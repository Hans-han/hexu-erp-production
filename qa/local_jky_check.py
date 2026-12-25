"""Separate loopback-only acceptance UI. No business API client, credentials, or shared demo ledger."""
import argparse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from threading import Lock
import webbrowser

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT))
from jky_order_audit import ROOT, snapshot, api
from jky_write_preview import PreviewBook, demo_source


PAGE=b"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>&#31166;&#24207; ERP | &#38144;&#21806;&#21333;&#26680;&#23545;</title>
<link rel="stylesheet" href="/audit.css"><div id="root"></div>
<script src="/connect.js"></script><script src="/audit.js"></script></html>"""
CONNECT="""
(() => {
  const key=location.hash.slice(1) || sessionStorage.getItem('hxAudit');
  if(location.hash){history.replaceState(null,'','/');sessionStorage.setItem('hxAudit',key)}
  window.auditCall=async(action,params)=>{
    const res=await fetch('/check',{method:'POST',credentials:'omit',
      headers:{'Content-Type':'application/json','X-Audit':key||''},
      body:JSON.stringify({action,params})});
    if(res.status===403)throw new Error('请通过本机的「吉客云订单验收.command」重新打开。');
    const data=await res.json();
    if(!res.ok)throw new Error(data.error||'操作未完成。');
    return data;
  }
})();
""".encode()


def _report():
    if ROOT.is_symlink() or ROOT.stat().st_mode & 0o077:
        raise ValueError('请使用私有数据目录')
    def private(name):
        path=ROOT/name
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077 or path.stat().st_size>250000:
            raise ValueError('请先取得本机私有抽查结果')
        return json.loads(path.read_text(encoding='utf8'))
    sample=private('order_sample.json')
    previous=snapshot(sample)
    if not (ROOT/'order_audit.json').exists():
        return previous
    report=private('order_audit.json')
    if (report['source']!='direct' or report.get('sample_time')!=sample['time'] or
            [(r['order_no'],r['sku']) for r in report['rows']]!=[(r['order_no'],r['sku']) for r in previous['rows']]):
        previous['issues']=['原单核对结果与所选样本不同，已隐藏旧结果。']
        return previous
    # A separate operator-verified Open Platform observation is shown only over
    # the precise report used to match its rows. Later direct reads always win.
    if (ROOT/'order_console_audit.json').exists():
        try:
            observed=private('order_console_audit.json')
            def identity(data):
                return [(r['line_key'],r['order_no'],r['web_order_no'],r['stockout_no'],r['sku'],
                         r['spec_id'],r['barcode'],r['qty'],r['sale'],r['total']) for r in data['rows']]
            if (observed.get('via')=='official-console' and observed.get('source')=='direct'
                    and observed.get('sample_time')==sample['time'] and observed.get('base_time')==report['time']
                    and observed['time']>report['time'] and identity(observed)==identity(report)):
                return observed
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            pass
    return report


def load_data():
    # A newer order query may add display facts, never replace prices from a different query.
    import order_snapshot as snapshot_db
    report = _report()
    path = ROOT/'orders.sqlite3'
    if report['source'] != 'direct' or not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        return report
    page = snapshot_db.page(path)
    if page['state'] not in ('ready','stale'):
        return report
    by_id = {r['line_id']:r for r in page['rows']}
    if set(by_id)!={r.get('line_key') for r in report['rows']}:
        return report
    from decimal import Decimal
    for record in report['rows']:
        current = by_id[record['line_key']]
        if (any(current[k]!=record.get(k) for k in ('order_no','web_order_no','sku','barcode','spec','goods_name'))
                or current['web_sub_order_no']!=record.get('sub_no')
                or not record.get('qty') or Decimal(record['qty'])!=current['qty']
                or not record.get('total') or Decimal(record['total'])*100!=current['sale_cents']):
            return report
    for record in report['rows']:
        current = by_id[record['line_key']]
        record['details'] = {k:current[k] for k in ('goods_type','category','combo_name','combo_sku',
            'trade_spec','trade_goods_name','trade_sku','platform_code','source_platform','source_brand','warehouse_name',
            'warehouse_code','inventory_warehouse_name','status_name')}
        record['details']['as_of']=page['observed_at']
    return report


class Workstation:
    def __init__(self, report):
        self.report=report
        self.book=PreviewBook()
        self.active={}
        self.lock=Lock()

    def handle(self, action, params):
        if type(params) is not dict:
            raise ValueError('无效参数')
        if action=='read' and not params:
            now=datetime.now(api.BEIJING).date()
            examples={k:demo_source(k) for k in ('quote','retail')}
            return dict(self.report,examples=examples,tomorrow=str(now+timedelta(days=1)),end=str(now+timedelta(days=30)))
        with self.lock:
            if action=='preview' and set(params)=={'kind','target_cents','start','end'}:
                kind=params['kind']
                source=demo_source(kind)
                result=self.book.preview(kind, source, params['target_cents'], start=params['start'], end=params['end'])
                self.active[kind]=result['token']
                return result
            if action=='simulate' and set(params)=={'token'}:
                kind=next((key for key,t in self.active.items() if t==params['token']),None)
                if kind:
                    return self.book.simulate(self.active.pop(kind),demo_source(kind))
                raise ValueError('预览已失效，请重新生成')
        raise ValueError('仅允许查看、预览和本机模拟')


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self,*args):
        pass

    def reply(self,status=403,body=b'',mime='text/plain'):
        self.send_response(status)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'none'; connect-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get('Host')!=self.server.address or self.path not in self.server.assets:
            return self.reply()
        return self.reply(200,*self.server.assets[self.path])

    def do_POST(self):
        if (self.path!='/check' or self.headers.get('Host')!=self.server.address or
                self.headers.get('Origin')!='http://'+self.server.address or
                self.headers.get('Content-Type')!='application/json' or
                self.headers.get('Transfer-Encoding') or
                not secrets.compare_digest(self.headers.get('X-Audit','').encode(),self.server.token.encode())):
            return self.reply()
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 1<=size<=2048:
                return self.reply()
            obj=json.loads(self.rfile.read(size))
            if type(obj) is not dict or set(obj)!={'action','params'}:
                return self.reply()
        except (ValueError,RecursionError):
            return self.reply()
        try:
            result=self.server.station.handle(obj['action'],obj['params'])
            status=200
        except ValueError as exc:
            result=dict(error=str(exc))
            status=400
        return self.reply(status,json.dumps(result,ensure_ascii=False).encode(),'application/json')


def serve(port=0):
    station=Workstation(load_data())
    ui=PROJECT/'ui-preview'
    with tempfile.TemporaryDirectory(prefix='hx-jky-assets-') as tmp:
        path=Path(tmp)/'audit.js'
        subprocess.run([str(ui/'node_modules/.bin/esbuild'),'src/JkyAudit.jsx','--bundle','--minify',
                        '--outfile='+str(path),'--log-level=warning'],check=True,cwd=ui)
        assets={'/':(PAGE,'text/html'),'/connect.js':(CONNECT,'text/javascript'),
                '/audit.js':(path.read_bytes(),'text/javascript'),'/audit.css':(path.with_suffix('.css').read_bytes(),'text/css')}
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.assets=assets
    server.address='127.0.0.1:'+str(server.server_port)
    server.token=secrets.token_urlsafe(32)
    server.station=station
    return server


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--open', action='store_true')
    args=parser.parse_args()
    with serve() as server:
        url='http://'+server.address+'/#'+server.token
        if args.open:
            print('仅本机可访问。请保留窗口，按 Ctrl+C 结束验收。',flush=True)
            if not webbrowser.open(url):
                print(url,flush=True)
        else:
            print(url,flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
