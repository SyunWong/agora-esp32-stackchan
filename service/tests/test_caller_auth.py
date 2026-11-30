"""Offline public-caller authorization, HTTP guards and call-scope regressions."""
from contextlib import nullcontext, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from caller_auth import CallerAuth
from stackchan_ai import SessionError
from stackchan_calls import caller_handler_class

INVITE = 'aB3dE6gH9jK2mN5pQ8sT1vW4yZ7_cF0iL3oR6uX9zA2'
OTHER_INVITE = 'xB3dE6gH9jK2mN5pQ8sT1vW4yZ7_cF0iL3oR6uX9zA2'
ORIGIN = 'https://calls.example.test'


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.auth = CallerAuth(INVITE, clock=lambda: self.now)

    def session(self, ip='192.0.2.1'):
        return self.auth.exchange(INVITE, ip)['access_token']

    def assert_error(self, code, fn):
        with self.assertRaises(SessionError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)

    def test_hash_only_state_and_fifteen_minute_session(self):
        session = self.auth.exchange(INVITE, '192.0.2.1')
        self.assertEqual(session['expires_at'], self.now + 900)
        self.assertEqual(self.auth.invite_expires_at, self.now + 30 * 86400)
        self.assertEqual(self.auth.authorize(session['access_token']), self.auth.invite_id)
        state = repr(vars(self.auth))
        for value in (INVITE, session['access_token'], '192.0.2.1'):
            self.assertNotIn(value, state)
        self.now += 900
        self.assert_error('session_expired', lambda: self.auth.authorize(session['access_token']))

    def test_configured_invite_expiry_bounds_session(self):
        auth = CallerAuth(INVITE, invite_expires_at=self.now + 30, clock=lambda: self.now)
        session = auth.exchange(INVITE, '192.0.2.1')
        self.assertEqual(session['expires_at'], self.now + 30)
        self.now += 30
        self.assert_error('invitation_expired', lambda: auth.exchange(INVITE, '192.0.2.1'))
        self.assert_error('session_expired', lambda: auth.authorize(session['access_token']))

    def test_secret_rotation_and_restart_invalidate_sessions(self):
        session = self.session()
        for secret in (INVITE, OTHER_INVITE):
            replacement = CallerAuth(secret, clock=lambda: self.now)
            self.assert_error('session_expired', lambda: replacement.authorize(session))
        replacement = CallerAuth(OTHER_INVITE, clock=lambda: self.now)
        self.assert_error('invitation_invalid', lambda: replacement.exchange(INVITE, '192.0.2.1'))
        self.assertNotEqual(replacement.invite_id, self.auth.invite_id)

    def test_exchange_limits_include_wrong_guesses_and_recover(self):
        for _ in range(self.auth.EXCHANGES_PER_IP_MINUTE):
            self.assert_error('invitation_invalid', lambda: self.auth.exchange('wrong', '192.0.2.1'))
        self.assert_error('rate_limited', lambda: self.session())
        self.assertTrue(self.session('192.0.2.2'))
        self.now += 60
        self.assertTrue(self.session())

    def test_create_rate_does_not_expire_or_limit_session_authorization(self):
        session = self.session()
        for _ in range(self.auth.CREATES_PER_SESSION_MINUTE):
            self.auth.admit_create(session)
        self.assert_error('rate_limited', lambda: self.auth.admit_create(session))
        for _ in range(100):
            self.assertEqual(self.auth.authorize(session), self.auth.invite_id)
        self.now += 60
        self.auth.admit_create(session)

    def test_new_sessions_cannot_bypass_total_create_limit(self):
        for index in range(4):
            session = self.session('192.0.2.' + str(index + 1))
            for _ in range(3):
                self.auth.admit_create(session)
        session = self.session('192.0.2.10')
        self.assert_error('rate_limited', lambda: self.auth.admit_create(session))

    def test_invalid_secret_configuration_and_tokens(self):
        for value in ('short', 'a' * 257, 'a' * 31 + ' ', None):
            with self.assertRaises(ValueError):
                CallerAuth(value)
        for value in (None, '', 'a\n' * 40, '汉字' * 32):
            self.assert_error('session_required', lambda: self.auth.authorize(value))

    def test_single_threaded_owner_can_use_no_threading_lock(self):
        import builtins
        original_import = builtins.__import__
        def checked_import(name, *args, **kwargs):
            if name == 'threading':
                raise AssertionError('cloud constructor must not import threading')
            return original_import(name, *args, **kwargs)
        with patch('builtins.__import__', side_effect=checked_import):
            auth = CallerAuth(INVITE, clock=lambda: self.now, lock_factory=nullcontext)
            session = auth.exchange(INVITE, '192.0.2.1')['access_token']
            self.assertEqual(auth.authorize(session), auth.invite_id)
            auth.admit_create(session)

    def test_default_lock_still_protects_local_threads(self):
        from concurrent.futures import ThreadPoolExecutor
        session = self.session()
        def create(_):
            try:
                self.auth.admit_create(session)
                return True
            except SessionError as exc:
                self.assertEqual(exc.code, 'rate_limited')
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(create, range(20)))
        self.assertEqual(sum(results), self.auth.CREATES_PER_SESSION_MINUTE)


