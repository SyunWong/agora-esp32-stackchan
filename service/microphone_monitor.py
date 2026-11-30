"""Loopback-only, receive-only monitor for the current StackChan AI session.

Uses existing local credentials and the AI recovery journal. No cloud control
calls, microphone capture, telemetry persistence, or audio recording.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import warnings
from pathlib import Path
import re
import time

from agora_token.RtcTokenBuilder2 import RtcTokenBuilder, Role_Subscriber
from server import ROOT, load_project_keys
from transcript_reader import TranscriptReader, public_response, response as transcript_response

ADDRESS = '127.0.0.1'
PORT = 8768
HOST = f'{ADDRESS}:{PORT}'
MONITOR_UID = '20004'
ROBOT_UID = '20001'


class MonitorError(Exception):
    def __init__(self, message, status=409):
        self.message, self.status = message, status


def current_session(journal, app_id, certificate, *, now=None, builder=RtcTokenBuilder):
    now = int(time.time()) if now is None else now
    try:
        row = json.loads(Path(journal).read_text())
        if (not isinstance(row, dict)
                or not isinstance(row.get('channel'), str)
                or not re.fullmatch(r'stackchan-ai-[a-f0-9]{32}', row['channel'])
                or not isinstance(row.get('session_id'), str)
                or not re.fullmatch(r'[a-f0-9]{32}', row['session_id'])
                or type(row.get('expires_at')) is not int
                or not isinstance(row.get('agent_id'), str)):
            raise ValueError()
    except (OSError, ValueError, TypeError):
        raise MonitorError('请先点机器人屏幕开始 AI 对话，再开始监听。') from None
    if not row['agent_id']:
        raise MonitorError('AI 正在连接，请稍后再点开始监听。')
    ttl = min(300, row['expires_at'] - now)
    if ttl <= 0:
        raise MonitorError('AI 会话已到期，请在机器人上重新开始对话。', 410)
    token = builder.build_token_with_user_account(
        app_id, certificate, row['channel'], MONITOR_UID, Role_Subscriber, ttl, ttl)
    if not token:
        raise MonitorError('监听凭证生成失败。', 503)
    return {'appId': app_id, 'channel': row['channel'], 'uid': MONITOR_UID,
            'robotUid': ROBOT_UID, 'sessionId': row['session_id'],
            'token': token, 'ttl': ttl}


def handler_class(session_provider, transcript_provider=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, data, content_type='application/json; charset=utf-8'):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Permissions-Policy', 'microphone=(), camera=(), display-capture=()')
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            self.send_header('Connection', 'close')
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            if (self.headers.get('Host') != HOST
                    or self.headers.get('Origin') not in (None, f'http://{HOST}')
                    or self.headers.get('Sec-Fetch-Site') not in (None, 'none', 'same-origin')):
                self.reply(403, {'error': 'forbidden'}); return
            if self.path == '/session':
                try:
                    self.reply(200, session_provider())
                except MonitorError as exc:
                    self.reply(exc.status, {'error': exc.message})
                except Exception:
                    self.reply(503, {'error': '监听暂时不可用，请稍后重试。'})
            elif self.path == '/transcript':
                try:
                    value = transcript_provider() if transcript_provider is not None else transcript_response('error')
                    self.reply(200, public_response(value))
                except Exception:
                    self.reply(200, transcript_response('error'))
            elif self.path in ('/', '/microphone-monitor.html', '/agora.js'):
                filename = 'agora.js' if self.path == '/agora.js' else 'microphone-monitor.html'
                try:
                    data = (ROOT / 'service/web' / filename).read_bytes()
                except OSError:
                    self.reply(503, {'error': '监听页面资源不可用。'}); return
                self.reply(200, data, 'text/javascript' if filename.endswith('.js') else 'text/html; charset=utf-8')
            else:
                self.reply(404, {'error': 'not_found'})
    return Handler


def main():
    logging.disable(logging.CRITICAL)
    warnings.filterwarnings('ignore', message='Valid config keys have changed in V2:', category=UserWarning)
    app_id, certificate = load_project_keys()
    journal = ROOT / 'private/ai-session-journal.json'
    transcript = TranscriptReader(journal, app_id, certificate)
    handler = handler_class(lambda: current_session(journal, app_id, certificate), transcript)
    server = ThreadingHTTPServer((ADDRESS, PORT), handler)
    print(f'StackChan microphone monitor ready: http://{HOST}; receive only, no recording', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        transcript.close()


if __name__ == '__main__':
    main()
