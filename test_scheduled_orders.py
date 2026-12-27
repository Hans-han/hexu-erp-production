"""Local scheduled-order integration; no external services and no real data."""
from contextlib import closing, ExitStack
from datetime import datetime, timezone
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import order_snapshot as snap
import scheduled_orders as program
import sales_desk
import server

DAY = '2026-12-24'
START = '2026-12-24 00:00:00'
END = '2026-12-24 23:59:59'
OBSERVED = '2026-12-25 08:00:00'
DUE = datetime(2026,12,25,8,30,tzinfo=program.BJ)


class ScheduledOrders(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        self.source, self.out = root/'orders.sqlite3', root/'private'
        self.out.mkdir(mode=0o700)
        stack.enter_context(patch.dict(os.environ, dict(ERP_DB=str(root/'ledger.sqlite3'),
            ERP_ADMIN_USER='qaadmin',ERP_ADMIN_PASSWORD='test-only-password',
            ERP_DEMO='0',ERP_COMPACT_ONLY='1',ERP_LOCAL_CONTEXT='acceptance',
            ERP_UNIFIED_ADMIN='0', ERP_JKY_ORDERS_FILE=str(self.source)), clear=True))
        stack.enter_context(patch.object(snap,'_now',return_value=DUE.replace(tzinfo=None)))
        stack.enter_context(patch('socket.socket.connect',side_effect=AssertionError('no network')))
        self.publish()
        server.initialize()
        with closing(server.connect()) as db:
            for name, role in [('qa-sales','sales'),('qa-other','sales'),('qa-finance','finance')]:
                server.maintain_user(db,name,'test-only-password',role)
        self.plan = dict(id='jky-orders',enabled=True,frequency='daily',at='08:30',
                         starts_on='2026-12-25',kind='orders',actor='qa-sales')

    def rows(self):
        for i, (owner, day, amount) in enumerate([
            ('qa-sales',DAY,None),('qa-other',DAY,5500),('qa-sales','2026-12-23',2200),
        ]):
            yield dict(line_id='JKY-'+format(i+1,'064x'),order_no='ORD-'+str(i),
                       web_order_no='SHOP-000'+str(i),ordered_at=day+' 08:00:00',
                       status='9090',qty=1,amount_cents=None,allocated_cents=None,sale_cents=amount,gift=0,goods_name='=中文商品',
                       sku='SKU',source_client='合成客户'+str(i),source_salesperson=owner)

    def publish(self, *, end=END):
        snap.publish(self.source,dict(start=START,end=end,observed_at=OBSERVED,rows=list(self.rows())))

    def tick(self, base=None, when=DUE):
        return program.tick([self.plan if base is None else base],self.out,when)

    def workbook(self):
        return next(self.out.rglob('*.xlsx'))

    def test_period_scope_idempotence_and_missing_amount(self):
        self.assertEqual(self.tick(when=datetime(2026,12,25,0,29,tzinfo=timezone.utc)),[])
        first,=self.tick()
        self.assertEqual((first['state'],first['rows'],first['start']),('generated',1,DAY))
        xlsx=self.workbook()
        self.assertEqual(xlsx.stat().st_mode&0o777,0o600)
        before=xlsx.read_bytes()
        with ZipFile(xlsx) as book:
            xml=book.read('xl/worksheets/sheet1.xml').decode()
        self.assertIn('SHOP-0000',xml)
        self.assertNotIn('SHOP-0001',xml)
        self.assertNotIn('SHOP-0002',xml)
        self.assertNotIn('供货',xml)
        self.assertNotIn('<f>',xml)
        self.assertIn('<c r="J2"/>',xml)
        self.assertEqual(self.tick()[0]['state'],'already_generated')
        self.assertEqual(xlsx.read_bytes(),before)
        self.assertEqual(len(list(self.out.rglob('*.xlsx'))),1)

    def test_uncovered_or_empty_not_issued_as_zero(self):
        self.publish(end='2026-12-24 20:30:00')
        self.assertEqual(self.tick()[0]['state'],'coverage_missing')
        self.assertEqual(len(list(self.out.rglob('*.xlsx'))),0)
        self.publish()
        self.assertEqual(self.tick(dict(self.plan,client='别的客户'))[0]['state'],'no_visible_rows')
        self.assertEqual(len(list(self.out.rglob('*.xlsx'))),0)

    def test_role_checked_even_for_repeated_job_and_finance_export(self):
        self.assertEqual(self.tick()[0]['state'],'generated')
        with closing(server.connect()) as db, db:
            db.execute('INSERT INTO staff_sales_modules(user_id,selection,revision) SELECT id,?,1 FROM erp_users WHERE name=?',
                       ('["sales"]','qa-sales'))
        self.assertEqual(self.tick()[0]['state'],'permission_denied')
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO erp_disabled_users(user_id) SELECT id FROM erp_users WHERE name='qa-sales'")
        self.assertEqual(self.tick()[0]['state'],'permission_denied')
        self.assertEqual(self.tick(dict(self.plan,kind='statement'))[0]['state'],'permission_denied')
        proposed=dict(self.plan,id='finance',actor='qa-finance',kind='statement')
        self.assertEqual(self.tick(proposed)[0]['state'],'no_verified_rows')
        self.assertEqual(len(list(self.out.rglob('*.xlsx'))),1)

    def test_finance_statement_contains_audited_sales_and_leaves_unrecorded_cash_blank(self):
        actor = 'qaadmin'
        identifier = next(self.rows())['line_id']
        with closing(server.connect()) as db, db:
            user = db.execute('SELECT id FROM erp_users WHERE name=?',(actor,)).fetchone()[0]
            who = dict(id=user,name=actor,role='admin',ad_scoped=False)
            live = sales_desk.handle(db,who,'GET',dict(view='line',line_id=identifier))
            sales_desk.handle(db,who,'POST',dict(action='line',version=live['version'],
                line_id=identifier,signature=live['live']['signature'],client='合成客户甲',
                brand='合成品牌',sku='SKU',platform='合成平台',sale=3300,supply=2200,
                freight=0,packing=0,other=0))
        stmt = dict(self.plan,id='finance-only',actor='qa-finance',kind='statement')
        entry,=self.tick(stmt)
        self.assertEqual((entry['state'],entry['rows']),('generated',1))
        from xml.etree import ElementTree as ET
        with ZipFile(self.workbook()) as book:
            xml = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
        ns = {'w':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        sheet = xml.findall('w:sheetData/w:row',ns)
        values = lambda row: [cell.findtext('.//w:t',None,ns) or cell.findtext('w:v',None,ns)
                              for cell in row.findall('w:c',ns)]
        data = dict(zip(values(sheet[0]),values(sheet[1])))
        self.assertIn('22.0', data.values())
        self.assertIn('33.0', data.values())
        self.assertIn('未核定', data.values())
        self.assertEqual(data['应收状态'],'未核定')
        self.assertIsNone(data['未收金额'])

    def test_imported_calendar_hole_blocks_until_archive_is_updated(self):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute('UPDATE snapshot SET start=?',('2026-12-18 00:00:00',))
            db.execute('CREATE TABLE coverage(days,expected,since,missing,archive)')
            db.execute('INSERT INTO coverage VALUES (6,7,?,?,0)',('2026-12-25','["2026-12-24"]'))
        self.assertEqual(self.tick()[0]['state'],'coverage_missing')
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute('UPDATE coverage SET days=7,since=?,missing=?',('2026-12-18','[]'))
        self.assertEqual(self.tick()[0]['state'],'generated')

    def test_explicit_schedule_and_local_only(self):
        self.assertEqual(program.due(dict(self.plan,frequency='weekly'),DUE),('2026-12-14','2026-12-20'))
        self.assertEqual(program.due(dict(self.plan,frequency='monthly'),DUE),('2026-11-01','2026-11-30'))
        self.assertEqual(self.tick(dict(self.plan,enabled=False)),[])
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='production'):
            with self.assertRaises(PermissionError):
                self.tick()
        for move in ({'id':'../escape'}, {'starts_on':'2026-12-31','frequency':'monthly'},
                     {'at':'8:30'}, {'recipient':'outside@example.invalid'}):
            with self.assertRaises(ValueError):
                program.plans([dict(self.plan,**move)])