class FakeSocket:
    def __init__(self, raw):
        self.request, self.response = io.BytesIO(raw), bytearray()
    def makefile(self, *_):
        return self.request
    def sendall(self, value):
        self.response.extend(value)
    def settimeout(self, _):
        pass


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.auth = CallerAuth(INVITE, clock=lambda: self.now)
        self.creates, self.ends = [], []
        outer = self
        class Manager:
            def status(self):
                return {'device_online': True, 'busy': False}
            def create(self, request_id, caller_name, **kwargs):
                outer.creates.append((request_id, kwargs))
                return {'created': True}
            def caller_end(self, call_id, capability):
                outer.ends.append((call_id, capability))
                if capability != 'existing-call-capability':
                    raise SessionError('forbidden', 403)
                return {'ended': True}
            caller_poll = caller_end
        self.manager = Manager()
        self.temp = tempfile.TemporaryDirectory()
        for filename in ('caller.html', 'agora.js'):
            (Path(self.temp.name) / filename).write_text('static-test')
        self.handler = caller_handler_class(self.manager, self.temp.name, public_origin=ORIGIN, auth=self.auth)

    def tearDown(self):
        self.temp.cleanup()

    def request(self, path, *, body=None, headers=None, method='POST', handler=None, ip='192.0.2.1'):
        fields = {'Host': 'calls.example.test', 'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin',
                  'Content-Type': 'application/json'}
        fields.update(headers or {})
        fields = {key: value for key, value in fields.items() if value is not None}
        payload = json.dumps(body or {}).encode()
        fields['Content-Length'] = str(len(payload))
        raw = f'{method} {path} HTTP/1.1\r\n'.encode()
        raw += ''.join(f'{key}: {value}\r\n' for key, value in fields.items()).encode()
        sock = FakeSocket(raw + b'\r\n' + payload)
        with redirect_stdout(io.StringIO()) as logs:
            (handler or self.handler)(sock, (ip, 10000), object())
        head, content = bytes(sock.response).split(b'\r\n\r\n', 1)
        self.assertEqual(logs.getvalue(), '')
        return int(head.split()[1]), content, head

    def session(self):
        status, body, _ = self.request('/auth/session', body={'invite': INVITE})
        self.assertEqual(status, 200)
        return json.loads(body)['access_token']

    def test_public_mode_requires_auth_and_exact_https_origin(self):
        for kwargs in ({'public_origin': ORIGIN}, {'auth': self.auth},
                       {'public_origin': 'http://calls.example.test', 'auth': self.auth},
                       {'public_origin': ORIGIN + '/path', 'auth': self.auth}):
            with self.assertRaises(ValueError):
                caller_handler_class(self.manager, self.temp.name, **kwargs)
        for header in ({'Origin': None}, {'Origin': 'null'}, {'Origin': 'https://evil.test'},
                       {'Host': 'evil.test'}, {'Sec-Fetch-Site': 'same-site'}, {'Sec-Fetch-Site': 'cross-site'}):
            self.assertEqual(self.request('/auth/session', body={'invite': INVITE}, headers=header)[0], 403)

    def test_config_and_static_whitelist_do_not_disclose_presence(self):
        status, body, _ = self.request('/auth/config', method='GET', headers={'Origin': None})
        self.assertEqual((status, json.loads(body)), (200, {'required': True}))
        self.assertEqual(self.request('/status', method='GET')[0], 401)
        for path in ('/', '/agora.js'):
            self.assertEqual(self.request(path, method='GET')[0], 200)
        for path in ('/transcript', '/ai/start', '/index.html', '/private/ai-control.json'):
            self.assertEqual(self.request(path, method='GET')[0], 404)

    def test_invite_can_be_opened_from_other_site_as_top_level_navigation(self):
        headers = {'Origin': None, 'Sec-Fetch-Site': 'cross-site',
                   'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}
        self.assertEqual(self.request('/', method='GET', headers=headers)[0], 200)
        self.assertEqual(self.request('/status', method='GET', headers=headers)[0], 403)

    def test_session_only_authorizes_status_and_create(self):
        session = self.session()
        headers = {'Authorization': 'Bearer ' + session}
        self.assertEqual(self.request('/status', method='GET', headers=headers)[0], 200)
        body = {'request_id': '1' * 32, 'caller_name': 'Alex'}
        self.assertEqual(self.request('/calls', body=body)[0], 401)
        self.assertEqual(self.request('/calls', body=body, headers=headers)[0], 200)
        self.assertIs(self.creates[0][1]['caller_auth'], self.auth)
        self.assertEqual(self.creates[0][1]['caller_session'], session)
        self.assertEqual(self.request('/calls/end', body={'call_id': '1' * 32}, headers=headers)[0], 403)

    def test_identity_expiry_does_not_block_existing_call_end_or_poll(self):
        session = self.session()
        self.now += 901
        self.assertEqual(self.request('/status', method='GET', headers={'Authorization': 'Bearer ' + session})[0], 401)
        for path in ('/calls/end', '/calls/poll'):
            status, _, _ = self.request(path, body={'call_id': '1' * 32},
                headers={'Authorization': 'Bearer existing-call-capability'})
            self.assertEqual(status, 200)

    def test_forwarded_ip_is_ignored_unless_explicitly_trusted(self):
        for index in range(5):
            status, _, _ = self.request('/auth/session', body={'invite': 'bad'},
                                       headers={'X-Forwarded-For': '203.0.113.' + str(index)})
            self.assertEqual(status, 401)
        status, _, headers = self.request('/auth/session', body={'invite': INVITE})
        self.assertEqual(status, 429)
        self.assertIn(b'Retry-After: 60', headers)

    def test_internal_host_is_independent_of_public_https_origin(self):
        handler = caller_handler_class(self.manager, self.temp.name, host='container:8769',
                                       public_origin=ORIGIN, auth=self.auth)
        self.assertEqual(self.request('/auth/config', method='GET', handler=handler,
                                     headers={'Host': 'container:8769'})[0], 200)
        self.assertEqual(self.request('/auth/config', method='GET', handler=handler)[0], 403)


if __name__ == '__main__':
    unittest.main()
