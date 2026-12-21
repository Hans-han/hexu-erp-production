"""Offline opt-in, send and revoke with real employee sessions and an in-memory bot."""
import datetime as dt
import json
import os
import re
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import employee_feishu as links
import period_delivery as job
import test_business_desks as fixture
import test_employee_delivery as employees
import test_daily_delivery as daily
from test_daily_delivery import NOW, PATH, reports


class ReceiptChecks(unittest.TestCase):
    login = fixture.Desks.login
    options = daily.DailyDelivery.options
    subscribe = daily.DailyDelivery.subscribe
    setUp = daily.DailyDelivery.setUp

    def account(self, name):
        return next(m for m in self.client.call('/api/staff')['rows'] if m['name']==name)

    def test_personal_scan_schedule_receive_and_disable(self):
        with self.db:
            self.db.execute("UPDATE erp_users SET role='editor' WHERE id=2")
            self.db.execute("INSERT INTO erp_job_roles VALUES(2,'operations')")
        user = self.login('second')
        user.call('/api/staff', expected=403)
        user.call(PATH, expected=403)
        user.call(links.API,dict(action='unbind'))
        self.login('preview').call(links.API,dict(action='start'),expected=403)
        os.environ['ERP_EMPLOYEE_SUMMARY_USERS']='second'
        self.assertEqual(self.account('second')['account']['delivery']['label'],'待个人绑定')
        qr = user.call(links.API, dict(action='start'))['url']
        phone = dict(REQUEST_METHOD='GET',HTTP_HOST='127.0.0.1',PATH_INFO=links.START,
                     QUERY_STRING=urlsplit(qr).query)
        code, _, _, headers = links.endpoint(phone)
        self.assertEqual(code,303)
        state = parse_qs(urlsplit(dict(headers)['Location']).query)['state'][0]
        phone.update(HTTP_COOKIE=dict(headers)['Set-Cookie'].split(';')[0],
                     PATH_INFO=links.CALLBACK, QUERY_STRING='code=simulation&state='+state)
        mock_identity = dict(tenant_key=employees.TENANT,open_id='ou_private_fixture',name='模拟员工')
        with patch.object(links,'_identity',return_value=mock_identity):
            code, page, _, _ = links.endpoint(phone)
        self.assertEqual(code,200)
        confirm = user.call(links.API)['confirmation']
        digits = re.search(r'>([0-9]{6})</strong>',page.decode())[1]
        self.assertTrue(user.call(links.API,dict(action='confirm',confirmation=confirm,match_code=digits))['bound'])
        self.assertEqual(self.account('second')['account']['delivery']['label'],'未订阅')
        old = user.call(PATH)
        user.call(PATH,dict(day=True,week=False,month=False,revision=old['revision'],
                            binding=old['binding'],confirm=True))
        self.assertEqual(job.run(NOW),dict(accepted=1))
        self.assertIn('ou_private_fixture',self.cli.call_args.args[0])
        self.assertFalse(job.run(NOW))
        self.assertEqual(self.cli.call_count,2)
        receipt = user.call(PATH)['receipts']
        self.assertEqual(receipt[0]['status'],'accepted')
        self.assertEqual(self.client.call(PATH)['receipts'],[])
        staff = self.account('second')
        self.assertNotIn('ou_private_fixture',str(staff))
        self.assertEqual(staff['account']['delivery']['receipts'],receipt)
        self.assertFalse(staff['account']['delivery']['alert'])
        self.client.call('/api/staff/status',dict(username='second',enabled=False,expected_version=staff['version']))
        user.call(PATH,expected=401)
        after=self.account('second')['account']
        self.assertFalse(after['bound'] or after['daily'] or after['delivery']['receipts'])
        self.assertEqual(after['delivery']['label'],'已停用')
        self.assertFalse(self.db.execute('SELECT 1 FROM employee_report_checks').fetchone())
        self.assertFalse(job.run(NOW+job.ONE))
        self.assertEqual(self.cli.call_count,2)

    def test_weekly_monthly_handoff_after_message_log_expires(self):
        when = dt.datetime(2026,6,1,10,30,tzinfo=job.CN)
        days = {(when.date()-dt.timedelta(days=i)).isoformat():[reports.entry()] for i in range(1,32)}
        self.file.write_text(json.dumps(dict(version=1,agent_id=90,days=days)))
        self.subscribe(day=False,week=True,month=True)
        self.cli.side_effect = [employees.IDENTITY,employees.RESPONSE]*2
        self.assertEqual(job.run(when),dict(accepted=2))
        with self.db:
            self.db.execute('DELETE FROM employee_sends')
        with patch.object(job,'_now',return_value=when+dt.timedelta(days=14)):
            week,month=self.client.call(PATH)['receipts']
            self.assertEqual(week['status'],'waiting')
            self.assertEqual((month['day'],month['end'],month['status']),('2026-05-01','2026-05-31','accepted'))
        self.client.call(links.API,dict(action='unbind'))
        self.assertFalse(self.db.execute('SELECT 1 FROM employee_report_checks').fetchone())

    def test_unconfirmed_and_failed_are_private_and_never_resent(self):
        self.subscribe(week=True)
        self.rpc.side_effect=[dict(status='failed'),dict(status='unknown')]
        self.assertEqual(job.run(NOW),dict(failed=1,unknown=1))
        self.assertFalse(job.run(NOW))
        details = self.account('staff')['account']['delivery']
        self.assertTrue(details['alert'])
        self.assertEqual([r['status'] for r in details['receipts']],['failed','unknown'])
        self.assertFalse(self.account('second')['account']['delivery']['receipts'])
        self.assertEqual(self.rpc.call_count,2)

    def test_waiting_for_missing_report_and_recovery(self):
        self.subscribe()
        feed = self.file.read_text()
        missing = json.loads(feed)
        del missing['days']['2026-12-13']
        self.file.write_text(json.dumps(missing))
        self.assertEqual(job.run(NOW),dict(waiting=1))
        self.assertIn('报齐',self.client.call(PATH)['receipts'][0]['message'])
        self.file.write_text(feed)
        self.assertEqual(job.run(NOW+dt.timedelta(minutes=15)),dict(accepted=1))
        self.assertEqual(self.client.call(PATH)['receipts'][0]['status'],'accepted')

    def test_subscription_after_due_date_not_a_failed_delivery(self):
        latest = self.subscribe(day=False,month=True)['receipts'][0]
        self.assertEqual(latest['status'],'waiting')
        self.assertIn('下期',latest['message'])
        self.assertFalse(self.account('staff')['account']['delivery']['alert'])
        self.cli.assert_not_called()
