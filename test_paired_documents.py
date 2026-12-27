"""Private, local-only receipt-bound document inspector tests."""
import json
import os
import stat
import unittest
from unittest.mock import patch

import test_receipt_worklist as fixtures
from qa import order_finance_hints as hints, paired_documents as docs


class PairedDocuments(unittest.TestCase):
    def setUp(self):
        fixture=self.fixture=fixtures.ReceiptWorklist()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.path=fixture.path
        self.raw=raw=fixture.f
        self.root=fixture.root
        raw.item[28]='14.50'
        raw.build()
        raw.publish()
        book=self.root/'headers.xlsx'
        raw.sheet(book,hints.FIELDS,[[fixture.product['order_no'],fixture.product['web_order_no'],
             '已完成','否','0001','洗面奶','120g','2','10','20','14.50','','0','','']])
        hints.publish(book,self.root)
        self.rows=docs.ev._order_window(self.path)[4]
        self.key,=self.rows
        self.index=self.root/docs.FILE

    def publish(self):
        return docs.publish(self.path,self.rows,self.raw.header,self.raw.detail)

    def test_pending_is_not_approved(self):
        original=[p.read_bytes() for p in (self.raw.header,self.raw.detail,self.fixture.ledger,self.path)]
        self.assertEqual(self.publish(),1)
        self.assertEqual(stat.S_IMODE(self.index.stat().st_mode),0o600)
        with self.assertRaises(FileExistsError):
            self.publish()
        item=docs.inspect_documents(self.path,self.rows)[self.key]
        self.assertEqual(item['receipt_no'],'IN-001')
        self.assertEqual(item['paired_cents'],1450)
        self.assertIn('结算等待',item['receipt_reason'])
        self.assertIn('未成本核算',item['receipt_reason'])
        self.assertIn('未取得进项票原件',item['invoice_reason'])
        self.assertIn('结算来源缺失',item['settlement_reason'])
        self.assertNotIn('api_checked_at',item)
        self.assertNotIn('party_hash',item)
        self.assertNotIn('supplier_hash',item)
        for secret in ['S-001','00000000123456789001','测试供方','测试公司','测试员工']:
            self.assertNotIn(secret,self.index.read_text())
        self.assertEqual(original,[p.read_bytes() for p in (self.raw.header,self.raw.detail,self.fixture.ledger,self.path)])

    def test_replaced_source_or_not_local(self):
        with patch.dict(os.environ,ERP_FULL_SUITE='1'):
            with self.assertRaises(ValueError):
                self.publish()
        self.raw.head[12]='已核算'
        self.raw.build()
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse(self.index.exists())

    def test_wrong_pair_or_corrupt_index(self):
        self.publish()
        for change in [dict(order_no='S-999'),dict(web_order_no='00000000123456789002'),
                       dict(qty=1),dict(spec='120ml'),dict(source_sale_unit_cents=999)]:
            bad={self.key:dict(self.rows[self.key],**change)}
            with self.assertRaises(ValueError):
                docs.inspect_documents(self.path,bad)
        with self.assertRaises(ValueError):
            docs.inspect_documents(self.path,{'other':self.rows[self.key]})
        doc=json.loads(self.index.read_bytes())
        next(iter(doc['records'].values()))['paired_cents']=1
        self.index.write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            docs.receipt_links(self.path,self.rows)

    def test_no_inference_when_unbound_and_no_partial_order(self):
        out=docs.inspect_documents(self.path,self.rows)
        self.assertNotIn('receipt_no',out[self.key])
        self.assertNotIn('paired_cents',out[self.key])
        self.fixture.publish(self.fixture.product,self.fixture.other)
        with self.assertRaises(ValueError):
            self.publish()

    def test_settlement_never_apportions_a_combined_bill(self):
        source=dict(origin='local',sync_error=None,total=0,end='2020-12-03 11:04:33')
        row=self.rows[self.key]
        self.assertIn('快照为空',docs._settlement(row,source,[],{}))
        record=dict(order_nos=[row['order_no'],'other'],status='已审核',settle_no='S')
        self.assertIn('分摊',docs._settlement(row,source,[record],{}))
        record['order_nos'].pop()
        self.assertIn('待查',docs._settlement(row,source,[record],{}))
        self.assertIn('核销另核',docs._settlement(row,source,[record],{'S':[{}]}))
