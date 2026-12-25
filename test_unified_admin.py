"""Deployment opt-in across existing sessions, stored job rules and review actors."""
import os
import unittest

import business_desks as api
import desk_approval
import employee_feishu
import server
import test_ad_monitor as ads
import test_business_desks as fixture
import test_sales_finance as sales
import test_staff_modules as staff


class UnifiedAdmins(unittest.TestCase):
    setUp = fixture.Desks.setUp
    login = fixture.Desks.login
    member = staff.StaffModules.member
    choose = staff.StaffModules.choose

    def test_enable_existing_sessions_and_restore_original_selection(self):
        self.choose(['trade'])
        viewer = self.login('second')
        preview = self.login('preview')
        preview.call('/api/staff', expected=403)
        self.assertEqual(viewer.call('/api/session')['modules'], ['trade'])
        os.environ.update(ERP_UNIFIED_ADMIN='1', ERP_DESK_WRITES='admin')
        admin = self.client.call('/api/session')
        for account in (viewer, preview):
            info = account.call('/api/session')
            self.assertEqual(info['role'], 'admin')
            self.assertIs(info['unified_admin'], True)
            self.assertIsNone(info['modules'])
            for k in ('can_plan_stock','can_refresh_stock','can_read_products','can_write_products'):
                self.assertEqual(info[k], admin[k], k)
            for k in ('desk_access', 'desk_writes'):
                self.assertEqual(set(info[k]) - {api.SUBSCRIPTIONS}, api.PATHS - {api.SUBSCRIPTIONS})
            self.assertTrue(all(m['unified_admin'] for m in account.call('/api/staff')['rows']))
        self.assertEqual(self.member()['role'], 'viewer')
        preview.call('/api/staff', dict(username='second',role='operations'), use_csrf=False, expected=403)
        preview.call(api.MONITOR, ads.balance())
        version = preview.call(api.SALES)['version']
        preview.call(api.SALES, dict(action='rate',platform='自营',bps=230,version=version))
        self.assertEqual(viewer.call(api.SALES)['rates'][0]['bps'], 230)
        self.assertEqual(desk_approval.employee(self.db,3)['role'], 'admin')
        self.assertIsNone(employee_feishu._employee(self.db,3))
        preview.call(api.SUBSCRIPTIONS,expected=403)
        os.environ.pop('ERP_UNIFIED_ADMIN')
        self.assertEqual(viewer.call('/api/session')['modules'], ['trade'])
        self.assertNotIn('unified_admin', preview.call('/api/session'))
        preview.call('/api/staff',expected=403)

    def test_boundaries_and_staff_management(self):
        os.environ.update(ERP_UNIFIED_ADMIN='1', ERP_MCP_USERS='{"robot":{}}', ERP_AI_READER='reader')
        preview = self.login('preview')
        preview.call('/api/staff',dict(username='second',role='operations'))
        self.assertEqual(self.member()['role'], 'operations')
        self.assertTrue(self.member()['unified_admin'])
        with self.db:
            self.db.execute('INSERT INTO staff_ad_scopes VALUES(2,1,1)')
        self.assertNotIn('unified_admin', self.member())
        self.assertIsNone(desk_approval.employee(self.db,2))
        for patch in (dict(name='robot'),dict(name='reader'),dict(role='customer'),dict(enabled=0),dict(ad_scoped=1)):
            row = dict(dict(name='employee',role='viewer',enabled=1,ad_scoped=0),**patch)
            self.assertIs(server.effective_staff(row),row)

    def test_roles_and_shared_account_supplier_receipt(self):
        f = sales.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        os.environ['ERP_UNIFIED_ADMIN']='1'
        for who in (f.ops,f.fin,f.editor,f.preview):
            self.assertEqual(who.call('/api/session')['role'],'admin')
            who.call('/api/staff')
        with f.db:
            f.db.execute('DELETE FROM sd_titles')
        f.sale('invoice_need',who=f.preview,invoice_need='none')
        f.sale('incoming_invoice',who=f.preview,supplier='供方甲',incoming='供方另名',in_qty=3,
               in_amount=4800,in_no='IN-123',reason='核对合同及货号',confirmed=True)
        for who in (f.ops,f.fin,f.editor,f.preview):
            line = f.line(who=who)['line']
            self.assertEqual(line['invoice_status'], '无需开票')
            self.assertEqual(line['incoming_invoice']['incoming'], '供方另名')
            self.assertEqual(line['source']['goods_name'], '商品1')
            self.assertIsNone(line['invoice'])

    def test_shared_usage_totals_and_weekly_budget_match_for_all_admins(self):
        usage = '/api/assistant?view=usage'
        viewer = self.login('second')
        preview = self.login('preview')
        before = self.client.call(usage)
        self.assertNotIn('preview', [r['name'] for r in before['members']])
        os.environ['ERP_UNIFIED_ADMIN']='1'
        with self.db:
            self.db.execute('''INSERT INTO employee_ai_usage
                (user_id,week,started,purpose,provider,state,input_count,output_count,cached)
                VALUES(3,?,0,'analysis','sample','reported',70,30,20)''', (before['week'],))
        change = dict(action='set_ai_budget',budget=2400,user_id=3,revision=0)
        viewer.call('/api/assistant',change)
        members = self.client.call(usage)['members']
        item = next(r for r in members if r['name']=='preview')
        self.assertEqual((item['total'],item['remaining'],item['revision']), (100,2300,1))
        for account in (viewer,preview):
            self.assertEqual(account.call(usage)['members'], members)
        preview.call('/api/assistant',change,expected=409)
        with self.db:
            self.db.execute('INSERT INTO erp_disabled_users VALUES(3)')
        self.assertNotIn('preview',[r['name'] for r in viewer.call(usage)['members']])
        viewer.call('/api/assistant',dict(change,revision=1),expected=400)

    def test_scope_counts_actual_approvers_and_restores_after_removal(self):
        os.environ['ERP_UNIFIED_ADMIN']='1'
        with self.db:
            self.db.execute("INSERT INTO erp_users SELECT 4,'reviewer',password_hash,'editor' FROM erp_users WHERE id=2")
            self.db.execute("INSERT INTO erp_job_roles VALUES(4,'finance')")
            self.db.execute('UPDATE fin_control SET dual=1')
        change = dict(username='reviewer',expected_version=0,restricted=True,reason='限定广告',grants=[])
        self.client.call('/api/staff/ad-scope',change)
        self.assertNotIn('unified_admin', self.member('reviewer'))
        with self.db:
            self.db.execute('INSERT INTO erp_disabled_users VALUES(3)')
        self.client.call('/api/staff/ad-scope',dict(change,username='second'),expected=400)
        self.assertTrue(self.member('second')['unified_admin'])
        self.client.call('/api/staff/ad-scope',dict(change,restricted=False,expected_version=1))
        self.assertTrue(self.member('reviewer')['unified_admin'])
