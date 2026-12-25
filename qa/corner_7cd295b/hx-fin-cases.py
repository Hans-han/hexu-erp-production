"""Run with python3 qa/corner_7cd295b/hx-fin-cases.py [repository root]. Isolated demo WSGI only."""
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode=True
sys.path.insert(0,sys.argv[1] if len(sys.argv)>1 else '.')
import server
from test_server import Browser

def report(**d):
    print(json.dumps(d,ensure_ascii=False))

with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,ERP_DEMO='1',ERP_DB=tmp+'/db'):
    assert server.dbpath().resolve()==Path(tmp,'db').resolve()
    server.initialize()
    a,b=Browser(),Browser()
    def post(path,d,who=a):
        st,obj=who.call('/api/'+path,d)
        assert st==200,(path,st,obj)
        return obj
    assert a.call('/api/login',dict(demo=True),host='localhost')[0]==200
    credentials=dict(username='QA-fin',password='Financial-Testing-2025')
    post('staff/credentials',dict(operation='create',**credentials))
    post('staff',dict(username='QA-fin',role='finance'))
    assert b.call('/api/login',credentials)[0]==200
    item=dict(sku='A',name='茶',warehouse='品牌仓',kind='代发',retail_cents=9900,supply_cents=7000,cost_cents=5000)
    post('trade/groups',dict(code='G1',name='试点团',client='客户甲',brand='品牌甲',starts_on='2025-11-01',ends_on='2025-11-30',mechanism='含税包邮',items=[item]))
    order=dict(source_id='qa1',order_no='00',line_no='1',group_code='G1',sku='A',ordered_on='2025-11-28',qty=10,retail_cents=None)
    line=post('trade/orders',order)['id']
    ref=post('trade/refunds',dict(source_id='RR',order_id=line,occurred_on='2025-12-01',qty=2))['id']
    line2=post('trade/orders',dict(order,source_id='qa2',order_no='000',status='待发货',retail_cents=10000))['id']
    post('finance-control',dict(action='enable',reason='测试'))
    single=b.call('/api/trade/retail-price',dict(order_id=line,retail_cents=10000,refund_amounts={str(ref):19500}))
    csv=b.call('/api/jobs/import',dict(kind='retail',text='order_source_id,retail_total_cents,refund_amounts\nqa1,100000,"{""RR"":19500}"\n'))
    pending=a.call('/api/finance-control')[1]['pending']
    report(case='retail-refund',order_id=line,refund_id=ref,web=single,csv=csv,pending=len(pending))
    for row in pending:
        post('finance-control',dict(action='reject',id=row['id'],reason='复现完成'))
    post('finance-control',dict(action='close',through='2025-11-30',reason='测试'))
    def inspect():
        db=server.connect()
        try:
            return dict(db.execute("SELECT status,net_sales_cents FROM tr_lines WHERE id=?",(line2,)).fetchone())
        finally:
            db.close()
    before=inspect()
    cancel=a.call('/api/trade/status',dict(order_id=line2,status='已取消',occurred_on='2025-11-29'))
    after=inspect()
    report(case='backdated-cancel',order_id=line2,closed_through='2025-11-30',cancel_date='2025-11-29',http=cancel,before=before,after=after)
