"""Workers adapter tests: fake fetch, real offline SDK comparison when installed."""
import asyncio
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT / 'cloud'), str(PROJECT / 'service')]
from provider import CloudProvider, ProviderError, MAX_RESPONSE_BYTES
from token_helper import convo_token, rtc_token, whip_token
from agora_token.AccessToken2 import AccessToken

try:
    import httpx
    from agora_agent.agentkit.token import generate_convo_ai_token
    from stackchan_ai import QuickstartProvider
    SDK_AVAILABLE = True
except ImportError:
    SDK_AVAILABLE = False


class Response:
    def __init__(self, value=None, status=200):
        self.status, self.value, self.was_read = status, value, False
        self.body = self
        self.canceled = False
        self.released = False
        self.parts = [json.dumps(value).encode()]

    async def cancel(self):
        self.canceled = True

    def getReader(self):
        return self

    def releaseLock(self):
        self.released = True

    async def read(self):
        self.was_read = True
        if self.parts:
            return SimpleNamespace(done=False, value=self.parts.pop(0))
        return SimpleNamespace(done=True)


class FetchProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests, self.responses = [], []
        async def fetch(url, **options):
            self.requests.append((url, options))
            if not self.responses:
                raise RuntimeError('synthetic-private-upstream-details')
            return self.responses.pop(0)
        self.provider = CloudProvider('a' * 32, 'b' * 32,
            deepseek_api_key='synthetic-deepseek', fish_audio_api_key='synthetic-fish', fetcher=fetch)

    async def test_join_and_token_scopes(self):
        self.responses = [Response({'agent_id': 'test-agent'})]
        self.assertEqual(await self.provider.start('test-channel', 'test-name', 90), 'test-agent')
        url, options = self.requests[0]
        self.assertTrue(url.endswith('/' + 'a' * 32 + '/join'))
        self.assertEqual(options['method'], 'POST')
        self.assertEqual(options['redirect'], 'manual')
        self.assertEqual(options['timeout'], 10)
        body = json.loads(options['body'])
        for token, ttl in ((body['properties']['token'], 90),
                (options['headers']['Authorization'].removeprefix('agora token='), 60)):
            parsed = AccessToken()
            self.assertTrue(parsed.from_string(token))
            self.assertTrue(parsed.verify_signature('b' * 32))
            self.assertEqual(parsed._AccessToken__expire, ttl)
            self.assertEqual([service.service_type() for service in parsed.services], [1, 2])
            rtc, rtm = parsed.services
            self.assertEqual(rtc._ServiceRtc__channel_name, b'test-channel')
            self.assertEqual(rtc._ServiceRtc__uid, b'20003')
            self.assertEqual(rtm._ServiceRtm__user_id, b'20003')

    async def test_lifecycle_paths_and_no_error_body_reads(self):
        not_found, forbidden = Response('private-body', 404), Response('private-body', 403)
        self.responses = [Response(), not_found, Response(), forbidden]
        await self.provider.stop('test-agent')
        await self.provider.stop('test-agent')
        await self.provider.speak('test-agent', 'test-channel', 'Alex is calling.')
        with self.assertRaises(ProviderError) as result:
            await self.provider.stop('test-agent')
        self.assertEqual(result.exception.code, 'provider_http_error')
        self.assertEqual(result.exception.upstream_status, 403)
        self.assertFalse(not_found.was_read)
        self.assertFalse(forbidden.was_read)
        self.assertTrue(not_found.canceled)
        self.assertTrue(forbidden.canceled)
        self.assertTrue(self.requests[0][0].endswith('/agents/test-agent/leave'))
        self.assertNotIn('body', self.requests[0][1])
        self.assertEqual(json.loads(self.requests[2][1]['body']),
            {'text': 'Alex is calling.', 'priority': 'INTERRUPT', 'interruptable': False})

    async def test_confirmation_fails_closed(self):
        for status in ('RUNNING', 'STARTING', 'STOPPING', 'IDLE', None):
            self.responses.append(Response({'status': status}))
            self.assertFalse(await self.provider.confirm_stopped('test-agent', 'test-channel'))
        for status in ('STOPPED', 'FAILED'):
            self.responses.append(Response({'status': status}))
            self.assertTrue(await self.provider.confirm_stopped('test-agent', 'test-channel'))
        self.responses.append(Response(status=404))
        self.assertTrue(await self.provider.confirm_stopped('test-agent', 'test-channel'))
        self.responses.append(Response(status=403))
        with self.assertRaises(ProviderError):
            await self.provider.confirm_stopped('test-agent', 'test-channel')

    async def test_redirect_is_not_followed_and_its_body_is_not_read(self):
        response = Response('private-body', 302)
        self.responses = [response]
        with self.assertRaises(ProviderError) as result:
            await self.provider.history('test-agent', 'test-channel')
        self.assertEqual(result.exception.upstream_status, 302)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0][1]['redirect'], 'manual')
        self.assertFalse(response.was_read)
        self.assertTrue(response.canceled)

    async def test_history_preserves_blank_and_unavailable_content(self):
        self.responses = [Response({'contents': [
            {'role': 'user', 'content': '', 'speech_start_ms': 1234, 'extra': 'unrelated'},
            {'role': 'user', 'content': None, 'speech_start_ms': False},
            {'role': 'assistant', 'content': 'synthetic test', 'speech_end_ms': 2345},
            {'role': 'system', 'content': 'not returned'},
        ]})]
        result = await self.provider.history('test-agent', 'test-channel')
        self.assertEqual(result, {'contents': [
            {'role': 'user', 'content': '', 'speech_start_ms': 1234, 'speech_end_ms': None},
            {'role': 'user', 'content': None, 'speech_start_ms': None, 'speech_end_ms': None},
            {'role': 'assistant', 'content': 'synthetic test', 'speech_start_ms': None, 'speech_end_ms': 2345},
        ]})

    async def test_history_preserves_only_integer_epoch_seconds_session_start(self):
        self.responses = [Response({'start_ts': 1800000008, 'contents': []})]
        self.assertEqual(await self.provider.history('test-agent', 'test-channel'),
            {'start_ts': 1800000008, 'contents': []})
        for start_ts in (None, False, '1800000008', 1800000008.0, -1, 123, 1800000008000):
            self.responses = [Response({'start_ts': start_ts, 'contents': []})]
            self.assertEqual(await self.provider.history('test-agent', 'test-channel'), {'contents': []})

    async def test_recovery_is_channel_scoped_and_paginates(self):
        self.responses = [
            Response({'data': {'list': [{'agent_id': 'one'}]}, 'meta': {'cursor': 'next'}}),
            Response(),
            Response({'data': {'list': [{'agent_id': 'two'}]}, 'meta': {'cursor': ''}}),
            Response(),
        ]
        await self.provider.recover('test-channel')
        self.assertTrue(self.requests[0][0].endswith('/agents?channel=test-channel&limit=20'))
        self.assertTrue(self.requests[2][0].endswith('&cursor=next'))
        self.assertTrue(self.requests[1][0].endswith('/agents/one/leave'))
        self.assertTrue(self.requests[3][0].endswith('/agents/two/leave'))

    async def test_recovery_loop_keeps_journal_owner_in_failure_state(self):
        page = {'data': {'list': []}, 'meta': {'cursor': 'same'}}
        self.responses = [Response(page), Response(page)]
        with self.assertRaises(ProviderError):
            await self.provider.recover('test-channel')
        self.assertEqual(len(self.requests), 2)

    async def test_fetch_failure_and_timeout_are_bounded_safe_errors(self):
        with self.assertRaises(ProviderError) as result:
            await self.provider.history('test-agent', 'test-channel')
        self.assertEqual(str(result.exception), 'provider_unavailable')
        async def never(*args, **kwargs):
            await asyncio.Event().wait()
        self.provider._fetch = never
        with self.assertRaises(ProviderError) as result:
            await self.provider._request('GET', '/agents/test', channel='test-channel', timeout=0.01)
        self.assertEqual(str(result.exception), 'provider_timeout')

    async def test_bad_response_and_identifier_do_not_escape_safe_errors(self):
        self.responses = [Response({'not_contents': []})]
        with self.assertRaises(ProviderError) as result:
            await self.provider.history('test-agent', 'test-channel')
        self.assertEqual(str(result.exception), 'invalid_provider_response')
        with self.assertRaises(ProviderError):
            await self.provider.stop('')

    async def test_oversized_chunk_is_rejected_before_copy_and_cancels_reader(self):
        class LargeChunk:
            byteLength = MAX_RESPONSE_BYTES + 1
            def to_bytes(self):
                raise AssertionError('Oversized JS chunk was copied into Python')
        response = Response()
        response.parts = [LargeChunk()]
        self.responses = [response]
        with self.assertRaises(ProviderError) as result:
            await self.provider.history('test-agent', 'test-channel')
        self.assertEqual(str(result.exception), 'invalid_provider_response')
        self.assertTrue(response.canceled)
        self.assertTrue(response.released)

    async def test_stream_limit_counts_all_chunks_and_rejects_non_utf8(self):
        for parts in ([b' ' * MAX_RESPONSE_BYTES, b' '], [b'\xff']):
            response = Response()
            response.parts = parts
            self.responses = [response]
            with self.assertRaises(ProviderError) as result:
                await self.provider.history('test-agent', 'test-channel')
            self.assertEqual(str(result.exception), 'invalid_provider_response')
            self.assertTrue(response.released)

    async def test_utf8_character_can_span_stream_chunks(self):
        response = Response()
        body = json.dumps({'contents': [{'role': 'user', 'content': '\u4e00'}]}, ensure_ascii=False).encode()
        split = body.index('\u4e00'.encode()) + 1
        response.parts = [body[:split], body[split:]]
        self.responses = [response]
        result = await self.provider.history('test-agent', 'test-channel')
        self.assertEqual(result['contents'][0]['content'], '\u4e00')
        self.assertTrue(response.released)
        self.assertFalse(response.canceled)

    @unittest.skipUnless(SDK_AVAILABLE, 'Requires installed SDK for offline parity check')
    async def test_join_matches_installed_sdk_wire_payload(self):
        sdk_requests = []
        def respond(request):
            sdk_requests.append(request)
            return httpx.Response(200, json={'agent_id': 'test-agent', 'create_ts': 1000})
        real = httpx.AsyncClient
        with patch('httpx.AsyncClient', side_effect=lambda **kwargs:
                real(transport=httpx.MockTransport(respond), **kwargs)):
            sdk = QuickstartProvider.from_environment('a' * 32, 'b' * 32, {
                'DEEPSEEK_API_KEY': 'synthetic-deepseek', 'FISH_AUDIO_API_KEY': 'synthetic-fish'})
        try:
            await sdk.start('test-channel', 'test-name', 90)
        finally:
            await sdk.close()
        self.responses = [Response({'agent_id': 'test-agent'})]
        await self.provider.start('test-channel', 'test-name', 90)
        expected = json.loads(sdk_requests[0].content)
        actual = json.loads(self.requests[0][1]['body'])
        expected['properties'].pop('token')
        actual['properties'].pop('token')
        self.assertEqual(actual, expected)

    @unittest.skipUnless(SDK_AVAILABLE, 'Requires installed SDK for offline token parity check')
    async def test_convo_token_bytes_match_sdk_with_fixed_clock_and_salt(self):
        with patch('time.time', return_value=1800000000), \
             patch('secrets.SystemRandom.randint', return_value=12345), \
             patch('random.randint', return_value=12345):
            actual = convo_token('a' * 32, 'b' * 32, 'test-channel', '20003', 60)
            expected = generate_convo_ai_token('a' * 32, 'b' * 32, 'test-channel', 20003, 60)
        self.assertEqual(actual, expected)

    async def test_browser_token_expiry_is_remaining_and_expired_fails(self):
        result = rtc_token('a' * 32, 'b' * 32, 'human-channel', 1050, clock=lambda: 1000)
        self.assertEqual(result['ttl'], 50)
        self.assertEqual(result['uid'], '20002')
        parsed = AccessToken()
        self.assertTrue(parsed.from_string(result['token']))
        self.assertTrue(parsed.verify_signature('b' * 32))
        self.assertEqual(parsed._AccessToken__expire, 50)
        with self.assertRaises(ValueError):
            rtc_token('a' * 32, 'b' * 32, 'human-channel', 999, clock=lambda: 1000)

    async def test_whip_token_matches_existing_local_helper(self):
        from server import whip_token as local_whip_token
        self.assertEqual(whip_token('a' * 32, 'b' * 32, 'test-channel', 1800000060),
                         local_whip_token('a' * 32, 'b' * 32, 'test-channel', 1800000060))


if __name__ == '__main__':
    unittest.main()
