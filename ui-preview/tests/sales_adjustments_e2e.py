"""Loopback-only cross-period sales acceptance against an isolated temporary ERP database."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from unittest.mock import patch
from wsgiref.simple_server import make_server

from invoice_e2e import HERE, Quiet, Desks, local_app, seed, server, order_snapshot, SALES
import trade


def exercise():
    env = {k: os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG','TERM','LC_ALL','TZ','CI',
                'PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH') if k in os.environ}
    f = Desks()
    f.setUp()
    try:
        rows = seed(f)
        now = order_snapshot._now()
        closed = (now.date().replace(day=1)-dt.timedelta(days=1)).isoformat()
        source = dict(rows[0],line_id='JKY-'+'a'*64,order_no='CLOSED-01',ordered_at=closed+' 10:00:00')
        unpriced=dict(rows[0],line_id='JKY-'+'b'*64,order_no='SIM-MAP-01',sku='NEW-01',goods_name='待核对商品')
        stamp = now.strftime('%Y-%m-%d %H:%M:%S')
        order_snapshot.publish(Path(os.environ['ERP_JKY_ORDERS_FILE']),dict(start=stamp,end=stamp,observed_at=stamp,
                                                                              rows=rows+[source,unpriced]))
        get = lambda: f.client.call(SALES+'?view=line&line_id='+source['line_id'])
        def write(action,**fields):
            f.client.call(SALES,dict(action=action,line_id=source['line_id'],version=get()['version'],**fields))
        write('line',signature=get()['live']['signature'],client='下游客户（模拟）',brand='测试品牌',platform='测试平台',
              sale=2600,supply=1600,freight=0,packing=0,other=0,sku=source['sku'])
        info = dict(title_id=1,kind='专票',name=source['goods_name'],amount=7800)
        write('invoice',incoming=source['goods_name'],in_qty=3,in_amount=4800,out_qty=3,in_no='IN-100',**info)
        write('invoice_handoff',reference='TEST-H-X',confirmed=True,evidence='交接凭据')
        write('invoice_issued',out_no='OUT-100',qty=3,confirmed=True,**info)
        write('receivable',bill='AR-100',company='公司',issued=closed,days=30,confirmed=True,evidence='影印件',
              amount=5200,received=0)
        raw = lambda: f.db.execute('SELECT payload FROM sd_lines WHERE day=?',(closed,)).fetchone()[0]
        original = raw()
        with f.db:
            f.db.execute('UPDATE fin_control SET closed_through=?',(closed,))
            for code in ('CON1','CON2'):
                trade.create_group(f.db,dict(code=code,name='冲突排期'+code,client='下游客户（模拟）',brand='测试品牌',
                   starts_at=stamp[:10]+'T00:00:00',ends_at=stamp[:10]+'T23:59:59',mechanism='含税',
                   items=[dict(sku=rows[0]['sku'],name=rows[0]['goods_name'],warehouse='仓'+code,
                   supply_cents=2600,cost_cents=1600)]))
        f.client.call(SALES,dict(action='after',line_id=rows[0]['line_id'],version=get()['version'],
                     kind='退货退款',ticket=0,state='已确认',day=stamp[:10],qty=1,refund=2600,carrier='快递',
                     tracking='TRACK-100',note='仓库退回'))
        stock=lambda: [tuple(r) for r in f.db.execute('SELECT * FROM tr_stock')]
        before=stock()
        with make_server('127.0.0.1',0,local_app,handler_class=Quiet) as srv:
            os.environ['ERP_EMPLOYEE_FEISHU_ORIGIN']='https://127.0.0.1:'+str(srv.server_port)
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            payload=dict(url='http://127.0.0.1:'+str(srv.server_port),pwd=f.password,closed=closed)
            try:
                subprocess.run(['node',str(HERE/'salesAdjustments.mjs')],input=json.dumps(payload),
                               env=env,text=True,check=True,timeout=65)
            finally:
                srv.shutdown()
        assert raw()==original
        assert get()['line']['receivable']['principal']==3700
        assert get()['line']['invoice']['effective']==dict(amount=6300,qty=3)
        assert not get()['follow_up']
        assert stock()==before
        assert f.client.call(SALES+'?view=group&group=CON1')['orders']==0
        group=f.client.call(SALES+'?view=group&group=CON2')
        assert group['orders']==1 and group['verified_return']==1 and group['net']==5200
        mapped = f.client.call(SALES+'?view=line&line_id='+unpriced['line_id'])['line']
        assert (mapped['client'],mapped['platform'],mapped['brand'])==('映射客户','映射平台','映射品牌')
        assert mapped['sale']==1500 and mapped['source']['sale_cents']==8000 and not mapped.get('receivable')
        f.cli.assert_not_called()
        f.rpc.assert_not_called()
        print('PASS 原月订单逐字未改，调整后发票净额 63 元，应收 37 元，未调用外部服务')
    finally:
        f.doCleanups()


if __name__=='__main__':
    with patch.object(server,'BASE',Path(sys.argv[1]).resolve() if len(sys.argv)>1 else server.BASE):
        exercise()
