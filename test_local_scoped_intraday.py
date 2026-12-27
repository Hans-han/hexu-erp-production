"""Local scoped ads intraday projection stays independent from the settled ledger."""
from datetime import date
import os
import sqlite3
import unittest
from unittest.mock import patch

import ads
import agent_read
from qa import local_scoped_ads as scoped
import staff_scope


class ScopedIntraday(unittest.TestCase):
    day='2025-03-02'

    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        staff_scope.init(self.db)
        self.db.executescript("""
          CREATE TABLE ad_accounts(account_id TEXT,client TEXT,product TEXT,start_date TEXT);
          INSERT INTO ad_accounts VALUES ('111','甲','巨量千川','2025-03-01'),('222','乙','巨量千川','2025-03-01'),
                                         ('333','甲','巨量千川','2025-03-01');
          INSERT INTO staff_ad_scopes VALUES(1,1,1),(2,1,1);
          INSERT INTO staff_ad_grants VALUES(1,'甲','111'),(2,'乙',NULL);
        """)
        rows=[dict(advertiser_id=k,advertiser_name='账户',company_id='111' if c=='甲' else k,customer=c,mismatch=False,
                   live_cents=3,goods_cents=7,standard_cents=price,cost_cents=10,local_fangzhou_day=self.day)
              for k,c,price in [('111','甲',45),('222','乙',90),('333','甲',5600)]]
        self.feed=dict(version=1,days={self.day:rows,'2025-03-01':[r.copy() for r in rows]},
                       local_export_times={self.day:dict(observed_from=self.day+'T10:45:00+08:00',
                                                         observed_to=self.day+'T10:47:00+08:00')})
        for mocked in (patch.object(ads,'today',return_value=date.fromisoformat(self.day)),
                       patch.object(agent_read,'load',return_value=self.feed),
                       patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_FULL_SUITE='0',
                                  ERP_AGENT_FILE='/tmp/.qc-test', ERP_JKY_ORDERS_FILE='/tmp/orders-partial.sqlite3')):
            mocked.start()
            self.addCleanup(mocked.stop)

    def test_scoped(self):
        for uid,account,total in [(1,'111',55),(2,'222',100)]:
            result=scoped.read(self.db,uid,self.day)
            self.assertEqual((result['report_state'],result['rows']),('open_day',[]))
            rows=result['intraday']['rows']
            self.assertEqual([(r['account_id'],r['total_cents']) for r in rows],[(account,total)])
            self.assertNotIn('month_cents',rows[0])
            prior=scoped.read(self.db,uid,'2025-03-01')
            self.assertNotIn('intraday',prior)
            self.assertEqual(prior['rows'][0]['month_cents'],10)
        with self.assertRaises(PermissionError):
            scoped.read(self.db,3,self.day)

    def test_incomplete(self):
        def missing():
            self.assertNotIn('intraday',scoped.read(self.db,1,self.day))
        with patch.dict(os.environ,ERP_FULL_SUITE='1'):
            missing()
        with patch.dict(os.environ,ERP_AGENT_FILE='/tmp/raw.json'):
            missing()
        self.assertNotIn('intraday',scoped.read(self.db,1,'2025-03-03'))
        with patch.dict(self.feed['local_export_times'],{},clear=True):
            missing()
        with patch.dict(self.feed['days']['2025-03-01'][0],customer='变更'):
            missing()
        for k,v in [('mismatch',True),('standard_cents',None),('goods_cents',9),
                    ('standard_cents',False),('local_fangzhou_day','2025-03-01')]:
            with patch.dict(self.feed['days'][self.day][0],{k:v}):
                missing()
        self.db.execute('DELETE FROM staff_ad_grants')
        missing()
