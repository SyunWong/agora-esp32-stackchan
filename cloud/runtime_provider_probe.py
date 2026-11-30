"""Optional, no-secret Workers runtime checks; never include in production routes.

Run only inside an authorized test Worker's request handler. All Agora calls are
intercepted in memory. The optional network check GETs only https://example.com/
with no credentials and never returns its content. No deployment happens here.
"""
import asyncio
import time

from provider import CloudProvider, ProviderError, MAX_RESPONSE_BYTES, _workers_fetch
from token_helper import convo_token, rtc_token, whip_token


async def run_provider_probe(*, check_public_fetch=False):
    from workers import Response
    results, replies, requests = {}, [], []

    async def fake_fetch(url, **options):
        requests.append((url, options))
        if not url.startswith('https://api.agora.io/api/conversational-ai-agent/'):
            raise ValueError('unexpected_probe_url')
        return replies.pop(0)

    provider = CloudProvider('a' * 32, 'b' * 32, deepseek_api_key='synthetic-deepseek',
                             fish_audio_api_key='synthetic-fish', fetcher=fake_fetch)
    async def record(name, function):
        try:
            results[name] = bool(await function())
        except Exception:
            results[name] = False

    async def join():
        replies.append(Response.json({'agent_id': 'synthetic-agent'}))
        return await provider.start('synthetic-channel', 'synthetic-name', 60) == 'synthetic-agent'

    async def history():
        replies.append(Response.json({'contents': [
            {'role': 'user', 'content': '', 'speech_start_ms': 1234},
            {'role': 'user', 'content': None},
            {'role': 'assistant', 'content': 'synthetic text'},
        ]}))
        result = await provider.history('synthetic-agent', 'synthetic-channel')
        return len(result['contents']) == 3 and result['contents'][0]['content'] == ''

    async def confirmation():
        replies.extend([Response.json({'status': 'RUNNING'}), Response('ignored', status=404)])
        return (not await provider.confirm_stopped('synthetic-agent', 'synthetic-channel') and
                await provider.confirm_stopped('synthetic-agent', 'synthetic-channel'))

    async def speak_and_stop():
        replies.extend([Response('ignored'), Response('ignored')])
        await provider.speak('synthetic-agent', 'synthetic-channel', 'Synthetic test.')
        await provider.stop('synthetic-agent')
        return True

    async def recover():
        replies.extend([Response.json({'data': {'list': [{'agent_id': 'synthetic-agent'}]},
                                      'meta': {'cursor': ''}}), Response('ignored')])
        await provider.recover('synthetic-channel')
        return True

    async def rejects_oversized_body():
        replies.append(Response('x' * (MAX_RESPONSE_BYTES + 1)))
        try:
            await provider.history('synthetic-agent', 'synthetic-channel')
        except ProviderError as error:
            return error.code == 'invalid_provider_response'
        return False

    async def timeout():
        async def slow(*args, **kwargs):
            await asyncio.sleep(0.1)
        original = provider._fetch
        provider._fetch = slow
        try:
            await provider._request('GET', '/synthetic', channel='synthetic-channel', timeout=0.01)
        except ProviderError as error:
            return error.code == 'provider_timeout'
        finally:
            provider._fetch = original
        return False

    for name, function in (('join', join), ('history', history), ('confirmation', confirmation),
                           ('speak_stop', speak_and_stop), ('recover', recover),
                           ('bounded_stream', rejects_oversized_body), ('timeout', timeout)):
        await record(name, function)
        replies.clear()

    try:
        results['stdlib_tokens'] = (
            convo_token('a' * 32, 'b' * 32, 'synthetic-channel').startswith('007') and
            rtc_token('a' * 32, 'b' * 32, 'synthetic-channel', int(time.time()) + 60)['ttl'] > 0 and
            whip_token('a' * 32, 'b' * 32, 'synthetic-channel', int(time.time()) + 60).count('.') == 2)
    except Exception:
        results['stdlib_tokens'] = False
    results['fake_request_count'] = len(requests)

    if check_public_fetch:
        try:
            response = await _workers_fetch('https://example.com/', method='GET',
                headers={'Accept': 'text/html'}, redirect='manual', timeout=5)
            results['public_fetch_status_is_int'] = type(response.status) is int
            results['public_fetch_status'] = response.status if type(response.status) is int else 0
            results['public_fetch_ok'] = 200 <= response.status < 300
            if response.body is not None:
                await response.body.cancel()
            results['public_fetch_cancel'] = True
        except Exception:
            results['public_fetch_ok'] = False
    return results
