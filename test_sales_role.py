"""Local WSGI tests for the cost-restricted sales job, using a disposable ERP."""
import base64
import datetime as dt
import io
import json
import os
from pathlib import Path
import secrets
import unittest
from urllib.parse import urlencode
from zipfile import ZipFile
from unittest.mock import patch

import business_desks
import desk_approval
import employee_feishu
import order_snapshot
import server
import test_business_desks as desks
import test_order_reader as orders
import test_sales_desk as desk


class SalesRole(unittest.TestCase):
    setUp = desks.Desks.setUp
    login = desks.Desks.login

    def check_session(self, client):
        info = client.call('/api/session')
        self.assertEqual(info['role'], 'sales')
        self.assertEqual(info['modules'], ['sales','collection','performance','after','orders_excel','order_assistant','my_products','crosscheck','materials','sales_follow','my_clients','my_quotes','repurchase'])
        for key in ('desk_access', 'desk_writes'):
            self.assertEqual(info[key], [business_desks.COLLECTION,business_desks.SALES])
        for key in ('unified_admin', 'agent_feed', 'ai_reader', 'can_plan_stock', 'can_edit_groups',
                    'can_refresh_stock', 'can_read_products', 'can_write_products', 'can_manage_contracts'):
            self.assertFalse(info.get(key), key)

    def test_unified_admin_cannot_override_sales(self):
        os.environ['ERP_UNIFIED_ADMIN'] = '1'
        self.client.call('/api/staff/credentials', dict(operation='create', username='seller',
                                                       role='sales', password=self.password))
        sales = self.login('seller')
        self.check_session(sales)
        self.assertEqual(self.login('preview').call('/api/session')['role'], 'admin')
        for path in ('/api/dashboard', '/api/assistant', '/api/products/list', '/api/finance-control',
                     '/api/trade/stock?include_jackyun=1', '/api/trade/settlements', '/api/collection-desk?view=candidates',
                     '/api/jobs/reports/1/download', '/api/staff', '/api/employee/feishu',
                     '/api/ui-preview/data/ads', '/api/integrations', '/api/trade/orders'):
            sales.call(path, expected=403)
        for view in ('history', 'settlement', 'finance', 'evidence'):
            sales.call('/api/trade/orders?source=jackyun&view=' + view, expected=403)
        for path in ('/api/assistant', '/api/employee/feishu/send', '/api/staff', '/api/trade/stock-plan'):
            sales.call(path, {}, expected=403)
        path = business_desks.SALES
        sales.call(path, {}, use_csrf=False, expected=403)
        sales.call(path, {'action':'tax_export'}, expected=403)
        # Secondary handlers must never run first, even if the action matches.
        with patch('sales_desk.handle', side_effect=PermissionError) as handler:
            sales.call(path+'?view=groups', expected=403)
            sales.call(path, {'action':'names_ai'}, expected=403)
            self.assertEqual(handler.call_count, 2)
            self.assertEqual(handler.call_args.args[1]['role'], 'sales')
        with patch.dict(os.environ, ERP_DESK_WRITES='admin'):
            self.assertEqual(sales.call('/api/session')['desk_writes'], [])
            sales.call(path, {}, expected=403)
        sales.call('/api/logout', {})
        self.assertFalse(sales.call('/api/session')['authenticated'])

    def test_switch_revokes_other_sessions_and_internal_apis(self):
        os.environ['ERP_UNIFIED_ADMIN'] = '1'
        previous = self.login('second')
        self.assertTrue(previous.call('/api/session')['unified_admin'])
        changed = self.client.call('/api/staff', dict(username='second', role='sales'))
        record = next(r for r in changed['rows'] if r['name']=='second')
        self.assertEqual(record['role'], 'sales')
        self.assertFalse(record.get('unified_admin'))
        self.assertFalse(previous.call('/api/session')['authenticated'])
        sales = self.login('second')
        self.check_session(sales)
        self.assertIsNone(employee_feishu._employee(self.db, 2))
        self.assertIsNone(desk_approval.employee(self.db, 2))
        self.client.call('/api/staff/modules', dict(username='second', version=record['version'],
                                                     modules=['finance']), expected=403)
        token = secrets.token_hex(24)
        with patch.dict(os.environ, ERP_MCP_USERS=json.dumps({'second':token})):
            sales.call('/mcp', dict(method='tools/list', jsonrpc='2.0', id=1), bearer=token, expected=403)
        self.client.call('/api/staff', dict(username='second', role='operations'))
        self.assertFalse(sales.call('/api/session')['authenticated'])
        self.assertTrue(self.login('second').call('/api/session')['unified_admin'])

    def test_customer_filter_and_existing_reader_projection(self):
        path = Path(os.environ['ERP_DB']).with_name('orders.sqlite')
        os.environ['ERP_JKY_ORDERS_FILE'] = str(path)
        with patch.object(order_snapshot, '_now', return_value=dt.datetime(2026,12,14,16)):
            rows = [orders.sample(i, customerName=c, customerTypeName='企业', seller='second')
                    for i,c in enumerate(('ABC','XYZ'), start=1)]
            order_snapshot.publish(path, order_snapshot.collect(orders.START, orders.END, lambda _: orders.reply(rows)))
        self.client.call('/api/staff', dict(username='second', role='sales'))
        sales = self.login('second')
        lookup = '/api/trade/orders?source=jackyun&q=JK&offset=0&until=2026-12-14'
        selected = sales.call(lookup + '&client=ABC')
        self.assertEqual(selected['clients'], ['ABC','XYZ'])
        self.assertEqual(selected['client'], 'ABC')
        self.assertEqual([r['client'] for r in selected['rows']], ['ABC'])
        self.assertEqual(set(selected['rows'][0]), set(order_snapshot.COLUMNS) | {'client', 'client_source'})
        sales.call(lookup + '&client=', expected=400)
        sales.call(lookup + '&client=ABC&client=XYZ', expected=400)
        os.environ['ERP_AI_READER'] = 'machine'
        with self.db:
            self.db.execute("INSERT INTO erp_users SELECT 4,'machine',password_hash,'viewer' FROM erp_users WHERE id=2")
        machine = self.login('machine')
        machine.call(lookup + '&client=ABC', expected=403)
        result = machine.call(lookup)
        self.assertNotIn('clients', result)
        self.assertNotIn('client', result)
        self.assertEqual(len(result['rows']), 2)
        self.assertEqual(set(result['rows'][0]), set(order_snapshot.BASE_COLUMNS))

    def test_maintenance_needs_finance_job_and_assigned_modules(self):
        path = business_desks.SALES
        with patch('sales_desk.handle', return_value={'ok':True}):
            for role in ('operations','sales','finance'):
                changed = self.client.call('/api/staff', dict(username='second', role=role))
                client = self.login('second')
                expected = 200 if role == 'finance' else 403
                for view in ('performance','orders_excel'):
                    client.call(path+'?view='+view)
                client.call(path+'?view=maintenance', expected=expected)
                for action in ('file_labels','product_label'):
                    client.call(path, {'action':action}, expected=expected)
            record = next(r for r in changed['rows'] if r['name']=='second')
            self.client.call('/api/staff/modules', dict(username='second', version=record['version'],
                                                         modules=['sales']))
            finance = self.login('second')
            finance.call(path+'?view=maintenance', expected=403)
            finance.call(path, {'action':'file_labels'}, expected=403)
            finance.call(path, {'action':'product_label'}, expected=403)
            finance.call(path+'?view=orders_excel')
            finance.call(path+'?view=performance')

    @patch.object(order_snapshot, '_now', return_value=dt.datetime(2026, 11, 8, 10))
    @patch('trade.today', return_value=dt.date(2026, 11, 8))
    def test_sales_can_follow_orders_but_never_retrieve_internal_prices(self, *_):
        self.source = Path(os.environ['ERP_DB']).with_name('orders.sqlite')
        os.environ.update(ERP_JKY_ORDERS_FILE=str(self.source), ERP_UNIFIED_ADMIN='1')
        desk.DeskTests.publish(self)
        self.client.call('/api/staff', dict(username='second', role='sales'))
        sales = self.login('second')
        path = business_desks.SALES
        line = path + '?view=line&line_id=' + desk.LINE
        initial = self.client.call(line)
        price = dict(action='line', version=initial['version'], line_id=desk.LINE,
                     signature=initial['live']['signature'], client='甲公司', brand='品牌', sku='GOOD01',
                     platform='平台', sale=2600, supply=1637, freight=310, packing=50, other=0,
                     note='private-price-note')
        sales.call(path, price, expected=403)
        saved = self.client.call(path, price)
        admin = self.client.call(line)
        self.assertEqual(admin['line']['supply'], 1637)
        # No salesperson was present upstream. Unassigned orders stay private.
        sales.call(line,expected=403)
        saved = self.client.call(path, dict(action='attribution', version=saved['version'], line_id=desk.LINE,
                                            owner='second',spend=None,evidence=''))
        need = sales.call(path, dict(action='invoice_need', version=saved['version'],
                                     line_id=desk.LINE, invoice_need='normal'))
        self.assertEqual(need['invoice_need'], 'normal')
        for view in ('rules','report','period_excel','group','batch','retail','maintenance',
                     'platform_fees','adjustments','invoice_pool','invoice_excel'):
            sales.call(path+'?view='+view, expected=403)
        limited = sales.call(line)
        self.assertEqual(limited['line']['sale'], 2600)
        self.assertEqual(limited['totals']['net'], 7800)
        performance = sales.call(path+'?view=performance')
        self.assertEqual(performance['rows'][0]['net'], 7800)
        meta = sales.call(path+'?'+urlencode(dict(view='invoice_meta', ids=json.dumps([desk.LINE]))))
        self.assertEqual(meta['items'][0]['invoice_need'], 'normal')
        source = sales.call(path+'?view=source&until='+desk.DAY)
        for result in (limited, performance, meta, source):
            text = json.dumps(result)
            self.assertNotIn('private-price-note',text)
            self.assertNotRegex(text, r'"(?:supply|supply_total|margin|freight|packing|fee|bps|spend|incoming_invoice|cost)"')
        snap = source['snapshot']
        file = sales.call(path+'?'+urlencode(dict(view='orders_excel', revision=source['version'],
            observed_at=snap['observed_at'], total=snap['total'], until=desk.DAY)))
        self.assertEqual(file['count'], 1)
        with ZipFile(io.BytesIO(base64.b64decode(file['content']))) as book:
            content = ''.join(book.read(f).decode() for f in book.namelist() if f.endswith('.xml'))
        self.assertIn('GOOD01', content)
        self.assertNotRegex(content, '供货|成本|毛利|private-price-note')

    def test_upgrade_preserves_existing_jobs_and_accepts_sales(self):
        with self.db:
            self.db.execute('DROP TABLE erp_job_roles')
            self.db.execute(server.JOB_SCHEMA.replace(",'sales'", ''))
            self.db.execute("INSERT INTO erp_job_roles VALUES(2,'operations'),(3,'finance')")
        with patch.object(server, 'HASH_ROUNDS', 500):
            server.initialize()
            server.initialize()
            server.maintain_user(self.db, 'seller', self.password, 'sales')
        self.assertEqual([tuple(r) for r in self.db.execute('SELECT * FROM erp_job_roles ORDER BY user_id')],
                         [(2,'operations'), (3,'finance'), (4,'sales')])
        self.assertFalse(self.db.execute('PRAGMA foreign_key_check').fetchall())
        self.check_session(self.login('seller'))
