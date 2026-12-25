"""Local acceptance import from the official console. No remote requests or credential inputs."""
import argparse
from decimal import Decimal
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import order_snapshot as snap
import jky_order_audit as audit
from jky_local_catalog import ROOT, store
import jky_channels

DB_NAME = 'orders.sqlite3'
CAT_NAME = 'subscriptions.json'


def import_catalog(folder, rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 3000:
        raise ValueError
    catalog = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError
        method, title = row
        if (not re.fullmatch(r'[\w.-]{1,160}', method, re.ASCII) or method in catalog
                or not isinstance(title, str) or not title.isprintable() or len(title)>300):
            raise ValueError
        catalog[method] = title
    result = dict(observed=snap._now().strftime(snap.TIME_FORMAT), methods=catalog)
    store(folder, CAT_NAME, result)
    return f'已保存 {len(catalog)} 项一般接口。目录仅供检索。'


def publish_orders(folder, sample, page, *, packages=None, channels=None):
    """Check the complete line identity set before replacing the private five-order snapshot."""
    if folder.is_symlink() or folder.stat().st_mode & 0o077:
        raise ValueError
    data = audit._data(page)
    trades = data['trades']
    index = audit._index(sample, trades)
    if data.get('totalResults') is not None and str(data['totalResults']) != str(len(trades)):
        raise ValueError
    stamps = [snap.date_time(t['gmtModified']) for t in trades]
    if channels is not None:
        channels.prepare(trades)
    rows = []
    for prior in sample['rows']:
        order, item, fallback = index[prior['line_id']]
        ref = snap._text(order['tradeId'])
        row = snap._line(order,item,ref,snap._assemblies(order,ref),fallback)
        if row['line_id'] != prior['line_id']:
            raise ValueError
        if channels is not None:
            channels.apply(row,order)
        if packages is not None:
            packages.apply(row, item)
        rows.append(row)
    target = folder/DB_NAME
    if target.exists():
        prev = snap.page(target)
        if (prev['state'] not in ('ready','stale') or prev['end']>max(stamps).strftime(snap.TIME_FORMAT)
                or {r['line_id'] for r in prev['rows']} != set(index)):
            raise ValueError
    snap.publish(target, dict(rows=rows, start=min(stamps).strftime(snap.TIME_FORMAT),
                              end=max(stamps).strftime(snap.TIME_FORMAT),
                              observed_at=snap._now().strftime(snap.TIME_FORMAT)))
    return '已写入本机原单快照，共 %d 单、%d 行。' % (len(trades),len(rows))


def catalog_html(folder):
    path = folder/CAT_NAME
    if path.is_symlink() or path.stat().st_size>1_000_000:
        raise ValueError
    data = json.loads(path.read_text(encoding='utf8'))
    rows = ''.join(f'<tr><td>{escape(name)}</td><td><code>{escape(method)}</code></td></tr>'
                   for method,name in data['methods'].items())
    return STYLE + f'''<main><small>禾序 ERP　 /　 Test erp　 /　 {escape(data["observed"])}</small>
<h1>吉客云接口目录</h1><p>已订阅的一般接口。未测试的方法仍可能有字段、套餐或业务限制。此页只查目录，不执行调用。</p>
<input id="q" type="search" placeholder="查组合装、价目、库存、采购单或 API 名" autofocus>
<p id="hits">{len(data["methods"])} 项</p><table><thead><tr><th>功能</th><th>接口方法</th></tr></thead><tbody>{rows}</tbody></table></main>
<script>const inp=document.querySelector('#q'); inp.oninput=()=>{{let n=0;
const terms=inp.value.trim().toLowerCase().split(/\\s+/);
for(const r of document.querySelectorAll('tbody tr')){{r.hidden=!terms.every(t=>r.textContent.toLowerCase().includes(t));if(!r.hidden)n++}}
document.querySelector('#hits').textContent=n+' 项'}}</script>'''


STYLE='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>禾序 ERP · 吉客云</title><style>
*{box-sizing:border-box}body{margin:0;background:#f3f7f5;color:#163933;font:15px/1.6 system-ui}
main{max-width:880px;margin:5vh auto;padding:24px}h1{font-size:26px}small,p{color:#526b64}form,table{border-spacing:0;background:white;border:1px solid #d9e5dc;border-radius:14px;width:100%}
form{margin:16px 0;padding:20px}th,td{padding:12px;text-align:left;border-bottom:1px solid #e6eee8;overflow-wrap:anywhere}code{color:#116750}
input,textarea{display:block;width:100%;margin:10px 0;padding:12px;border:1px solid #bccfc8;border-radius:9px;font:inherit}
textarea{height:85px;font:13px monospace}a{color:#126b56}button{font:inherit;color:white;background:#096453;padding:9px 18px;border-radius:9px;border:0;cursor:pointer}
</style>'''
FORM=STYLE+'''<main><small>禾序 ERP　 /　 本机验收</small><h1>从吉客云官方控制台导入</h1>
<p>只接受当前抽查的订单和接口名称。请勿粘贴密钥、请求头或收件人资料。导入成功只更新本机快照，保留 ERP 校对记录。</p>
<form method="post" action="/catalog"><label>应用已订阅的一般接口 · 方法和名称列表<textarea name="rows" required autocomplete="off"></textarea></label>
<button>保存接口目录</button></form>
<form method="post" action="/orders"><label>原 5 单 · 销售单查询响应<textarea name="orders" required autocomplete="off"></textarea></label>
<button>核对并导入订单</button></form></main>'''


class Intake(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(6)

    def send(self,html,status=200):
        data=html.encode()
        self.send_response(status)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; style-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path!='/' or self.headers.get('Host')!=self.server.address:
            return self.send('',403)
        self.send(FORM)

    def do_POST(self):
        from qa.connect_jackyun import read_sample
        if (self.headers.get('Host')!=self.server.address or self.headers.get('Origin')!='http://'+self.server.address
                or self.path not in ('/orders','/catalog') or self.path in self.server.done
                or self.headers.get('Transfer-Encoding') or self.headers.get_content_type()!='application/x-www-form-urlencoded'):
            return self.send('',403)
        try:
            size=int(self.headers['Content-Length'])
            if not 1<=size<=1_000_000:
                raise ValueError
            form=parse_qs(self.rfile.read(size).decode(),strict_parsing=True,max_num_fields=1)
            key='orders' if self.path=='/orders' else 'rows'
            raw=json.loads(form[key][0],parse_float=Decimal,object_pairs_hook=audit.api._unique,
                           parse_constant=audit.api._reject_constant)
            if key=='orders':
                channels=None
                if isinstance(raw,dict) and set(raw)=={'orders','channels'}:
                    channel_page, raw=raw['channels'],raw['orders']
                    channels=jky_channels.Lookup(lambda _:channel_page)
                msg=publish_orders(ROOT,read_sample()[0],raw,channels=channels)
            else:
                msg=import_catalog(ROOT,raw)
            self.server.done.add(self.path)
        except (OSError,ValueError,TypeError,ArithmeticError,KeyError,IndexError,AttributeError,RecursionError) as e:
            print('校验失败',type(e).__name__,flush=True)
            return self.send(STYLE+'<main>格式、订单身份、权限或修改时间不符。未导入。<p><a href="/">返回</a></p></main>',400)
        self.send(STYLE+'<main><h1>'+escape(msg)+'</h1><a href="/">返回导入页</a></main>')


if __name__=='__main__':
    os.umask(0o077)
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--receive',action='store_true')
    cli.add_argument('--orders-only',action='store_true')
    opts=cli.parse_args()
    if opts.receive:
        if not opts.orders_only:
            from qa.connect_jackyun import read_sample
            read_sample()
        with HTTPServer(('127.0.0.1',0),Intake) as s:
            s.address=f'127.0.0.1:{s.server_port}'
            s.done={'/catalog'} if opts.orders_only else set()
            s.timeout=900
            print('http://'+s.address+'/',flush=True)
            while len(s.done)<2:
                import select
                if not select.select([s],[],[],s.timeout)[0]:
                    break
                s.handle_request()
    else:
        print(catalog_html(ROOT))

