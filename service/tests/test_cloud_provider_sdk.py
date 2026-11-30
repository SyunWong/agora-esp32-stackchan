"""Portable provider checks: synthetic credentials and HTTP MockTransport only."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stackchan_ai import GREETING, PROMPT, QuickstartProvider, SessionError

try:
    import httpx
    import agora_agent
    SDK_AVAILABLE = True
except ImportError:
    SDK_AVAILABLE = False


@unittest.skipUnless(SDK_AVAILABLE, 'Requires the pinned cloud SDK dependencies')
class CloudProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.environment = {'AGORA_AREA': 'us',
                            'DEEPSEEK_API_KEY': 'synthetic-deepseek',
                            'FISH_AUDIO_API_KEY': 'synthetic-fish'}

    async def test_portable_join_preserves_voice_model_and_session_contract(self):
        requests = []
        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={'agent_id': 'offline-test-agent', 'create_ts': 1000})
        real_client = httpx.AsyncClient
        def make_client(**kwargs):
            return real_client(transport=httpx.MockTransport(respond), **kwargs)
        with patch('httpx.AsyncClient', side_effect=make_client), patch(
                'importlib.util.spec_from_file_location', side_effect=AssertionError('Unexpected source import')):
            provider = QuickstartProvider.from_environment('a' * 32, 'b' * 32, self.environment)
        try:
            _, stt, _, _ = provider._vendors(provider._settings)
            self.assertEqual(stt.to_config()['params']['model'], 'nova-3')
            result = await provider.start('offline-channel', 'offline-name', 60)
            self.assertEqual(result, 'offline-test-agent')
            self.assertEqual(len(requests), 1)
            request = requests[0]
            self.assertEqual(request.method, 'POST')
            self.assertTrue(request.url.path.endswith('/projects/' + 'a' * 32 + '/join'))
            self.assertTrue(request.headers['Authorization'].startswith('agora token=007'))
            body = json.loads(request.content)
            self.assertEqual(body['preset'], 'deepgram_nova_3')
            properties = body['properties']
            self.assertEqual(properties['agent_rtc_uid'], '20003')
            self.assertEqual(properties['remote_rtc_uids'], ['20001'])
            self.assertIs(properties['enable_string_uid'], True)
            self.assertEqual(properties['idle_timeout'], 30)
            self.assertEqual(properties['asr']['vendor'], 'deepgram')
            self.assertEqual(properties['asr']['params']['language'], 'en-US')
            # SDK 2.12.0 selects managed nova-3 via the top-level preset, then
            # removes params.model; both builder and final wire are checked.
            llm = properties['llm']
            self.assertEqual(llm['url'], 'https://api.deepseek.com/chat/completions')
            self.assertEqual(llm['params'], {'model': 'deepseek-flash',
                'thinking': {'type': 'disabled'}, 'max_tokens': 160})
            self.assertEqual(llm['greeting_message'], GREETING)
            self.assertEqual(llm['greeting_configs'], {'interruptable': False})
            self.assertEqual(llm['system_messages'], [{'role': 'system', 'content': PROMPT}])
            self.assertEqual(properties['tts'], {'vendor': 'fishaudio', 'params': {
                'api_key': 'synthetic-fish', 'reference_id': 'c534e7a4e96741ac97f253d0294df468',
                'backend': 's2-pro'}})
            self.assertEqual(properties['turn_detection']['config'], {
                'speech_threshold': 0.5,
                'start_of_speech': {'mode': 'vad', 'vad_config': {
                    'interrupt_duration_ms': 160, 'prefix_padding_ms': 300}},
                'end_of_speech': {'mode': 'vad', 'vad_config': {'silence_duration_ms': 480}},
            })
            self.assertEqual(properties['parameters']['audio_scenario'], 'aiserver')
        finally:
            await provider.close()

    async def test_explicit_mapping_does_not_fall_back_to_process_secrets(self):
        with patch.dict('os.environ', self.environment, clear=True), patch('httpx.AsyncClient') as client:
            with self.assertRaises(SessionError) as result:
                QuickstartProvider.from_environment('a' * 32, 'b' * 32, {})
            self.assertEqual(str(result.exception), 'missing_deepseek_api_key')
            client.assert_not_called()

    async def test_missing_voice_key_and_invalid_region_fail_without_client(self):
        for changes, expected in (({'FISH_AUDIO_API_KEY': '  '}, 'missing_fish_audio_api_key'),
                                  ({'AGORA_AREA': 'cn'}, 'unsupported_region'),
                                  ({'AGORA_AREA': 'invalid-sensitive-value'}, 'unsupported_region')):
            with self.subTest(expected=expected), patch('httpx.AsyncClient') as client:
                with self.assertRaises(SessionError) as result:
                    QuickstartProvider.from_environment('a' * 32, 'b' * 32, self.environment | changes)
                self.assertEqual(str(result.exception), expected)
                client.assert_not_called()

    async def test_default_environment_accepts_existing_us_aliases(self):
        with patch.dict('os.environ', self.environment | {'AGORA_AREA': 'global'}, clear=True):
            provider = QuickstartProvider.from_environment('a' * 32, 'b' * 32)
        try:
            self.assertEqual(provider._settings.area_name, 'us')
            self.assertEqual(provider._settings.deepseek_api_key, 'synthetic-deepseek')
        finally:
            await provider.close()

    async def test_existing_local_constructor_still_uses_its_original_builder(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'src').mkdir()
            (root / 'src/agent.py').write_text(
                "def _normalize_area(value):\n    return 'us'\n"
                "class Agent:\n    def _build_vendors(self):\n"
                "        return ('existing-local-builder', self.deepseek_api_key)\n")
            (root / '.env').write_text('DEEPSEEK_API_KEY=synthetic-local-key\n')
            provider = QuickstartProvider(root, 'a' * 32, 'b' * 32)
            try:
                self.assertEqual(provider._vendors(provider._settings),
                                 ('existing-local-builder', 'synthetic-local-key'))
            finally:
                await provider.close()


if __name__ == '__main__':
    unittest.main()
