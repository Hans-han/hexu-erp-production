import os
import unittest
from unittest.mock import patch

import test_business_desks as fx
import business_desks as desks
import period_delivery
import employee_feishu
import test_ad_monitor as reports

class StaffSummary(unittest.TestCase):
    login = fx.Desks.login
    setUp = fx.Desks.setUp

    def test_aggregate_only(self):
        for role in ('finance','operations'):
            with self.db:
                self.db.execute("UPDATE erp_users SET role='editor' WHERE id=2")
                self.db.execute('INSERT OR REPLACE INTO erp_job_roles VALUES(2,?)',(role,))
            staff=self.login('second')
            staff.call(desks.SUBSCRIPTIONS,expected=403)
            with patch.dict(os.environ, ERP_EMPLOYEE_SUMMARY_USERS='second,preview'):
                sess=staff.call('/api/session')
                self.assertFalse(sess['agent_feed'])
                self.assertIn(desks.SUBSCRIPTIONS,sess['desk_writes'])
                self.assertTrue(staff.call(employee_feishu.API)['setup']['ads'])
                self.login('preview').call(desks.SUBSCRIPTIONS,expected=403)
                staff.call(desks.MONITOR,expected=403)
                status=staff.call(desks.SUBSCRIPTIONS)
                staff.call(desks.SUBSCRIPTIONS,dict(week=False,day=True,month=False,
                    confirm=True,revision=status['revision'],binding=status['binding']))
        self.assertFalse(period_delivery.run(reports.NOW).get('accepted'))
        with patch.dict(os.environ, ERP_EMPLOYEE_SUMMARY_USERS='second'):
            self.assertEqual(period_delivery.run(reports.NOW),{'accepted':1})
            self.assertIn('ou_employee2', self.cli.call_args.args[0])
            self.assertFalse(period_delivery.run(reports.NOW))
