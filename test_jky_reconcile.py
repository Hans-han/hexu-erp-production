"""No credentials, network or production data in the collection tests."""
from collections import Counter
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from qa import jky_reconcile as bulk, auto_purchases, auto_dispatch
import test_auto_inbound
from test_jky_order_audit import NO, SAMPLE, WEB, ORDER, ITEM

class Reconcile(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        fixture=test_auto_inbound.Inbound()
        fixture.setUp()
        fixture.orig.update(source_sale_unit_cents=1123)
        self.args=fixture.args
        self.trade=dict(ORDER,customerAccount='store',shopId='123',tradeType=5)
        self.match=dict(channel='123',tid=WEB,code='C123',owner='员工一')

    def test_exact_customer_and_untrusted_hints(self):
        def join(*matches, **changes):
            return bulk._customer(dict(self.trade,**changes),{'store':dict(partial=False,matches=list(matches))})
        self.assertEqual(join(self.match)['code'],'C123')
        self.assertEqual(join(self.match)['hint'],'员工一')
        self.assertEqual(join(self.match)['seller'],'')
        self.assertFalse(join(self.match,shopId='456')['code'])
        self.assertFalse(join(self.match,customerAccount='other')['code'])
        self.assertFalse(join(self.match,onlineTradeNo='001')['code'])
        self.assertTrue(join(self.match,dict(self.match,code='C456'))['conflict'])
        self.assertTrue(join(self.match,customerCode='C456')['conflict'])
        self.assertFalse(join(dict(self.match,code='散客'))['code'])
        self.assertFalse(bulk._customer(self.trade,{'store':dict(partial=True,matches=[self.match])})['code'])

    def test_sales_fetch_exact_and_minimized(self):
        def read(method,payload):
            self.assertEqual(method,bulk.api.SALES)
            return dict(code=200,result=dict(data=dict(trades=[
                dict(self.trade,tradeNo=n,private='omit',goodsDetail=[dict(ITEM,sellPrice='11.23',sellTotal='22.46')])
                for n in payload['tradeNo'].split(',')])))
        nums=[f'N-{i}' for i in range(51)]
        docs=bulk.fetch_sales(dict.fromkeys(nums),read,self.folder)
        self.assertEqual(len(docs),51)
        self.assertNotIn('private',docs[nums[0]])
        self.assertNotIn('receiverPhone',docs[nums[0]]['goodsDetail'][0])
        self.assertEqual(docs,bulk.fetch_sales(dict.fromkeys(nums),bulk.Reader(0),self.folder))
        with self.assertRaises(ValueError):
            bulk.sales_page(lambda m,p:read(m,dict(tradeNo='BAD')),nums[:1])

    def test_resume_offline_keeps_coverage_separate(self):
        pending=Counter()
        read=bulk.Reader(0)
        with patch.object(bulk.catalog,'connect',side_effect=AssertionError):
            self.assertEqual(bulk.fetch_crm({'A':self.trade,'B':self.trade},read,self.folder,pending=pending),{})
            self.assertEqual(bulk.fetch_receipts({'REC1':[]},read,self.folder,pending=pending),[])
            self.assertEqual(dict(pending),dict(crm_pending=1,pending_orders=2,receipt_pending=1))
            self.assertEqual(read.count,0)

    def test_verified_collection_bound_to_snapshot(self):
        groups,trades,refs,inbound,purchases=self.args
        key=bulk.digest([SAMPLE['time'],groups])
        doc=bulk.assemble(groups,SAMPLE['time'],trades,{},refs,{},inbound,purchases,Counter(),SAMPLE['time'])
        self.assertEqual(doc['summary']['verified_supply'],1)
        proof=doc['batches'][0]['rows'][0]['reconcile']['movement']
        self.assertEqual(proof,dict(receipt_no='R01',purchase_no='PUR001',qty=2,unit='套',sku='T1',taxed_cents=510))
        self.assertEqual(doc['batches'][0]['rows'][0]['purchase_link']['order_no'],'PUR001')
        doc['snapshot']=key
        doc['checksum']=bulk.digest(doc)
        bulk.store(self.folder,bulk.FILE,doc)
        with patch.object(auto_purchases.calibration,'ROOT',self.folder),patch.object(bulk,'cohort') as snapshot:
            snapshot.return_value=(groups,SAMPLE['time'],key)
            self.assertEqual(len(auto_purchases.report_rows(self.folder)),1)
            snapshot.return_value=(groups,SAMPLE['time'],'different')
            self.assertFalse(auto_purchases.report_rows(self.folder))
            snapshot.return_value=(groups,SAMPLE['time'],key)
            doc['summary']['checked']=999
            bulk.store(self.folder,bulk.FILE,doc)
            self.assertFalse(auto_purchases.report_rows(self.folder))

    def test_mismatch_blocks_publication_and_dispatch(self):
        groups,trades,refs,inbound,purchases=self.args
        groups[NO][0]['web_order_no']='changed'
        with self.assertRaises(ValueError):
            bulk.assemble(groups,SAMPLE['time'],trades,{},refs,{},inbound,purchases,Counter(),SAMPLE['time'])
        order=dict(lines=groups[NO],web_order_no='changed',seller_changed=True)
        self.assertEqual(auto_dispatch._route(order,{}, {}, {})[0],'stale')

