"""Loopback-only frontend preview against the existing cloud caller API.

No secrets are loaded. The browser supplies the shared password/session normally.
Only explicit caller routes are proxied; device routes are never available.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import urllib.error
import urllib.request

WEB = Path(__file__).resolve().parents[2] / 'service/web'
ASSETS = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/agora.js': ('agora.js', 'text/javascript; charset=utf-8'),
          '/stackchan.5d1842ec5775.webp': ('stackchan.5d1842ec5775.webp', 'image/webp'),
          '/lines.png': ('lines.png', 'image/png')}
GET_ROUTES = {'/auth/config', '/status', '/healthz'}
POST_ROUTES = {'/auth/session', '/calls', '/calls/poll', '/calls/end'}

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log passwords, capabilities, or request bodies.

    def respond(self, code, data, kind='application/json'):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Permissions-Policy', 'microphone=(self), camera=()')
        self.end_headers()
        self.wfile.write(data)

    def handle_request(self):
        host = '127.0.0.1:' + str(self.server.server_port)
        # Reject cross-site requests and DNS rebinding before forwarding anything.
        if (self.headers.get('Host') != host
                or self.headers.get('Origin') not in (None, 'http://' + host)
                or self.headers.get('Sec-Fetch-Site') not in (None, 'none', 'same-origin')):
            return self.respond(403, b'{"error":"forbidden"}')
        if self.command == 'GET' and self.path in ASSETS:
            name, kind = ASSETS[self.path]
            return self.respond(200, (WEB / name).read_bytes(), kind)
        allowed = GET_ROUTES if self.command == 'GET' else POST_ROUTES
        if self.path not in allowed:
            return self.respond(404, b'{"error":"not_found"}')
        origin = self.server.upstream
        headers = {'Origin': origin, 'Sec-Fetch-Site': 'same-origin',
                   'User-Agent': 'StackChan-Caller-Preview/1.0'}
        body = None
        if self.command == 'POST':
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                length = 0
            if (not 0 < length <= 512 or self.headers.get('Transfer-Encoding')
                    or self.headers.get('Content-Type', '').split(';')[0] != 'application/json'):
                return self.respond(400, b'{"error":"invalid_request"}')
            self.connection.settimeout(10)
            body = self.rfile.read(length)
            headers['Content-Type'] = 'application/json'
        if self.headers.get('Authorization'):
            headers['Authorization'] = self.headers['Authorization']
        request = urllib.request.Request(origin + self.path, data=body,
                                         headers=headers, method=self.command)
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=8) as response:
                return self.respond(response.status, response.read())
        except urllib.error.HTTPError as error:
            return self.respond(error.code, error.read())
        except (OSError, urllib.error.URLError):
            return self.respond(502, b'{"error":"preview_upstream_unavailable"}')

    do_GET = handle_request
    do_POST = handle_request

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from configure import origin
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', required=True, type=origin, help='Your deployed caller HTTPS origin')
    parser.add_argument('--port', type=int, default=8770)
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.upstream = args.origin
    print(f'Caller preview: http://127.0.0.1:{server.server_port}', flush=True)
    server.serve_forever()
