"""One-use loopback form to receive an authenticated ERP ad report copied by its user."""
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import stat
import sys
import tempfile
import time

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qa import local_qc_reports as qc

LIMIT = 32 * 1024 * 1024


def save_report(raw, folder=qc.PRIVATE):
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError()
    for name in ('ads.json', 'daily.json'):
        if os.path.lexists(folder/name):
            raise FileExistsError()
    if not 0 < len(raw) <= LIMIT:
        raise ValueError()
    feed = qc._feed(raw, qc.START, qc.END)
    # This intake accepts the public view only. Do not store credentials or raw source fields.
    compact = qc.live_compact_ads.project(feed)
    payload = json.dumps(compact,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')
    if len(payload) > LIMIT:
        raise ValueError()
    with tempfile.NamedTemporaryFile(dir=folder,prefix='.ads-intake-') as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name,folder/'ads.json')
    days = sorted(compact['days'])
    report_days = (date.fromisoformat(qc.END) - date.fromisoformat(qc.START)).days + 1
    count = sum(map(len, compact['days'].values()))
    return f'已保存到本机，{days[0]} 至 {days[-1]} 共 {len(days)} 天、{count} 条账户记录。所选范围内另有 {report_days-len(days)} 天无记录。导入页已关闭。'


FORM = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>禾序 ERP · 导入千川日报</title>
<style>
*{box-sizing:border-box}body{margin:0;padding:6vh 18px;background:#f4f7f5;color:#163933;font:15px/1.6 system-ui}
main{max-width:760px;margin:auto;padding:25px;background:white;border:1px solid #d9e5dc;border-radius:14px}
h1{font-size:25px}small,p{color:#526b64}textarea{display:block;width:100%;padding:12px;border:1px solid #bccfc8;border-radius:9px;height:31vh;font:13px monospace;margin:6px 0 18px}button{font:inherit;color:white;background:#096453;padding:9px 18px;border-radius:9px;border:0;cursor:pointer}
</style><main><small>禾序 ERP　/　仅限本机</small><h1>导入千川账户日报</h1>
<p>只保留 2026 年 11 月 25 日至 12 月 24 日的账户明细。不会连接正式站。请勿粘贴密码、密钥或登录信息。</p>
<form autocomplete="off"><label>日报 JSON<textarea required spellcheck="false" autocomplete="off" autofocus placeholder="在此粘贴已登录 ERP 里的账户日报 JSON"></textarea></label>
<button type="submit">校验并保存到本机</button></form><p role="status"></p></main>
<script nonce="NONCE">
const form=document.querySelector('form'),text=form.querySelector('textarea'),out=document.querySelector('[role=status]');
form.onsubmit=async e=>{
e.preventDefault();const btn=form.querySelector('button');btn.disabled=true;out.textContent='正在核对数据…';
try{const res=await fetch(location.pathname,{method:'POST',credentials:'omit',headers:{'Content-Type':'application/json'},body:text.value});
out.textContent=await res.text();if(res.ok){text.value='';form.remove();}}
catch{out.textContent='连接已关闭，请检查本机导入状态。'}finally{btn.disabled=false;}
};</script></html>'''


class Intake(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def valid(self):
        return (self.client_address[0]=='127.0.0.1' and self.path==self.server.route
                and self.headers.get('Host')==self.server.host and not self.server.done)

    def reply(self,status,text,nonce=None):
        body=text.encode('utf8')
        self.send_response(status)
        self.send_header('Content-Type',('text/html' if nonce else 'text/plain')+'; charset=utf-8')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.valid():
            return self.reply(404,'页面已关闭。')
        nonce=secrets.token_urlsafe(24)
        self.reply(200,FORM.replace('NONCE',nonce),nonce)

    def do_POST(self):
        if (not self.valid() or self.headers.get('Origin')!='http://'+self.server.host
                or self.headers.get_content_type()!='application/json' or 'Transfer-Encoding' in self.headers):
            return self.reply(403,'请求无效。')
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=LIMIT:
                raise ValueError()
            raw=self.rfile.read(length)
            if len(raw)!=length:
                raise ValueError()
            message=save_report(raw,self.server.folder)
        except FileExistsError:
            return self.reply(409,'本机已有账户日报，未覆盖。')
        except (ValueError,KeyError,TypeError,OverflowError,RecursionError):
            return self.reply(400,'校验失败，请检查日报日期、格式、账户编号和金额。没有保存。')
        except OSError:
            return self.reply(500,'无法保存，请检查本机目录权限。')
        self.server.done=True
        self.reply(200,message)


def listener(folder=qc.PRIVATE):
    server=HTTPServer(('127.0.0.1',0),Intake)
    server.host='127.0.0.1:%s'%server.server_port
    server.folder=folder
    server.route='/import/'+secrets.token_urlsafe(24)
    server.done=False
    server.timeout=1
    return server


if __name__=='__main__':
    with listener() as server:
        print('http://'+server.host+server.route,flush=True)
        until=time.monotonic()+1800
        while not server.done and time.monotonic()<until:
            server.handle_request()
