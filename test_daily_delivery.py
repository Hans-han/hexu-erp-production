"""Exercise employee HTTP, scheduling and the relay with no real Feishu network."""
import datetime as dt
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import ad_monitor
import business_desks
import employee_delivery
import period_delivery as job
import test_ad_monitor as reports
import test_business_desks as fixture
import test_employee_delivery as employees

NOW = reports.NOW
PATH = business_desks.SUBSCRIPTIONS
YESTERDAY = '2026-12-13'


class DailyDelivery(unittest.TestCase):
    login = fixture.Desks.login

    def setUp(self):
        fixture.Desks.setUp(self)
        clock = patch.object(job, '_now', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.file = Path(os.environ['ERP_AGENT_FILE'])

    def options(self, **changes):
        state = self.client.call(PATH)
        return dict(dict(day=True, week=False, month=False, binding=state['binding'],
                         revision=state['revision'], confirm=True), **changes)

    def subscribe(self, **changes):
        return self.client.call(PATH, self.options(**changes))

    def test_beijing_schedule(self):
        t = dt.datetime(2026, 6, 1, 1, 30, tzinfo=dt.timezone.utc)
        self.assertEqual(job.due(t - dt.timedelta(seconds=1)), [])
        self.assertEqual(job.due(t), ['day','week','month'])
        self.assertEqual(job.due(t + dt.timedelta(hours=15)), [])
        self.assertEqual(job.due(t + dt.timedelta(days=1)), ['day'])
        with self.assertRaises(ValueError):
            job.due(t.replace(tzinfo=None))

    def test_legacy_subscription_does_not_opt_in_or_reset(self):
        with self.db:
            self.db.execute('DROP TABLE period_subscriptions')
            self.db.execute('''CREATE TABLE period_subscriptions(user_id INTEGER PRIMARY KEY,
                binding_id TEXT UNIQUE REFERENCES employee_feishu_links(binding_id) ON DELETE CASCADE,
                weekly INTEGER,monthly INTEGER,revision INTEGER,changed_at TEXT)''')
            self.db.execute("""INSERT INTO period_subscriptions SELECT 1,binding_id,1,0,9,'original'
                               FROM employee_feishu_links WHERE user_id=1""")
            job.init(self.db)
            job.init(self.db)
        state = self.client.call(PATH)
        self.assertEqual((state['day'], state['week'], state['month'], state['revision']), (False,True,False,9))
        self.assertIsNone(state['daily_status'])
        self.assertTrue(self.subscribe()['day'])
        old = self.options(month=True)
        del old['day']
        self.assertTrue(self.client.call(PATH, old)['day'])
        self.assertTrue(self.client.call(PATH)['month'])
        self.cli.assert_not_called()

    def test_employee_bound_confirmed_and_cancellable(self):
        for extra in [dict(day=1), dict(day='true'), dict(confirm=False), dict(open_id='ou_another')]:
            self.client.call(PATH, self.options(**extra), expected=400)
        self.client.call(PATH, self.options(binding='changed'), expected=409)
        self.client.call(PATH, self.options(), use_csrf=False, expected=403)
        self.login('preview').call(PATH, self.options(), expected=403)
        before = self.options()
        state = self.subscribe()
        self.assertEqual(state['daily_status']['status'], 'waiting')
        self.client.call(PATH, before, expected=409)
        self.assertIsNone(self.subscribe(day=False)['daily_status'])
        self.assertFalse(job.run(NOW))
        self.cli.assert_not_called()

    def test_late_day_then_real_zero_once_and_readback(self):
        self.subscribe()
        feed = json.loads(self.file.read_text())
        del feed['days'][YESTERDAY]
        for rows in (None, [], [reports.entry(amount=None)]):
            if rows is not None:
                feed['days'][YESTERDAY] = rows
            self.file.write_text(json.dumps(feed))
            self.assertEqual(job.run(NOW), {'waiting':1})
            self.assertFalse(self.db.execute('SELECT 1 FROM employee_sends').fetchall())
        self.cli.assert_not_called()
        feed['days'][YESTERDAY] = [reports.entry(amount=0)]
        self.file.write_text(json.dumps(feed))
        self.assertEqual(job.run(NOW + dt.timedelta(minutes=15)), {'accepted':1})
        args, raw = self.cli.call_args.args
        body = json.loads(raw)
        self.assertIn(employees.PERSON, args)
        self.assertIn('--idempotency-key', args)
        self.assertFalse(body['config']['enable_forward'])
        self.assertEqual(body['config']['summary']['content'], '禾序 ERP · 千川消耗日报')
        self.assertIn(YESTERDAY, raw)
        table = next(c for c in body['body']['elements'] if c['tag'] == 'table')
        amounts = {r['v0']:r['v1'] for r in table['rows']}
        self.assertEqual(amounts['全域合计'], '¥0.00')
        self.assertNotIn('较前日增减', amounts)
        self.assertNotIn('前日全域', amounts)
        self.assertEqual(table['columns'][0]['display_name'],'指标')
        self.assertNotIn('竞价消耗', amounts)
        self.assertEqual(amounts['标准推广'], '未知')
        self.assertEqual(amounts['全域赠款'], '未知')
        self.assertEqual(amounts['全域非赠款'], '未知')
        self.assertEqual(amounts['标准赠款'], '未知')
        self.assertEqual(amounts['标准非赠款'], '未知')
        for private in (employees.PERSON, '某企业', reports.AID, '某账户'):
            self.assertNotIn(private, raw)
        state = self.client.call(PATH)['daily_status']
        self.assertEqual((state['day'], state['status']), (YESTERDAY, 'accepted'))
        self.subscribe(day=False)
        self.subscribe()
        with patch.object(ad_monitor, 'summary', side_effect=AssertionError):
            self.assertFalse(job.run(NOW.replace(hour=23, minute=45)))
        self.assertEqual(self.cli.call_count, 2)

    def test_overlap_keeps_each_period_independent(self):
        self.subscribe(week=True, month=True)
        t = dt.datetime(2026, 6, 1, 9, 30, tzinfo=job.CN)
        days = {(t.date()-dt.timedelta(days=i)).isoformat():[reports.entry()] for i in range(1,32)}
        self.file.write_text(json.dumps(dict(version=1,agent_id=90,days=days)))
        self.cli.side_effect = [employees.IDENTITY, employees.RESPONSE]*3
        self.assertEqual(job.run(t), {'accepted':3})
        self.assertFalse(job.run(t))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM employee_sends').fetchone()[0], 3)
        self.assertEqual([json.loads(c.args[1])['header']['title']['content']
                          for c in self.cli.call_args_list[1::2]], list(job.TITLES.values()))

    def test_unknown_delivery_never_retries(self):
        self.subscribe()
        self.cli.side_effect = [employees.IDENTITY, TimeoutError()]
        self.assertEqual(job.run(NOW), {'unknown':1})
        self.assertFalse(job.run(NOW))
        self.assertEqual(self.client.call(PATH)['daily_status']['status'], 'unknown')
        self.assertEqual(self.cli.call_count, 2)

    def test_withdrawal_between_intent_and_handoff(self):
        self.subscribe()
        original = employee_delivery._outbound
        def withdraw(db, *args, **kwargs):
            db.execute('UPDATE period_subscriptions SET daily=0')
            return original(db, *args, **kwargs)
        with patch.object(employee_delivery, '_outbound', side_effect=withdraw):
            self.assertEqual(job.run(NOW), {'failed':1})
        self.cli.assert_not_called()

    def test_role_changed_unbound_or_disabled(self):
        self.subscribe()
        for key, value in [('ERP_EMPLOYEE_REPORTS','0'), ('ERP_DEMO','1'), ('ERP_EMPLOYEE_FEISHU_SEND','0'),
                           ('ERP_EMPLOYEE_FEISHU_TENANT_KEY','changed')]:
            with patch.dict(os.environ, {key:value}):
                self.assertFalse(job.run(NOW).get('accepted'))
        with self.db:
            self.db.execute("UPDATE erp_users SET role='viewer' WHERE id=1")
        self.assertFalse(job.run(NOW).get('accepted'))
        with self.db:
            self.db.execute('DELETE FROM employee_feishu_links WHERE user_id=1')
        self.assertFalse(job.run(NOW))
        self.cli.assert_not_called()

    def test_custom_slot_validation_legacy_and_timezone(self):
        self.assertEqual(self.client.call(PATH)['daily_time'], '09:30')
        for invalid in ('09:15', '9:30', '10:01', '23:59', '24:00', 945, None, ['09:30']):
            self.client.call(PATH, self.options(daily_time=invalid), expected=400)
        state = self.subscribe(daily_time='12:30')
        self.assertIn('12:30', state['daily_status']['message'])
        self.assertEqual(self.subscribe()['daily_time'], '12:30')
        legacy = self.options()
        del legacy['day']
        self.assertEqual(self.client.call(PATH,legacy)['daily_time'], '12:30')
        start = NOW.replace(minute=30).astimezone(dt.timezone.utc)
        self.assertFalse(job.run(start-dt.timedelta(seconds=1)))
        self.cli.assert_not_called()
        self.assertEqual(job.run(start), {'accepted':1})
        self.subscribe(daily_time='13:15')
        self.assertFalse(job.run(NOW.replace(hour=13)))
        self.assertEqual(self.cli.call_count,2)

    def test_latest_slot_preserves_weekly_and_expires(self):
        self.subscribe(daily_time='23:45',week=True)
        self.cli.side_effect=[employees.IDENTITY,employees.RESPONSE]*2
        self.assertEqual(job.run(NOW),{'accepted':1})
        self.assertIn('千川经营周报', self.cli.call_args.args[1])
        self.assertFalse(job.run(NOW.replace(hour=23, minute=44)))
        self.assertFalse(job.run(NOW.replace(hour=23, minute=46)))
        self.assertEqual(job.run(NOW.replace(hour=23,minute=45,second=10)),{'accepted':1})
        self.assertIn('千川消耗日报', self.cli.call_args.args[1])
        self.assertFalse(job.run(NOW.replace(hour=23,minute=45,second=30)))

    def test_partial_account_wait_and_fresh_day_delivery(self):
        self.subscribe(daily_time='12:15')
        feed = json.loads(self.file.read_text())
        feed['days'][YESTERDAY].append(reports.entry(aid=reports.BID,amount=None))
        self.file.write_text(json.dumps(feed))
        self.assertEqual(job.run(NOW), {'waiting':1})
        self.cli.assert_not_called()
        feed['days'][YESTERDAY][1] = reports.entry(aid=reports.BID,amount=0)
        self.file.write_text(json.dumps(feed))
        self.cli.side_effect = [employees.IDENTITY,employees.RESPONSE]*2
        self.assertEqual(job.run(NOW+dt.timedelta(minutes=15)), {'accepted':1})
        self.assertFalse(job.run(NOW+dt.timedelta(minutes=30)))
        tomorrow = NOW+dt.timedelta(days=1)
        with patch.object(ad_monitor,'_now',return_value=tomorrow):
            feed['days'][NOW.date().isoformat()] = [reports.entry()]
            self.file.write_text(json.dumps(feed))
            self.assertFalse(job.run(tomorrow-dt.timedelta(minutes=15)))
            self.assertEqual(job.run(tomorrow), {'accepted':1})
            self.assertFalse(job.run(tomorrow+dt.timedelta(minutes=15)))
        self.assertIn('2026-12-14',self.cli.call_args.args[1])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM employee_sends').fetchone()[0], 2)
