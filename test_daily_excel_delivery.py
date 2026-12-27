"""Exercise subscription, clock, permission rechecks, XLSX upload and private messages offline."""
import base64
import datetime as dt
import json
import os
import unittest
from unittest.mock import patch

import ad_monitor
import employee_delivery
import employee_managed as managed
import period_delivery as job
import qc_daily_excel
import test_daily_delivery as daily
import test_employee_delivery as fx
import test_employee_file_relay as relay

DUE = daily.NOW.replace(hour=9, minute=30)


class ExcelSchedule(unittest.TestCase):
    login = daily.DailyDelivery.login
    options = daily.DailyDelivery.options
    subscribe = daily.DailyDelivery.subscribe

    def setUp(self):
        daily.DailyDelivery.setUp(self)
        os.environ['ERP_EMPLOYEE_MANAGED'] = '1'
        state = self.file.with_name('app.json')
        state.write_text(json.dumps(dict(app_id=fx.APP, tenant_key=fx.TENANT, app_secret='test-secret')))
        config = patch.object(managed, 'STATE', state)
        config.start()
        self.addCleanup(config.stop)
        self.rpc.side_effect = lambda _, payload: managed.dispatch(payload)
        mock = patch('http.client.HTTPSConnection')
        self.tls = mock.start()
        self.addCleanup(mock.stop)
        self.token = relay.response(dict(code=0, tenant_access_token='synthetic'))
        self.upload = relay.response(dict(code=0, data=dict(file_key='file_test')))
        self.accept = relay.response(dict(code=0, data=dict(message_id='om_accepted')))
        self.tls.return_value.getresponse.side_effect = [self.token, self.accept, self.token, self.upload, self.accept]

    def state(self):
        return self.client.call(daily.PATH)

    def test_daily_once_to_same_employee_with_independent_receipts(self):
        self.assertFalse(self.state()['excel'])
        self.assertTrue(self.state()['excel_available'])
        self.assertTrue(self.subscribe(excel=True)['excel'])
        self.assertEqual(job.run(DUE - dt.timedelta(minutes=1)), {})
        self.tls.assert_not_called()
        with patch.object(ad_monitor, '_load', wraps=ad_monitor._load) as load:
            self.assertEqual(job.run(DUE.astimezone(dt.timezone.utc)), {'accepted':2})
            self.assertEqual(load.call_count, 1)
            self.assertEqual(job.run(DUE + dt.timedelta(minutes=15)), {})
            self.assertEqual(load.call_count, 1)
        requests = self.tls.return_value.request.call_args_list
        sent = [json.loads(c.kwargs['body']) for c in requests if '/im/v1/messages?' in c.args[1]]
        self.assertEqual([(r['msg_type'],r['receive_id']) for r in sent],
                         [('interactive',fx.PERSON),('file',fx.PERSON)])
        self.assertNotEqual(sent[0]['uuid'], sent[1]['uuid'])
        self.assertEqual(json.loads(sent[1]['content']), dict(file_key='file_test'))
        upload, = [c.kwargs['body'] for c in requests if c.args[1].endswith('/im/v1/files')]
        self.assertIn('千川日耗-2026-12-13.xlsx'.encode(), upload)
        data, = [c.args[1] for c in self.rpc.call_args_list if c.args[1]['action']=='daily_xlsx']
        self.assertIn(base64.b64decode(data['workbook']), upload)
        self.assertNotIn(data['workbook'][:100], '\n'.join(self.db.iterdump()))
        self.assertEqual([(r['kind'],r['status']) for r in self.state()['receipts']],
                         [('day','accepted'),('excel','accepted')])
        self.subscribe(excel=False)
        self.subscribe(excel=True)
        self.assertEqual(job.run(daily.NOW), {})
        self.cli.assert_not_called()

    def test_default_old_clients_and_unbind(self):
        for opts in [dict(excel=1),dict(excel=True, day=False),dict(excel=True, open_id='ou_other'),
                     dict(excel=True, workbook='external')]:
            self.client.call(daily.PATH, self.options(**opts), expected=400)
        self.assertFalse(self.subscribe()['excel'])
        self.subscribe(excel=True)
        self.assertTrue(self.subscribe()['excel'])
        self.assertFalse(self.subscribe(day=False)['excel'])
        self.assertFalse(self.subscribe()['excel'])
        self.subscribe(excel=True)
        with self.db:
            self.db.execute('DELETE FROM employee_feishu_links WHERE user_id=1')
        self.assertFalse(self.db.execute('SELECT * FROM daily_excel_subscriptions').fetchall())
        self.assertFalse(job.run(DUE))
        self.tls.assert_not_called()

    def test_only_summary_or_unmanaged_cannot_opt_in(self):
        with patch.dict(os.environ, ERP_EMPLOYEE_MANAGED='0'):
            self.assertFalse(self.state()['excel_available'])
            self.client.call(daily.PATH, self.options(excel=True), expected=403)
        self.subscribe(excel=True)
        with patch.object(job, '_can_excel', return_value=False):
            self.assertFalse(self.state()['excel_available'])
            self.client.call(daily.PATH, self.options(excel=True), expected=403)
            self.assertEqual(job.run(DUE), {'accepted':1,'blocked':1})
            self.assertFalse(self.subscribe(excel=False)['excel'])
        self.assertEqual(job.run(daily.NOW), {})
        self.assertEqual(self.tls.call_count,2)

    def test_aggregate_only_employee_cannot_request_a_file(self):
        with self.db:
            self.db.execute("UPDATE erp_users SET role='editor' WHERE id=2")
            self.db.execute("INSERT OR REPLACE INTO erp_job_roles VALUES(2,'finance')")
        with patch.dict(os.environ, ERP_EMPLOYEE_SUMMARY_USERS='second'):
            staff = self.login('second')
            status = staff.call(daily.PATH)
            self.assertFalse(status['excel_available'])
            data = dict(week=False, day=True, month=False, confirm=True, revision=status['revision'],
                        binding=status['binding'])
            staff.call(daily.PATH, dict(data, excel=True), expected=403)
            staff.call(daily.PATH, data)
            self.assertEqual(job.run(DUE), {'accepted':1})
        self.assertEqual(self.tls.call_count, 2)
        self.assertFalse(self.db.execute('SELECT * FROM daily_excel_subscriptions').fetchall())

    def test_delayed_real_zero_custom_time(self):
        self.subscribe(excel=True, daily_time='10:45')
        feed = json.loads(self.file.read_text())
        rows = feed['days'].pop(daily.YESTERDAY)
        self.file.write_text(json.dumps(feed))
        self.assertEqual(job.run(DUE), {})
        self.assertEqual(job.run(DUE.replace(hour=10, minute=45)), {'waiting':2})
        self.tls.assert_not_called()
        rows[0]['cost_cents'] = 0
        feed['days'][daily.YESTERDAY] = rows
        self.file.write_text(json.dumps(feed))
        self.assertEqual(job.run(daily.NOW), {'accepted':2})

    def test_optional_daily_requirements_hold_both_outputs_until_covered(self):
        self.subscribe(excel=True)
        os.environ.update(ERP_QC_DAILY_REQUIRE='standard,materials',
                          ERP_QC_DAILY_REQUIRE_USERS='staff')
        self.assertEqual(job.run(DUE), {'waiting':2})
        feed = json.loads(self.file.read_text())
        row = feed['days'][daily.YESTERDAY][0]
        row.update(promotion_day=daily.YESTERDAY,promotion_source='qianchuan_standard_api',
                   standard_cents=0)
        self.file.write_text(json.dumps(feed))
        self.assertEqual(job.run(DUE+dt.timedelta(minutes=15)), {'waiting':2})
        self.tls.assert_not_called()
        self.assertFalse(self.db.execute('SELECT 1 FROM employee_sends').fetchall())
        # Zero in both verified channels is sufficient. Missing data never was.
        row['cost_cents'] = 0
        self.file.write_text(json.dumps(feed))
        self.assertEqual(job.run(DUE+dt.timedelta(minutes=30)), {'accepted':2})
        self.assertFalse(job.run(daily.NOW))
        self.assertEqual(self.tls.call_count,5)

    def test_optional_guard_does_not_hold_an_unrelated_recipient(self):
        self.subscribe(excel=True)
        os.environ.update(ERP_QC_DAILY_REQUIRE='standard,full_video',
                          ERP_QC_DAILY_REQUIRE_USERS='second')
        self.assertEqual(job.run(DUE), {'accepted':2})
        with self.assertRaises(ValueError):
            with patch.dict(os.environ,ERP_QC_DAILY_REQUIRE='typo'):
                job._daily_ready(dict(total_cents=1),dict(name='second'))

    def test_late_materials_unlock_verified_127_account_report_once(self):
        import agent_feed
        import qc_material_collect as video
        from test_agent_feed import _bid
        from test_qc_material_collect import Provider

        self.subscribe(excel=True)
        os.environ.update(ERP_QC_DAILY_REQUIRE='standard,full_video,materials',
                          ERP_QC_MATERIAL_FILE=str(self.file.with_name('video.json')))
        ids = [str(180000000000000001+i) for i in range(127)]
        bids = [dict(_bid(aid,10,20000,10000,15000,5000,agent_id=90),
                     standard_cents=0,standard_day=daily.YESTERDAY) for aid in ids]
        source = agent_feed.project([dict(day=daily.YESTERDAY,agent_id=90,bids=bids,bills=[])],90)
        self.file.write_text(json.dumps(source))
        self.assertEqual(job.run(DUE), {'waiting':2})
        self.tls.assert_not_called()
        config = dict(agent_id='90',advertiser_ids=ids,require_all=True,max_requests=1200)
        with patch.object(video,'datetime') as clock:
            clock.now.return_value = DUE
            result = video.run_schedule(config,source,day=daily.YESTERDAY,enabled=True,get=Provider())
        self.assertEqual(result['days'][0]['verified'],127)
        self.assertEqual(job.run(DUE+dt.timedelta(minutes=15)), {'accepted':2})
        self.assertEqual(job.run(DUE+dt.timedelta(minutes=30)), {})
        self.assertEqual(self.tls.call_count,5)
        payload = json.loads(next(c.kwargs['body'] for c in self.tls.return_value.request.call_args_list
                                  if '/im/v1/messages?' in c.args[1]))
        self.assertIn('55.50%', payload['content'])
        self.assertIn('49.99%', payload['content'])

    def test_no_duplicate_card_if_upload_rejected(self):
        self.subscribe(excel=True)
        self.tls.return_value.getresponse.side_effect = [self.token,self.accept,self.token,
                                                           relay.response(dict(code=99991672),400)]
        self.assertEqual(job.run(DUE), {'accepted':1,'failed':1})
        self.assertEqual(job.run(daily.NOW), {})
        state = self.state()
        self.assertEqual(state['daily_status']['status'],'accepted')
        self.assertIn('文件上传',state['receipts'][1]['message'])
        self.assertEqual(self.tls.call_count,4)

    def test_matching_legacy_card_allows_later_attachment_without_resending(self):
        self.subscribe()
        current = job.card
        with patch.object(job,'card',side_effect=lambda summary: current(summary,legacy_day_comparison=True)):
            self.assertEqual(job.run(DUE), {'accepted':1})
        self.subscribe(excel=True)
        self.assertEqual(job.run(daily.NOW), {'accepted':1})
        self.assertEqual([(r['kind'],r['status']) for r in self.state()['receipts']],
                         [('day','accepted'),('excel','accepted')])
        sends=[c for c in self.tls.return_value.request.call_args_list if '/im/v1/messages?' in c.args[1]]
        self.assertEqual(len(sends),2)

    def test_changed_feed_after_card_suppresses_late_file(self):
        self.subscribe()
        self.assertEqual(job.run(DUE), {'accepted':1})
        self.subscribe(excel=True)
        before = self.file.read_text()
        feed = json.loads(before)
        feed['days'][daily.YESTERDAY][0]['cost_cents'] += 1
        self.file.write_text(json.dumps(feed))
        self.assertEqual(job.run(daily.NOW), {'changed':1})
        self.assertIn('与已发日报不一致', self.state()['receipts'][1]['message'])
        self.assertEqual(self.tls.call_count, 2)
        self.file.write_text(before)
        self.assertEqual(job.run(daily.NOW), {'accepted':1})

    def test_report_error_does_not_break_summary(self):
        self.subscribe(excel=True)
        with patch.object(qc_daily_excel, 'from_snapshot', side_effect=ValueError):
            self.assertEqual(job.run(DUE), {'accepted':1,'unavailable':1})
        self.assertEqual(job.run(daily.NOW), {'accepted':1})
        self.assertEqual(self.tls.call_count,5)

    def test_withdraw_during_generation(self):
        self.subscribe(excel=True)
        original = employee_delivery._daily_file
        def withdraw(db, *args, **kwargs):
            db.execute('DELETE FROM daily_excel_subscriptions')
            return original(db, *args, **kwargs)
        with patch.object(employee_delivery, '_daily_file', side_effect=withdraw):
            self.assertEqual(job.run(DUE), {'accepted':1,'failed':1})
        self.assertEqual(self.tls.call_count,2)
        self.assertFalse(self.state()['excel'])
