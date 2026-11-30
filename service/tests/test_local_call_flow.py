"""Cross-component protocol checks: real HTTP handlers + both real managers.

The cloud provider and transport socket are the only fakes. No real credentials,
network, audio, hardware, or conversation content are used.
"""
import asyncio
from contextlib import redirect_stdout
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_server import handler_class
from stackchan_ai import Manager
from stackchan_calls import CallManager, caller_handler_class


class Clock:
    value = 1790000000

    def __call__(self):
        return self.value


class Cloud:
    def __init__(self):
        self.started, self.stopped, self.announced = [], [], []
        self.contents = []

    async def start(self, channel, name, ttl):
        self.started.append(channel)
        return 'fake-agent-' + str(len(self.started))

    async def stop(self, agent_id):
        self.stopped.append(agent_id)

    async def recover(self, channel):
        pass

    async def history(self, agent_id, channel):
        return {'contents': copy.deepcopy(self.contents)}

    async def speak(self, agent_id, channel, text):
        self.announced.append((agent_id, channel))

    async def confirm_stopped(self, agent_id, channel):
        return agent_id in self.stopped


class Socket:
    def __init__(self, data):
        self.input = io.BytesIO(data)
        self.output = bytearray()

    def makefile(self, *_):
        return self.input

    def sendall(self, data):
        self.output.extend(data)

    def settimeout(self, _):
        pass


class LocalCallFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.clock, self.cloud = Clock(), Cloud()
        self.ai = Manager(self.cloud, lambda channel, expiry: 'fake-ai-token',
                          Path(self.temp.name) / 'journal.json', clock=self.clock)

        def rtc(channel, expiry):
            return {'appId': 'fake-app', 'channel': channel, 'uid': '20002',
                    'robotUid': '20001', 'token': 'fake-caller-token',
                    'expiresAt': expiry, 'ttl': expiry - self.clock()}
        self.calls = CallManager(self.ai, lambda channel, expiry: 'fake-device-token',
                                 rtc, clock=self.clock, watch_interval=.01)
        self.device = handler_class(self.ai, {'host': '192.0.2.1', 'port': 8767,
                                              'key': 'fake-device-key'}, self.calls)
        self.browser = caller_handler_class(self.calls, Path(__file__).resolve().parents[1] / 'web')

    def tearDown(self):
        self.calls.close()
        self.ai.close()
        self.temp.cleanup()

    def request(self, device, path, value, capability=None):
        host = '192.0.2.1:8767' if device else '127.0.0.1:8769'
        headers = {'Host': host, 'Content-Type': 'application/json'}
        if device:
            headers['Authorization'] = 'Bearer fake-device-key'
        else:
            headers['Origin'] = 'http://' + host
            headers['Sec-Fetch-Site'] = 'same-origin'
            if capability is not None:
                headers['Authorization'] = 'Bearer ' + capability
        data = json.dumps(value).encode()
        headers['Content-Length'] = str(len(data))
        request = ('POST ' + path + ' HTTP/1.1\r\n' + ''.join(
            key + ': ' + value + '\r\n' for key, value in headers.items()) + '\r\n').encode() + data
        socket = Socket(request)
        with redirect_stdout(io.StringIO()):
            (self.device if device else self.browser)(socket, ('127.0.0.1', 12345), object())
        head, body = bytes(socket.output).split(b'\r\n\r\n', 1)
        return int(head.split(b' ')[1]), json.loads(body)

    def poll_device(self, session='', call='', state='idle', connected=False):
        return self.request(True, '/device/poll', {'state': state,
            'ai_session_id': session, 'call_id': call, 'media_connected': connected})

    def make_call(self, request_id='a' * 32):
        status, call = self.request(False, '/calls', {'request_id': request_id, 'caller_name': 'Alex'})
        self.assertEqual(status, 200)
        self.assertIsNone(call['rtc'])
        return call['call_id'], call['access_token']

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = predicate()
            if result:
                return result
            time.sleep(.01)
        self.fail('bounded protocol transition did not complete')

    def test_voice_answer_private_human_and_ai_resume(self):
        self.cloud.contents = [{'role': 'user', 'content': 'Answer.',
                                'speech_start_ms': (self.clock() - 10) * 1000}]
        status, ai = self.request(True, '/ai/start', {'request_id': 'initial-ai-request'})
        self.assertEqual(status, 200)
        self.poll_device(ai['session_id'], state='ai', connected=True)
        call_id, capability = self.make_call()
        self.poll_device(ai['session_id'], call_id, 'ringing', True)
        self.wait_for(lambda: self.cloud.announced)
        status, ringing = self.request(False, '/calls/poll', {'call_id': call_id}, capability)
        self.assertEqual(ringing['call']['state'], 'ringing')  # Old Answer cannot act.
        self.assertIsNone(ringing['rtc'])
        self.clock.value += 1
        self.cloud.contents.append({'role': 'user', 'content': 'Answer.',
                                    'speech_start_ms': self.clock() * 1000})
        self.wait_for(lambda: self.request(False, '/calls/poll', {'call_id': call_id}, capability)[1]['call']['state'] == 'accepting')
        self.assertEqual(self.request(True, '/device/call', {'call_id': call_id, 'action': 'ready'})[0], 409)
        self.assertEqual(self.request(True, '/ai/stop', {'request_id': 'initial-ai-request'})[1]['state'], 'stopped')

        def ready():
            status, value = self.request(True, '/device/call', {'call_id': call_id, 'action': 'ready'})
            return value if status == 200 and 'grant' in value else None
        accepted = self.wait_for(ready)
        self.assertIn('/pub/stackchan-human-', accepted['grant']['whip_url'])
        self.assertEqual(accepted['grant']['session_id'], call_id)
        status, caller = self.request(False, '/calls/poll', {'call_id': call_id}, capability)
        self.assertIn(caller['rtc']['channel'], accepted['grant']['whip_url'])
        self.assertEqual(caller['rtc']['uid'], '20002')
        self.assertEqual(self.request(True, '/ai/start', {'request_id': 'forbidden-mid-call'})[0], 409)
        self.assertEqual(self.request(True, '/device/call', {'call_id': call_id, 'action': 'connected'})[1]['call']['state'], 'active')
        self.poll_device('', call_id, 'human', True)
        status, ended = self.request(False, '/calls/end', {'call_id': call_id}, capability)
        self.assertEqual(ended['call']['reason'], 'caller_hangup')
        self.assertIsNone(ended['rtc'])
        late = self.request(True, '/device/call', {'call_id': call_id, 'action': 'ready'})[1]
        self.assertEqual(late['call']['state'], 'ended')
        self.assertNotIn('grant', late)
        # Ending the server call is not evidence the device stopped its old
        # media. Acknowledge the local privacy barrier before resuming AI.
        self.poll_device('', '', 'transition', False)
        self.assertEqual(self.request(True, '/ai/start', {'request_id': 'resumed-ai-request'})[0], 200)
        self.assertEqual(len(self.cloud.started), 2)
        self.assertTrue(all(channel.startswith('stackchan-ai-') for channel in self.cloud.started))

    def test_standby_cancel_and_old_capability_cannot_control_new_call(self):
        self.poll_device()
        old_id, old_cap = self.make_call()
        self.assertEqual(self.request(False, '/calls/poll', {'call_id': old_id}, 'wrong')[0], 403)
        status, ended = self.request(False, '/calls/end', {'call_id': old_id}, old_cap)
        self.assertEqual(ended['call']['reason'], 'caller_cancel')
        self.poll_device()
        new_id, new_cap = self.make_call('b' * 32)
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(self.request(False, '/calls/end', {'call_id': new_id}, old_cap)[0], 403)
        self.assertEqual(self.request(True, '/device/call', {'call_id': old_id, 'action': 'accept'})[0], 409)
        self.assertEqual(self.request(True, '/device/call', {'call_id': new_id, 'action': 'reject'})[1]['call']['reason'], 'rejected')
        self.assertEqual(self.request(False, '/calls/poll', {'call_id': new_id}, new_cap)[1]['rtc'], None)
        self.assertEqual(self.cloud.started, [])


if __name__ == '__main__':
    unittest.main()
