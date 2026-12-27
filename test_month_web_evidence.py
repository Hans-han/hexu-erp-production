"""Offline, synthetic, private fixtures only."""
from contextlib import closing
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import jobs
import order_snapshot as snap
from qa import invoice_web_screen as screen, month_web_evidence as monthly
from test_invoice_source_review import DAY, export, line, quote
from test_invoice_web_screen import refund, workbook


class MonthlyEvidence(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.path = root/'orders-partial.sqlite3'
        self.old = root/'previous.sqlite3'
        self.web = root/'quote-web.json'
        self.screen = root/screen.FILE
        self.sale = root/'sales.xlsx'
        self.quotes = root/'quotes.xlsx'
        self.after = root/'refunds.xlsx'
        for cm in (patch.dict(os.environ, ERP_FULL_SUITE='0', ERP_LOCAL_CONTEXT='acceptance',
                              ERP_JKY_ORDERS_FILE=str(self.path)),
                   patch('socket.socket.connect',side_effect=AssertionError('禁止外联'))):
            cm.start()
            self.addCleanup(cm.stop)
        for path in (self.old,self.path):
            snap.publish(path,dict(start=DAY+' 00:00:00', end=DAY+' 23:59:59',
                                   observed_at=DAY+' 23:59:59', rows=[line(trade_sku='001')]))
        self.write_sale()
        self.quotes.write_bytes(workbook([quote(),quote(客户报价单号='PENDING-PRIVATE',状态='待审核')]))
        with ZipFile(self.quotes,'a') as book, ZipFile(BytesIO(jobs.xlsx(['阶梯报价'],[]))) as tier:
            book.writestr('xl/worksheets/sheet2.xml',tier.read('xl/worksheets/sheet1.xml'))
        self.after.write_bytes(workbook([refund(网店订单号='W1',销售渠道='门店',退款金额='19.98',
                                                   退款申请时间=DAY+' 14:00:00',网店规格编码='001',金额='19.98')]))

    def write_sale(self,bind=True,**kwargs):
        self.sale.write_bytes(workbook([export(下单时间=DAY+' 12:15:00',金额='19.98',货品名称='商品',
                                                  手机='PHONE-PRIVATE',**kwargs)]))

        if bind:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS imported_days(day TEXT PRIMARY KEY,digest TEXT)')
                db.execute('INSERT OR REPLACE INTO imported_days VALUES(?,?)',
                           (DAY,hashlib.sha256(self.sale.read_bytes()).hexdigest()))

    def build(self,**overrides):
        args=dict(orders=self.path,baseline=self.old,sales=self.sale,quotes=self.quotes,after=self.after,
                  start=DAY,end=DAY,order_count=1,line_count=1,sheets=2,active=1,active_rows=1,cases=1)
        return monthly.build(**{**args, **overrides})

    def test_private_rollup_without_personal_data_or_overwrite(self):
        originals = [self.path,self.old,self.sale,self.quotes,self.after]
        before = [monthly._stamp(p) for p in originals]
        result = self.build()
        self.assertEqual((0,1,1,1,1998),(result['same_source'],result['preflight']['aligned'],
                         result['preflight']['agreed'],result['web_refunds']['unique_paid'],
                         result['web_refunds']['amount']))
        self.assertEqual(before,[monthly._stamp(p) for p in originals])
        self.assertEqual(json.loads(self.screen.read_text())['bound'],screen._bound(self.path))
        self.assertNotIn('samples',result['web_refunds'])
        self.assertNotIn('exceptions',result['preflight'])
        for file in (self.web,self.screen):
            self.assertEqual(0o600,file.stat().st_mode&0o777)
            self.assertNotIn('PRIVATE',file.read_text())
        with self.assertRaises(ValueError):
            self.build()

    def test_one_export_never_proves_itself_but_refund_risk_still_visible(self):
        result = self.build(baseline=None)
        self.assertEqual((1,0,0,1),(result['same_source'],result['preflight']['aligned'],
                         result['preflight']['agreed'],result['web_refunds']['success']))

    def test_refuses_conflicts_counts_and_symlink(self):
        for key in ('order_count','line_count','sheets','active','active_rows','cases'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.build(**{key:7})
        with self.assertRaises(ValueError):
            self.build(baseline=self.path)
        self.write_sale(bind=False,客户编号='OTHER')
        with self.assertRaisesRegex(ValueError,'导入记录不一致'):
            self.build()
        for field,value in [('单价','9.98'),('订单编号','wrong'),('网店订单号','wrong'),('数量','3'),('订单状态','待审核')]:
            self.write_sale(**{field:value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.build()
        self.assertFalse(self.web.exists() or self.screen.exists())
        self.screen.symlink_to(self.after)
        with self.assertRaises(ValueError):
            self.build()
        self.assertTrue(self.screen.is_symlink())

    def test_no_partial_files_or_production(self):
        with patch.dict(os.environ, ERP_FULL_SUITE='1'), self.assertRaises(ValueError):
            self.build()
        with patch.object(monthly.review,'read',side_effect=ValueError), self.assertRaises(ValueError):
            self.build()
        self.assertFalse(self.web.exists() or self.screen.exists())
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.build()


if __name__=='__main__':
    unittest.main()
