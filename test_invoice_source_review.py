"""Synthetic, isolated tests of the read-only invoice preflight."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import order_snapshot as snap
from qa import invoice_source_review as review

DAY = '2026-12-02'


def line(i=1, **kw):
    data = dict(line_id='JKY-'+format(i,'064x'), order_no='S'+str(i), web_order_no='W'+str(i),
                ordered_at=DAY+' 12:15:00', status='9090', qty=2, gift=0, sku='X', goods_name='商品',
                spec='30ml', barcode='001', unit='瓶', source_sale_unit_cents=999, sale_cents=1998,
                amount_cents=9999, allocated_cents=123)
    return {**data, **kw}


def export(i=1, **kw):
    return {'订单编号':'S'+str(i), '网店订单号':'W'+str(i), '货品编号':'X', '规格':'30ml',
            '数量':'2', '单价':'9.99', '客户编号':'C', '销售渠道':'门店', '订单状态':'已完成', '赠品':'否', **kw}


def quote(**kw):
    return {'客户报价单号':'Q', '货品编号':'X', '客户编号':'C', '状态':'已生效', '作废时间':'',
            '有效时间（起）':DAY+' 00:00:00', '有效时间（止）':'', '货品状态':'未修改', '销售渠道':'门店',
            '规格':'30ml', '货品条码':'001', '单位':'瓶', '报价':'9.99', **kw}


class SourceReviewTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)/'orders.sqlite3'
        self.web = self.path.with_name('quote-web.json')
        for cm in (patch.dict(os.environ, ERP_JKY_ORDERS_FILE=str(self.path), ERP_LOCAL_CONTEXT='acceptance'),
                   patch.object(snap,'_now',return_value=datetime(2026,12,3)),
                   patch('socket.socket.connect',side_effect=AssertionError('禁止外联'))):
            cm.start()
            self.addCleanup(cm.stop)

    def publish(self, *rows):
        snap.publish(self.path,dict(start=DAY+' 00:00:00', end=DAY+' 23:59:59',
                                   observed_at=DAY+' 23:59:59', rows=list(rows)))

    def compare(self, rows, quotes=None):
        self.web.write_text(json.dumps(dict(orders=rows, quotes=[quote()] if quotes is None else quotes)))
        self.web.chmod(0o600)
        return self.read()

    def read(self):
        return review.read(self.path, DAY, DAY)

    def test_gifts_cancelled_zero_and_changed_amount(self):
        self.publish(line(), line(2, gift=1), line(3, status='5010'), line(4, sale_cents=0,source_sale_unit_cents=0),
                     line(5,sale_cents=800), line(6,source_sale_unit_cents=None))
        before = self.path.read_bytes()
        r = self.compare([export(), export(4, 单价='0'), export(5), export(6)])
        self.assertEqual((5,5,1,4,2,1,1,1,1),tuple(r[k] for k in
                         'orders lines gifts eligible aligned matched zero conflicts missing'.split()))
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual({'line_id','order_no','goods_name','reason'}, set(r['exceptions'][0]))

    def test_quote_rules_cache_and_price_difference(self):
        self.publish(line())
        r = self.compare([export()])
        self.assertEqual((1,1,1), (r['quotes'],r['quoted'],r['agreed']))
        r['exceptions'].append('tamper')
        self.assertEqual([],self.read()['exceptions'])
        x = self.compare([export()],[quote(报价='9.98')])
        self.assertEqual((1,0,1), (x['matched'],x['agreed'],x['quote_conflicts']))
        for q in [[quote(),quote()], [quote(单位='箱')], [quote(规格='50ml')], [quote(销售渠道='其他')],
                  [quote(客户编号='D')], [quote(**{'有效时间（止）':DAY+' 10:00:00'})]]:
            self.assertEqual(0,self.compare([export()],q)['quoted'])

    def test_ambiguous_and_unrelated_evidence(self):
        self.publish(line())
        self.assertEqual('missing',self.read()['evidence'])
        self.assertEqual(0,self.compare([export(网店订单号='wrong')])['matched'])
        self.assertEqual(0,self.compare([export(单价='1')])['quotes'])
        self.assertEqual(1,self.compare([export(),export()])['conflicts'])
        self.assertEqual(0,self.compare([export(订单状态='发货在途')])['matched'])
        self.publish(line(),line(2,order_no='S1',web_order_no='W1'))
        self.assertEqual(2,self.compare([export()])['conflicts'])

    def test_missing_customer_and_malformed_export(self):
        self.publish(line(),line(2))
        r=self.compare([export(客户编号=''),export(2,客户编号='D')])
        self.assertEqual((1,1),(r['missing_customer'],r['no_customer_quote']))
        self.web.write_text('{')
        self.assertEqual('invalid',self.read()['evidence'])
        self.web.unlink()
        self.web.symlink_to(self.path)
        self.assertEqual('invalid',self.read()['evidence'])

    def test_scope_date_and_bounded_exceptions(self):
        self.publish(*(line(i) for i in range(60)))
        r=self.read()
        self.assertEqual((50,60,0),(len(r['exceptions']),r['missing'],r['matched']))
        with self.assertRaises(ValueError):
            review.read(self.path,'2026-11-01',DAY)
        with self.assertRaises(PermissionError):
            review.read(self.path.with_name('another.sqlite3'),DAY,DAY)

    def test_embedded_customer_and_quote(self):
        self.publish(line())
        offer=dict(mode='按规格报价',customerCode='C',channelId=1,currencyCode='CNY',quotationNo='Q',
                   quotationStatusExplain='已生效',expirydateBegin=DAY+' 00:00:00',
                   items=[dict(goodsNo='X',skuName='30ml',unit='瓶',barcode='001',
                               quotedPrice='9.99',editStatusExplain='未修改')])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE crm(line_id TEXT PRIMARY KEY,code TEXT,channel TEXT)')
            db.execute("INSERT INTO crm SELECT line_id,'C','1' FROM lines")
            db.execute('CREATE TABLE offers(payload TEXT)')
            db.execute('INSERT INTO offers VALUES (?)',(json.dumps([offer]),))
        unlinked=self.read()
        self.assertEqual((0,1,1),(unlinked['matched'],unlinked['quoted'],unlinked['agreed']))
        r=self.compare([export()])
        self.assertEqual(('api',1,1),(r['quote_evidence'],r['quoted'],r['agreed']))
        self.assertEqual(0,self.compare([export(客户编号='D')])['matched'])
