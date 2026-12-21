import os
import unittest
from unittest.mock import patch
import employee_feishu
import period_delivery
import test_ad_monitor
import test_business_desks as fixture


class Readiness(unittest.TestCase):
    login = fixture.Desks.login

    def setUp(self):
        fixture.Desks.setUp(self)

    def test_checks_do_not_send_or_subscribe(self):
        def state():
            return self.client.call(employee_feishu.API)['setup']
        flags = state()
        self.assertEqual(flags, dict(personal=True,configured=True,site=True,bot=True,reports=True,ads=True,last_check=None))
        now = test_ad_monitor.NOW
        self.assertEqual(period_delivery.run(now), {})
        self.assertEqual(state()['last_check'],now.astimezone(period_delivery.CN).strftime('%Y-%m-%d %H:%M'))
        with patch.dict(os.environ, ERP_EMPLOYEE_FEISHU_SEND='0',ERP_EMPLOYEE_REPORTS='0'):
            self.assertFalse(state()['bot'])
            self.assertFalse(state()['reports'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM period_subscriptions').fetchone()[0],0)
        self.rpc.assert_not_called()

    def test_shared_account_and_viewer(self):
        profile=self.login('preview').call(employee_feishu.API)
        self.assertEqual(profile['setup'],dict(personal=False))
        with patch.dict(os.environ,ERP_AGENT_READER='second'):
            reader=self.login('second')
            setup=reader.call(employee_feishu.API)['setup']
            self.assertNotIn('last_check',setup)
            self.assertTrue(setup['ads'])
            initial=reader.call('/api/report-delivery')
            saved=reader.call('/api/report-delivery',dict(day=True,week=False,month=False,daily_time='10:15',
                revision=initial['revision'],binding=initial['binding'],confirm=True))
            self.assertEqual(saved['daily_time'],'10:15')
            self.assertFalse(self.client.call('/api/report-delivery')['day'])
