"""Local-only credential entry for the experimental firmware, never NVS writes."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
from urllib.parse import parse_qs

os.umask(0o077)
ROOT=Path(__file__).resolve().parents[2]
HOST='127.0.0.1:8766'
PAGE='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>StackChan Wi-Fi</title>
<style>body{font:18px system-ui;max-width:560px;margin:60px auto;padding:24px;background:#f8f6f0}input,button{display:block;font:inherit;padding:12px;margin:12px 0;width:100%;box-sizing:border-box}button{background:#1d6866;color:white;border:0;border-radius:8px}</style>
<h1>StackChan Wi-Fi</h1><p>请输入机器人要使用的 <b>2.4GHz Wi-Fi</b>。电脑可以使用其他网络。</p>
<p>请使用普通密码连接的网络，需要网页登录的访客网络暂不支持。密码只保存在这台电脑上，用于更新机器人，不上传云端。</p>
<form method="post" action="/save"><label>Wi-Fi 名称<input name="ssid" maxlength="32" required autocomplete="off"></label>
<label>Wi-Fi 密码<input name="password" type="password" minlength="8" maxlength="63" required autocomplete="off"></label>
<button>保存网络设置</button></form></html>'''

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def allowed(self):
        return self.headers.get('Host')==HOST and self.headers.get('Sec-Fetch-Site')!='cross-site'
    def do_GET(self):
        if not self.allowed(): self.send_error(403); return
        data=PAGE.encode();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(data)
    def do_POST(self):
        if not self.allowed() or self.headers.get('Origin')!='http://'+HOST or self.path!='/save':
            self.send_error(403);return
        size=int(self.headers.get('Content-Length','0'))
        if not 0<size<=4096:self.send_error(400);return
        try:
            form=parse_qs(self.rfile.read(size).decode());ssid=form['ssid'][0];password=form['password'][0]
            if not 1<=len(ssid.encode())<=32 or not 8<=len(password.encode())<=63:raise ValueError()
        except (ValueError,KeyError,UnicodeError):self.send_error(400);return
        path=ROOT/'private/test-wifi.json';path.write_text(json.dumps({'ssid':ssid,'password':password}))
        self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers()
        self.wfile.write('<meta charset="utf-8"><h2>已保存到本机</h2><p>可关闭本页，继续配置测试固件。</p>'.encode())
        print('Experimental Wi-Fi configuration saved; values not logged',flush=True)

if __name__ == '__main__':
    (ROOT / 'private').mkdir(mode=0o700, exist_ok=True)
    HTTPServer(('127.0.0.1',8766),Handler).serve_forever()
