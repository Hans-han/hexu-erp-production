"""Synthetic original-document links only; no read/write to the real ledger."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import purchase_flow_evidence as flow


def fixtures():
    item=dict(sku='SKU1',barcode='001',spec='S',warehouse_code='A',unit='件')
    row=dict(item,line_id='JKY-'+'a'*64,ordered_at='2026-12-20 12:00:00',qty=2)
    purchase=dict(order_no='P-1',line_ref='001',supplier_code='SUP',unit_price='7.1234')
    rec=dict(number='R-1',line_ref='001',qty=2,day='2026-12-21',item=item,evidence_ref='收货凭据')
    inv=dict(number='I-1',line_ref='001',supplier_name='合成供方',evidence_ref='进项关联凭据')
    entry=dict(line_id=row['line_id'],ordered_at=row['ordered_at'],qty=2,
               purchase={k:purchase[k] for k in flow.PURCHASE},item=item,receipts=[rec],invoice=inv)
    formal=dict(in_no='I-1',supplier='合成供方',in_qty=2,in_amount=1425,confirmed=True)
    return row,purchase,entry,formal


class PurchaseFlowTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.file=self.root/flow.NAME
        self.row,self.purchase,self.entry,self.formal=fixtures()

    def write(self,*records):
        self.file.write_text(json.dumps(dict(format='erp.purchase-flow.v1',source='local-audited-originals',
                                            rows=records)))
        self.file.chmod(0o600)

    def report(self,formal=None):
        return flow.project(self.root,self.row,self.purchase,formal)

    def test_missing_and_partial_never_identify_a_formal_invoice(self):
        self.assertEqual(self.report()['receipt']['state'],'unlinked')
        self.assertEqual(self.report()['invoice']['state'],'unlinked')
        self.entry['receipts'][0]['qty']=1
        self.write(self.entry)
        data=self.report(self.formal)
        self.assertEqual((data['receipt']['state'],data['receipt']['qty'],data['receipt']['expected']),('partial',1,2))
        self.assertEqual(data['invoice']['state'],'pending_receipt')
        self.assertNotIn('number',data['invoice'])

    def test_full_receipt_requires_confirmed_exact_formal_invoice(self):
        self.write(self.entry)
        self.assertEqual(self.report()['receipt']['state'],'received')
        self.assertEqual(self.report()['invoice']['state'],'pending_confirmation')
        self.assertEqual(self.report(self.formal)['invoice']['state'],'linked')
        for patch in (dict(in_no='I-2'),dict(supplier='另一供方'),dict(in_amount=1424),
                      dict(in_qty=1),dict(confirmed=False),dict(in_diff_confirmed=True)):
            self.assertEqual(self.report(dict(self.formal,**patch))['invoice']['state'],'conflict')

    def test_an_invoice_covering_multiple_rows_must_not_reuse_the_same_detail(self):
        other=deepcopy(self.entry)
        other['line_id']='JKY-'+'b'*64
        other['receipts'][0].update(number='R-2')
        self.write(self.entry,other)
        self.assertEqual(self.report(self.formal)['invoice']['state'],'conflict')
        other['invoice'].update(line_ref='002')
        self.write(self.entry,other)
        self.assertEqual(self.report(self.formal)['invoice']['state'],'linked')
        other['receipts'][0].update(number='R-1')
        self.write(self.entry,other)
        self.assertEqual(self.report(self.formal)['receipt']['state'],'conflict')

    def test_rejects_future_receipt_and_bad_second_without_forbidding_pre_sale_receipt(self):
        self.entry['receipts'][0]['day']='2026-12-19'
        with patch.object(flow,'_today',return_value='2026-12-20'):
            self.write(self.entry)
            self.assertEqual(self.report()['receipt']['state'],'received')
            self.entry['receipts'][0]['day']='2026-12-21'
            self.write(self.entry)
            self.assertEqual(self.report()['receipt']['state'],'invalid_source')
        self.entry['receipts'][0]['day']='2026-12-19'
        self.entry['ordered_at']='2026-12-20 12:00:99'
        self.write(self.entry)
        self.assertEqual(self.report()['receipt']['state'],'invalid_source')

    def test_rejects_file_changed_during_read(self):
        self.write(self.entry)
        meta=self.file.stat()
        changed=SimpleNamespace(**{k:getattr(meta,k) for k in ('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns')})
        changed.st_mtime_ns+=1
        with patch('purchase_flow_evidence.os.fstat',side_effect=[meta,changed]):
            self.assertEqual(self.report()['receipt']['state'],'invalid_source')

    def test_refuses_old_order_and_mismatched_receipt_identity(self):
        self.write(self.entry)
        for k in ('sku','barcode','spec','warehouse_code','unit','ordered_at'):
            self.assertEqual(flow.project(self.root,dict(self.row,**{k:'changed'}),self.purchase,
                                          self.formal)['receipt']['state'],'conflict')
        self.entry['receipts'][0]['item']=dict(self.entry['item'],warehouse_code='A2')
        self.write(self.entry)
        self.assertEqual(self.report(self.formal)['receipt']['state'],'conflict')
        self.file.chmod(0o644)
        self.assertEqual(self.report()['receipt']['state'],'invalid_source')

    def test_contradictory_suppliers_or_item_for_one_purchase_detail(self):
        other=deepcopy(self.entry)
        other['line_id']='JKY-'+'b'*64
        other['receipts'][0].update(number='R-2')
        other['invoice'].update(number='I-2')
        other['purchase'].update(order_no='p-1',supplier_code='OTHER')
        self.write(self.entry,other)
        self.assertEqual(self.report(self.formal)['receipt']['state'],'conflict')
        other['purchase']['supplier_code']='SUP'
        other['item']=dict(other['item'],sku='B')
        self.write(self.entry,other)
        self.assertEqual(self.report(self.formal)['receipt']['state'],'conflict')
        other['purchase']['line_ref']='002'
        other['invoice'].update(number='i-1',line_ref='002',supplier_name='其他供方')
        self.write(self.entry,other)
        self.assertEqual(self.report(self.formal)['invoice']['state'],'conflict')

    def test_index_deduplicates_across_full_batch_and_is_invalidated_after_replace(self):
        def make(i):
            copy=deepcopy(self.entry)
            copy['line_id']='JKY-'+format(i,'064x')
            for obj in [copy['receipts'][0],copy['invoice'],copy['purchase']]:
                obj['line_ref']='L'+str(i)
            return copy
        records=[self.entry]+[make(n) for n in range(499)]
        self.write(*records)
        with patch.object(flow,'_document',wraps=flow._document) as read:
            for _ in range(3):
                self.assertEqual(self.report(self.formal)['invoice']['state'],'linked')
            self.assertEqual(read.call_count,1)
            records[-1]['invoice'].update(number='i-1',line_ref='001')
            self.write(*records)
            self.assertEqual(self.report(self.formal)['invoice']['state'],'conflict')
            self.assertEqual(read.call_count,2)
        self.write(*records,make(499))
        self.assertEqual(self.report(self.formal)['receipt']['state'],'invalid_source')
