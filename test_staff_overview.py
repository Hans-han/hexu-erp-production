import unittest
import test_business_desks
import staff_overview


class AccountOverview(unittest.TestCase):
    login = test_business_desks.Desks.login

    def setUp(self):
        test_business_desks.Desks.setUp(self)

    def test_account(self):
        with self.db:
            self.db.execute("""INSERT INTO period_subscriptions
              SELECT user_id,binding_id,0,0,1,'today',1,'08:40'
              FROM employee_feishu_links WHERE user_id=2""")
            for action in ['岗位 second finance','显示名 second private','停用 second2','其他 second']:
                self.db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(1,?,'2026-12-18 17:00:00')",(action,))
        staff = self.client.call('/api/staff')['rows']
        info = next(r['account'] for r in staff if r['name']=='second')
        self.assertTrue(info['bound'] and info['daily'])
        self.assertEqual(info['daily_time'],'08:40')
        self.assertEqual(info['open_receivables'],0)
        self.assertEqual([e['action'] for e in info['history']],['显示名','岗位'])
        self.assertEqual(info['history'][0]['at'],'2026-12-19 01:00:00')
        self.assertNotIn('private',str(info))
        self.assertNotIn('ou_employee',str(info))
        self.login('second').call('/api/staff',expected=403)
