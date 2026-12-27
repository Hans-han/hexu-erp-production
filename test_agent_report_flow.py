"""Offline WSGI tests for report navigation, exact batches and current-view XLSX."""
import base64
from contextlib import closing
import io
import json
import os
import secrets
import shutil
import sqlite3
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
import zipfile

import server
import test_local_stats as fixtures
from qa import assistant_history, local_jky_erp as local
from qa.p0_wsgi import TestClient as Client


CHAT = '/api/agent/chat'


def request(report, action, **kw):
    payload = dict(ref=report['ref'], proof=report['card']['proof'])
    if action == 'batch':
        payload.update(batch='report')
    elif action == 'excel':
        payload.update(brief='excel', view=dict(rows=[0], columns=[0]))
    else:
        payload.update(brief='drill', index=0)
    return dict(payload, **kw)


def sheet(result):
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(result['content']))) as book:
        root = ElementTree.fromstring(book.read('xl/worksheets/sheet1.xml'))
    return [[''.join(cell.itertext()) for cell in row] for row in root.findall('.//{*}sheetData/{*}row')]


class ReportFlow(unittest.TestCase):
    def setUp(self):
        self.site = fixtures.LocalStats()
        self.addCleanup(self.site.doCleanups)
        self.site.setUp()
        self.addCleanup(self.site.tearDown)
        enter = self.site.stack.enter_context
        enter(patch.dict(os.environ, ERP_LOCAL_RULES='1', ERP_LOCAL_DEEPSEEK='0'))
        with closing(server.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO erp_settings(key,value) VALUES('local_jky_ledger','acceptance-v1')")
            assistant_history.initialize(db)
        enter(patch.object(server, 'application', local.local_app(10180, full=True)))
        self.admin = Client()
        self.admin.call('/api/login', dict(username=local.FULL_USER, password=self.site.password))

    def seller(self):
        creds = dict(username='qa-sales', password=secrets.token_urlsafe(18))
        self.admin.call('/api/staff/credentials', dict(operation='create', role='sales', **creds))
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO staff_order_pool SELECT id FROM erp_users WHERE name='qa-sales'")
            db.execute("INSERT INTO staff_sales_modules SELECT id,?,1 FROM erp_users WHERE name='qa-sales'",
                       (json.dumps(['sales', 'order_assistant', 'orders_excel']),))
        sales = Client()
        sales.call('/api/login', creds)
        return sales

    def reports(self, user):
        grouped = user.call(CHAT, dict(brief='ask', message='订单按状态汇总'))
        self.assertEqual(grouped['card']['dim'], '状态')
        detail = user.call(CHAT, request(grouped, 'drill'))
        self.assertNotEqual(detail['ref'], grouped['ref'])
        label = grouped['card']['rows'][0][0]
        self.assertEqual(detail['card']['cuts'], {'状态': label})
        self.assertNotIn('全部状态', detail['card']['source'])
        self.assertIn('状态 '+label, detail['card']['source'])
        self.assertEqual(detail['card']['dim'], '明细')
        self.assertEqual({row[6] for row in detail['card']['rows']}, {label})
        self.assertEqual(len({row[0] for row in detail['card']['rows']}), grouped['card']['rows'][0][1])
        return grouped, detail

    def test_drill_again_keeps_both_filters_and_batch_is_exact(self):
        group, detail = self.reports(self.admin)
        by_item = self.admin.call(CHAT, dict(brief='ask', ref=detail['ref'], message='继续按商品汇总'))
        self.assertEqual(by_item['card']['dim'], '商品')
        selected = self.admin.call(CHAT, request(by_item, 'drill', index=1))
        self.assertEqual(selected['card']['cuts'], dict(detail['card']['cuts'], 商品=by_item['card']['rows'][1][0]))
        restored = self.admin.call(CHAT, dict(brief='restore', ref=selected['ref']))
        self.assertEqual(restored['card'], selected['card'])
        self.assertEqual(len(selected['card']['rows']), 1)
        batch = self.admin.call(CHAT, request(selected, 'batch'))
        self.assertEqual(batch['brand'], '@report')
        self.assertEqual([r['source']['line_id'] for r in batch['lines']], selected['pricing_lines'])
        self.assertEqual(batch['lines'][0]['source']['sku'], selected['card']['rows'][0][4])
        self.assertIn(selected['card']['rows'][0], detail['card']['rows'])

    def test_excel_uses_only_selected_cells_in_requested_order(self):
        _, detail = self.reports(self.admin)
        view = dict(rows=[1, 0], columns=[4, 0])
        rows = sheet(self.admin.call(CHAT, request(detail, 'excel', view=view)))
        self.assertEqual(rows[0], ['SKU', '吉客云单号'])
        self.assertEqual(rows[1:3], [[detail['card']['rows'][i][j] for j in view['columns']] for i in view['rows']])
        self.assertFalse(any('WEB-' in str(row) for row in rows))
        self.assertIn('当前视图 2 行', str(rows[3:]))

    def test_undated_group_retains_only_undated_orders_and_new_query_resets_scope(self):
        days = self.admin.call(CHAT, dict(brief='ask', message='订单按日期汇总'))
        index = next(i for i, row in enumerate(days['card']['rows']) if row[0] == '日期待核')
        undated = self.admin.call(CHAT, request(days, 'drill', index=index))
        self.assertEqual(undated['card']['cuts'], {'日期': '日期待核'})
        records = self.admin.call(CHAT, request(undated, 'batch'))['lines']
        self.assertEqual({line['source']['order_no'] for line in records}, {'C', 'F'})
        self.assertFalse(any(line['source']['ordered_at'] for line in records))
        reset = self.admin.call(CHAT, dict(brief='ask', ref=undated['ref'], message='全部订单明细'))
        self.assertEqual(reset['card']['cuts'], {})
        self.assertEqual(reset['card']['total'], len(self.site.rows))

    def test_invoice_and_empty_reports_cannot_be_used_for_batch(self):
        invoices = self.admin.call(CHAT, dict(brief='ask', message='订单开票资料'))
        self.assertTrue(invoices['card']['invoice'])
        self.admin.call(CHAT, request(invoices, 'batch'), 400)
        self.admin.call(CHAT, request(invoices, 'drill'), 400)
        none = self.admin.call(CHAT, dict(brief='ask', message='商品「不存在的商品」订单明细'))
        self.assertEqual(none['card']['rows'], [])
        self.admin.call(CHAT, request(none, 'batch'), 400)

    def test_reject_invalid_indexes_injected_selection_and_stale_views(self):
        group, detail = self.reports(self.admin)
        for report, action in ((group, 'drill'), (detail, 'batch'), (detail, 'excel')):
            self.admin.call(CHAT, request(report, action, proof='stale'), 409)
        for index in (False, -1, '1', len(group['card']['rows'])):
            self.admin.call(CHAT, request(group, 'drill', index=index), 400)
        self.admin.call(CHAT, request(detail, 'drill'), 400)
        self.admin.call(CHAT, request(group, 'batch'), 400)
        self.admin.call(CHAT, request(detail, 'batch', ids=['malformed']), 400)
        self.admin.call(CHAT, request(detail, 'batch', brand='@quotes'), 400)
        for view in ({}, None, dict(rows=[], columns=[0]), dict(rows=[0], columns=[1, 1]),
                     dict(rows=[0, 0], columns=[0]), dict(rows=[True], columns=[0]),
                     dict(rows=[0], columns=[-1]), dict(rows=[0], columns=[len(detail['card']['columns'])]),
                     dict(rows=[len(detail['card']['rows'])], columns=[0])):
            self.admin.call(CHAT, request(detail, 'excel', view=view), 400)

    def test_snapshot_change_rejects_all_previously_valid_actions(self):
        group, detail = self.reports(self.admin)
        other = self.site.folder / 'orders-refreshed.sqlite3'
        shutil.copyfile(self.site.path, other)
        other.chmod(0o600)
        with closing(sqlite3.connect(other)) as db, db:
            db.execute('UPDATE lines SET sale_cents=sale_cents+50 WHERE sale_cents IS NOT NULL')
        with patch.object(local, 'ORDER_FILE', other.name), patch.dict(os.environ, ERP_JKY_ORDERS_FILE=str(other)):
            for report, action in ((group, 'drill'), (detail, 'batch'), (detail, 'excel')):
                self.admin.call(CHAT, request(report, action), 409)

    def test_sales_cannot_reuse_admin_or_keep_revoked_grants(self):
        group, detail = self.reports(self.admin)
        seller = self.seller()
        for report, action in ((group, 'drill'), (detail, 'batch'), (detail, 'excel')):
            seller.call(CHAT, request(report, action), 409)
        grouped, own = self.reports(seller)
        self.assertEqual(own['pricing_lines'], [])
        batch = seller.call(CHAT, request(own, 'batch'))
        self.assertEqual([r['source']['sku'] for r in batch['lines']], [r[4] for r in own['card']['rows']])
        for line in batch['lines']:
            self.assertFalse({'offers', 'prices', 'orderPrice', 'cost', 'cost_cents', 'supplier'} & line['source'].keys())
        with self.subTest('single column'):
            self.assertEqual(sheet(seller.call(CHAT, request(own, 'excel')))[1], [own['card']['rows'][0][0]])
        with closing(server.connect()) as db, db:
            db.execute('UPDATE staff_sales_modules SET selection=?', (json.dumps(['sales', 'order_assistant']),))
        seller.call(CHAT, request(own, 'excel'), 403)
        seller.call(CHAT, request(own, 'batch'))
        with closing(server.connect()) as db, db:
            db.execute('UPDATE staff_sales_modules SET selection=?', (json.dumps(['sales']),))
        for report, action in ((grouped, 'drill'), (own, 'batch'), (own, 'excel')):
            seller.call(CHAT, request(report, action), 403)

    def test_removing_pool_access_revokes_previously_visible_orders(self):
        seller = self.seller()
        grouped, own = self.reports(seller)
        with closing(server.connect()) as db, db:
            db.execute('DELETE FROM staff_order_pool')
        for report, action in ((grouped, 'drill'), (own, 'batch'), (own, 'excel')):
            seller.call(CHAT, request(report, action), 409)
        seller.call(CHAT, dict(brief='restore', ref=own['ref']), 409)
        self.assertEqual(seller.call(CHAT, dict(brief='list'))['history'], [])

    def test_own_scope_drop_on_reassignment_and_no_foreign_handoff(self):
        seller = self.seller()
        with closing(server.connect()) as db, db:
            db.execute('DELETE FROM staff_order_pool')
        assigned = self.site.folder / 'assigned.sqlite3'
        shutil.copyfile(self.site.path, assigned)
        assigned.chmod(0o600)
        with closing(sqlite3.connect(assigned)) as db, db:
            db.execute("UPDATE lines SET source_salesperson=CASE order_no WHEN 'A' THEN 'qa-sales' ELSE 'other' END")
        with patch.object(local, 'ORDER_FILE', assigned.name), patch.dict(os.environ, ERP_JKY_ORDERS_FILE=str(assigned)):
            group, own = self.reports(seller)
            products = seller.call(CHAT, dict(brief='ask', message='按商品汇总订单'))
            product = seller.call(CHAT, request(products, 'drill'))
            product_name = products['card']['rows'][0][0]
            self.assertEqual(product['card']['cuts']['商品'], product_name)
            self.assertNotIn(product_name, str(seller.call(CHAT, dict(brief='list'))))
            self.assertEqual(own['card']['total'], 2)
            self.assertEqual({r[0] for r in own['card']['rows']}, {'A'})
            batch = seller.call(CHAT, request(own, 'batch'))
            ids = [line['source']['line_id'] for line in batch['lines']]
            self.assertEqual(ids, [line['line_id'] for line in self.site.rows if line['order_no'] == 'A'])
            handoff = dict(batch='handoff', observed=batch['observed'], version=batch['version'], ids=ids)
            seller.call(CHAT, dict(handoff, ids=ids + [self.site.rows[2]['line_id']]), 403)
            self.admin.call(CHAT, handoff, 403)
            seller.call(CHAT, dict(handoff, batch='resolve'), 403)
            seller.call(CHAT, dict(handoff, version=batch['version'] + 1), 409)
            with closing(sqlite3.connect(assigned)) as db, db:
                db.execute("UPDATE lines SET source_salesperson='other' WHERE order_no='A'")
            for report, action in ((group, 'drill'), (own, 'batch'), (own, 'excel')):
                seller.call(CHAT, request(report, action), 409)
            seller.call(CHAT, handoff, 403)
            self.assertEqual(seller.call(CHAT, dict(brief='restore', ref=own['ref']))['card']['rows'], [])
            restored = seller.call(CHAT, dict(brief='restore', ref=product['ref']))
            self.assertEqual(restored['card']['rows'], [])
            self.assertNotIn(product_name, str(restored))
            with closing(server.connect()) as db:
                from qa import agent_tasks
                self.assertFalse(agent_tasks.waiting(db))


if __name__ == '__main__':
    unittest.main()
