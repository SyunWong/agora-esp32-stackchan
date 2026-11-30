"""Loopback-only HUMAN_ONLY PoC. No Agent API and no cloud deployment.

Long-lived credentials stay in this process. A temporary WHIP credential is
written into the ignored experimental header; browser RTC tokens are short-lived.
"""
import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import secrets
import time
import sys
import threading

from agora_token.RtcTokenBuilder2 import RtcTokenBuilder, Role_Publisher

os.umask(0o077)
ROOT = Path(__file__).resolve().parents[1]
PORT = 8765
HOST = f'127.0.0.1:{PORT}'

TELEMETRY_FIELDS = frozenset((
    'elapsed_seconds', 'mic_level', 'mic_published', 'muted', 'tone_active',
    'local_send_bitrate', 'local_send_packets', 'local_lost_packets',
    'local_loss_rate', 'local_rtt_ms', 'local_jitter_ms',
    'remote_receive_bitrate', 'remote_receive_packets', 'remote_lost_packets',
    'remote_discarded_packets', 'remote_loss_rate', 'remote_transport_delay_ms',
    'remote_receive_delay_ms', 'remote_total_duration_seconds', 'remote_freeze_seconds',
))
CONNECTION_STATES = frozenset(('DISCONNECTED', 'CONNECTING', 'CONNECTED', 'RECONNECTING', 'DISCONNECTING'))

def same_origin(headers):
    return (headers.get('Host') == HOST and
            headers.get('Sec-Fetch-Site') != 'cross-site' and
            headers.get('Origin') in (None, 'http://' + HOST))

def validate_telemetry(value):
    # Never persist raw SDK objects, identifiers, token strings or audio samples.
    if not isinstance(value, dict) or set(value) - (TELEMETRY_FIELDS | {'connection'}):
        raise ValueError('Unexpected telemetry fields')
    if not isinstance(value.get('connection'), str) or value['connection'] not in CONNECTION_STATES:
        raise ValueError('Invalid connection state')
    if 'elapsed_seconds' not in value:
        raise ValueError('Missing elapsed time')
    for key, number in value.items():
        if key == 'connection':
            continue
        if type(number) not in (int, float) or not math.isfinite(number) or not 0 <= number <= 1e12:
            raise ValueError('Invalid numeric telemetry')
        if key in ('mic_level', 'mic_published', 'muted', 'tone_active') and number > 1:
            raise ValueError('Invalid level or flag')
    return dict(value)

class TelemetryStore:
    def __init__(self, directory):
        self.path = directory / ('browser-telemetry-' + str(time.time_ns()) + '.jsonl')
        self.rows = 0
        self.lock = threading.Lock()

    def append(self, value):
        clean = validate_telemetry(value)
        with self.lock:
            if self.rows >= 240:
                return False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, 'w') as output:
                output.write(json.dumps(clean, allow_nan=False, separators=(',', ':')) + '\n')
            self.rows += 1
            return True

def load_project_keys():
    values = {}
    for name in ('AGORA_APP_ID', 'AGORA_APP_CERTIFICATE'):
        value = os.environ.get(name, '')
        if not re.fullmatch(r'[0-9a-fA-F]{32}', value):
            raise RuntimeError(f'Missing or malformed {name}')
        values[name] = value
    return values['AGORA_APP_ID'], values['AGORA_APP_CERTIFICATE']

def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()

def whip_token(app_id, certificate, channel, expiry):
    header = b64(b'{"alg":"HS256","typ":"JWT"}')
    payload = b64(json.dumps({'version':'1.0','appID':app_id,'streamID':channel,
        'exp':expiry,'action':'pub','enableSubAuth':True}, separators=(',',':')).encode())
    unsigned = header + '.' + payload
    return unsigned + '.' + b64(hmac.new(certificate.encode(), unsigned.encode(), hashlib.sha256).digest())

def main():
    app_id, certificate = load_project_keys()
    channel = 'stackchan-poc-' + secrets.token_hex(8)
    header = ROOT/'esp-webrtc-solution/solutions/agora_demo/main/stackchan_session_local.h'
    if '--reuse-channel' in sys.argv:
        previous = header.read_text()
        match = re.search(r'/pub/(stackchan-poc-[0-9a-f]{16})\?stringuid=', previous)
        if not match: raise RuntimeError('No valid existing test channel to reuse')
        channel = match[1]
    device_uid, browser_uid = '20001', '20002'
    expiry = int(time.time()) + 1800
    token = whip_token(app_id, certificate, channel, expiry)
    url = f'https://ap-webrtc-whip.ap.sd-rtn.com/pub/{channel}?stringuid={device_uid}&duplex=true'
    lines = ['#pragma once', '// Private short-lived PoC settings. Never commit.']
    for name in ('STACKCHAN_WIFI_SSID', 'STACKCHAN_WIFI_PASSWORD'):
        value = os.environ.get(name)
        if not value:
            raise RuntimeError(f'Missing {name}')
        # Fixed-size octal escapes preserve UTF-8 bytes and C quoting.
        encoded = ''.join(f'\\{byte:03o}' for byte in value.encode())
        lines.append(f'#define {name} "{encoded}"')
    lines += [f'#define STACKCHAN_WHIP_URL {json.dumps(url)}',
              f'#define STACKCHAN_WHIP_TOKEN {json.dumps(token)}',
              f'#define STACKCHAN_SESSION_EXPIRY {expiry}']
    if '--reuse-channel' in sys.argv:
        if not previous.startswith('#pragma once\n// Private short-lived PoC settings.'):
            raise RuntimeError('The existing header belongs to a different mode')
        mode = 'w'
    else:
        mode = 'x'
    with header.open(mode, encoding='utf-8') as out:
        out.write('\n'.join(lines) + '\n')
    telemetry = TelemetryStore(ROOT / 'private')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # No credential or request logging.

        def do_GET(self):
            if not same_origin(self.headers):
                self.send_error(403); return
            if self.path == '/session':
                ttl = min(600, expiry - int(time.time()))
                if ttl <= 0:
                    self.send_error(410); return
                rtc = RtcTokenBuilder.build_token_with_user_account(app_id, certificate,
                    channel, browser_uid, Role_Publisher, ttl, ttl)
                data = json.dumps({'appId':app_id,'channel':channel,'uid':browser_uid,
                                  'token':rtc,'agentCount':0}).encode()
                content_type = 'application/json'
            elif self.path in ('/', '/index.html', '/agora.js'):
                filename = 'agora.js' if self.path == '/agora.js' else 'loopback-poc.html'
                data = (ROOT/'service/web'/filename).read_bytes()
                content_type = 'text/javascript' if filename.endswith('.js') else 'text/html; charset=utf-8'
            else:
                self.send_error(404); return
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers(); self.wfile.write(data)

        def do_POST(self):
            if not same_origin(self.headers):
                self.send_error(403); return
            if self.path != '/telemetry':
                self.send_error(404); return
            if self.headers.get_content_type() != 'application/json' or self.headers.get('Transfer-Encoding'):
                self.send_error(415); return
            try:
                size = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                self.send_error(400); return
            if not 0 < size <= 4096:
                self.send_error(413); return
            self.connection.settimeout(2)
            try:
                value = json.loads(self.rfile.read(size))
                stored = telemetry.append(value)
            except (ValueError, OverflowError, TimeoutError):
                self.send_error(400); return
            if not stored:
                self.send_error(429); return
            self.send_response(204)
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()

    print(f'HUMAN_ONLY browser test at http://{HOST}; credentials expire in 30 minutes', flush=True)
    ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()

if __name__ == '__main__':
    main()
