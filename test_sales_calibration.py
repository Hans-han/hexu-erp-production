"""End-to-end checks against disposable catalogs; no external connections."""
import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import Mock
import test_inventory_alignment as pairing
import test_sales_desk as desk
import jky_local_catalog as local


class Queue(unittest.TestCase):
    setUp = pairing.InventoryAlignment.setUp
    page = pairing.InventoryAlignment.page
    import_name = pairing.InventoryAlignment.import_name

    def test_filter_before_paging_and_keep_skipped_out_of_the_queue(self):
        extra=[dict(self.f.source[1],line_id=f'JKY-{i:064x}',order_no=f'NEW-{i:04d}',source_client='待核客户',
                    web_order_no=f'00{i}') for i in range(1000,1360)]
        extra[-1]['barcode']='00000000333'
        extra[-2]['status']='5010'
        self.f.publish([*self.f.source,*extra])
        all_rows = self.page(client='待核客户',name_scope='all')
        self.assertEqual(all_rows['total'],360)
        self.assertEqual(all_rows['name_counts'],dict(all=360,check=1,waiting=358,matched=0,closed=1))
        self.assertEqual(len(all_rows['rows']),50)
        check=self.page(client='待核客户',name_scope='check')
        self.assertEqual(check['total'],1)
        self.assertEqual(check['rows'][0]['order_no'],'NEW-1359')
        self.assertIn('条码',check['rows'][0]['alignment']['label'])
        self.assertEqual(self.page(name_scope='waiting',offset='350',client='待核客户')['next_offset'],None)
        self.page(name_scope='other',expected=400)
        self.page(actor=self.f.ops,name_scope='all',expected=403)

    def test_unapproved_import_visible_without_materializing_a_bill(self):
        self.import_name()
        hit=self.page(q='SIM-1',name_scope='check')
        row,=hit['rows']
        self.assertEqual(row['alignment']['label'],'品名建议待审')
        self.assertFalse(row['alignment']['recorded'] or row['alignment']['mapped'])


class Trace(unittest.TestCase):
    setUp=desk.DeskTests.setUp
    publish=desk.DeskTests.publish
    line=desk.DeskTests.line
    read=desk.DeskTests.read
    write=desk.DeskTests.write

    def test_no_reuse_of_previous_customer_quote_and_no_sales_leak(self):
        self.line(note='旧客户价目')
        with self.assertRaisesRegex(ValueError, '新的核价依据'):
            self.line(client='新客户',note='旧客户价目')
        self.line(client='新客户',sale=2500,supply=1500,note='改按新客户报价')
        history=self.read()['price_history']
        self.assertEqual(len(history),1)
        self.assertEqual((history[0]['before']['supply'],history[0]['after']['supply']),(1600,1500))
        self.assertNotIn('price_history',self.read(who=desk.OPS))
        self.line(client='新客户',sale=2500,supply=1500,note='只改备注')
        self.assertEqual(self.read()['price_history'],history)

    def test_switch_to_matching_rule_gets_new_source(self):
        self.line()
        self.write('rule', client='另一个客户',sku='GOOD01',sale=2600,supply=1300)
        self.line(client='另一个客户',supply=1300)
        self.assertEqual(self.read()['price_history'][0]['after']['price_source'],'基础价')


class PrivateReader(unittest.TestCase):
    def test_guard_for_snapshot_rotation(self):
        c=Mock()
        def read(path,query):
            i=query['offset']
            return dict(end='x',observed_at=str(i),start='start',offset=i,limit=1,state='ready',total=2,
                        rows=[dict(sku='GOOD01',ordered_at='2026-12-24',line_id=str(i))])
        c.request.side_effect=read
        with self.assertRaises(local.SnapshotChanged):
            local.get_pages(c)

    def test_intentional_whitelist_and_private_output(self):
        c=Mock()
        c.request.return_value=dict(end='x',observed_at='now',start='start',offset=0,limit=1,state='ready',total=1,
                     rows=[dict(sku='00001',ordered_at='2026-12-24',line_id='x',sale_cents=200,
                                source_client='private',order_no='private',note='private')])
        data=local.get_pages(c)
        self.assertEqual(data['rows'],[dict(sku='00001',day='2026-12-24',sale_cents=200)])
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/'private'
            local.store(f,'sales.json',data)
            self.assertNotIn('private',(f/'sales.json').read_text())
            self.assertFalse((f/'sales.json').stat().st_mode & 0o077)
