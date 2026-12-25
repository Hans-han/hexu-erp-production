"""Offline order list and finance queue contract."""
import json
import unittest
from urllib.parse import urlencode
import test_sales_finance as fx
from business_desks import SALES


class ListFlow(unittest.TestCase):
    def setUp(self):
        self.f = f = fx.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.ids = [row['line_id'] for row in f.source]

    def read(self, actor=None, ids=None, expected=200):
        q = urlencode(dict(view='invoice_meta', ids=json.dumps(self.ids if ids is None else ids)))
        return (actor or self.f.ops).call(SALES+'?'+q,expected=expected)

    def test_receivable_progress_only_for_finance(self):
        f=self.f
        def cash():
            return self.read(f.fin,self.ids[:1])['items'][0]['payment']
        f.admit(amount=7800)
        self.assertEqual(cash()['balance'],7800)
        f.collect(7800)
        self.assertEqual(cash()['balance'],0)
        self.assertNotIn('payment',self.read()['items'][0])

    def test_projection_and_boundaries(self):
        self.read(self.f.preview,expected=403)
        for ids in [[], self.ids*26, ['invalid']]:
            self.read(ids=ids,expected=400)
        self.f.sale('attribution',owner='张三',spend=0,evidence='分摊原凭据')
        self.f.sale('invoice_kind',kind='专票')
        rows=sorted(self.read()['items'],key=lambda x:x['line_id'])
        self.assertEqual([r['spend'] for r in rows],[0,None])
        self.assertEqual(rows[0]['owner'],'张三')
        self.assertEqual(rows[0]['invoice_kind'],'专票')
        self.assertEqual(rows[0]['titles'],[dict(id=1,title='模拟抬头',has_tax=True)])
        self.assertNotIn('分摊原凭据',str(rows))
        self.assertNotIn('ZZ1234567890',str(rows))

    def test_sales_and_finance_see_consistent_stages(self):
        f=self.f
        def order():
            return self.read(ids=self.ids[:1])['items'][0]
        def stage(expected):
            self.assertEqual(order()['status'],expected)
            pool=f.fin.call(SALES+'?view=invoice_pool&start=2000-01-01&end='+fx.TODAY)
            self.assertEqual(pool['rows'][0]['status'],expected)
        self.assertEqual(order()['status'],'none')
        entry=dict(line_id=self.ids[0],title_id=1,kind='普票',note='开票申请')
        def submit():
            f.ops.call(SALES,dict(action='invoice_request',entries=[entry],version=self.read()['version']))
        submit()
        stage('pending')
        f.refund(300)
        stage('blocked')
        self.assertIn('变化',order()['hold'])
        f.fin.call(SALES,dict(action='invoice_return',version=self.read()['version'],
                             entries=[dict(line_id=self.ids[0],reason='请重新确认金额')]))
        stage('returned')
        self.assertEqual(order()['net'],7500)
        submit()
        f.sale('invoice',title_id=1,kind='普票',incoming='商品1',name='商品1',in_no='IN-ABC',
               in_qty=3,in_amount=4800,amount=7500,out_qty=3)
        stage('ready')
        f.sale('invoice_handoff',reference='HAND-2',confirmed=True,evidence='交接记录')
        stage('handoff')
        f.sale('invoice_issued',title_id=1,kind='普票',name='商品1',amount=7500,out_no='OUT-ABC',qty=3,confirmed=True)
        stage('issued')
        self.assertEqual([step['label'] for step in order()['timeline']],
                         ['销售提交','财务审核','登记交接','实票回录'])
        self.assertNotIn('OUT-ABC',str(order()))
        self.assertNotIn('IN-ABC',str(order()))
