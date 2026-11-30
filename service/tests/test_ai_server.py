"""Exercise the real HTTP parser/handler with a fake manager and socket.

No listener, cloud SDK, credentials, or device is used. Run with:
    python3 -m unittest discover -s service/tests -p test_ai_server.py
"""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_server import handler_class
from stackchan_ai import SessionError


class FakeManager:
    def __init__(self):
        self.calls = []
        self.error = None

    def record(self, action, value, result):
        self.calls.append((action, value))
        if self.error:
            raise self.error
        return result

    def start(self, request_id):
        return self.record('start', request_id, {'session_id': 'session001'})

    def heartbeat(self, session_id):
        return self.record('heartbeat', session_id, {'state': 'active'})

    def stop(self, **identifier):
        return self.record('stop', identifier, {'state': 'stopped'})


class FakeSocket:
    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = bytearray()

    def makefile(self, *_):
        return self.request

    def sendall(self, value):
        self.response.extend(value)

    def settimeout(self, _):
        pass


class HTTPControlTests(unittest.TestCase):
    def setUp(self):
        self.manager = FakeManager()
        self.handler = handler_class(self.manager, {
            'host': '192.0.2.1', 'port': 8767, 'key': 'test-key-only',
        })

    def request(self, path='/ai/start', value=None, *, headers=None,
                body=None, method='POST'):
        if body is None:
            body = json.dumps(value if value is not None else {'request_id': 'request001'}).encode()
        fields = {
            'Host': '192.0.2.1:8767', 'Authorization': 'Bearer test-key-only',
            'Content-Type': 'application/json', 'Content-Length': str(len(body)),
        }
        for key, value in (headers or {}).items():
            if value is None:
                fields.pop(key, None)
            else:
                fields[key] = value
        request = f'{method} {path} HTTP/1.1\r\n'.encode()
        request += ''.join(f'{key}: {value}\r\n' for key, value in fields.items()).encode('latin-1')
        connection = FakeSocket(request + b'\r\n' + body)
        output = io.StringIO()
        with redirect_stdout(output):
            self.handler(connection, ('127.0.0.1', 12345), object())
        head, payload = bytes(connection.response).split(b'\r\n\r\n', 1)
        status = int(head.split(b' ', 2)[1])
        return status, payload, output.getvalue(), head

    def assert_rejected(self, status, **kwargs):
        before = list(self.manager.calls)
        result = self.request(**kwargs)
        self.assertEqual(result[0], status)
        self.assertEqual(self.manager.calls, before)

    def test_valid_start_and_response_privacy_headers(self):
        status, payload, _, headers = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(payload), {'session_id': 'session001'})
        self.assertEqual(self.manager.calls, [('start', 'request001')])
        self.assertIn(b'Cache-Control: no-store', headers)
        self.assertIn(b'Connection: close', headers)

    def test_heartbeat_and_both_stop_identifier_forms(self):
        self.assertEqual(self.request('/ai/heartbeat', {'session_id': 'session001'})[0], 200)
        self.assertEqual(self.request('/ai/stop', {'session_id': 'session001'})[0], 200)
        self.assertEqual(self.request('/ai/stop', {'request_id': 'request001'})[0], 200)
        self.assertEqual(self.manager.calls, [
            ('heartbeat', 'session001'),
            ('stop', {'session_id': 'session001'}),
            ('stop', {'request_id': 'request001'}),
        ])

    def test_authentication_and_browser_headers(self):
        for headers in (
            {'Authorization': None}, {'Authorization': 'Bearer wrong'},
            {'Authorization': 'Bearer \u00f1'}, {'Host': None},
            {'Host': 'attacker.example:8767'}, {'Origin': 'http://192.0.2.1:8767'},
            {'Origin': 'null'}, {'Sec-Fetch-Site': 'same-origin'},
        ):
            with self.subTest(headers=headers):
                self.assert_rejected(403, headers=headers)

    def test_route_and_content_type(self):
        self.assert_rejected(404, path='/ai/start?extra=true')
        self.assert_rejected(501, method='GET')
        self.assert_rejected(415, headers={'Content-Type': 'text/plain'})
        self.assert_rejected(415, headers={'Transfer-Encoding': 'chunked'})

    def test_body_size_encoding_and_shape(self):
        for body, headers in (
            (b'', {}), (b'x' * 257, {}), (b'{', {}), (b'\xff', {}),
            (b'[]', {}), (b'{}', {}), (b'{"request_id":123}', {}),
            (b'{"session_id":"session001"}', {}),
            (b'{"request_id":"request001","extra":true}', {}),
            (b'{"request_id":"request001"}', {'Content-Length': '64'}),
            (b'{"request_id":"request001"}', {'Content-Length': None}),
        ):
            with self.subTest(body=body, headers=headers):
                self.assert_rejected(400, body=body, headers=headers)
        self.assert_rejected(400, path='/ai/stop', value={
            'session_id': 'session001', 'request_id': 'request001',
        })

    def test_manager_error_status_preserved(self):
        for code, status in [('session_busy', 409), ('session_expired', 410), ('operation_pending', 503)]:
            self.manager.error = SessionError(code, status)
            actual, payload, _, _ = self.request()
            self.assertEqual(actual, status)
            self.assertEqual(json.loads(payload), {'error': code})

    def test_unexpected_error_details_not_exposed(self):
        self.manager.error = RuntimeError('do-not-expose-this-value')
        status, payload, output, _ = self.request()
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(payload), {'error': 'service_unavailable'})
        self.assertNotIn('do-not-expose', output)
        self.assertNotIn(b'do-not-expose', payload)


if __name__ == '__main__':
    unittest.main()
