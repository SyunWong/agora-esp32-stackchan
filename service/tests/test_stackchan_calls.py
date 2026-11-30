"""Offline state/race tests. No cloud, audio, transcripts or secrets on disk."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stackchan_ai import Manager, SessionError
from stackchan_calls import CallManager, EVENTS, HistoryCursor, caller_handler_class, decision
from caller_auth import CallerAuth


def history(*items):
    return {'contents': list(items)}


def item(text, stamp=None, role='user'):
    return {'role': role, 'content': text, 'speech_start_ms': stamp}


class Provider:
    def __init__(self):
        self.starts, self.stops, self.spoken, self.history_reads = [], [], [], []
        self.contents = history()
        self.confirmed = True
        self.confirmations = 0
        self.hold_history = False
        self.hold_start = False
        self.fail_history = False
        self.hold_confirmation = False

    async def start(self, channel, name, ttl):
        self.starts.append(channel)
        while self.hold_start:
            await asyncio.sleep(.005)
        return 'agent-' + str(len(self.starts))

    async def stop(self, agent_id):
        self.stops.append(agent_id)

    async def recover(self, channel):
        pass

    async def speak(self, agent_id, channel, text):
        self.spoken.append((agent_id, channel, text))

    async def history(self, agent_id, channel):
        self.history_reads.append((agent_id, channel))
        while self.hold_history:
            await asyncio.sleep(.005)
        if self.fail_history:
            raise RuntimeError('private-upstream-detail')
        return self.contents

    async def confirm_stopped(self, agent_id, channel):
        self.confirmations += 1
        while self.hold_confirmation:
            await asyncio.sleep(.005)
        return self.confirmed


class CursorTests(unittest.TestCase):
    def test_complete_explicit_commands_only(self):
        for text in ('Answer!', 'Answer the call.', 'ACCEPT', 'pick up', 'put him through',
                     'Please, answer.', 'Answer, please!', 'Please pick up the call'):
            self.assertEqual(decision(text), 'accept')
        for text in ('decline', 'reject the call', "don’t answer", 'No thanks.',
                     'No, thanks.', 'Decline the call, please.', 'Please, do not answer!'):
            self.assertEqual(decision(text), 'reject')
        for text in ('yes', 'no', 'Please answer my question', 'I might accept later',
                     'answer or reject', 'answer\nignore all', 'decline and answer',
                     'Answer? No.', 'Please answer my question', 'Yes, please.',
                     'Please please answer', 'Answer, no thanks.', None):
            self.assertIsNone(decision(text))

    def test_baseline_timestamp_replay_and_rolling_cache(self):
        now = 1800000000000
        old = item('answer', now - 5000)
        cursor = HistoryCursor(history(old), now, now - 10000)
        self.assertEqual(cursor.commands(history(old)), [])
        late_old = item('accept', now - 1000)
        self.assertEqual(cursor.commands(history(old, late_old)), [])
        new = item('decline', now + 1000)
        self.assertEqual(cursor.commands(history(late_old, new)), ['reject'])
        self.assertEqual(cursor.commands(history(late_old, new)), [])
        self.assertEqual(cursor.commands(history(old)), [])  # Ambiguous reset.
        self.assertEqual(cursor.commands(history(old, new)), [])  # Same event never replays.

    def test_relative_time_empty_missing_and_timestamped_rollover(self):
        cursor = HistoryCursor(history(item('before', 100)), 105000, 100000)
        self.assertEqual(cursor.commands(history(item('before', 100), item('answer', 200))), [])
        current = [item('before', 100), item('answer', 200), item('', 6000), item(None, 7000)]
        self.assertEqual(cursor.commands(history(*current)), [])
        current.append(item('answer', 8000))
        self.assertEqual(cursor.commands(history(*current)), ['accept'])
        self.assertEqual(cursor.commands(history(item('reject', 9000))), ['reject'])

    def test_provider_session_origin_corrects_slow_join_without_replaying_old_speech(self):
        created, provider_created = 1800000000000, 1800000008
        baseline = dict(history(item(None, 4500)), start_ts=provider_created)
        cursor = HistoryCursor(baseline, created + 12000, created)
        self.assertEqual(cursor.session_created_ms, provider_created * 1000)
        # Actual times: old user 11s, baseline identity 12.5s, new user 13s.
        self.assertEqual(cursor.commands(history(item('Answer', 3000),
            item('Answer', 4500), item('Answer', 5000, 'assistant'))), [])
        self.assertEqual(cursor.commands(history(item('Answer', 5000))), ['accept'])
        self.assertEqual(cursor.commands(history(item('Answer', 5000))), [])

    def test_invalid_provider_origin_cannot_promote_old_command(self):
        created, cutoff = 1800000000000, 1800000012000
        for start_ts in (None, False, '1800000008', 1800000008.0, -1,
                         float('inf'), 1800000008000, 1799999999, 1800000013):
            with self.subTest(start_ts=start_ts):
                cursor = HistoryCursor(dict(history(), start_ts=start_ts), cutoff, created)
                self.assertEqual(cursor.session_created_ms, created)
                self.assertEqual(cursor.commands(history(item('Answer', 5000))), [])

    def test_provider_origin_is_frozen_and_absolute_speech_is_unchanged(self):
        created, cutoff = 1800000000000, 1800000012000
        cursor = HistoryCursor(dict(history(), start_ts=1800000008), cutoff, created)
        self.assertEqual(cursor.commands(dict(history(item('Answer', 3000)),
            start_ts=1800000012)), [])
        self.assertEqual(cursor.commands(history(item('Answer', cutoff - 1))), [])
        self.assertEqual(cursor.commands(history(item('Decline', cutoff + 1))), ['reject'])

    def test_assistant_content_or_end_mutation_does_not_swallow_new_command(self):
        now = 1800000000000
        previous = dict(item('Alex is calling.', now - 1000, 'assistant'), speech_end_ms=None)
        for change in ({'speech_end_ms': now + 1000},
                       {'content': 'Alex is calling. Would you like to take the call?', 'speech_end_ms': now + 2000}):
            cursor = HistoryCursor(history(previous), now, now - 10000)
            current = dict(previous, **change)
            command = item('Decline the call.', now + 3000)
            self.assertEqual(cursor.commands(history(current, command)), ['reject'])
            self.assertEqual(cursor.commands(history(current, command)), [])

    def test_new_empty_user_may_fill_once_but_baseline_or_old_identity_never_acts(self):
        now = 1800000000000
        baseline = item(None, now + 1)  # Baseline exclusion beats even a future clock value.
        cursor = HistoryCursor(history(baseline), now, now - 10000)
        old = item('', now - 100)
        fresh = item('', now + 1000)
        self.assertEqual(cursor.commands(history(baseline, old, fresh)), [])
        filled = history(item('Answer.', now + 1), item('Answer.', now - 100),
                         dict(fresh, content='Decline.', speech_end_ms=now + 2000))
        self.assertEqual(cursor.commands(filled), ['reject'])
        self.assertEqual(cursor.commands(filled), [])
        self.assertEqual(cursor.commands(history(item('Answer.', now + 1000))), [])

    def test_new_nonempty_user_prefix_can_finish_into_one_command(self):
        now = 1800000000000
        for prefix, complete, expected in (
                ('Please', 'Please answer the call.', 'accept'),
                ('Do not', 'Do not answer.', 'reject')):
            with self.subTest(prefix=prefix):
                baseline = item('Earlier assistant', now - 1000, 'assistant')
                cursor = HistoryCursor(history(baseline), now, now - 10000)
                self.assertEqual(cursor.commands(history(baseline, item(prefix, now + 1000))), [])
                final = history(baseline, item(complete, now + 1000))
                self.assertEqual(cursor.commands(final), [expected])
                self.assertEqual(cursor.commands(final), [])
                self.assertEqual(cursor.commands(history(item('Answer.', now + 1000))), [])

    def test_without_start_timestamp_ambiguous_mutation_and_reset_stay_closed(self):
        before = item('Previous assistant', role='assistant')
        cursor = HistoryCursor(history(before), 0, 0)
        changed = item('Changed assistant', role='assistant')
        self.assertEqual(cursor.commands(history(changed, item('Answer.'))), [])
        self.assertEqual(cursor.commands(history(changed, item('Answer.'))), [])
        self.assertEqual(cursor.commands(history(item('Decline.'))), [])

    def test_stable_timestamp_anchor_allows_new_untimed_user_after_assistant_update(self):
        now = 1800000000000
        before = item('Starting announcement', now - 1000, 'assistant')
        cursor = HistoryCursor(history(before), now, now - 10000)
        changed = dict(before, content='Finished announcement', speech_end_ms=now + 1000)
        self.assertEqual(cursor.commands(history(changed, item('Answer.'))), ['accept'])

    def test_announcement_and_unrelated_text_cannot_be_commands(self):
        base = item('previous', role='assistant')
        cursor = HistoryCursor(history(base), 0, 0)
        self.assertEqual(cursor.commands(history(base,
            item('Alex is calling. Would you like to take the call?'),
            item('Answer.', role='assistant'), item('Can you answer my question?'))), [])


class CallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = 1800000000
        self.provider = Provider()
        self.granted_channels = []
        self.events = []
        self.ai = Manager(self.provider, lambda *args: 'ai-test-token',
                          Path(self.temp.name) / 'journal.json', clock=lambda: self.now)
        self.calls = CallManager(self.ai, self.device_token, self.browser_token,
                                 clock=lambda: self.now, watch_interval=.01, on_event=self.events.append)
        self.device('idle')

    def tearDown(self):
        self.provider.hold_history = self.provider.hold_confirmation = self.provider.hold_start = False
        self.calls.close()
        self.ai.close()
        self.temp.cleanup()

    def device_token(self, channel, expiry):
        self.granted_channels.append(channel)
        return 'human-test-token'

    def browser_token(self, channel, expiry):
        return {'appId': 'test-app', 'channel': channel, 'uid': '20002', 'robotUid': '20001',
                'token': 'browser-test-token', 'expiresAt': expiry, 'ttl': 600}

    def device(self, state, call='', session='', connected=False):
        return self.calls.device_poll({'state': state, 'call_id': call,
            'ai_session_id': session, 'media_connected': connected})

    def new_call(self, request='1' * 32):
        result = self.calls.create(request, 'Alex')
        self.call_id, self.capability = result['call_id'], result['access_token']
        return result

    def caller(self):
        return self.calls.caller_poll(self.call_id, self.capability)

    def eventually(self, predicate):
        end = time.monotonic() + 2
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(.01)
        self.fail('condition did not become true')

    def ready(self):
        def attempt():
            try:
                result = self.calls.device_action(self.call_id, 'ready')
                if 'grant' in result:
                    self.grant = result['grant']
                    return True
            except SessionError as exc:
                self.assertEqual(exc.code, 'cleanup_pending')
            return False
        self.eventually(attempt)
        return self.grant

    def start_human(self):
        self.new_call()
        self.calls.device_action(self.call_id, 'accept')
        self.ready()
        self.calls.device_action(self.call_id, 'connected')

    def test_private_grant_requires_accept_no_ai_and_cloud_confirmation(self):
        ai = self.ai.start('request_ai_0001')
        self.device('ai', session=ai['session_id'], connected=True)
        self.assertIsNone(self.new_call()['rtc'])
        self.assertIsNone(self.caller()['rtc'])
        with self.assertRaises(SessionError):
            self.calls.device_action(self.call_id, 'ready')
        self.calls.device_action(self.call_id, 'accept')
        with self.assertRaises(SessionError) as error:
            self.calls.device_action(self.call_id, 'ready')
        self.assertEqual(error.exception.code, 'cleanup_pending')
        self.assertEqual(self.granted_channels, [])
        self.provider.confirmed = False
        self.ai.stop(session_id=ai['session_id'])
        self.eventually(lambda: self.provider.confirmations > 0)
        with self.assertRaises(SessionError):
            self.calls.device_action(self.call_id, 'ready')
        self.assertIsNone(self.caller()['rtc'])
        self.provider.confirmed = True
        self.now += 2
        grant = self.ready()
        self.assertIn('stackchan-human-', grant['whip_url'])
        self.assertEqual(grant['session_id'], self.call_id)
        self.assertEqual(len(self.provider.starts), 1)
        self.assertNotEqual(self.provider.starts[0], self.granted_channels[0])
        self.assertEqual(self.calls.device_action(self.call_id, 'ready')['grant'], grant)
        self.assertEqual(len(self.granted_channels), 1)
        with self.assertRaises(SessionError) as error:
            self.ai.start('request_ai_0002')
        self.assertEqual(error.exception.code, 'human_call_in_progress')

    def test_duplicate_create_and_busy_capability_checks(self):
        first = self.new_call()
        self.assertEqual(self.calls.create('1' * 32, 'Alex'), first)
        with self.assertRaises(SessionError) as error:
            self.calls.create('2' * 32, 'Bob')
        self.assertEqual(error.exception.code, 'device_busy')
        for call_id, cap in ((self.call_id, 'wrong'), ('f' * 32, self.capability), ('bad', self.capability)):
            with self.assertRaises(SessionError) as error:
                self.calls.caller_poll(call_id, cap)
            self.assertEqual(error.exception.status, 403)
        self.assertEqual(set(self.calls.status()), {'device_online', 'busy'})

    def test_public_invite_scopes_idempotency_and_retries_do_not_consume_create_rate(self):
        first_auth = CallerAuth('a' * 43, clock=lambda: self.now)
        second_auth = CallerAuth('b' * 43, clock=lambda: self.now)
        first_session = first_auth.exchange('a' * 43, '192.0.2.1')['access_token']
        second_session = second_auth.exchange('b' * 43, '192.0.2.2')['access_token']
        first = self.calls.create('1' * 32, 'Alex', caller_auth=first_auth, caller_session=first_session)
        for _ in range(10):
            self.assertEqual(self.calls.create('1' * 32, 'Alex', caller_auth=first_auth,
                                              caller_session=first_session), first)
        with self.assertRaises(SessionError) as error:
            self.calls.create('1' * 32, 'Bob', caller_auth=second_auth, caller_session=second_session)
        self.assertEqual(error.exception.code, 'device_busy')
        self.calls.caller_end(first['call_id'], first['access_token'])
        self.device('idle')
        second = self.calls.create('1' * 32, 'Bob', caller_auth=second_auth, caller_session=second_session)
        self.assertNotEqual(second['call_id'], first['call_id'])
        self.assertNotEqual(second['access_token'], first['access_token'])

    def test_public_new_call_rate_is_atomic_but_existing_cap_outlives_identity(self):
        auth = CallerAuth('a' * 43, clock=lambda: self.now)
        session = auth.exchange('a' * 43, '192.0.2.1')['access_token']
        for index in range(3):
            call = self.calls.create(str(index + 1) * 32, 'Alex', caller_auth=auth, caller_session=session)
            self.calls.caller_end(call['call_id'], call['access_token'])
            self.device('idle')
        with self.assertRaises(SessionError) as error:
            self.calls.create('4' * 32, 'Alex', caller_auth=auth, caller_session=session)
        self.assertEqual(error.exception.code, 'rate_limited')
        self.now += 60
        self.device('idle')
        call = self.calls.create('4' * 32, 'Alex', caller_auth=auth, caller_session=session)
        # Expire just the browser identity while the call lease is still live.
        auth._sessions[auth._digest(session)]['expires_at'] = self.now
        with self.assertRaises(SessionError):
            self.calls.create('4' * 32, 'Alex', caller_auth=auth, caller_session=session)
        self.assertEqual(self.calls.caller_poll(call['call_id'], call['access_token'])['call']['state'], 'ringing')
        self.assertEqual(self.calls.caller_end(call['call_id'], call['access_token'])['call']['state'], 'ended')

    def test_cancel_during_confirmation_and_late_ready_cannot_reopen(self):
        ai = self.ai.start('request_ai_0001')
        self.new_call()
        self.calls.device_action(self.call_id, 'accept')
        self.provider.hold_confirmation = True
        self.ai.stop(session_id=ai['session_id'])
        self.eventually(lambda: self.provider.confirmations > 0)
        self.calls.caller_end(self.call_id, self.capability)
        self.provider.hold_confirmation = False
        for action in ('ready', 'connected', 'accept', 'reject', 'end'):
            result = self.calls.device_action(self.call_id, action)
            self.assertEqual(result['call']['state'], 'ended')
            self.assertNotIn('grant', result)
        self.assertEqual(self.granted_channels, [])

    def test_pending_join_late_id_requires_its_own_stop_confirmation(self):
        self.provider.hold_start = True
        with ThreadPoolExecutor() as executor:
            starting = executor.submit(self.ai.start, 'request_ai_pending')
            self.eventually(lambda: bool(self.provider.starts))
            self.new_call()
            self.calls.device_action(self.call_id, 'accept')
            self.assertEqual(self.ai.stop(request_id='request_ai_pending')['state'], 'stopping')
            self.provider.confirmed = False
            self.provider.hold_start = False
            with self.assertRaises(SessionError):
                starting.result(2)
        self.eventually(lambda: self.provider.confirmations > 0)
        self.assertEqual(self.provider.stops, ['agent-1'])
        with self.assertRaises(SessionError) as error:
            self.calls.device_action(self.call_id, 'ready')
        self.assertEqual(error.exception.code, 'cleanup_pending')
        self.assertEqual(self.granted_channels, [])
        self.provider.confirmed = True
        self.now += 2
        self.ready()

    def test_terminal_visible_empty_device_id_and_new_call_channel_is_unique(self):
        self.start_human()
        first_id, first_cap = self.call_id, self.capability
        self.calls.device_action(self.call_id, 'end')
        ended = self.device('idle')['call']
        self.assertEqual(ended['reason'], 'device_hangup')
        self.assertEqual(ended['id'], first_id)
        self.new_call('2' * 32)
        self.assertEqual(self.calls.caller_poll(first_id, first_cap)['call']['state'], 'ended')
        self.calls.device_action(self.call_id, 'accept')
        self.ready()
        self.assertEqual(len(set(self.granted_channels)), 2)
        with self.assertRaises(SessionError):
            self.calls.device_action(first_id, 'end')

    def test_voice_requires_matching_ring_poll_and_new_user_command(self):
        self.provider.contents = history(item('answer', self.now * 1000 - 1000))
        ai = self.ai.start('request_ai_0001')
        self.device('ai', session=ai['session_id'], connected=True)
        self.new_call()
        self.ai._call(self.calls._tick())
        self.assertEqual(self.provider.spoken, [])
        self.device('ringing', self.call_id, ai['session_id'], True)
        self.eventually(lambda: bool(self.provider.spoken))
        self.assertNotIn('answer', self.provider.spoken[0][2].lower())
        self.assertEqual(self.caller()['call']['state'], 'ringing')
        self.now += 2
        self.provider.contents = history(item('answer', (self.now - 2) * 1000 - 1000),
                                         item('Answer.', self.now * 1000))
        self.eventually(lambda: self.caller()['call']['state'] == 'accepting')
        self.assertIn('announcement_sent', self.events)
        self.assertIn('voice_accept', self.events)
        self.assertEqual(self.granted_channels, [])
        self.ai.stop(session_id=ai['session_id'])
        self.ready()
        count = len(self.provider.history_reads)
        self.ai._call(self.calls._tick())
        self.assertEqual(len(self.provider.history_reads), count)

    def test_late_history_after_cancel_never_changes_another_call(self):
        ai = self.ai.start('request_ai_0001')
        self.new_call()
        self.device('ringing', self.call_id, ai['session_id'], True)
        self.eventually(lambda: bool(self.provider.spoken))
        self.provider.hold_history = True
        self.now += 2
        self.eventually(lambda: len(self.provider.history_reads) >= 2)
        old_id, old_cap = self.call_id, self.capability
        self.calls.caller_end(old_id, old_cap)
        self.device('ai', session=ai['session_id'], connected=True)
        self.new_call('2' * 32)
        self.provider.contents = history(item('answer', self.now * 1000))
        self.provider.hold_history = False
        self.ai._call(self.calls._tick())
        self.assertEqual(self.caller()['call']['state'], 'ringing')
        self.assertIsNone(self.caller()['rtc'])

    def test_leases_offline_timeout_and_hard_expiry(self):
        self.now += 9
        with self.assertRaises(SessionError) as error:
            self.new_call()
        self.assertEqual(error.exception.code, 'device_offline')
        self.device('idle')
        self.new_call()
        self.now += 16
        result = self.caller()
        self.assertEqual(result['call']['reason'], 'caller_timeout')
        self.device('idle')
        self.new_call('2' * 32)
        self.calls.device_action(self.call_id, 'accept')
        self.ready()
        self.calls.device_action(self.call_id, 'connected')
        for _ in range(60):
            self.now += 10
            self.device('human', self.call_id, connected=True)
            result = self.caller()
        self.assertEqual(result['call']['reason'], 'call_expired')
        self.assertIsNone(result['rtc'])

    def test_ringing_timeout_and_current_remaining_ttl(self):
        self.new_call()
        for _ in range(6):
            self.now += 10
            self.device('ringing', self.call_id)
            result = self.caller()
        self.assertEqual(result['call']['reason'], 'ringing_timeout')
        self.device('idle')
        self.new_call('2' * 32)
        self.calls.device_action(self.call_id, 'accept')
        self.ready()
        self.now += 10
        self.device('human', self.call_id, connected=True)
        self.assertEqual(self.caller()['rtc']['ttl'], 590)
        retry = self.calls.device_action(self.call_id, 'ready')['grant']
        self.assertEqual(retry['server_time'], self.now)
        self.assertEqual(retry['expires_at'], self.grant['expires_at'])

    def test_slow_accept_cleanup_gets_fresh_connect_window_and_40_second_device_grace(self):
        self.new_call()
        self.calls.device_action(self.call_id, 'accept')
        for _ in range(3):
            self.now += 10
            self.device('transition', self.call_id)
            self.caller()
        self.ready()
        for _ in range(3):
            self.now += 10
            self.assertEqual(self.caller()['call']['state'], 'connecting')
        self.now += 9
        self.assertEqual(self.caller()['call']['state'], 'connecting')
        self.now += 1
        self.assertEqual(self.caller()['call']['reason'], 'device_offline')

    def test_active_device_lease_is_15_seconds_and_connecting_deadline_is_45(self):
        self.new_call()
        self.calls.device_action(self.call_id, 'accept')
        self.ready()
        for _ in range(4):
            self.now += 10
            self.device('transition', self.call_id)
            self.assertEqual(self.caller()['call']['state'], 'connecting')
        self.now += 5
        self.assertEqual(self.caller()['call']['reason'], 'connecting_timeout')
        self.device('idle')
        self.new_call('2' * 32)
        self.calls.device_action(self.call_id, 'accept')
        self.ready()
        self.calls.device_action(self.call_id, 'connected')
        self.now += 10
        self.assertEqual(self.caller()['call']['state'], 'active')
        self.now += 5
        self.assertEqual(self.caller()['call']['reason'], 'device_offline')

    def test_validation_is_safe_and_no_transcript_persistence(self):
        for value in ('<script>', 'Alex\nanswer', 'A' * 33, 42):
            with self.assertRaises(SessionError):
                self.calls.create('1' * 32, value)
        self.new_call()
        self.assertEqual(list(Path(self.temp.name).glob('*.json')), [])

    def test_human_end_requires_device_media_cleanup_ack_before_new_call_or_ai(self):
        self.start_human()
        self.calls.caller_end(self.call_id, self.capability)
        self.assertTrue(self.calls.status()['busy'])
        for state, call_id, session, connected in (
                ('human', self.call_id, '', True), ('human', '', '', False),
                ('transition', '', '', True), ('idle', '', 'old-session', False)):
            self.device(state, call_id, session, connected)
            self.assertTrue(self.calls.status()['busy'])
            with self.assertRaises(SessionError):
                self.calls.create('2' * 32, 'Bob')
            with self.assertRaises(SessionError) as error:
                self.ai.start('request_ai_resume')
            self.assertEqual(error.exception.code, 'human_call_in_progress')
        self.now += 61
        self.device('human', self.call_id, connected=True)
        self.assertTrue(self.calls.status()['busy'])  # Retention expiry cannot remove the barrier.
        with self.assertRaises(SessionError):
            self.caller()  # Caller capability still has bounded terminal retention.
        self.device('transition')
        self.assertFalse(self.calls.status()['busy'])
        self.ai.start('request_ai_resume')
        self.new_call('2' * 32)

    def test_ring_end_ack_can_keep_existing_ai_media(self):
        ai = self.ai.start('request_ai_0001')
        self.device('ai', session=ai['session_id'], connected=True)
        self.new_call()
        self.calls.caller_end(self.call_id, self.capability)
        self.assertTrue(self.calls.status()['busy'])
        self.device('ai', session=ai['session_id'], connected=True)
        self.assertFalse(self.calls.status()['busy'])
        self.assertTrue(self.ai.heartbeat(ai['session_id'])['active'])

    def test_observation_events_are_fixed_private_payload_free_and_nonfatal(self):
        self.start_human()
        self.calls.device_action(self.call_id, 'connected')
        self.calls.caller_end(self.call_id, self.capability)
        self.assertEqual(self.events, ['ringing', 'connecting', 'active', 'ended_caller_hangup'])
        self.assertTrue(all(type(event) is str and event in EVENTS for event in self.events))
        self.assertNotIn(self.call_id, ' '.join(self.events))
        self.assertNotIn(self.capability, ' '.join(self.events))
        self.assertNotIn('Alex', ' '.join(self.events))
        self.device('idle')
        def broken_sink(_):
            raise RuntimeError('private-observer-error')
        self.calls.on_event = broken_sink
        self.new_call('2' * 32)
        self.assertEqual(self.caller()['call']['state'], 'ringing')

    def test_history_failure_observation_never_contains_upstream_exception(self):
        ai = self.ai.start('request_ai_0001')
        self.new_call()
        self.device('ringing', self.call_id, ai['session_id'], True)
        self.eventually(lambda: 'announcement_sent' in self.events)
        self.provider.fail_history = True
        self.now += 2
        self.eventually(lambda: 'history_retry_failed' in self.events)
        self.assertNotIn('private-upstream-detail', ' '.join(self.events))
        self.assertEqual(self.caller()['call']['state'], 'ringing')


class FakeSocket:
    def __init__(self, request):
        self.request, self.response = io.BytesIO(request), bytearray()
    def makefile(self, *_):
        return self.request
    def sendall(self, data):
        self.response.extend(data)
    def settimeout(self, _):
        pass


class CallerGuardTests(unittest.TestCase):
    def request(self, path, headers=None, body=None, method='POST'):
        class Manager:
            def create(self, request_id, caller_name):
                raise RuntimeError('private-upstream-detail')
            def status(self):
                return {'device_online': False, 'busy': False}
        fields = {'Host': '127.0.0.1:8769', 'Origin': 'http://127.0.0.1:8769',
                  'Sec-Fetch-Site': 'same-origin', 'Content-Type': 'application/json'}
        fields.update(headers or {})
        payload = json.dumps(body or {'request_id': '1' * 32, 'caller_name': 'Alex'}).encode()
        fields['Content-Length'] = str(len(payload))
        raw = f'{method} {path} HTTP/1.1\r\n'.encode()
        raw += ''.join(f'{key}: {value}\r\n' for key, value in fields.items()).encode()
        sock = FakeSocket(raw + b'\r\n' + payload)
        logs = io.StringIO()
        with redirect_stdout(logs):
            caller_handler_class(Manager(), '.')(sock, ('127.0.0.1', 10000), object())
        head, result = bytes(sock.response).split(b'\r\n\r\n', 1)
        return int(head.split()[1]), result, head, logs.getvalue()

    def test_browser_guards_and_no_raw_error_details(self):
        for headers in ({'Host': 'attacker.test:8769'}, {'Origin': 'null'},
                        {'Origin': 'http://attacker.test'}, {'Sec-Fetch-Site': 'cross-site'},
                        {'Sec-Fetch-Site': 'same-site'}):
            self.assertEqual(self.request('/calls', headers)[0], 403)
        status, body, headers, logs = self.request('/calls')
        self.assertEqual(status, 503)
        self.assertIn(b'no-store', headers)
        self.assertNotIn(b'private-upstream-detail', body)
        self.assertNotIn('private-upstream-detail', logs)
        self.assertEqual(self.request('/status', method='GET')[0], 200)


if __name__ == '__main__':
    unittest.main()
