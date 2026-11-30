"""Lifecycle tests with an async cloud double; never contact Agora or record audio."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stackchan_ai import Manager, SessionError


class Cloud:
    def __init__(self):
        self.started = []
        self.stopped = []
        self.recovered = []
        self.hold_start = False
        self.entered = threading.Event()
        self.release = threading.Event()
        self.fail_stop = False
        self.fail_start = False

    async def start(self, channel, name, ttl):
        self.started.append((channel, name, ttl))
        self.entered.set()
        if self.hold_start:
            while not self.release.is_set():
                await asyncio.sleep(0.01)
        if self.fail_start:
            raise RuntimeError('DO NOT LEAK PROVIDER KEY')
        return 'test-agent-id'

    async def stop(self, agent_id):
        if self.fail_stop:
            raise RuntimeError('DO NOT LEAK PROVIDER KEY')
        self.stopped.append(agent_id)

    async def recover(self, channel):
        if self.fail_stop:
            raise RuntimeError('DO NOT LEAK PROVIDER KEY')
        self.recovered.append(channel)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'journal.json'
        self.cloud = Cloud()
        self.now = 1000
        self.manager = self.new_manager()

    def new_manager(self):
        return Manager(self.cloud, lambda channel, expiry: 'test-short-lived-token',
                       self.path, max_seconds=60, lease_seconds=10,
                       clock=lambda: self.now)

    def tearDown(self):
        self.cloud.release.set()
        self.cloud.fail_stop = False
        self.manager.close()
        self.temp.cleanup()

    def eventually(self, predicate):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.025)
        self.fail('condition did not become true')

    def test_second_manager_cannot_reap_live_first_manager(self):
        self.manager.start('request_0020')
        with self.assertRaises(SessionError) as error:
            self.new_manager()
        self.assertEqual(error.exception.code, 'service_already_running')
        self.assertEqual(self.cloud.stopped, [])

    def test_retry_reuses_session_and_stopped_request_never_restarts(self):
        result = self.manager.start('request_0001')
        self.assertEqual(result['server_time'], self.now)
        self.assertEqual(result['expires_at'] - result['server_time'], 60)
        self.assertEqual(self.manager.start('request_0001'), result)
        self.assertEqual(len(self.cloud.started), 1)
        self.assertTrue(self.manager.heartbeat(result['session_id'])['active'])
        journal = self.path.read_text()
        self.assertNotIn('token', journal)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.manager.stop(session_id=result['session_id'])
        self.assertEqual(self.cloud.stopped, ['test-agent-id'])
        self.assertFalse(self.path.exists())
        with self.assertRaises(SessionError) as error:
            self.manager.start('request_0001')
        self.assertEqual(error.exception.code, 'request_already_stopped')
        self.assertFalse(self.manager.stop(session_id=result['session_id'])['active'])

    def test_stop_during_join_never_returns_live_credentials(self):
        self.cloud.hold_start = True
        with ThreadPoolExecutor() as executor:
            result = executor.submit(self.manager.start, 'request_0002')
            self.assertTrue(self.cloud.entered.wait(1))
            stopped = self.manager.stop(request_id='request_0002')
            self.assertFalse(stopped['active'])
            self.cloud.release.set()
            with self.assertRaises(SessionError) as error:
                result.result(2)
        self.assertEqual(error.exception.code, 'start_canceled')
        self.assertEqual(self.cloud.stopped, ['test-agent-id'])
        self.assertFalse(self.path.exists())

    def test_delayed_start_after_stop_is_blocked(self):
        self.manager.stop(request_id='request_0003')
        with self.assertRaises(SessionError):
            self.manager.start('request_0003')
        self.assertEqual(self.cloud.started, [])

    def test_lost_heartbeat_stops_cloud_and_rejects_revival(self):
        result = self.manager.start('request_0004')
        self.now += 11
        with self.assertRaises(SessionError) as error:
            self.manager.heartbeat(result['session_id'])
        self.assertEqual(error.exception.code, 'session_expired')
        self.eventually(lambda: bool(self.cloud.stopped))
        self.assertFalse(self.path.exists())

    def test_hard_deadline_cannot_be_extended_with_heartbeats(self):
        result = self.manager.start('request_0005')
        for _ in range(6):
            self.now += 9
            self.manager.heartbeat(result['session_id'])
        self.now += 7
        with self.assertRaises(SessionError):
            self.manager.heartbeat(result['session_id'])
        self.eventually(lambda: bool(self.cloud.stopped))

    def test_failed_stop_blocks_new_session_and_retains_recovery(self):
        result = self.manager.start('request_0006')
        self.cloud.fail_stop = True
        with self.assertRaises(SessionError) as error:
            self.manager.stop(session_id=result['session_id'])
        self.assertEqual(str(error.exception), 'cleanup_pending')
        self.assertTrue(self.path.exists())
        with self.assertRaises(SessionError):
            self.manager.start('request_0007')
        self.cloud.fail_stop = False
        self.eventually(lambda: not self.path.exists())
        self.manager.start('request_0007')

    def test_journal_recovers_known_and_unknown_cloud_outcomes(self):
        self.manager.close()
        for agent_id in ('test-agent-id', ''):
            self.path.write_text(json.dumps({
                'request_id': 'request_0008', 'session_id': 'a' * 32,
                'channel': 'stackchan-ai-' + 'b' * 32, 'agent_id': agent_id,
                'created_at': 900, 'expires_at': 960}))
            self.manager = self.new_manager()
            if not agent_id:
                self.assertTrue(self.path.exists())
                self.now += 36
                self.eventually(lambda: not self.path.exists())
            self.assertFalse(self.path.exists())
            self.manager.close()
        self.assertIn('test-agent-id', self.cloud.stopped)
        self.assertIn('stackchan-ai-' + 'b' * 32, self.cloud.recovered)

    def test_failed_join_has_safe_error_and_recovery_quarantine(self):
        self.cloud.fail_start = True
        with self.assertRaises(SessionError) as error:
            self.manager.start('request_0009')
        self.assertEqual(str(error.exception), 'agent_start_failed')
        self.assertTrue(self.path.exists())
        with self.assertRaises(SessionError):
            self.manager.start('request_0010')
        self.now += 36
        self.eventually(lambda: not self.path.exists())


if __name__ == '__main__':
    unittest.main()
