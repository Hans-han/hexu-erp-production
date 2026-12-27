"""No network, private exports, or persistent ledgers are required for these checks."""
from contextlib import closing
from datetime import date, timedelta
import json
import os
import secrets
import sqlite3
import unittest
from unittest.mock import patch

import agent_pilot_runtime
import server
import test_local_stats as fixture
from qa import agent_finance, assistant_history, invoice_source_review, jky_assistant, local_jky_erp as local
from qa.p0_wsgi import TestClient as LocalClient


class FinanceAssistant(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.LocalStats()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        enter = self.fixture.stack.enter_context
        enter(patch.dict(os.environ, ERP_LOCAL_RULES='1', ERP_LOCAL_DEEPSEEK='0'))
        with closing(server.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO erp_settings(key,value) VALUES('local_jky_ledger','acceptance-v1')")
            assistant_history.initialize(db)
        enter(patch.object(server, 'application', local.local_app(10180, full=True)))
        self.client = LocalClient()
        self.client.call('/api/login', dict(username=local.FULL_USER, password=self.fixture.password))

    def ask(self, text, status=200):
        return self.client.call('/api/agent/chat', dict(message=text), expected=status)

    def test_authoritative_preflight(self):
        with patch.object(agent_pilot_runtime, 'run', side_effect=AssertionError('unexpected model call')):
            result = self.ask('财务待审核为什么是零？')
            self.assertEqual(result['runtime'], 'erp-query')
            self.assertIn('财务待审核 0 行', result['answer'])
            self.assertIn('可新送审 0 行', result['answer'])
            self.assertIn(['送审前待办', '2 行', '核对价格'], result['card']['rows'])
            self.assertNotIn('SKU-', str(result))
            self.assertNotIn('JKY-', str(result))
            self.assertEqual(self.ask('客户报价差异')['card']['rows'][0][1], '证据不足')
            self.assertEqual(self.ask('退款差异怎么处理')['card']['rows'][0][1], '证据不足')
        with closing(server.connect()) as db:
            record = db.execute('SELECT token,entry FROM assistant_history ORDER BY seq LIMIT 1').fetchone()
            self.assertEqual(set(json.loads(record[1])), {'text', 'finance'})
        result = self.client.call('/api/agent/chat', {'brief':'restore', 'ref':record[0]})
        self.assertTrue(result['finance_review'])
        self.assertEqual(result['runtime'], 'restore')

    def test_model_only_sees_allowed_enum(self):
        with patch.dict(os.environ, ERP_LOCAL_DEEPSEEK='1', ERP_LOCAL_RULES='0'):
            with patch.object(agent_pilot_runtime, 'run', return_value={'view':'invoice_review'}) as run:
                result = self.ask('有多少行能直接推给财务？')
                self.assertEqual(result['runtime'], 'harness-real')
                args = run.call_args.args
                self.assertEqual(args[0], {agent_pilot_runtime.ERP_VIEW_TOOL:['invoice_review']})
                self.assertEqual(args[1], (agent_pilot_runtime.ERP_VIEW_TOOL, 'invoice_review'))
                self.assertEqual(args[2](), {'view':'invoice_review'})
            with patch.object(agent_pilot_runtime, 'run', side_effect=OSError):
                result = self.ask('开票前校对')
                self.assertEqual(result['runtime'], 'erp-query')
                self.assertIn('DeepSeek 暂不可用', result['answer'])

    def test_denies_other_roles_and_writes(self):
        LocalClient().call('/api/agent/chat', {'message':'客户报价差异'}, expected=403)
        with patch.object(agent_finance, '_read') as read, patch.object(jky_assistant, 'verify_view') as model:
            for role, scoped in (('sales',False), ('admin',True), ('operations',True)):
                auth = ({'name':'localadmin', 'role':role, 'ad_scoped':scoped}, None)
                with patch.object(jky_assistant, 'access', return_value=auth):
                    self.ask('财务待审核有多少行', 403)
            for text in ('帮我提交送审', '把客户报价改成10', '审核待审核工单', '最近7天客户报价差异', '退款差异客户甲'):
                self.ask(text, 400)
            read.assert_not_called()
            model.assert_not_called()
        self.assertIsNone(agent_finance.intent('待审核订单'))
        self.assertIsNone(agent_finance.intent('打开批量开票'))

    def test_sales_login_cannot_read_report_or_restore_admin_card(self):
        route = '/api/agent/chat'
        self.ask('财务待审核有多少行')
        history = self.client.call(route, dict(brief='list'))['history']
        credentials = dict(username='qa-sales', password=secrets.token_urlsafe(18))
        self.client.call('/api/staff/credentials', dict(operation='create', role='sales', **credentials))
        sales = LocalClient()
        sales.call('/api/login', credentials)
        with patch.object(agent_finance, '_read') as read, patch.object(jky_assistant, 'verify_view') as model:
            sales.call(route, dict(message='开票预检'), 403)
            sales.call(route, dict(brief='ask', message='客户报价差异'), 403)
            self.assertEqual(sales.call(route, dict(brief='list'))['history'], [])
            sales.call(route, dict(brief='restore', ref=history[0]["id"]), 409)
            read.assert_not_called()
            model.assert_not_called()

    def test_order_status_does_not_route_to_invoice_review(self):
        route = '/api/agent/chat'
        credentials = dict(username='qa-sales', password=secrets.token_urlsafe(18))
        self.client.call('/api/staff/credentials', dict(operation='create', role='sales', **credentials))
        sales = LocalClient()
        sales.call('/api/login', credentials)
        with patch.object(agent_finance, '_read') as read:
            for options in ({}, {'brief':'ask', 'ref':''}):
                for client in (self.client, sales):
                    for question in ('订单待审核有多少', '销售单待审核有多少', '吉客云待审核订单'):
                        response = client.call(route, dict(message=question, **options))
                        self.assertNotIn('finance_review', response)
                        self.assertIn(response['card']['kind'], ('jky', 'brief'))
                sales.call(route, dict(message='待审核的开票申请有多少', **options), 403)
            read.assert_not_called()
        for text in ('待审核的开票申请有多少', '发票申请待审核', '待审核为什么是零'):
            self.assertTrue(self.ask(text)['finance_review'])

    def test_sales_shared_pool_label_survives_restore_and_requires_both_modules(self):
        route = '/api/agent/chat'
        credentials = dict(username='qa-sales', password=secrets.token_urlsafe(18))
        self.client.call('/api/staff/credentials', dict(operation='create', role='sales', **credentials))
        sales = LocalClient()
        sales.call('/api/login', credentials)
        personal = sales.call(route, dict(message='销售单明细'))
        self.assertIn('本人负责', personal['answer'])
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO staff_order_pool SELECT id FROM erp_users WHERE name='qa-sales'")
        self.assertEqual(sales.call(route, dict(brief='list'))['history'], [])
        pooled = sales.call(route, dict(message='销售单明细'))
        ref = sales.call(route, dict(brief='list'))['history'][0]['id']
        for result in (pooled, sales.call(route, dict(brief='restore', ref=ref))):
            self.assertIn('共享订单池', result['answer'])
            self.assertIn('共享订单池', result['card']['title'])
            self.assertNotIn('pricing_lines', result)
        for selected in (['order_assistant'], ['sales']):
            with patch.object(jky_assistant.staff_modules, 'selection', return_value=selected):
                sales.call(route, dict(message='销售单明细'), 403)
                sales.call(route, dict(brief='restore', ref=ref), 403)

    def test_unavailable_is_not_a_zero(self):
        with patch.object(agent_finance.local_stats, '_invoice_delivery', return_value=None):
            result = self.ask('开票预检', 409)
            self.assertIn('暂时无法核实', str(result))

    def test_missing_tail_uses_collected_dates_in_finance_and_order_reports(self):
        history = self.fixture.folder/'orders-partial.sqlite3'
        history.write_bytes(self.fixture.before)
        history.chmod(0o600)
        first, last = date.fromisoformat(fixture.START[:10]), date.fromisoformat(fixture.END[:10])
        dates = [str(first+timedelta(days=i)) for i in range((last-first).days+1)]
        gaps = [day for day in dates if day not in (fixture.DAY,fixture.NEXT)]
        with closing(sqlite3.connect(history)) as db, db:
            db.execute('CREATE TABLE coverage(days,expected,since,missing,archive)')
            db.execute('INSERT INTO coverage VALUES(?,?,?,?,0)',
                       (2,len(dates),str(last+timedelta(days=1)),json.dumps(gaps)))
        with patch.dict(os.environ, ERP_JKY_ORDERS_FILE=str(history)), patch.object(local,'ORDER_FILE',history.name):
            result = self.ask('开票预检')
            self.assertIn('快照已过期', result['answer'])
            self.assertIn('缺采 28 天', result['answer'])
            self.assertIn('至 '+fixture.NEXT, result['card']['source'])
            route = '/api/agent/chat'
            report = self.client.call(route, dict(brief='ask', message='订单明细'))
            self.assertEqual(report['card']['coverage']['through'], fixture.NEXT)
            self.assertEqual(report['card']['coverage']['days'], 2)
            gap = self.client.call(route, dict(brief='ask', message='查 2026-12-24 的订单'))
            self.assertEqual(gap['card']['coverage']['days'], 0)
            self.assertTrue(all(n is None for _,n in gap['card']['metrics']))
            with closing(sqlite3.connect(history)) as db, db:
                db.execute('UPDATE coverage SET days=0,missing=?',(json.dumps(dates),))
            self.ask('开票预检', 409)
            self.client.call(route, dict(brief='restore', ref=report['ref']), 409)

    def test_report_download_honors_sales_export_and_archive_permissions(self):
        route = '/api/agent/chat'
        credentials = dict(username='qa-sales', password=secrets.token_urlsafe(18))
        self.client.call('/api/staff/credentials', dict(operation='create', role='sales', **credentials))
        base = ['sales', 'order_assistant']
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO staff_order_pool SELECT id FROM erp_users WHERE name='qa-sales'")
            db.execute("INSERT INTO staff_sales_modules SELECT id,?,1 FROM erp_users WHERE name='qa-sales'",
                       (json.dumps(base),))
        sales = LocalClient()
        sales.call('/api/login', credentials)
        ref = sales.call(route, dict(brief='ask', message='订单明细'))['ref']
        self.assertTrue(sales.call(route, dict(brief='restore', ref=ref))['card']['rows'])
        with patch('qa.agent_brief.plan') as model:
            sales.call(route, dict(brief='ask', message='导出订单明细'), 403)
            model.assert_not_called()
        sales.call(route, dict(brief='excel', ref=ref), 403)
        sales.call(route, dict(brief='restore', ref=ref, pdf=True), 403)
        sales.call(route, dict(brief='excel', ref=ref, archive=True), 403)
        with closing(server.connect()) as db, db:
            db.execute("UPDATE staff_sales_modules SET selection=?", (json.dumps(base+['orders_excel']),))
        self.assertTrue(sales.call(route, dict(brief='excel', ref=ref))['content'])
        sales.call(route, dict(brief='excel', ref=ref, archive=True), 403)
        sales.call(route, dict(brief='restore', ref=ref, archive=True), 403)
        with closing(server.connect()) as db, db:
            db.execute("UPDATE staff_sales_modules SET selection=?", (json.dumps(base+['orders_excel','materials']),))
        self.assertTrue(sales.call(route, dict(brief='excel', ref=ref, archive=True))['content'])
        sales.call(route, dict(brief='ask', message='开票资料'), 403)

    def test_counts_are_live_and_refunds_are_candidates(self):
        read = invoice_source_review.read
        through = fixture.END[:10]
        def enriched(*args):
            return dict(read(*args), web_screen=dict(success=8, amount=56900,
                                                     unique_paid=6, unique_amount=44300, order_through=through))
        with patch.object(agent_finance.invoice_requests, 'read',
                          return_value={'counts':{'pending':{'count':3}}, 'awaiting_receipt':2}), \
             patch.object(invoice_source_review, 'read', side_effect=enriched), \
             patch.object(agent_finance.customer_price_book, 'report',
                          return_value=dict(conflict=1, matched=0, pending=1, group_count=1)):
            result = self.ask('财务待审核为什么是零')
            self.assertIn('财务待审核 3 行', result['answer'])
            self.assertIn(['其中唯一候选', '6 笔', '¥443.00'], result['card']['rows'])
            self.assertIn(['长期价格档案', '0 行命中', '1 行 / 1 组待确认'], result['card']['rows'])
            self.assertIn(['平台退款成功', '8 笔', '¥569.00'], result['card']['rows'])
            self.assertNotIn('此后订单仍需核对', result['answer'])
            through = str(date.fromisoformat(through)-timedelta(days=1))
            self.assertIn('此后订单仍需核对', self.ask('财务待审核为什么是零')['answer'])
