"""Local-only browser acceptance. Run from the source repository with python3 -B."""
import os,sys,json
from pathlib import Path
import datetime as dt,subprocess,threading
from wsgiref.simple_server import make_server, WSGIRequestHandler
from zoneinfo import ZoneInfo

HERE=Path(__file__).parent.absolute()
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
import server, ad_monitor, order_snapshot
from test_business_desks import Desks
from test_ad_monitor import entry
from business_desks import SALES

class Quiet(WSGIRequestHandler):
    def log_message(self,*args): pass

def local_app(e,start):
    e["wsgi.url_scheme"]="https"
    return server.application(e,start)

def seed(f):
    d=Path(os.environ['ERP_DB']).parent
    now=dt.datetime.now(ZoneInfo('Asia/Shanghai'))
    ad_monitor._now.return_value=now
    days={(now.date()-dt.timedelta(days=i)).isoformat():[entry()] for i in range(1,47)}
    Path(os.environ['ERP_AGENT_FILE']).write_text(json.dumps(dict(version=1,agent_id=90,days=days)))
    with f.db:
        for uid,role in enumerate(('finance','operations','editor'),start=4):
            f.db.execute("INSERT INTO erp_users SELECT ?,?,password_hash,'editor' FROM erp_users WHERE id=2",(uid,'employee'+str(uid)))
            if role!='editor': f.db.execute('INSERT INTO erp_job_roles VALUES(?,?)',(uid,role))
    path=d/'sale.sqlite'
    os.environ['ERP_JKY_ORDERS_FILE']=str(path)
    snap=order_snapshot._now()
    t=lambda secs: (snap-dt.timedelta(seconds=secs)).strftime('%Y-%m-%d %H:%M:%S')
    rows=[dict(line_id='JKY-'+str(i)*64,order_no='SIM-000'+str(i),sku='TEST0'+str(i),goods_name=name,gift=0,
              ordered_at=t(0),status='9090',qty=3,sale_cents=8000,amount_cents=0,allocated_cents=7400)
          for i,name in enumerate(('修护精华 30ml','保湿面霜 50g','洁面乳 100ml'),start=1)]
    order_snapshot.publish(path,dict(start=t(3600),end=t(0),observed_at=t(0),rows=rows))
    client=f.client
    client.call(SALES,dict(action='rate',version=client.call(SALES)['version'],platform='测试平台',bps=100))
    for row in rows:
        real=client.call(SALES+'?view=line&line_id='+row['line_id'])
        client.call(SALES,dict(action='line',version=real['version'],line_id=row['line_id'],client='下游客户（模拟）',
          brand='测试品牌',sku=row['sku'],platform='测试平台',sale=2600,supply=1600,freight=310,packing=50,other=0,
          signature=real['live']['signature']))
    for title,tax in [('模拟客户甲有限公司','TEST1234567890'),('模拟客户乙','')]:
        client.call(SALES, dict(action='title',version=client.call(SALES)['version'],line_id=rows[0]['line_id'],title=title,tax=tax))
    return rows

def check(f,rows):
    def get(row,http=None): return (http or f.client).call(SALES+'?view=line&line_id='+row['line_id'])
    first,second,other=(get(row)['line'] for row in rows)
    assert first['invoice_status']=='三方一致' and first['invoice_kind']=='专票', first
    assert first['invoice']['issued']['out_no']=='OUT-001' and first['invoice']['in_no']=='IN-001'
    assert first['invoice']['in_amount']==4800 and first['invoice']['issued']['amount']==7800
    assert first['invoice']['handoff']['reference']=='HAND-01'
    assert second['invoice_kind']=='普票' and second['invoice_status']=='已核红字差额',second
    assert second['invoice']['issued']['amount']==7800 and second['invoice']['effective']['amount']==6300
    assert second['receivable']['principal']==3700 and second['receivable']['net']==6300
    pool=f.client.call('/api/collection-desk?origin=%E9%94%80%E5%94%AE%E5%AF%B9%E8%B4%A6')
    assert pool['total']==2
    bills={r['bill']: r for r in pool['rows']}
    assert bills['SIM-AR-2']['balance']==3700
    returned=bills['SIM-AR-3']
    assert returned['received']==4800 and returned['balance']==0 and returned['returned']==400
    assert returned['returns'][0]['original']=='SIM-PAY-3' and returned['returns'][0]['ref']=='SIM-RETURN-3'
    assert get(rows[2])['received']==4800
    assert second['invoice']['in_diff_confirmed'] and second['invoice']['in_qty']==2
    assert not other['invoice_kind'] and other['invoice'] is None
    for who in ('employee5','employee6','preview'):
        user=f.login(who)
        seen=get(rows[0],user)
        assert not seen['rights']['finance']
        assert not (seen.get('line') or {}).get('invoice')
        assert all(t not in json.dumps(seen,ensure_ascii=False) for t in ('IN-001','OUT-001','TEST1234567890','invoice_kind'))
        for action in ('invoice_kind','invoice','invoice_issued'):
            data=dict(action=action,version=seen['version'],line_id=rows[0]['line_id'])
            if action=='invoice_kind': data['kind']='普票'
            user.call(SALES,data,expected=403)
    print('PASS 逐行回读，财务登记核实。运营、编辑、preview 的 9 次写入均被拒绝，票号税号不可见。')

def run():
    env={k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG','TERM','LC_ALL','TZ','CI','PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH') if k in os.environ}
    f=Desks()
    f.setUp()
    try:
        rows=seed(f)
        with make_server('127.0.0.1',0,local_app,handler_class=Quiet) as srv:
            os.environ['ERP_EMPLOYEE_FEISHU_ORIGIN']='https://127.0.0.1:'+str(srv.server_port)
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            data=dict(url='http://127.0.0.1:'+str(srv.server_port),pwd=f.password,rows=rows)
            try:
                subprocess.run(['node',str(HERE/'invoice.mjs')],input=json.dumps(data),env=env,text=True,check=True,timeout=125)
            finally:
                srv.shutdown()
        check(f,rows)
        f.cli.assert_not_called()
        f.rpc.assert_not_called()
        print('PASS 隔离 WSGI 与本机浏览器，无外发或生产写入。')
    finally:
        f.doCleanups()

if __name__=='__main__':
    run()
