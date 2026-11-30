"""Diagnostics must not leak speech, credentials, identifiers, or exception text."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from query_ai_health import read_journal, safe_error, state_name, summarize_history


class HealthSummaryTests(unittest.TestCase):
    def test_history_emits_counts_types_and_numeric_timings_only(self):
        private = 'PRIVATE-SPEECH-KEY-CHANNEL-DO-NOT-PRINT'
        response = SimpleNamespace(status='RUNNING', agent_id=private, contents=[
            SimpleNamespace(role='user', content=private, speech_start_ms=20,
                            speech_end_ms=700, speech_algorithmic_delay=15, token=private),
            {'role': 'assistant', 'content': private, 'speech_start_ms': 1000,
             'speech_end_ms': 2000, 'unrecognized_private_field': private},
            {'role': private, 'content': [{'text': private, 'audio': private}],
             'speech_start_ms': private, 'speech_end_ms': float('inf')},
        ])
        result = summarize_history(response)
        self.assertEqual(result['role_counts'], {'user': 1, 'assistant': 1, 'system': 0,
                                                'tool': 0, 'unknown': 1})
        self.assertEqual(result['content_type_counts'], {'string': 2, 'list': 1})
        self.assertEqual(result['speech_timings']['user']['last_end_ms'], 700)
        self.assertNotIn('unknown', result['speech_timings'])
        self.assertNotIn(private, json.dumps(result, allow_nan=False))

    def test_unexpected_payload_is_not_stringified(self):
        result = summarize_history({'status': 'SECRET-STATUS', 'contents': 'SECRET-CONTENT'})
        self.assertEqual(result['contents_type'], 'string')
        self.assertEqual(result['state'], 'UNKNOWN')
        self.assertNotIn('SECRET', json.dumps(result))

    def test_errors_emit_http_status_and_fixed_code_only(self):
        exc = RuntimeError('PRIVATE API-KEY AND REQUEST BODY')
        exc.status_code = 401
        self.assertEqual(safe_error(exc), {'status': 'error', 'error': 'http_error', 'http_status': 401})
        exc.status_code = 'PRIVATE'
        self.assertEqual(safe_error(exc)['http_status'], None)
        self.assertNotIn('PRIVATE', json.dumps(safe_error(exc)))

    def test_journal_status_does_not_reveal_file_content(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'journal.json'
            self.assertEqual(read_journal(path), (None, 'absent'))
            path.write_text('{bad-json-secret')
            self.assertEqual(read_journal(path), (None, 'unreadable'))
            path.write_text(json.dumps({'channel': 'wrong-secret-value'}))
            self.assertEqual(read_journal(path), (None, 'invalid_or_starting'))

    def test_status_allowlist(self):
        self.assertEqual(state_name('RUNNING'), 'RUNNING')
        self.assertEqual(state_name(2), 'RUNNING')
        self.assertEqual(state_name('private arbitrary status'), 'UNKNOWN')
        self.assertEqual(state_name(True), 'UNKNOWN')


if __name__ == '__main__':
    unittest.main()
