"""Read-only sales workbook, receipt corroboration and whole-order checks."""
from contextlib import closing
import sqlite3
from types import SimpleNamespace
import unittest

import test_pending_receipts as fixtures
import test_local_match as matched
from qa import order_finance_hints as hints, real_finance_evidence as ev, real_finance_check as replay, sendable_review as live


class OrderFinanceHints(unittest.TestCase):
    def setUp(self):
        f=self.f=fixtures.PendingReceipts()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.item[28]='14.50'
        f.build()
        f.publish()
        self.root=f.folder
        self.xlsx=self.root/'read.xlsx'
        self.order=dict(f.row,source_sale_unit_cents=1000)
        self.excel=dict(订单编号=self.order['order_no'],网店订单号=self.order['web_order_no'],
            订单状态='已完成',赠品='否',货品编号='0001',货品名称='洗面奶',规格='120g',
            数量='2',单价='10',金额='20',供应商结算金额='14.5',收款状态='',收款金额='0',
            结算时间='',发票号码='',无关列='秘密地址')
        self.rows={'K':self.order}
        self.groups={self.order['order_no']:['K']}

    def publish(self,*rows):
        fields=list(self.excel)
        self.f.sheet(self.xlsx,fields,[[r[k] for k in fields] for r in rows])
        return hints.publish(self.xlsx,self.root)

    def compare(self):
        return hints.compare(self.root,self.rows,self.groups,set(self.rows))

    def test_export_not_payment_or_invoice_and_no_identity_stored(self):
        self.publish(self.excel)
        data=self.compare()
        self.assertEqual(data['export_state'],'ready')
        self.assertEqual(tuple(data[k] for k in ('export_orders','supplier_hint_orders','corroborated_orders',
                          'payment_hint_orders','invoice_number_orders')),(1,1,1,0,0))
        body=(self.root/hints.FILE).read_text()
        for key in ('洗面奶','秘密地址','14.5','S-001',self.excel['网店订单号']):
            self.assertNotIn(key,body)
        self.assertEqual(hints.compare(self.root,self.rows,self.groups,set())['corroborated_orders'],0)
        self.assertIsNone(hints.compare(self.root,self.rows,self.groups,None)['corroborated_orders'])

    def test_cross_order_different_amount_extra_item_and_quantity_block(self):
        for row in (dict(self.excel,网店订单号='123456789001'),dict(self.excel,规格='120g×2'),dict(self.excel,金额='19')):
            self.publish(row)
            self.assertEqual(self.compare()['export_orders'],0)
        self.publish(self.excel,dict(self.excel,货品编号='other'))
        self.assertEqual(self.compare()['export_orders'],0)
        self.publish(dict(self.excel,供应商结算金额='14.51'))
        self.assertEqual(self.compare()['corroborated_orders'],0)
        self.assertEqual(self.compare()['export_orders'],1)

    def test_header_repetition_gifts_and_damaged_optional_projection(self):
        self.publish(self.excel,dict(self.excel,赠品='是',货品编号='赠品'))
        self.assertEqual(self.compare()['corroborated_orders'],1)
        with self.assertRaises(ValueError):
            self.publish(self.excel,dict(self.excel,赠品='是',供应商结算金额='5'))
        with self.assertRaises(ValueError):
            self.publish(self.excel,self.excel)
        self.assertEqual(self.compare()['corroborated_orders'],1)
        (self.root/hints.FILE).write_text('{}')
        self.assertEqual(self.compare()['export_state'],'invalid')
        self.assertIsNone(self.compare()['export_orders'])

    def test_approved_document_does_not_prove_a_customer_payment(self):
        f=matched.OrderMatchTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.publish()
        with closing(sqlite3.connect(f.path)) as db,db:
            db.execute("UPDATE lines SET web_order_no='001',gift=0,line_id=rowid")
            db.row_factory=sqlite3.Row
            rows={r['line_id']:dict(r) for r in db.execute('SELECT * FROM lines')}
        def totals():
            return ev._delivery(f.path,rows,*ev.local_match._evidence(f.root),SimpleNamespace(refunds=set()),None,{})
        out=totals()
        self.assertEqual((out['eligible_orders'],out['settlement_orders'],out['settled_bill_orders']),(2,1,1))
        self.assertIsNone(out['payment_hint_orders'])
        f.ar[0]['amount_cents']=1001
        f.publish()
        self.assertEqual(totals()['settled_bill_orders'],0)
        f.docs[0]['order_nos']=['JK1','JK2']
        f.publish()
        self.assertEqual(totals()['settlement_orders'],0)

    def test_whole_order_excludes_unfinished_or_split_siblings(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE lines(order_no,gift)')
            db.executemany('INSERT INTO lines VALUES (?,?)',[('O',0),('O',0),('O',1)])
            idx=SimpleNamespace(db=db,columns='*')
            row=dict(order_no='O',gift=0,ordered_at='T',web_order_no='W',source_shop_key='S',source_client='C')
            self.assertFalse(live.whole_groups(idx,{'a':row}))
            self.assertFalse(live.whole_groups(idx,{'a':row,'b':dict(row,web_order_no='W2')}))
            self.assertFalse(live.whole_groups(idx,{'a':row,'b':dict(row,source_client='C2')}))
            self.assertEqual(live.whole_groups(idx,{'a':row,'b':row}),{'O':['a','b']})

    def test_all_lines_same_title_or_explicit_exempt_and_no_partial_cap(self):
        scope={'O':['a','b']}
        self.assertEqual(live._whole_ready(scope,{'a':1},set()),0)
        self.assertEqual(live._whole_ready(scope,{'a':1},{'b'}),1)
        self.assertEqual(live._whole_ready(scope,{'a':1,'b':2},set()),0)
        self.assertEqual(live._whole_ready(scope,{}, {'a','b'}),0)
        entries=[(dict(order_no='O',line_id=k,source_salesperson='owner'),{},dict(title='T',kind='普票',tax=''),{})
                 for k in ('a','b')]
        self.assertEqual(ev._complete_orders(scope,entries[:1]),(0,[]))
        self.assertEqual(ev._complete_orders(scope,entries),(1,entries))
        self.assertEqual(replay._whole_batch(entries,1),[])
        self.assertEqual(replay._whole_batch(entries,2),entries)
        entries[1][2]['title']='T2'
        self.assertEqual(ev._complete_orders(scope,entries),(0,[]))
