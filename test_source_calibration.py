import os
import json
import tempfile
from pathlib import Path
import sqlite3
from unittest import TestCase
from unittest.mock import patch

import sales_desk
import source_calibration as sc


class Calibration(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        sales_desk.init(self.db)
        self.row=dict(line_id=('JKY-'+'a'*64),order_no='T-1',sku='SKU-A',barcode='1234',spec='S',
                      warehouse_code='A',unit='件',qty=2,ordered_at='2026-12-20 12:00:00',status='9090')
        self.seen={self.row['line_id']:{**self.row,'qty':'2.00','cost':'12.345','stock_cost':'4.99',
                                      'finance_status':'21','supplier_candidates':['V1'],'supplier_code':''}}
        self.admin={'role':'admin','name':'QA admin'}
        self.cost={'action':'source_cost_override','line_id':self.row['line_id'],'signature':'source-v1',
                   'cost_cents':1000,'reason':'synthetic invoice evidence'}
        self.env=patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.db.close)
        self.src=patch('sales_desk._source',return_value={'row':self.row,'signature':'source-v1'})
        self.src.start()
        self.addCleanup(self.src.stop)

    def test_actual_not_stock_and_preserve_precision(self):
        p=sc.project(self.db,self.row,admin=True,evidence=self.seen)
        self.assertEqual((p['cost_cents'],p['cost_exact'],p['cost_state']), (1235,'12.345','verified'))
        self.assertFalse(p['can_override'])
        self.assertEqual(p['supplier_candidates'],['V1'])
        self.assertEqual(p['supplier_code'],'')

    def test_unsettled_and_moved_warehouse(self):
        self.seen[('JKY-'+'a'*64)].update(cost=None,finance_status='10')
        p=sc.project(self.db,self.row,admin=True,evidence=self.seen)
        self.assertEqual((p['cost_cents'],p['cost_state']), (None,'unsettled'))
        p=sc.project(self.db,{**self.row,'warehouse_code':'B'},admin=True,evidence=self.seen)
        self.assertEqual((p['cost_cents'],p['cost_state']), (None,'conflict'))

    def test_purchase_is_independent_and_requires_structured_same_line_evidence(self):
        proof=dict(order_no='P-1',line_ref='001',supplier_code='V-1',unit_price='7.1234',
                   unit='件',basis='CNY_tax_inclusive',evidence_ref='F-101')
        seen=self.seen[self.row['line_id']]
        seen.update(supply='7.1234',supply_ref='1.11',supplier_code='V-1',purchase_link=proof)
        value=sc.project(self.db,self.row,admin=True,evidence=self.seen)
        self.assertEqual(value['purchase_state'],'verified')
        self.assertEqual(value['purchase']['unit_price'],'7.1234')
        self.assertEqual(value['purchase']['line_ref'],'001')
        self.assertEqual(value['cost_exact'],'12.345')
        self.assertNotIn('purchase',sc.project(self.db,self.row,admin=False,evidence=self.seen))
        for changes in (dict(warehouse_code='B'),dict(barcode='4321'),dict(qty=3),dict(status='5010')):
            next=sc.project(self.db,{**self.row,**changes},admin=True,evidence=self.seen)
            self.assertEqual(next['purchase_state'],'conflict')
            self.assertIsNone(next['purchase'])
        seen.pop('purchase_link')
        next=sc.project(self.db,self.row,admin=True,evidence=self.seen)
        self.assertEqual(next['purchase_state'],'pending')
        self.assertIsNone(next['purchase'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM sd_changes').fetchone()[0],0)

    def test_override_verified_conflict_and_admin_only(self):
        with patch('source_calibration.report_rows',return_value={}):
            with self.assertRaises(PermissionError):
                sales_desk.handle(self.db,{'role':'finance','name':'finance'},'POST',{**self.cost,'version':0})
            self.assertEqual(sc.write(self.db,self.admin,self.cost,0)['version'],1)
        p=sc.project(self.db,self.row,admin=True,evidence={})
        self.assertEqual((p['cost_cents'],p['cost_state']), (1000,'manual'))
        p=sc.project(self.db,self.row,admin=True,evidence=self.seen)
        self.assertEqual((p['cost_cents'],p['cost_state']), (1235,'conflict'))
        self.assertEqual(self.db.execute('select count(*) from sd_changes').fetchone()[0],1)

    def test_mapping_only_same_identity_and_never_overwrites_source_brand(self):
        m={'action':'source_supplier_mapping','line_id':self.row['line_id'],'signature':'source-v1',
           'supplier_code':'V1','brand':'Test Brand','reason':'Verified purchase allocation'}
        with patch('source_calibration.report_rows',return_value={}):
            sc.write(self.db,self.admin,m,0)
        p=sc.project(self.db,{**self.row,'line_id':'next','order_no':'T-2'},evidence={})
        self.assertEqual((p['supplier_code'],p['brand']), ('V1','Test Brand'))
        p=sc.project(self.db,{**self.row,'source_brand':'Source Brand'},evidence={})
        self.assertEqual((p['brand'],p['brand_status']), ('Source Brand','conflict'))
        p=sc.project(self.db,{**self.row,'warehouse_code':'B'},evidence={})
        self.assertEqual((p['supplier_code'],p['brand']), ('',''))
        with patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':''}):
            self.assertIsNone(sc.project(self.db,self.row,admin=True,evidence=self.seen))
            with self.assertRaises(PermissionError):
                sc.write(self.db,self.admin,m,1)

    def test_non_admin_payload_never_includes_actual_cost_or_stock_reference(self):
        evidence={self.row['line_id']:{**self.seen[self.row['line_id']],'stock_cost':'7.00'}}
        projected=sc.project(self.db,self.row,evidence=evidence)
        self.assertFalse(projected['cost_visible'])
        self.assertTrue(all(k not in projected for k in ('cost_cents','cost_exact','cost_state','cost_source','manual','stock_cost_cents')))
        projected=sc.project(self.db,self.row,admin=True,evidence=evidence)
        self.assertEqual((projected['cost_cents'],projected['stock_cost_cents']),(1235,700))
        rows=[dict(self.row)]
        sc.list_costs(self.db,{'role':'sales'},rows)
        sc.list_costs(self.db,{'role':'finance'},rows)
        self.assertNotIn('admin_cost',rows[0])
        with patch('source_calibration.report_rows',return_value=evidence):
            sc.list_costs(self.db,self.admin,rows)
        self.assertEqual(rows[0]['admin_cost']['cost_cents'],1235)


    def test_direct_purchase_requires_current_sales_identity_and_unshared_purchase_line(self):
        link=dict(order_no='PUR-1',line_ref='a001',supplier_code='S1',unit_price='5.01',
                  basis='CNY_tax_inclusive',unit='件',evidence_ref='PUR-REF')
        row=dict(self.row,web_order_no='W01',web_sub_order_no='0007',goods_name='商品甲',
                 source_sale_unit_cents=1000,sale_cents=2000)
        proof=dict(self.seen[row['line_id']],line_key=row['line_id'],supplier_code='S1',supply='5.01',
                   purchase_link=link,web_order_no='W01',sub_no='0007',goods_name='商品甲',
                   sale='10.00',total='20.00',amount_checked=True,status='已完成')
        def inspect(data):
            return sc.project(self.db,row,admin=True,evidence={row['line_id']:data},catalog={})
        self.assertEqual(inspect(proof)['purchase_state'],'verified')
        for changed in [dict(web_order_no='W02'),dict(sub_no='7'),dict(goods_name='商品乙'),
                        dict(line_key='JKY-'+'c'*64),dict(status='已取消'),dict(sale='9.99'),
                        dict(total='19.98'),dict(amount_checked=False)]:
            with self.subTest(changed=changed):
                self.assertEqual(inspect(dict(proof,**changed))['purchase_state'],'conflict')
        self.assertIsNone(inspect(dict(proof,web_order_no='W02'))['cost_cents'])
        with tempfile.TemporaryDirectory() as work, patch.object(sc,'ROOT',Path(work)):
            target=Path(work)/'order_audit.json'
            another='JKY-'+'b'*64
            duplicate=dict(proof,line_key=another,line_id=another,order_no='T-2',supplier_code='S2',
                           purchase_link=dict(link,order_no='pur-1',line_ref='A001',supplier_code='S2'))
            def write(records):
                target.write_text(json.dumps(dict(source='direct',via='local-api',rows=records)))
                target.chmod(0o600)
            write([proof,duplicate])
            facts=sc.project(self.db,row,admin=True,catalog={})
            self.assertEqual(facts['purchase_state'],'conflict')
            self.assertIsNone(facts['purchase'])
            self.assertEqual(facts['cost_state'],'verified')
            duplicate['purchase_link']['line_ref']='A002'
            write([proof,duplicate])
            self.assertEqual(sc.project(self.db,row,admin=True,catalog={})['purchase_state'],'verified')
            write([proof,dict(duplicate,purchase_link=link),duplicate])
            self.assertEqual(sc.project(self.db,row,admin=True,catalog={})['purchase_state'],'conflict')
            write([dict(proof,order_no='S'+str(i),line_key='JKY-'+format(i,'064x')) for i in range(6)])
            self.assertEqual(sc.report_rows(),{})
            write([dict(proof,line_key='JKY-'+format(i,'064x')) for i in range(16)])
            self.assertEqual(sc.report_rows(),{})

    def test_manual_cost_does_not_cross_web_orders_or_hide_unsettled_source(self):
        self.row.update(web_order_no='WEB1',web_sub_order_no='007',goods_name='商品')
        with patch.object(sc,'report_rows',return_value={}):
            sc.write(self.db,self.admin,self.cost,0)
        def value(row):
            return sc.project(self.db,row,admin=True,evidence={},catalog={})
        self.assertEqual(value(self.row)['cost_state'],'manual')
        for change in [dict(web_order_no='WEB2'),dict(web_sub_order_no='7'),dict(goods_name='其他')]:
            stale=value(dict(self.row,**change))
            self.assertEqual((stale['cost_state'],stale['cost_cents']),('conflict',None))
        other=dict(self.row,line_id='JKY-'+'f'*64)
        evidence={other['line_id']:dict(other,cost='10.00',finance_status='10')}
        pending=sc.project(self.db,other,admin=True,evidence=evidence,catalog={})
        self.assertEqual((pending['cost_state'],pending['cost_cents']),('unsettled',None))
