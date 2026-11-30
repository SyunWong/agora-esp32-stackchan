#!/usr/bin/env python3
"""Read active StackChan AI metadata without emitting or saving conversation text.

Use the existing quickstart SDK virtualenv. No mutation, media connection, prompt,
start, stop, or model inference is performed. Optional --check-llm does only the
DeepSeek GET /models metadata request; it cannot prove an inference will succeed.

Installed agora-agents 2.12.0 methods used:
  AsyncAgora.agents.get(appid, agent_id, request_options=...)
  AsyncAgora.agents.get_history(appid, agent_id, request_options=...)
The official SDK documents get_history as running-session cached history (not a
complete transcript archive). The returned contents are reduced in memory to
fixed role/type counts and numeric speech timings, and are never written.

Sources:
https://docs.agora.io/en/api-reference/api-ref/conversational-ai/query.md
https://docs.agora.io/en/api-reference/api-ref/conversational-ai/history.md
https://api-docs.deepseek.com/api/list-models/
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import sys
import time
import warnings

ROOT = Path(__file__).resolve().parents[2]
STATES = ('IDLE', 'STARTING', 'RUNNING', 'STOPPING', 'STOPPED', 'RECOVERING', 'FAILED')
ROLES = ('user', 'assistant', 'system', 'tool', 'unknown')


def field(item, name, default=None):
    return item.get(name, default) if isinstance(item, dict) else getattr(item, name, default)


def kind(value):
    if value is None:
        return 'null'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, list):
        return 'list'
    if isinstance(value, dict):
        return 'mapping'
    if hasattr(value, 'model_dump') or hasattr(value, 'dict'):
        return 'sdk_model'
    return 'other'


def numeric(value):
    return value if type(value) in (int, float) and math.isfinite(value) and 0 <= value < 1e12 else None


def state_name(value):
    if isinstance(value, str) and value in STATES:
        return value
    if type(value) is int and 0 <= value < len(STATES):
        return STATES[value]
    return 'UNKNOWN'


def safe_error(exc):
    status = getattr(exc, 'status_code', None)
    status = status if type(status) is int and 100 <= status < 600 else None
    return {'status': 'error', 'error': 'http_error' if status else 'query_failed',
            'http_status': status}


def summarize_history(response):
    """Do not stringify SDK objects, roles, content, exceptions, or extra fields."""
    contents = field(response, 'contents')
    result = {'status': 'ok', 'state': state_name(field(response, 'status')),
              'contents_type': kind(contents), 'cached_entries': 0,
              'role_counts': {role: 0 for role in ROLES},
              'entry_type_counts': {}, 'content_type_counts': {}, 'speech_timings': {}}
    if not isinstance(contents, list):
        return result
    result['cached_entries'] = len(contents)
    timings = {role: {'starts': [], 'ends': [], 'delays': []} for role in ROLES}
    for item in contents:
        role = field(item, 'role')
        role = role if isinstance(role, str) and role in ROLES else 'unknown'
        result['role_counts'][role] += 1
        for target, value in (('entry_type_counts', item), ('content_type_counts', field(item, 'content'))):
            label = kind(value)
            result[target][label] = result[target].get(label, 0) + 1
        for attr, target in (('speech_start_ms', 'starts'), ('speech_end_ms', 'ends'),
                             ('speech_algorithmic_delay', 'delays')):
            number = numeric(field(item, attr))
            if number is not None:
                timings[role][target].append(number)
    for role, values in timings.items():
        if any(values.values()):
            result['speech_timings'][role] = {
                'start_count': len(values['starts']), 'end_count': len(values['ends']),
                'first_start_ms': min(values['starts'], default=None),
                'last_end_ms': max(values['ends'], default=None),
                'max_algorithmic_delay_ms': max(values['delays'], default=None)}
    return result


def read_journal(path):
    if not path.exists():
        return None, 'absent'
    try:
        row = json.loads(path.read_text())
        if (not isinstance(row, dict)
            or not re.fullmatch(r'stackchan-ai-[a-f0-9]{32}', row.get('channel', ''))
            or not isinstance(row.get('agent_id'), str) or not row['agent_id']
            or type(row.get('created_at')) is not int
            or type(row.get('expires_at')) is not int):
            return None, 'invalid_or_starting'
        return row, 'active'
    except (OSError, ValueError, TypeError):
        return None, 'unreadable'


async def query(check_llm=False):
    sys.path.insert(0, str(ROOT / 'service'))
    from server import load_project_keys
    from agora_agent import Area, AsyncAgora
    from agora_agent.agentkit.token import generate_convo_ai_token
    import httpx

    row, journal_status = read_journal(ROOT / 'private/ai-session-journal.json')
    result = {'schema_version': 1, 'journal_status': journal_status}
    if row is None and not check_llm:
        return result
    app_id, certificate = load_project_keys()
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as http:
        if row:
            token = generate_convo_ai_token(app_id, certificate, row['channel'], 20003, token_expire=60)
            opts = {'additional_headers': {'Authorization': 'agora token=' + token},
                    'max_retries': 0, 'timeout_in_seconds': 10}
            client = AsyncAgora(area=Area.US, app_id=app_id, app_certificate=certificate,
                                timeout=10, httpx_client=http, debug=False)
            result['session_age_s'] = max(0, int(time.time()) - row['created_at'])
            result['session_remaining_s'] = max(0, row['expires_at'] - int(time.time()))
            started = time.monotonic()
            try:
                response = await client.agents.get(app_id, row['agent_id'], request_options=opts)
                result['agent_query'] = {'status': 'ok', 'state': state_name(field(response, 'status')),
                                         'has_stop_timestamp': int(bool(numeric(field(response, 'stop_ts'))))}
            except Exception as exc:
                result['agent_query'] = safe_error(exc)
            result['agent_query']['query_ms'] = round((time.monotonic() - started) * 1000)
            started = time.monotonic()
            try:
                history = await client.agents.get_history(app_id, row['agent_id'], request_options=opts)
                result['history_query'] = summarize_history(history)
                del history
            except Exception as exc:
                result['history_query'] = safe_error(exc)
            result['history_query']['query_ms'] = round((time.monotonic() - started) * 1000)
        if check_llm:
            key = os.environ.get('DEEPSEEK_API_KEY', '').strip()
            if not key:
                result['llm_metadata'] = {'status': 'not_configured'}
            else:
                started = time.monotonic()
                try:
                    response = await http.get('https://api.deepseek.com/models',
                                              headers={'Authorization': 'Bearer ' + key})
                    if response.status_code == 200:
                        data = response.json()
                        models = data.get('data') if isinstance(data, dict) else None
                        if not isinstance(models, list):
                            result['llm_metadata'] = {'status': 'invalid_response', 'http_status': 200}
                        else:
                            available = any(isinstance(item, dict) and item.get('id') == 'deepseek-flash'
                                            for item in models)
                            result['llm_metadata'] = {'status': 'ok', 'http_status': 200,
                                                      'configured_model_available': int(available),
                                                      'model_count': len(models)}
                        del data, models
                    else:
                        result['llm_metadata'] = {'status': 'error', 'error': 'http_error',
                                                  'http_status': response.status_code}
                except Exception as exc:
                    result['llm_metadata'] = safe_error(exc)
                result['llm_metadata']['query_ms'] = round((time.monotonic() - started) * 1000)
            del key
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-llm', action='store_true', help='Also GET DeepSeek model metadata; no inference.')
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    # No SDK warnings/logging/exception repr may escape into the diagnostic output.
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), warnings.catch_warnings():
        warnings.simplefilter('ignore')
        try:
            result = asyncio.run(query(args.check_llm))
        except ImportError:
            result = {'status': 'error', 'error': 'sdk_environment_required'}
        except Exception:
            result = {'status': 'error', 'error': 'diagnostic_failed'}
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))


if __name__ == '__main__':
    main()
