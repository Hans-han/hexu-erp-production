"""Exercise the actual session, HTTP, audit, role and private delivery boundaries."""
import datetime as dt
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import ad_monitor
import business_desks as api
import period_delivery as delivery
import test_ad_monitor as reports
import test_employee_delivery as employees
from qa.accept_http import HTTP


class Desks(unittest.TestCase):
    login = employees.EmployeeDelivery.login

    def setUp(self):
        employees.EmployeeDelivery.setUp(self)
        path = Path(os.environ['ERP_DB']).with_name('source.json')
        os.environ.update(ERP_AGENT_FILE=str(path), ERP_AGENT_READER='preview', ERP_REBATE_AGENT_ID='90',
                          ERP_EMPLOYEE_REPORTS='1')
        days = {(reports.NOW.date()-dt.timedelta(days=i)).isoformat():[reports.entry()] for i in range(1,8)}
        path.write_text(json.dumps(dict(version=1,agent_id=90,days=days)))
        clock = patch.object(ad_monitor,'_now',return_value=reports.NOW)
        clock.start()
        self.addCleanup(clock.stop)
        with self.db:
            self.db.execute("INSERT INTO erp_users SELECT 3,'preview',password_hash,'viewer' FROM erp_users WHERE id=2")

    def test_session(self):
        fresh = HTTP('pair')
        self.addCleanup(fresh.close)
        preview = self.login('preview')
        self.assertEqual(set(self.client.call('/api/session')['desk_access']),api.PATHS)
        self.assertEqual(preview.call('/api/session')['desk_writes'],[])
        for path in api.PATHS:
            fresh.call(path,expected=401)
            preview.call(path,{},expected=403)
            if path != api.SUBSCRIPTIONS:
                preview.call(path)
            else:
                preview.call(path,expected=403)
            self.client.call(path,{},use_csrf=False,expected=403)
        self.client.call(api.MONITOR+'?day=1&day=2',expected=400)
        self.client.call(api.MONITOR,reports.balance())
        self.assertTrue(preview.call(api.MONITOR)['rows'][0]['alert'])
        self.client.call(api.MONITOR,reports.balance(),expected=409)
        before = self.client.call(api.SALES)
        self.client.call(api.SALES,dict(action='rate',platform='自营',bps=230,version=before['version']))
        self.assertEqual(self.client.call(api.SALES)['rates'][0]['bps'],230)
        self.assertNotIn('rates',preview.call(api.SALES))

    def test_subscription_bound_to_one_employee(self):
        path = api.SUBSCRIPTIONS
        current = self.client.call(path)
        opt = dict(week=True,month=False,revision=0,binding=current['binding'],confirm=True)
        self.assertTrue(self.client.call(path,opt)['week'])
        self.client.call(path,opt,expected=409)
        self.assertFalse(delivery.run(reports.NOW.replace(hour=9,minute=29)))
        self.assertEqual(delivery.run(reports.NOW),{'accepted':1})
        self.assertEqual(self.cli.call_count,2)
        self.assertIn(employees.PERSON,self.cli.call_args.args[0])
        self.assertIn('千川经营周报',self.cli.call_args.args[1])
        self.assertFalse(delivery.run(reports.NOW))
        with self.db:
            self.db.execute('DELETE FROM employee_feishu_links WHERE user_id=1')
        self.assertFalse(self.db.execute('SELECT 1 FROM period_subscriptions').fetchall())
        self.client.call(path,expected=403)

    def test_calendar_and_revocation(self):
        path = api.SUBSCRIPTIONS
        t = dt.datetime(2026,6,1,1,30,tzinfo=dt.timezone.utc)
        self.assertEqual(delivery.due(t), ['day','week','month'])
        self.assertEqual(delivery.due(t+dt.timedelta(days=1)), ['day'])
        current=self.client.call(path)
        self.client.call(path,dict(week=True,month=True,revision=0,binding=current['binding'],confirm=True))
        os.environ.pop('ERP_AGENT_FILE')
        self.assertFalse(delivery.run(reports.NOW).get('accepted'))
        self.client.call(path,expected=403)
        self.cli.assert_not_called()

    def test_job_boundaries(self):
        for uid, role in enumerate(('operations','editor','finance'),start=4):
            with self.db:
                self.db.execute("INSERT INTO erp_users SELECT ?,?,password_hash,'editor' FROM erp_users WHERE id=2",(uid,'employee'+str(uid)))
                if role!='editor':
                    self.db.execute('INSERT INTO erp_job_roles VALUES(?,?)',(uid,role))
            user=self.login('employee'+str(uid))
            self.assertEqual(set(user.call('/api/session')['desk_writes']),{api.SALES,api.COLLECTION})
            user.call(api.MONITOR, expected=403)
            user.call(api.SUBSCRIPTIONS, expected=403)
            user.call(api.SALES+'?view=source&until=2026-12-14')
            data=user.call(api.SALES)
            self.assertEqual(data['rights']['finance'],role=='finance')
            user.call(api.SALES,dict(action='rate',platform='销货平台',bps=250,version=data['version']),
                      expected=200 if role=='finance' else 403)
            if role!='finance':
                user.call(api.SALES,dict(action='invoice',version=data['version']),expected=403)
                user.call(api.COLLECTION,dict(action='collect'),expected=403)
