"""Offline cloud-tool checks: temporary bindings and mocked HTTP only."""
import contextlib
import getpass
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import types
import unittest
from unittest.mock import patch

import cloud_smoke
import prepare_cloud


ORIGIN = 'https://cloud.example.test'
PASSWORD = 'SyntheticPassForOfflineTest'
BASE = {'PUBLIC_ORIGIN': ORIGIN, 'DEVICE_ID': 'synthetic-device',
        'DEVICE_KEY': 'synthetic-device-key', 'CALLER_INVITE': 'legacy-' + 'i' * 40,
        'INVITE_EXPIRES_AT': '1800000000', 'AGORA_APP_ID': 'synthetic-app',
        'AGORA_APP_CERTIFICATE': 'synthetic-cert', 'DEEPSEEK_API_KEY': 'synthetic-deepseek',
        'FISH_AUDIO_API_KEY': 'synthetic-fish'}


class CloudToolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='stackchan-cloud-tools-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.directory = self.root / 'private/cloud'
        self.directory.mkdir(parents=True)
        self.bindings = self.directory / 'bindings.json'
        for module in (prepare_cloud, cloud_smoke):
            p = patch.object(module, 'ROOT', self.root)
            p.start(); self.addCleanup(p.stop)
        p = patch('socket.socket.connect', side_effect=AssertionError('network forbidden'))
        p.start(); self.addCleanup(p.stop)
        old_mask = os.umask(0o077)
        self.addCleanup(os.umask, old_mask)

    def write_bindings(self, values):
        self.bindings.write_text(json.dumps(values, indent=2) + '\n')

    def prepare(self, password=PASSWORD):
        output = io.StringIO()
        with patch.object(prepare_cloud.getpass, 'getpass', return_value=password) as hidden, \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            prepare_cloud.main(['--origin', ORIGIN])
        return output.getvalue(), hidden

    def test_add_password_preserves_existing_secrets_and_legacy_link(self):
        self.write_bindings(BASE)
        legacy = self.directory / 'invite-url.txt'
        legacy.write_text('synthetic-old-rollback-link')
        output, hidden = self.prepare(' Exact Synthetic Password ')
        values = json.loads(self.bindings.read_text())
        self.assertEqual({key: values[key] for key in BASE}, BASE)
        self.assertEqual(values['CALLER_PASSWORD'], ' Exact Synthetic Password ')
        hidden.assert_called_once_with('Website password (hidden): ')
        self.assertEqual((self.directory / 'caller-url.txt').read_text(), ORIGIN + '/\n')
        self.assertEqual(legacy.read_text(), 'synthetic-old-rollback-link')
        self.assertEqual(stat.S_IMODE(self.bindings.stat().st_mode), 0o600)
        for secret in [*BASE.values(), values['CALLER_PASSWORD']]:
            self.assertNotIn(secret, output)
        self.assertFalse((self.directory / 'local-session-header.backup').exists())

    def test_existing_password_is_not_prompted_or_rewritten(self):
        self.write_bindings(BASE | {'CALLER_PASSWORD': PASSWORD})
        original = self.bindings.read_bytes()
        output, hidden = self.prepare('replacement-must-not-be-used')
        hidden.assert_not_called()
        self.assertEqual(self.bindings.read_bytes(), original)
        self.assertNotIn(PASSWORD, output)

    def test_new_bindings_use_hidden_password_and_only_bare_share_url(self):
        values = {k: BASE[k] for k in ('AGORA_APP_ID', 'AGORA_APP_CERTIFICATE',
                                     'DEEPSEEK_API_KEY', 'FISH_AUDIO_API_KEY')}
        dotenv = types.SimpleNamespace(dotenv_values=lambda _: values)
        with patch.dict('sys.modules', {'dotenv': dotenv}):
            output, hidden = self.prepare()
        result = json.loads(self.bindings.read_text())
        self.assertEqual(result['CALLER_PASSWORD'], PASSWORD)
        self.assertEqual({key: result[key] for key in values}, values)
        self.assertEqual(len(result['DEVICE_KEY']), 64)
        self.assertGreaterEqual(len(result['CALLER_INVITE']), 32)
        self.assertFalse((self.directory / 'invite-url.txt').exists())
        self.assertEqual((self.directory / 'caller-url.txt').read_text(), ORIGIN + '/\n')
        self.assertNotIn(PASSWORD, output)
        hidden.assert_called_once()

    def test_password_bounds_match_server_without_trimming(self):
        for value in (' ', 'a' * 128, '\u754c' * 85):
            self.assertTrue(prepare_cloud.valid_password(value))
        for value in ('', 'a' * 129, '\u754c' * 86, '\ud800', None, 123):
            self.assertFalse(prepare_cloud.valid_password(value))

    def test_invalid_or_unavailable_hidden_input_never_writes(self):
        self.write_bindings(BASE)
        original = self.bindings.read_bytes()
        for failure in ('', 'a' * 129, getpass.GetPassWarning('no terminal'), EOFError()):
            mock = {'side_effect': failure} if isinstance(failure, Exception) else {'return_value': failure}
            with patch.object(prepare_cloud.getpass, 'getpass', **mock), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                prepare_cloud.main(['--origin', ORIGIN])
            self.assertEqual(self.bindings.read_bytes(), original)
            self.assertFalse((self.directory / 'caller-url.txt').exists())

    def test_bad_existing_password_is_not_silently_rotated(self):
        self.write_bindings(BASE | {'CALLER_PASSWORD': ''})
        original = self.bindings.read_bytes()
        with patch.object(prepare_cloud.getpass, 'getpass') as hidden, \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            prepare_cloud.main(['--origin', ORIGIN])
        hidden.assert_not_called()
        self.assertEqual(self.bindings.read_bytes(), original)

    def test_explicit_provision_never_copies_website_password_to_device(self):
        self.write_bindings(BASE | {'CALLER_PASSWORD': PASSWORD})
        header = self.root / 'esp-webrtc-solution/solutions/agora_demo/main/stackchan_session_local.h'
        header.parent.mkdir(parents=True)
        original = '#define KEEP_AUDIO_CONFIGURATION 1\n#define STACKCHAN_CONTROL_KEY "old-synthetic-key"\n'
        header.write_text(original)
        with contextlib.redirect_stdout(io.StringIO()), patch.object(prepare_cloud.getpass, 'getpass') as hidden:
            prepare_cloud.main(['--origin', ORIGIN, '--provision'])
        hidden.assert_not_called()
        self.assertEqual((self.directory / 'local-session-header.backup').read_text(), original)
        result = header.read_text()
        self.assertIn('#define KEEP_AUDIO_CONFIGURATION 1\n', result)
        self.assertIn(BASE['DEVICE_KEY'], result)
        self.assertNotIn(PASSWORD, result)
        self.assertNotIn(BASE['CALLER_INVITE'], result)

    def smoke(self, online=False, auth_failure=False):
        self.write_bindings(BASE | {'CALLER_PASSWORD': PASSWORD})
        self.requests = []
        def request(method, url, **kwargs):
            path = url.removeprefix(ORIGIN)
            self.requests.append((method, path, kwargs))
            self.assertFalse(kwargs['allow_redirects'])
            if path == '/healthz': status, value = 200, {'enabled': True}
            elif path == '/auth/session':
                self.assertEqual(kwargs['json'], {'password': PASSWORD})
                status, value = (401, {'error': PASSWORD}) if auth_failure else (200, {'access_token': 'synthetic-session'})
            elif path == '/status':
                status, value = (200, {'device_online': online, 'busy': False}) if 'Authorization' in kwargs['headers'] else (401, {'error': 'session_required'})
            elif path == '/ai/start':
                status, value = 200, {'session_id': 'synthetic-session-id',
                    'whip_url': 'https://ap-webrtc-whip.ap.sd-rtn.com/pub/stackchan-ai-synthetic'}
            else: status, value = 200, {}
            return types.SimpleNamespace(status_code=status, json=lambda: value)
        output = io.StringIO()
        session = types.SimpleNamespace(request=request)
        with patch.object(cloud_smoke.requests, 'Session', return_value=session), contextlib.redirect_stdout(output):
            if online or auth_failure:
                with self.assertRaises(RuntimeError): cloud_smoke.main(['--simulate-device'])
            else: cloud_smoke.main(['--simulate-device'])
        persisted = (self.directory / 'smoke-results.json').read_text()
        for secret in (PASSWORD, BASE['CALLER_INVITE'], BASE['DEVICE_KEY'], 'synthetic-session'):
            self.assertNotIn(secret, output.getvalue())
            self.assertNotIn(secret, persisted)

    def test_smoke_uses_password_and_separate_device_auth(self):
        self.smoke()
        paths = [path for _, path, _ in self.requests]
        self.assertEqual(paths, ['/healthz', '/status', '/auth/session', '/status',
                                 '/device/poll', '/ai/start', '/ai/heartbeat', '/ai/stop'])
        for _, path, kwargs in self.requests:
            if path.startswith(('/device/', '/ai/')):
                self.assertEqual(kwargs['headers']['Authorization'], 'Bearer ' + BASE['DEVICE_KEY'])
                self.assertNotIn(PASSWORD, json.dumps(kwargs))

    def test_smoke_online_guard_still_prevents_simulation(self):
        self.smoke(online=True)
        self.assertFalse(any(path.startswith(('/device/', '/ai/')) for _, path, _ in self.requests))

    def test_smoke_never_logs_unknown_server_error_as_password(self):
        self.smoke(auth_failure=True)
        self.assertEqual(len(self.requests), 3)

    def test_smoke_missing_password_refuses_before_network(self):
        self.write_bindings(BASE)
        with patch.object(cloud_smoke.requests, 'Session') as session, \
                self.assertRaisesRegex(RuntimeError, '^Cloud caller password is missing;'):
            cloud_smoke.main(['--simulate-device'])
        session.assert_not_called()

    def test_smoke_still_requires_explicit_simulation_flag(self):
        with patch.object(cloud_smoke.requests, 'Session') as session, \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cloud_smoke.main([])
        session.assert_not_called()


if __name__ == '__main__':
    unittest.main()
