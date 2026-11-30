"""Explicit live cloud control smoke, with no audio or credential output.

Run before flashing the cloud firmware, so the simulated device is the only
owner. Does one bounded AI join/stop. Never print grant/token/SDK response bodies.
"""
import argparse
import json
from pathlib import Path
import secrets
import time

import requests

ROOT = Path(__file__).resolve().parents[2]
SAFE_ERRORS = frozenset(('password_invalid', 'session_required', 'session_expired',
    'forbidden', 'rate_limited', 'service_unavailable', 'service_not_enabled',
    'invalid_request', 'session_busy', 'session_not_active', 'session_expired',
    'request_already_stopped', 'human_call_in_progress', 'agent_start_failed'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--simulate-device', action='store_true')
    if not parser.parse_args(argv).simulate_device:
        parser.error('--simulate-device is required; never run against an online physical device')
    config = json.loads((ROOT / 'private/cloud/bindings.json').read_text())
    if not isinstance(config.get('CALLER_PASSWORD'), str) or not config['CALLER_PASSWORD']:
        raise RuntimeError('Cloud caller password is missing; run prepare_cloud.py first')
    origin = config['PUBLIC_ORIGIN']
    http = requests.Session()
    results = []

    def call(path, body=None, *, device=False, bearer=None, status=200):
        headers = {'Authorization': 'Bearer ' + config['DEVICE_KEY']} if device else {'Origin': origin}
        if bearer is not None:
            headers['Authorization'] = 'Bearer ' + bearer
        started = time.monotonic()
        response = http.request('GET' if body is None else 'POST', origin + path,
            json=body, headers=headers, timeout=(15, 35), allow_redirects=False)
        elapsed = round(time.monotonic() - started, 3)
        try:
            value = response.json()
        except ValueError:
            value = {}
        row = {'path': path, 'status': response.status_code, 'seconds': elapsed}
        # Only known fixed error codes, never general response text.
        if isinstance(value, dict) and isinstance(value.get('error'), str) and value['error'] in SAFE_ERRORS:
            row['error'] = value['error']
        results.append(row)
        print(json.dumps(row), flush=True)
        if response.status_code != status:
            raise RuntimeError('Unexpected cloud status')
        return value

    session = request_id = None
    try:
        health = call('/healthz')
        if not health.get('enabled'):
            raise RuntimeError('Cloud service is not enabled')
        call('/status', status=401)
        caller = call('/auth/session', {'password': config['CALLER_PASSWORD']})['access_token']
        state = call('/status', bearer=caller)
        if state.get('device_online') or state.get('busy'):
            raise RuntimeError('Refusing to replace an online or busy device')
        idle = {'state': 'idle', 'ai_session_id': '', 'call_id': '', 'media_connected': False}
        call('/device/poll', idle, device=True)
        request_id = secrets.token_hex(16)
        grant = call('/ai/start', {'request_id': request_id}, device=True)
        session = grant['session_id']
        if not grant['whip_url'].startswith('https://ap-webrtc-whip.ap.sd-rtn.com/pub/stackchan-ai-'):
            raise RuntimeError('Invalid scoped grant')
        call('/ai/heartbeat', {'session_id': session}, device=True)
    finally:
        try:
            if request_id:
                call('/ai/stop', {'session_id': session} if session else {'request_id': request_id}, device=True)
        finally:
            (ROOT / 'private/cloud/smoke-results.json').write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()
