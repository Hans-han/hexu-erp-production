"""Run from hexu-erp-acceptance: python3 -B qa/corner_7cd295b/hx-order-cases.py"""
import io
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(Path.cwd()))
from test_trade import DistributionTest
import jobs


def trial(scenario):
    fixture = DistributionTest()
    fixture.setUp()
    try:
        fixture.post('/groups',dict(fixture.group,code="G2",brand="品牌乙",
                     items=[dict(fixture.item,kind="自有",warehouse="自有仓")]))
        fixture.post('/stock',dict(sku='A',warehouse='自有仓',owner='本公司',quantity=10,
                                   ref='ST1',occurred_on='2026-11-27'))
        order = fixture.post('/orders',dict(fixture.order,group_code='G2'))['id']
        return scenario(fixture, order)
    finally:
        fixture.doCleanups()


def attempt(fixture,path,body):
    try:
        return fixture.post(path,body)
    except ValueError as exc:
        return {'rejected':str(exc)}


def payment(f,oid):
    f.post('/payments',dict(ref='A',order_id=oid,paid_on='2026-12-01',side='ar',amount=70000))
    f.post('/refunds',dict(source_id='R',order_id=oid,occurred_on='2026-12-02',qty=2))
    decision=attempt(f,'/payments',dict(ref='B',order_id=oid,paid_on='2026-11-29',side='ar',amount=14000,direction='reverse'))
    raw,_=jobs.party_statement(f.db,'customer','客户甲','2026-11-01','2026-11-30')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        root=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        values=[float(e.text) for e in list(root.find('{*}sheetData'))[-1].iter() if e.tag.endswith('}v')]
    return {'case':'11月退款核销引用12月收款和退货','decision':decision,
            '11月Excel实际[发生,已付,未结]元':values,'expected':[700,0,700],
            'passed':'rejected' in decision and values==[700,0,700]}


def restock(f,oid):
    f.post('/refunds',dict(source_id='R1',order_id=oid,occurred_on='2026-12-02',qty=10))
    decision=attempt(f,'/refunds',dict(source_id='R2',order_id=oid,occurred_on='2026-11-29',qty=0,restock=10))
    stock=next(s for s in f.get('/stock')['rows'] if s['kind']=='自有')
    resale=attempt(f,'/orders',dict(f.order,source_id='ORDER2',order_no='N2',group_code='G2',ordered_on='2026-11-30'))
    return {'case':'11月补入库引用12月退货','decision':decision,'11月可用库存':stock['available'],'expected':0,
            '11月再次出库10件':resale,'passed':'rejected' in decision and stock['available']==0 and 'rejected' in resale}


def shipment(f,oid):
    f.post('/refunds',dict(source_id='R1',order_id=oid,occurred_on='2026-12-02',qty=10,restock=10))
    decision=attempt(f,'/orders',dict(f.order,source_id='ORDER2',order_no='N2',group_code='G2',ordered_on='2026-11-30'))
    balance=f.db.execute("SELECT SUM(delta) FROM tr_stock_moves WHERE occurred_on<='2026-11-30'").fetchone()[0]
    return {'case':'11月补发货引用12月退货入库','decision':decision,'11月底实存':balance,'expected':0,
            'passed':'rejected' in decision and balance==0}


if __name__ == '__main__':
    for case in (payment,restock,shipment):
        print(json.dumps(trial(case), ensure_ascii=False))
