"""Offline full production profile check, against temporary accounts only."""
import os,secrets,tempfile,json,sys,sqlite3
from pathlib import Path
from urllib.parse import quote
from qa.p0_wsgi import TestClient

def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        data=Path('data/jky-private').resolve()
        from test_live_compact_ads import report
        (root/'daily.json').write_text(json.dumps(report()))
        pwd=secrets.token_urlsafe(20)
        os.environ.update(ERP_DB=str(root/'db.sqlite3'),ERP_ADMIN_USER='adminqa',ERP_ADMIN_PASSWORD=pwd,
            ERP_AGENT_READER='adqa',ERP_COMPACT_ONLY='1',ERP_DEMO='0',ERP_UNIFIED_ADMIN='0',ERP_FULL_SUITE='1',
            ERP_AGENT_FILE=str(root/'daily.json'),ERP_JKY_ORDERS_FILE=str(data/'orders-recent.sqlite3'),
            ERP_JKY_FINANCE_FILE=str(data/'finance-history.json'))
        import server,full_runtime
        server.initialize()
        db=server.connect()
        for name,role in (('adqa','viewer'),('salesqa','sales'),('personqa','sales')):
            server.maintain_user(db,name,pwd,role)
        with db:
            db.execute("insert into staff_module_settings select id,?,1 from erp_users where name='adqa'",('["ads"]',))
            db.execute("insert into staff_order_pool select id from erp_users where name='salesqa'")
        import suite_reports
        prepared=suite_reports.run()
        assert prepared['state']=='ready'
        server.application=full_runtime.install(server.application)
        full_runtime.mirror(data/'stock.json',root/'suite/stock.json')
        clients=[]
        for name in ('adminqa','adqa','salesqa','personqa'):
            t=TestClient()
            t.call('/api/login',dict(username=name,password=pwd))
            s=t.call('/api/session')
            assert s['full_suite'] and not s.get('local_context')
            print(name,s['role'],s['real_agent'],flush=True)
            clients.append(t)
        checks(*clients)
def checks(a,b,c,d):
    for t in (a,b):assert t.call('/api/ui-preview/data/ads')['days']
    for p in ['local-book?book=modules','local-wms','local-match','local-stats?view=cash','local-stats?view=sales','local-operations?feature='+quote('产品管理'),'local-operations?feature='+quote('平台订单'),'local-brand-spend','local-video-material-evidence?day=2026-12-23']:
        url='/api/'+p
        r=a.call(url)
        if p in ('local-match','local-wms'):
            assert r.get('prepared_at')
        print(p,r.get('state'),len(r.get('rows',[])),flush=True)
        for t in (b,c):t.call(url,expected=403)
    receiving='/api/local-match?scope=receiving&limit=10&keyword=&offset=0&status=all'
    assert a.call(receiving).get('prepared_at')
    for t in (b,c,d):
        t.call(receiving,expected=403)
    a.call('/api/local-book',dict(book='modules',rows=[],version=0))
    a.call('/api/local-book',dict(book='modules',rows=[],version=0),409)
    for t in (b,c):t.call('/api/local-book',dict(book='modules',rows=[],version=1),403)
    b.call('/api/sales-desk?view=source',expected=403)
    for t in (c,d):t.call('/api/ui-preview/data/ads',expected=403)
    for v in ('source','my_clients','my_quotes','repurchase','sales_follow','my_products','crosscheck'):
        url='/api/sales-desk?view='+v
        x=c.call(url)
        print(v,len(x.get('rows',x.get('customers',[]))),flush=True)
        assert not any(k in json.dumps(x) for k in ('"supply":','"cost":','"purchase_price":'))
        y=d.call(url)
        assert not y.get('rows') and not y.get('customers')
        b.call(url,expected=403)
    url='/api/agent/chat'
    b.call(url,dict(message='我的订单'),403)
    c.call(url,dict(message='查成本'),403)
    for t in (a,c):
        assert t.call(url,dict(message='我的订单'))['card']['rows']
        t.call(url,dict(batch='brand',brand=''))
    print('PASS')
if __name__=='__main__':main()
