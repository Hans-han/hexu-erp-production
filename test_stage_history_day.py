"""Closed-day append tests. All inputs and outputs are disposable local fixtures."""
from contextlib import closing
from datetime import date
import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from qa import sales_period,stage_history_day as append
import order_snapshot as snap
from test_local_sales_export import sample


class DayStage(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        block=patch('socket.socket.connect',side_effect=AssertionError('不得联网'))
        block.start()
        self.addCleanup(block.stop)
        self.root=Path(tmp.name)
        self.base=self.root/'original'
        cache=self.base/'sales-history'
        self.base.mkdir(mode=0o700)
        cache.mkdir(mode=0o700)
        first=date(2025,1,30)
        last=date(2025,1,31)
        self.day=date(2025,2,1)
        row=dict(line_id='JKY-'+'a'*64,order_no='original',web_order_no='WEB-1',sku='SKU-1',goods_name='原单商品',
                 ordered_at=str(last)+' 02:00:00',status='9090',qty=1,amount_cents=500,sale_cents=500,
                 allocated_cents=500,gift=0,customer_code='C-1',channel_id='P-1')
        self.cache=cache/(str(last)+'-1.json')
        self.cache.write_text(json.dumps(dict(rows=[row],mode=1,start=str(last)+' 00:00:00',end=str(last)+' 23:59:59')))
        self.cache.chmod(0o600)
        with patch.object(sales_period,'ROOT',self.base),patch.object(sales_period,'CACHE',cache),patch('builtins.print'):
            sales_period.publish(True,(first,last))
        self.file=self.root/'orders.xlsx'
        sample(self.file,{'下单时间':str(self.day)+' 05:00:00','物流状态':'已签收'})
        self.src=self.base/append.NAME
        with closing(sqlite3.connect(self.src)) as db,db:
            db.execute("INSERT INTO offers VALUES ('test-quote')")
            db.execute('UPDATE coverage SET archive=1')
        for document in ('finance-history.json','invoice-web-screen.json'):
            p=self.base/document
            p.write_text('{"old":true}')
            p.chmod(0o600)
        self.out=self.root/'checked'

    def stage(self,n=1):
        return append.stage(self.file,self.day,n,self.out,self.base)

    def test_copies_all_history_and_sidecars_leaves_original_unmodified(self):
        old=self.src.read_bytes()
        result=self.stage()
        self.assertEqual(self.src.read_bytes(),old)
        self.assertFalse((self.cache.parent/'2025-02-01-web.json').exists())
        self.assertTrue(result['staged_only'])
        self.assertTrue(result['web_refund_recheck'])
        self.assertEqual((result['previous_lines'],result['total_lines'],result['total_orders']),(1,2,2))
        self.assertEqual(result['dual_ids'],1)
        self.assertEqual(result['windows']['previous']['known_sales_cents'],500)
        self.assertEqual(result['windows']['added']['known_sales_cents'],1000)
        self.assertEqual(result['windows']['rolling']['known_sales_cents'],1500)
        self.assertEqual(result['windows']['rolling']['missing_due'],1)
        self.assertEqual(result['prior_refund_scope'],'invalid')
        self.assertEqual((self.out/'finance-history.json').read_bytes(),(self.base/'finance-history.json').read_bytes())
        self.assertNotIn('private',(self.out/'sales-history'/'2025-02-01-web.json').read_text())

    def test_only_verified_prior_refund_warnings_can_follow_a_copy(self):
        screen=append.invoice_web_screen
        quote=self.base/'quote-web.json'
        quote.write_text(json.dumps({'orders':[{'订单编号':'original'}]}))
        quote.chmod(0o600)
        source=self.base/screen.FILE
        key='JKY-'+'a'*64
        doc=dict(version=1,bound=screen._bound(self.src),matches=[dict(lines=[key],exact=key,pending=True,
                 state='success',cents=300)],loaded_at='2025-02-01 00:00:00',cases=1,details=1,active=0,
                 pending_quotes=0,active_rows=0)
        source.write_text(json.dumps(doc))
        before=source.read_bytes()
        self.assertEqual(self.stage()['prior_refund_scope'],'previous_only')
        self.assertEqual(source.read_bytes(),before)
        output=self.out/append.NAME
        stamp=append.local_wms._private_file(output.with_name(screen.FILE))
        with closing(sqlite3.connect(output)) as db:
            db.row_factory=sqlite3.Row
            rows=db.execute('SELECT * FROM lines').fetchall()
        report=screen.screen(output,rows,stamp)
        self.assertEqual((report['order_through'],report['success']),('2025-01-31',1))
        self.assertTrue(screen.screen(output,[r for r in rows if r['order_no']=='T001'],stamp)['unavailable'])
        self.out=self.root/'repeat'
        quote.write_text(json.dumps({'orders':[{'订单编号':'T001'}]}))
        doc['bound']=screen._bound(self.src)
        source.write_text(json.dumps(doc))
        self.assertEqual(self.stage()['prior_refund_scope'],'overlap')
        self.assertEqual(self.out.stat().st_mode&0o077,0)
        self.assertEqual((self.out/append.NAME).stat().st_mode&0o077,0)
        with closing(sqlite3.connect(self.out/append.NAME)) as db:
            self.assertEqual(db.execute('SELECT * FROM offers').fetchone()[0],'test-quote')
            self.assertEqual(db.execute("SELECT code,channel FROM crm WHERE code!=''").fetchone(),('C-1','P-1'))
            self.assertEqual(db.execute('SELECT days,expected,since,archive FROM coverage').fetchone(),(2,3,'2025-01-31',0))
            self.assertEqual(db.execute("SELECT web_order_no FROM lines WHERE order_no='T001'").fetchone()[0],'000001')
            self.assertEqual(db.execute('SELECT source_logistics FROM delivery').fetchone()[0],'已签收')
            self.assertEqual(db.execute('SELECT day FROM imported_days').fetchone()[0],'2025-02-01')
            db.row_factory=sqlite3.Row
            self.assertEqual(snap.coverage_info(db,db.execute('SELECT * FROM snapshot').fetchone())['coverage_end'],
                             '2025-02-01 23:59:59')
        with self.assertRaises(ValueError):self.stage()

    def test_rejects_conflicting_order_and_never_leaves_a_partial_directory(self):
        with closing(sqlite3.connect(self.src)) as db,db:
            db.execute("UPDATE lines SET order_no='T001'")
        old=self.src.read_bytes()
        with self.assertRaisesRegex(ValueError,'跨日期重复'):
            self.stage()
        self.assertFalse(self.out.exists())
        self.assertEqual(self.src.read_bytes(),old)

    def test_filters_count_permissions_and_current_day(self):
        with self.assertRaises(ValueError):self.stage(2)
        with self.assertRaises(ValueError):append.stage(self.file,self.day,1,self.base/'bad',self.base)
        with self.assertRaises(ValueError):append.stage(self.file,snap._now().date(),1,self.out,self.base)
        with self.assertRaises(ValueError):append.stage(self.file,date(2025,2,2),1,self.out,self.base)
        (self.base/'finance-history.json').chmod(0o644)
        with self.assertRaises(ValueError):self.stage()
        self.assertFalse(self.out.exists())

    def test_preexisting_day_shard_stops_duplicate_staging(self):
        (self.cache.parent/'2025-02-01-web.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'已有采集分片'):
            self.stage()
        self.assertFalse(self.out.exists())

    def test_optional_product_columns_preserve_identifiers_without_recipient_details(self):
        sample(self.file,{'下单时间':str(self.day)+' 06:00:00','客户编号':'0019','货品条码':'00092',
                          '单位':'瓶','网店子订单号':'0001','品牌':'样品','销售平台':'内贸'})
        result=self.stage()
        self.assertEqual(result['customer_codes'],1)
        with closing(sqlite3.connect(self.out/append.NAME)) as db:
            line=db.execute("SELECT c.code,c.channel,l.barcode,l.unit,l.web_sub_order_no,l.source_brand,l.source_platform "
                            "FROM lines l JOIN crm c USING(line_id) WHERE l.order_no='T001'").fetchone()
            self.assertEqual(line,('0019','','00092','瓶','0001','样品','内贸'))
        self.assertNotIn('private',(self.out/'sales-history'/'2025-02-01-web.json').read_text())
