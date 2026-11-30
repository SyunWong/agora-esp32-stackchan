"""Read committed ConvoAI history into a short-lived, local-only display cache.

Only SDK agents.get_history is called. No Agent lifecycle, media, recording, or
transcript persistence is performed. The API supplies committed/cached messages,
not interim word-by-word STT. Speech timestamps are forwarded in milliseconds:
current docs describe Unix time while the installed SDK describes relative time.
Source: https://docs.agora.io/en/api-reference/api-ref/conversational-ai/history.md
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import threading
import time

from stackchan_ai import STT_LANGUAGE

# This is the local join configuration, not a readback of cloud runtime settings.
PROVIDER = 'Deepgram'
MODEL = 'nova-3'
LANGUAGE = STT_LANGUAGE
MESSAGES = {
    'active': '显示云端已提交的识别文字和缓存对话，不是逐字实时字幕；STT 信息为本机配置。',
    'idle': '请先点机器人屏幕开始 AI 对话。',
    'starting': 'AI 正在连接，识别文字稍后出现。',
    'error': '暂时无法读取识别结果，请稍后重试。',
    'changed': '会话已切换，正在读取新的识别结果。',
}


def field(value, key, default=None):
    return value.get(key, default) if isinstance(value, dict) else getattr(value, key, default)


def timestamp(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def response(status, session_id=None, *, items=None, message=None):
    return {'sessionId': session_id, 'status': status, 'provider': PROVIDER,
            'model': MODEL, 'language': LANGUAGE, 'items': items or [],
            'message': MESSAGES[message or status]}


def public_response(value):
    """One explicit wire allowlist; never serialize an SDK object or extra fields."""
    if not isinstance(value, dict) or value.get('status') not in ('active', 'idle', 'error'):
        return response('error')
    status = value['status']
    session_id = value.get('sessionId')
    if not isinstance(session_id, str) or not re.fullmatch(r'[a-f0-9]{32}', session_id):
        session_id = None
    result = response(status, session_id)
    if value.get('message') in MESSAGES.values():
        result['message'] = value['message']
    if status != 'active':
        return result  # Errors and idle never retain stale conversation text.
    source = value.get('items')
    if not isinstance(source, list):
        return response('error', session_id)
    for item in source:
        if (not isinstance(item, dict) or item.get('role') not in ('user', 'assistant')
                or not isinstance(item.get('text'), str)
                or type(item.get('index')) is not int or item['index'] < 0):
            continue
        result['items'].append({'index': item['index'], 'role': item['role'], 'text': item['text'],
                                'speechStartMs': timestamp(item.get('speechStartMs')),
                                'speechEndMs': timestamp(item.get('speechEndMs'))})
    return result


def history_items(history):
    contents = field(history, 'contents')
    if contents is None:
        return []
    if not isinstance(contents, list):
        raise ValueError('invalid_history_shape')
    result = []
    for index, item in enumerate(contents):
        role, content = field(item, 'role'), field(item, 'content')
        if role not in ('user', 'assistant') or not isinstance(content, str):
            continue
        result.append({'index': index, 'role': role, 'text': content,
                       'speechStartMs': timestamp(field(item, 'speech_start_ms')),
                       'speechEndMs': timestamp(field(item, 'speech_end_ms'))})
    return result


class AgoraHistoryClient:
    """Fresh bounded HTTP client per serialized fetch; no cross-loop client reuse."""
    def __init__(self, app_id, certificate):
        from agora_agent import Area, AsyncAgora
        from agora_agent.agentkit.token import generate_convo_ai_token
        import httpx
        self.app_id, self.certificate = app_id, certificate
        self.Area, self.AsyncAgora = Area, AsyncAgora
        self.generate_token, self.httpx = generate_convo_ai_token, httpx

    def __call__(self, row):
        return asyncio.run(asyncio.wait_for(self._get(row), timeout=8))

    async def _get(self, row):
        token = self.generate_token(self.app_id, self.certificate, row['channel'],
                                    20003, token_expire=60)
        async with self.httpx.AsyncClient(timeout=6, follow_redirects=False) as http:
            client = self.AsyncAgora(area=self.Area.US, app_id=self.app_id,
                app_certificate=self.certificate, httpx_client=http, timeout=6, debug=False)
            return await client.agents.get_history(self.app_id, row['agent_id'], request_options={
                'additional_headers': {'Authorization': 'agora token=' + token},
                'max_retries': 0, 'timeout_in_seconds': 6})


class TranscriptReader:
    def __init__(self, journal, app_id=None, certificate=None, *, fetch_history=None,
                 cache_seconds=2, now=time.time, monotonic=time.monotonic):
        if not 0 <= cache_seconds <= 2:
            raise ValueError('cache_seconds must be between zero and two')
        self.journal = Path(journal)
        self.fetch_history = fetch_history if fetch_history is not None else AgoraHistoryClient(app_id, certificate)
        self.cache_seconds, self.now, self.monotonic = cache_seconds, now, monotonic
        self._state_lock = threading.Lock()
        self._fetch_lock = threading.Lock()
        self._identity = None
        self._cached = None
        self._cached_at = 0
        self._cache_epoch = 0
        self._expiry_timer = None

    def _snapshot(self):
        try:
            row = json.loads(self.journal.read_text())
        except FileNotFoundError:
            return None, response('idle')
        except (OSError, ValueError):
            return None, response('error')
        if (not isinstance(row, dict)
                or not isinstance(row.get('session_id'), str)
                or not re.fullmatch(r'[a-f0-9]{32}', row['session_id'])
                or not isinstance(row.get('channel'), str)
                or not re.fullmatch(r'stackchan-ai-[a-f0-9]{32}', row['channel'])
                or type(row.get('expires_at')) is not int
                or not isinstance(row.get('agent_id'), str)):
            return None, response('error')
        if row['expires_at'] <= self.now():
            return None, response('idle')
        if not row['agent_id']:
            return None, response('active', row['session_id'], message='starting')
        return row, None

    @staticmethod
    def _key(row):
        return (row['session_id'], row['agent_id'], row['channel'], row['expires_at']) if row else None

    def _cache_for(self, identity):
        with self._state_lock:
            if self._identity != identity:
                self._identity = identity
                self._discard_locked()
            if self._cached is not None:
                if self.monotonic() - self._cached_at < self.cache_seconds:
                    return deepcopy(self._cached)
                self._discard_locked()
        return None

    def _discard_locked(self):
        self._cached = None
        self._cache_epoch += 1
        if self._expiry_timer is not None:
            self._expiry_timer.cancel()
            self._expiry_timer = None

    def _expire(self, epoch):
        with self._state_lock:
            if self._cache_epoch == epoch:
                self._discard_locked()

    def close(self):
        with self._state_lock:
            self._identity = None
            self._discard_locked()

    def __call__(self):
        row, early = self._snapshot()
        identity = self._key(row)
        cached = self._cache_for(identity)  # Discard old session before taking the network lock.
        if early is not None:
            return early
        if cached is not None:
            return cached
        if not self._fetch_lock.acquire(timeout=9):
            latest, _ = self._snapshot()
            self._cache_for(self._key(latest))
            return response('error', latest['session_id'] if latest else None)
        try:
            # A concurrent request may already have fetched the current session.
            row, early = self._snapshot()
            identity = self._key(row)
            cached = self._cache_for(identity)
            if early is not None:
                return early
            if cached is not None:
                return cached
            try:
                history = self.fetch_history(row)
                result = response('active', row['session_id'], items=history_items(history))
                del history
            except Exception:
                result = response('error', row['session_id'])
            # A stopped/replaced session must never publish its late cloud result.
            latest, early = self._snapshot()
            latest_identity = self._key(latest)
            self._cache_for(latest_identity)
            if latest_identity != identity:
                return early if early is not None else response('active', latest['session_id'], message='changed')
            with self._state_lock:
                self._identity = identity
                self._discard_locked()
                self._cached = result
                self._cached_at = self.monotonic()
                self._expiry_timer = threading.Timer(self.cache_seconds, self._expire,
                                                     args=(self._cache_epoch,))
                self._expiry_timer.daemon = True
                self._expiry_timer.start()
            return deepcopy(result)
        finally:
            self._fetch_lock.release()
