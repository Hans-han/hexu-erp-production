"""Module selections over the actual compact WSGI session and SQLite database."""
import unittest
import test_business_desks as fixture
from test_employee_delivery import QUERY
from staff_modules import API


class StaffModules(unittest.TestCase):
    setUp = fixture.Desks.setUp
    login = fixture.Desks.login

    def member(self, name='second'):
        return next(m for m in self.client.call('/api/staff')['rows'] if m['name'] == name)

    def choose(self, modules, expected=200, member=None):
        m = member or self.member()
        return self.client.call(API, dict(username=m['name'], version=m['version'], modules=modules),
                                expected=expected)

    def test_admin_only_and_version(self):
        viewer = self.login('second')
        old = self.member()
        self.assertIsNone(old['modules'])
        self.assertNotIn('sales', old['available_modules'])
        viewer.call(API, dict(username='second', version=old['version'], modules=['trade']), expected=403)
        self.client.call(API, dict(username='second', version=old['version'], modules=['trade']),
                         use_csrf=False, expected=403)
        for name in ('staff','preview'):
            self.choose(['trade'],403,self.member(name))
        for invalid in ([], ['ads'], ['unknown'], ['trade','trade'], ['collection'], 'ads', [{}]):
            self.choose(invalid,400)
        self.choose(['trade'])
        self.assertFalse(viewer.call('/api/session')['authenticated'])
        self.choose(None,409,old)
        self.assertEqual(self.member()['account']['history'][0]['action'], '模块权限')
        self.choose(None)
        self.assertIsNone(self.login('second').call('/api/session')['modules'])
        self.choose(['finance'],409,old)

    def test_enforcement_and_reports(self):
        with self.db:
            self.db.execute("""INSERT INTO period_subscriptions
                SELECT user_id,binding_id,1,0,1,'now',1,'09:30' FROM employee_feishu_links WHERE user_id=2""")
        self.choose(['trade','assistant'])
        employee = self.login('second')
        self.assertEqual(employee.call('/api/session')['modules'], ['trade','assistant'])
        self.assertFalse(self.member()['account']['bound'])
        self.assertFalse(self.db.execute('SELECT 1 FROM period_subscriptions WHERE user_id=2').fetchone())
        employee.call('/api/trade/stock')
        employee.call('/api/assistant', QUERY)
        employee.call('/api/assistant',dict(agent='distribution',query=dict(tool='get_settlement',
                      args=dict(side='ar',party='a'))), expected=403)
        for path in ('/api/dashboard','/api/ads/accounts','/api/trade/orders','/api/trade/settlements',
                     '/api/employee/feishu','/api/collection-desk','/api/sales-desk'):
            employee.call(path, expected=403)
        employee.call('/api/logout',{})

    def test_desk_and_role_boundaries(self):
        self.client.call('/api/staff',dict(username='second',role='operations'))
        self.choose(['sales'])
        employee = self.login('second')
        self.assertEqual(employee.call('/api/session')['desk_access'], ['/api/sales-desk'])
        employee.call('/api/sales-desk')
        employee.call('/api/collection-desk', expected=403)
        employee.call('/api/trade/groups', {}, expected=403)
        self.client.call('/api/staff', dict(username='second',role='viewer'), expected=400)
        self.choose(['sales','trade'])
        self.client.call('/api/staff', dict(username='second',role='viewer'))
        self.assertEqual(self.member()['modules'], ['trade'])

    def test_report_delivery_remains_restricted_after_role_configuration_changes(self):
        import os
        import period_delivery
        import test_ad_monitor
        self.choose(['trade','feishu'])
        os.environ['ERP_AGENT_READER'] = 'second'
        with self.db:
            self.db.execute("""INSERT INTO period_subscriptions
                SELECT user_id,binding_id,1,0,1,'now',1,'09:30' FROM employee_feishu_links WHERE user_id=2""")
        employee = self.login('second')
        self.assertFalse(employee.call('/api/session')['agent_feed'])
        employee.call('/api/report-delivery',expected=403)
        self.assertFalse(period_delivery.run(test_ad_monitor.NOW).get('accepted'))
        self.cli.assert_not_called()

    def test_create_with_selection_is_atomic(self):
        import secrets
        body = dict(operation='create', username='warehouse', password=secrets.token_urlsafe(22),
                    display_name='库管', role='viewer')
        self.client.call('/api/staff/credentials',dict(body,modules=['sales']),expected=400)
        self.assertFalse(self.db.execute("SELECT 1 FROM erp_users WHERE name='warehouse'").fetchone())
        self.client.call('/api/staff/credentials',dict(body,modules=['trade']))
        self.assertEqual(self.member('warehouse')['modules'], ['trade'])
