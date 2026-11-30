"""Installed Agora SDK wire-shape checks using httpx.MockTransport only.

Run with the existing quickstart SDK Python. Synthetic credentials are local test
fixtures; no environment, provider keys, network, or live Agent are accessed.
"""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stackchan_ai import QuickstartProvider

try:
    import httpx
    from agora_agent import Area, AsyncAgora
    from agora_agent.core.api_error import ApiError
    SDK_AVAILABLE = True
except ImportError:
    SDK_AVAILABLE = False


@unittest.skipUnless(SDK_AVAILABLE, 'Run with the existing quickstart SDK environment')
class ProviderWireTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.response_status = 200
        self.response_body = {}
        def respond(request):
            self.requests.append(request)
            return httpx.Response(self.response_status, json=self.response_body)
        self.provider = QuickstartProvider.__new__(QuickstartProvider)
        self.provider._app_id = 'a' * 32
        self.provider._certificate = 'b' * 32
        self.provider._http = httpx.AsyncClient(transport=httpx.MockTransport(respond), timeout=1)
        self.provider._client = AsyncAgora(area=Area.US, app_id=self.provider._app_id,
            app_certificate=self.provider._certificate, httpx_client=self.provider._http,
            timeout=1, debug=False)

    async def asyncTearDown(self):
        await self.provider.close()

    def assert_request(self, method, suffix):
        request = self.requests[-1]
        self.assertEqual(request.method, method)
        self.assertTrue(request.url.path.endswith('/projects/' + 'a' * 32 + '/agents/test-agent' + suffix))
        self.assertTrue(request.headers.get('Authorization', '').startswith('agora token=007'))
        self.assertNotIn('b' * 32, request.content.decode())
        return request

    async def test_speak_priority_and_interruptable_are_serialized(self):
        await self.provider.speak('test-agent', 'test-ring-channel', 'Alex is calling.')
        request = self.assert_request('POST', '/speak')
        self.assertEqual(json.loads(request.content), {
            'text': 'Alex is calling.', 'priority': 'INTERRUPT', 'interruptable': False})
        with self.assertRaises(ValueError):
            await self.provider.speak('test-agent', 'test-ring-channel', 'a' * 513)
        self.assertEqual(len(self.requests), 1)

    async def test_history_is_scoped_get_and_preserves_optional_content(self):
        self.response_body = {'start_ts': 1800000008,
                             'contents': [{'role': 'user', 'content': '', 'speech_start_ms': 1000},
                                           {'role': 'assistant', 'content': None}]}
        result = await self.provider.history('test-agent', 'test-ring-channel')
        self.assert_request('GET', '/history')
        self.assertEqual(result.start_ts, 1800000008)
        self.assertEqual(result.contents[0].content, '')
        self.assertIsNone(result.contents[1].content)
        self.assertEqual(len(self.requests), 1)

    async def test_stop_confirmation_requires_terminal_status_or_404(self):
        for status in ('RUNNING', 'STARTING', 'STOPPING', 'IDLE', None):
            self.response_body = {'status': status}
            self.assertFalse(await self.provider.confirm_stopped('test-agent', 'test-ring-channel'))
            self.assert_request('GET', '')
        for status in ('STOPPED', 'FAILED'):
            self.response_body = {'status': status}
            self.assertTrue(await self.provider.confirm_stopped('test-agent', 'test-ring-channel'))
        self.response_status, self.response_body = 404, {'reason': 'not_found'}
        self.assertTrue(await self.provider.confirm_stopped('test-agent', 'test-ring-channel'))
        self.response_status = 403
        before = len(self.requests)
        with self.assertRaises(ApiError):
            await self.provider.confirm_stopped('test-agent', 'test-ring-channel')
        self.assertEqual(len(self.requests), before + 1)


if __name__ == '__main__':
    unittest.main()
