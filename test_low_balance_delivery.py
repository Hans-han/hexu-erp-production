"""Exercise personal low balance warnings through real sessions with a mock bot only."""
import json
import os
import unittest
from unittest.mock import patch

import ad_monitor
import employee_delivery
import employee_feishu
import period_delivery as job
import test_employee_delivery as bot
import test_daily_delivery as fixture
from test_daily_delivery import NOW, PATH, reports
from business_desks import MONITOR


class LowBalance(unittest.TestCase):
    login = fixture.DailyDelivery.login
    options = fixture.DailyDelivery.options
    setUp = fixture.DailyDelivery.setUp
    subscribe = fixture.DailyDelivery.subscribe

    def opt_in(self):
        return self.subscribe(day=False, low_balance=True)

    def balance(self, **changes):
        self.client.call(MONITOR, reports.balance(**changes))

    def test_explicit_consent_and_binding(self):
        self.balance()
        state = self.client.call(PATH)
        self.assertTrue(state['low_balance_available'])
        self.assertFalse(state['low_balance'])
        for change in [dict(low_balance=1), dict(low_balance='false'), dict(low_balance=None),
                       dict(low_balance=True, confirm=False), dict(low_balance=True, user_id=2)]:
            self.client.call(PATH, self.options(**change), expected=400)
        self.assertFalse(self.subscribe(day=False)['low_balance'])
        self.assertFalse(job.run(NOW))
        opted = self.opt_in()
        self.assertTrue(opted['low_balance'])
        self.assertEqual(opted['receipts'][0]['kind'], 'low_balance')
        self.assertIsNone(opted['daily_status'])
        self.assertTrue(self.subscribe(day=False)['low_balance'])  # old client preserves newer setting
        self.assertFalse(self.subscribe(day=False, low_balance=False)['receipts'])
        self.assertFalse(job.run(NOW))
        self.opt_in()
        self.client.call(employee_feishu.API,dict(action='unbind'))
        self.assertFalse(self.db.execute('SELECT 1 FROM low_balance_subscriptions').fetchone())
        self.assertFalse(job.run(NOW))
        self.cli.assert_not_called()

    def test_strict_threshold_and_private_per_account_per_day(self):
        feed = json.loads(self.file.read_text())
        for rows in feed['days'].values():
            rows.append(reports.entry(reports.BID))
        self.file.write_text(json.dumps(feed))
        self.balance(balance='200000')
        self.balance(account_id=reports.BID)
        self.opt_in()
        self.cli.side_effect = [bot.IDENTITY,bot.RESPONSE] * 3
        self.assertFalse(job.run(NOW.replace(hour=9,minute=29)))
        self.assertEqual(job.run(NOW), {'accepted':1})
        args, raw = self.cli.call_args.args
        self.assertIn(bot.PERSON, args)
        self.assertFalse(json.loads(raw)['config']['enable_forward'])
        for label in ('千川低余额预警', reports.BID, '¥199,999.99', '¥100,000.00', '¥200,000.00'):
            self.assertIn(label, raw)
        self.assertNotIn(reports.AID, raw)
        self.assertNotIn('独立账户后台日结单', raw)
        self.assertFalse(job.run(NOW))
        self.balance(balance='100000',version=1)
        self.assertEqual(job.run(NOW), {'accepted':1})
        self.assertIn(reports.AID,self.cli.call_args.args[1])
        self.assertNotIn(reports.BID,self.cli.call_args.args[1])
        self.subscribe(day=False, low_balance=False)
        self.opt_in()
        self.assertFalse(job.run(NOW))
        receipts = self.client.call(PATH)['receipts']
        self.assertEqual(receipts[0]['status'],'accepted')
        self.assertNotIn(reports.AID, str(receipts))
        tomorrow = NOW + job.ONE
        feed['days'][reports.DAY] = [reports.entry(),reports.entry(reports.BID)]
        self.file.write_text(json.dumps(feed))
        with patch.object(ad_monitor, '_now', return_value=tomorrow):
            self.assertFalse(job.run(tomorrow))
            self.balance(day=tomorrow.date().isoformat())
            self.assertEqual(job.run(tomorrow), {'accepted':1})
        self.assertEqual(self.cli.call_count,6)

    def test_incomplete_stale_and_unconfirmed_owner_do_not_send(self):
        self.opt_in()
        self.assertFalse(job.run(NOW))
        self.balance(time='08:14')
        self.assertFalse(job.run(NOW))
        self.balance(version=1)
        feed = json.loads(self.file.read_text())
        for row in (dict(cost_cents=None), dict(mismatch=True), dict(company_id='35')):
            feed['days']['2026-12-11'] = [dict(reports.entry(),**row)]
            self.file.write_text(json.dumps(feed))
            self.assertFalse(job.run(NOW))
        self.cli.assert_not_called()
        self.assertFalse(self.db.execute('SELECT 1 FROM low_balance_notices').fetchone())
        self.file.write_text('{')
        self.assertEqual(job.run(NOW), {'unavailable':1})
        self.assertEqual(self.client.call(PATH)['receipts'][0]['status'],'unavailable')

    def test_unknown_handoff_never_retried_in_a_new_batch(self):
        feed = json.loads(self.file.read_text())
        for rows in feed['days'].values():
            rows.append(reports.entry(reports.BID))
        self.file.write_text(json.dumps(feed))
        self.balance()
        self.opt_in()
        self.cli.side_effect = [bot.IDENTITY,TimeoutError(),bot.IDENTITY,bot.RESPONSE]
        self.assertEqual(job.run(NOW), {'unknown':1})
        self.balance(account_id=reports.BID)
        self.assertEqual(job.run(NOW), {'accepted':1})
        self.assertNotIn(reports.AID,self.cli.call_args.args[1])
        self.assertFalse(job.run(NOW))
        self.assertEqual(self.client.call(PATH)['receipts'][0]['status'],'unknown')
        self.assertEqual(self.cli.call_count,4)

    def test_summary_only_employee_never_sees_details_or_enables(self):
        with self.db:
            self.db.execute("UPDATE erp_users SET role='editor' WHERE id=2")
        os.environ['ERP_EMPLOYEE_SUMMARY_USERS']='second'
        user = self.login('second')
        state = user.call(PATH)
        self.assertFalse(state['low_balance_available'])
        request = dict(day=False,week=False,month=False,binding=state['binding'],revision=0,confirm=True)
        user.call(PATH,dict(request,low_balance=True),expected=403)
        self.assertFalse(user.call(PATH,request)['low_balance'])
        self.cli.assert_not_called()

    def test_recheck_permission_and_consent_before_release(self):
        self.opt_in()
        self.balance()
        with patch.dict(os.environ, ERP_LOCAL_CONTEXT='reports'):
            self.assertFalse(job.run(NOW).get('accepted'))
        original = employee_delivery._outbound
        def cancel(db, *args, **kwargs):
            db.execute('DELETE FROM low_balance_subscriptions')
            return original(db,*args,**kwargs)
        with patch.object(employee_delivery,'_outbound',side_effect=cancel):
            self.assertEqual(job.run(NOW), {'failed':1})
        self.assertFalse(job.run(NOW))
        self.cli.assert_not_called()

    def test_only_ten_per_private_card_and_next_page_rechecks_balance(self):
        ids = [str(int(reports.AID) + i) for i in range(12)]
        feed = json.loads(self.file.read_text())
        for day in feed['days']:
            feed['days'][day] = [reports.entry(aid) for aid in ids]
        self.file.write_text(json.dumps(feed))
        for aid in ids:
            self.balance(account_id=aid)
        self.opt_in()
        self.cli.side_effect = [bot.IDENTITY,bot.RESPONSE] * 2
        self.assertEqual(job.run(NOW), {'accepted':1})
        raw = self.cli.call_args.args[1]
        self.assertIn('另有 2 户',raw)
        self.assertEqual([aid for aid in ids if aid in raw],ids[:10])
        self.balance(account_id=ids[10],balance='200000',version=1)
        self.assertEqual(job.run(NOW), {'accepted':1})
        self.assertEqual([aid for aid in ids if aid in self.cli.call_args.args[1]], ids[11:])
        self.assertFalse(job.run(NOW))

    def test_revoke_detail_right_even_when_summary_access_remains(self):
        self.balance()
        self.opt_in()
        os.environ['ERP_EMPLOYEE_SUMMARY_USERS']='staff'
        with self.db:
            self.db.execute("UPDATE erp_users SET role='editor' WHERE id=1")
        self.assertEqual(job.run(NOW), {'blocked':1})
        self.cli.assert_not_called()
        self.assertFalse(self.db.execute('SELECT 1 FROM low_balance_notices').fetchone())
