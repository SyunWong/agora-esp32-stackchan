"""Authenticated development-LAN AI control; browser caller stays on loopback."""
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import signal
import threading
import time

from server import ROOT, load_project_keys, whip_token, RtcTokenBuilder, Role_Publisher
from stackchan_ai import Manager, QuickstartProvider, SessionError
from stackchan_calls import CallManager, caller_handler_class


def handler_class(manager, config, calls=None):
    expected_host = f"{config['host']}:{config['port']}"
    expected_auth = 'Bearer ' + config['key']

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, value):
            data = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            # This is a provisioned device endpoint, never a cross-origin Web API.
            if (self.headers.get('Host') != expected_host or
                    self.headers.get('Origin') is not None or
                    self.headers.get('Sec-Fetch-Site') is not None or
                    not hmac.compare_digest(self.headers.get('Authorization', '').encode(), expected_auth.encode())):
                self.reply(403, {'error': 'forbidden'}); return
            if self.path not in ('/ai/start', '/ai/heartbeat', '/ai/stop', '/device/poll', '/device/call'):
                self.reply(404, {'error': 'not_found'}); return
            if self.path.startswith('/device/') and calls is None:
                self.reply(503, {'error': 'service_unavailable'}); return
            if self.headers.get_content_type() != 'application/json' or self.headers.get('Transfer-Encoding'):
                self.reply(415, {'error': 'json_required'}); return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 256:
                    raise ValueError()
                self.connection.settimeout(3)
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError()
                value = json.loads(raw)
                if self.path == '/device/poll':
                    keys = {'state', 'ai_session_id', 'call_id', 'media_connected'}
                elif self.path == '/device/call':
                    keys = {'call_id', 'action'}
                else:
                    key = 'request_id' if self.path == '/ai/start' else 'session_id'
                    if self.path == '/ai/stop' and isinstance(value, dict) and 'request_id' in value:
                        key = 'request_id'
                    keys = {key}
                if not isinstance(value, dict) or set(value) != keys:
                    raise ValueError()
                if self.path != '/device/poll' and any(not isinstance(value[item], str) for item in keys):
                    raise ValueError()
            except (ValueError, TimeoutError, ConnectionError):
                self.reply(400, {'error': 'invalid_request'}); return
            try:
                if self.path == '/ai/start':
                    result = manager.start(value[key])
                elif self.path == '/ai/heartbeat':
                    result = manager.heartbeat(value[key])
                elif self.path == '/device/poll':
                    result = calls.device_poll(value)
                elif self.path == '/device/call':
                    result = calls.device_action(value['call_id'], value['action'])
                else:
                    result = manager.stop(**value)
                self.reply(200, result)
                if self.path not in ('/ai/heartbeat', '/device/poll'):
                    print('Device control ' + self.path.rsplit('/', 1)[-1] + ' completed', flush=True)
            except SessionError as exc:
                self.reply(exc.status, {'error': exc.code})
                print('AI control result: ' + exc.code, flush=True)
            except Exception:
                self.reply(503, {'error': 'service_unavailable'})
                print('AI control failed; private upstream details suppressed', flush=True)
    return Handler


def main():
    # Vendor SDK errors may embed request configuration; never log raw payloads.
    logging.disable(logging.CRITICAL)
    config = json.loads((ROOT / 'private/ai-control.json').read_text())
    app_id, certificate = load_project_keys()
    provider = QuickstartProvider.from_environment(app_id, certificate)
    manager = Manager(provider, lambda channel, expiry: whip_token(app_id, certificate, channel, expiry),
                      ROOT / 'private/ai-session-journal.json')
    def browser_token(channel, expiry):
        ttl = max(1, expiry - int(time.time()))
        return {'appId': app_id, 'channel': channel, 'uid': '20002', 'robotUid': '20001',
                'token': RtcTokenBuilder.build_token_with_user_account(app_id, certificate,
                    channel, '20002', Role_Publisher, ttl, ttl), 'expiresAt': expiry, 'ttl': ttl}
    calls = CallManager(manager,
        lambda channel, expiry: whip_token(app_id, certificate, channel, expiry), browser_token,
        on_event=lambda event: print('Call event: ' + event, flush=True))
    server = caller_server = caller_thread = None
    try:
        server = ThreadingHTTPServer((config['host'], config['port']), handler_class(manager, config, calls))
        caller_server = ThreadingHTTPServer(('127.0.0.1', 8769), caller_handler_class(calls, ROOT / 'service/web'))
        # Drain bounded in-flight handlers before closing their shared state owner.
        server.daemon_threads = caller_server.daemon_threads = False
        def shutdown(*_):
            threading.Thread(target=server.shutdown, daemon=True).start()
        signal.signal(signal.SIGTERM, shutdown)
        signal.signal(signal.SIGINT, shutdown)
        caller_thread = threading.Thread(target=caller_server.serve_forever, name='stackchan-caller-http', daemon=True)
        caller_thread.start()
        print('StackChan device control ready on the private LAN; caller page is loopback-only on port 8769', flush=True)
        server.serve_forever()
    finally:
        if caller_thread:
            caller_server.shutdown()
            caller_thread.join(3)
        if caller_server:
            caller_server.server_close()
        if server:
            server.server_close()
        calls.close()
        manager.close()


if __name__ == '__main__':
    main()
