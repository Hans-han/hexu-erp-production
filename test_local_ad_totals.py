"""Local-only Fangzhou daily totals. No external API, account or real ledger."""
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ad_monitor
import ads
import live_compact_ads
import qc_spend
import trade
from qa import local_qc_reports as qc


DAY = '2026-12-27'
BEFORE = '2026-12-26'
NOW = datetime(2026,12,27,15,30,tzinfo=trade.TZ)
ADMIN = dict(role='admin',name='localadmin',ad_scoped=False)


def row(number=1, **changes):
    return dict(dict(advertiser_id=str(number),advertiser_name='本机测试',
                     company_id='11',customer='测试客户',mismatch=False,cost_cents=120,
                     local_fangzhou_day=DAY,standard_cents=0),**changes)


class LocalAdTotals(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.path=self.folder/'feed.json'
        env=patch.dict(os.environ,dict(ERP_LOCAL_CONTEXT='acceptance',
                       ERP_AGENT_FILE=str(self.path)),clear=True)
        env.start()
        self.addCleanup(env.stop)
        clock=patch.object(ad_monitor,'_now',return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        ads.init(self.db)
        ad_monitor.init(self.db)

    def monitor(self,who=ADMIN):
        return ad_monitor.handle(self.db,who,'GET',dict(kind='monitor',day=DAY))

    def save(self,days):
        self.path.write_text(json.dumps(dict(version=1,days=days)))

    def test_compact_history_and_127_current_accounts_in_merged_feed(self):
        data=dict(source='qianchuan_agent',days={BEFORE:[['1','本机测试','11','测试客户',25,False]]})
        old=qc._feed(json.dumps(data).encode(),BEFORE,DAY)
        old['days'][DAY]=[row(i,local_live_cents=i,local_goods_cents=120-i,cost_cents=120)
                          for i in range(1,121)]+[row(i,cost_cents=0) for i in range(121,128)]
        self.save(old['days'])
        result=self.monitor()
        self.assertFalse(result['editable'])
        current=[item['today'] for item in result['rows']]
        self.assertEqual(len(current),127)
        self.assertTrue(all(item['standard_official'] and item['standard_cents']==0 for item in current))
        self.assertEqual(sum(item['promotion_cents'] for item in current),120*120)
        self.assertEqual(ad_monitor._totals(current)['standard_cents'],0)
        for item in current:
            self.assertEqual(item['company_id'],'11')
            self.assertEqual(item['promotion_cents'],item['total_cents'])
            for field in ('standard_grant_cents','standard_non_grant_cents','grant_cents',
                          'non_grant_cents','bid_cents','bid_grant_cents','first_bps','quality_bps'):
                self.assertIsNone(item[field])
        previous=next(item['latest'] for item in result['rows'] if item['account_id']=='1')
        self.assertEqual(previous['total_cents'],25)
        self.assertIsNone(previous['standard_cents'])
        self.assertIsNone(previous['promotion_cents'])
        compact=live_compact_ads.read(ADMIN,False)
        self.assertEqual(len(compact['days'][DAY][0]),6)
        self.assertEqual(compact['days'][DAY][0][4],120)

    def test_standard_updates_promotion_only_for_matching_day(self):
        self.save({DAY:[row(standard_cents=40,live_cents=100,goods_cents=20)],
                   BEFORE:[row(standard_cents=75,local_fangzhou_day=BEFORE)]})
        account=self.monitor()['rows'][0]
        self.assertEqual(account['today']['promotion_cents'],160)
        self.assertEqual(account['latest']['promotion_cents'],195)
        self.assertIsNone(account['today']['standard_non_grant_cents'])
        self.assertIsNone(account['today']['first_cents'])
        self.assertIsNone(account['today']['quality_cents'])
        missing=row()
        del missing['local_fangzhou_day']
        self.assertEqual(qc_spend.daily_promotion(missing,DAY),{})
        self.assertEqual(qc_spend.daily_promotion(row(),BEFORE),{})
        for change in (dict(standard_cents=True),dict(standard_cents=None),dict(standard_cents=-1),
                       dict(standard_cents=1.5),dict(standard_cents=2**53-1),
                       dict(cost_cents=None),dict(cost_cents=True),dict(mismatch=True),
                       dict(local_live_cents=119),dict(local_live_cents=1,local_goods_cents=118),
                       dict(live_cents=120),dict(live_cents=10,goods_cents=30),
                       dict(live_cents=0,goods_cents=120,local_live_cents=10,local_goods_cents=110),
                       dict(promotion_issue='daily_mismatch'),dict(promotion_day=BEFORE)):
            with self.subTest(change=change):
                self.assertEqual(qc_spend.daily_promotion(row(**change),DAY),{})

    def test_no_other_runtime_uses_local_totals_or_changes_normal_api_logic(self):
        official=dict(promotion_day=DAY,promotion_source='qianchuan_standard_api',standard_cents=230)
        for context,suite in (('acceptance','1'),('','1'),('reports','0'),('','0')):
            with self.subTest(context=context,suite=suite),patch.dict(os.environ,
                    ERP_LOCAL_CONTEXT=context,ERP_FULL_SUITE=suite):
                self.assertEqual(qc_spend.daily_promotion(row(),DAY),{})
                self.assertEqual(qc_spend.daily_promotion(official,DAY)['standard'],230)
        self.assertEqual(qc_spend.daily_promotion(official,DAY)['standard'],230)

    def test_no_old_or_manual_split_injection(self):
        item=row(local_fangzhou_day=BEFORE,bid_cents=8,bid_grant_cents=5,
                 monitor_observed_at=NOW.isoformat(),roi2_grant_cents=10,roi2_non_grant_cents=110,
                 bill_grant_mf=20,bill_non_grant_mf=120,standard_grant_cents=0,standard_non_grant_cents=0)
        manual=dict(company_id='11',cost_cents=120,grant_cents=60,standard_cents=0,standard_grant_cents=0)
        daily=ad_monitor._details(item,manual,BEFORE,NOW)
        self.assertEqual(daily['standard_cents'],0)
        for field in ('grant_cents','standard_grant_cents','standard_non_grant_cents',
                      'bid_cents','bill_grant_mf','bill_non_grant_mf','non_grant_cents'):
            self.assertIsNone(daily[field])

    def test_permissions_unchanged(self):
        self.save({DAY:[row()]})
        for role,scoped in (('sales',False),('customer',False),('admin',True),('viewer',True)):
            with self.subTest(role=role,scoped=scoped),self.assertRaises(PermissionError):
                self.monitor(dict(ADMIN,role=role,ad_scoped=scoped))
