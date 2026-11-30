"""Local transcript endpoint: provenance, privacy, cache and session isolation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from microphone_monitor import HOST, handler_class
from transcript_reader import TranscriptReader, history_items, response


class FakeSocket:
    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = bytearray()

    def makefile(self, *_):
        return self.request

    def sendall(self, value):
        self.response.extend(value)


class MonitorHTTPTests(unittest.TestCase):
    def request(self, provider, *, path='/transcript', headers=None):
        fields = {'Host': HOST, 'Origin': f'http://{HOST}', 'Sec-Fetch-Site': 'same-origin'}
        for key, value in (headers or {}).items():
            if value is None:
                fields.pop(key, None)
            else:
                fields[key] = value
        raw = f'GET {path} HTTP/1.1\r\n'
        raw += ''.join(f'{key}: {value}\r\n' for key, value in fields.items()) + '\r\n'
        connection = FakeSocket(raw.encode())
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            handler_class(lambda: {'test': 'session'}, provider)(connection, ('127.0.0.1', 1234), object())
        head, body = bytes(connection.response).split(b'\r\n\r\n', 1)
        return int(head.split(b' ', 2)[1]), json.loads(body), head, output.getvalue()

    def test_exact_text_whitelist_and_no_store_no_logging(self):
        original = '实际识别文字 <script> & "quotes"\n第二行'
        value = response('active', 'a' * 32, items=[{'index': 0, 'role': 'user', 'text': original,
                                                  'speechStartMs': 10, 'speechEndMs': None,
                                                  'token': 'SECRET'}])
        value['private_key'] = 'SECRET'
        code, body, headers, output = self.request(lambda: value)
        self.assertEqual(code, 200)
        self.assertEqual(body['items'][0]['text'], original)
        self.assertEqual(set(body), {'sessionId', 'status', 'provider', 'model', 'language', 'items', 'message'})
        self.assertNotIn('SECRET', json.dumps(body))
        self.assertEqual(output, '')
        self.assertIn(b'Cache-Control: no-store', headers)
        self.assertIn(b'Permissions-Policy: microphone=(), camera=(), display-capture=()', headers)

    def test_origin_guards_precede_provider(self):
        calls = []
        for fields in ({'Host': 'evil.example'}, {'Host': None}, {'Origin': 'null'},
                       {'Origin': 'https://evil.example'}, {'Sec-Fetch-Site': 'cross-site'},
                       {'Sec-Fetch-Site': 'same-site'}):
            code, _, _, _ = self.request(lambda: calls.append(1), headers=fields)
            self.assertEqual(code, 403)
        self.assertEqual(calls, [])

    def test_missing_provider_and_upstream_exception_are_fixed_errors(self):
        def fail():
            raise RuntimeError('SECRET request and conversation text')
        for provider in (None, fail):
            code, body, _, output = self.request(provider)
            self.assertEqual((code, body['status'], body['items']), (200, 'error', []))
            self.assertNotIn('SECRET', json.dumps(body) + output)
        self.assertEqual(self.request(None, path='/session')[1], {'test': 'session'})


class TranscriptReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'journal.json'
        self.clock = 1000
        self.tick = 0
        self.readers = []
        self.save_session('a')

    def tearDown(self):
        for reader in self.readers:
            reader.close()
        self.temp.cleanup()

    def save_session(self, letter, *, agent_id=None, expiry=1600):
        row = {'session_id': letter * 32, 'channel': 'stackchan-ai-' + letter * 32,
               'agent_id': agent_id if agent_id is not None else 'agent-' + letter,
               'expires_at': expiry}
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(row)); tmp.replace(self.path)

    def reader(self, fetch):
        reader = TranscriptReader(self.path, fetch_history=fetch,
                                  now=lambda: self.clock, monotonic=lambda: self.tick)
        self.readers.append(reader)
        return reader

    def test_only_real_strings_and_supported_roles_preserve_empty(self):
        history = {'contents': [
            {'role': 'user', 'content': ''}, {'role': 'assistant', 'content': ' 原样 '},
            {'role': 'user', 'content': None}, {'role': 'user'},
            {'role': 'system', 'content': 'private prompt'},
            SimpleNamespace(role='user', content='你好', speech_start_ms=123,
                            speech_end_ms=float('nan'), key='private') ]}
        result = self.reader(lambda _: history)()
        self.assertEqual([x['text'] for x in result['items']], ['', ' 原样 ', '你好'])
        self.assertEqual([x['index'] for x in result['items']], [0, 1, 5])
        self.assertIsNone(result['items'][-1]['speechEndMs'])
        self.assertEqual(result['items'][-1]['speechStartMs'], 123)
        self.assertEqual(sorted(p.name for p in Path(self.temp.name).iterdir()), ['journal.json'])

    def test_cache_has_two_second_ttl_and_responses_are_independent(self):
        calls = []
        reader = self.reader(lambda row: calls.append(row['agent_id']) or
                             {'contents': [{'role': 'user', 'content': 'recognition'}]})
        first = reader(); first['items'][0]['text'] = 'mutated by caller'
        self.tick = 1.9
        self.assertEqual(reader()['items'][0]['text'], 'recognition')
        self.assertEqual(len(calls), 1)
        self.tick = 2.1; reader()
        self.assertEqual(len(calls), 2)

    def test_concurrent_requests_share_one_cloud_fetch(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        def fetch(row):
            calls.append(row['agent_id']); entered.set(); release.wait(2)
            return {'contents': [{'role': 'user', 'content': 'same result'}]}
        reader = self.reader(fetch)
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(reader) for _ in range(6)]
            self.assertTrue(entered.wait(1)); release.set()
            values = [future.result(3) for future in futures]
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(value == values[0] for value in values))

    def test_session_change_during_fetch_discards_late_old_text(self):
        entered, release = threading.Event(), threading.Event()
        def fetch(row):
            if row['agent_id'] == 'agent-a':
                entered.set(); release.wait(2)
                return {'contents': [{'role': 'user', 'content': 'OLD-PRIVATE-TEXT'}]}
            return {'contents': [{'role': 'user', 'content': 'new session'}]}
        reader = self.reader(fetch)
        with ThreadPoolExecutor() as pool:
            first = pool.submit(reader); self.assertTrue(entered.wait(1))
            self.save_session('b'); release.set(); result = first.result(3)
        self.assertEqual(result['sessionId'], 'b' * 32)
        self.assertEqual(result['items'], [])
        self.assertNotIn('OLD-PRIVATE-TEXT', json.dumps(result))
        self.assertEqual(reader()['items'][0]['text'], 'new session')

    def test_stopping_during_fetch_discards_late_text(self):
        entered, release = threading.Event(), threading.Event()
        def fetch(_):
            entered.set(); release.wait(2)
            return {'contents': [{'role': 'user', 'content': 'OLD-PRIVATE-TEXT'}]}
        reader = self.reader(fetch)
        with ThreadPoolExecutor() as pool:
            future = pool.submit(reader); self.assertTrue(entered.wait(1))
            self.path.unlink(); release.set(); result = future.result(3)
        self.assertEqual(result['status'], 'idle')
        self.assertEqual(result['items'], [])

    def test_errors_cached_and_no_upstream_details_or_stale_text(self):
        calls = []
        def fetch(_):
            calls.append(1)
            raise RuntimeError('SECRET transcript and authorization')
        reader = self.reader(fetch)
        for _ in range(3):
            result = reader()
            self.assertEqual(result['status'], 'error')
            self.assertEqual(result['items'], [])
            self.assertNotIn('SECRET', json.dumps(result))
        self.assertEqual(len(calls), 1)

    def test_idle_expired_and_starting_do_not_query_cloud(self):
        calls = []
        reader = self.reader(lambda _: calls.append(1))
        self.save_session('a', expiry=999)
        self.assertEqual(reader()['status'], 'idle')
        self.save_session('a', agent_id='')
        self.assertEqual(reader()['status'], 'active')
        self.path.unlink()
        self.assertEqual(reader()['status'], 'idle')
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
