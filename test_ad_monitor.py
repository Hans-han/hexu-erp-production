"""Isolated day, amount and source boundaries for account monitoring."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import ad_monitor as desk
import ads
import advertiser_sync
import agent_feed
import trade

NOW = datetime(2026, 12, 14, 12, 15, tzinfo=trade.TZ)
DAY = '2026-12-14'
ADMIN = dict(name='owner', role='admin', ad_scoped=False)
VIEW = dict(name='preview', role='viewer', ad_scoped=False)
AID = '190000000000987654'
BID = '190000000000987655'


def entry(aid=AID, amount=10000000):
    return dict(advertiser_id=aid, customer='某企业', advertiser_name='某账户', company_id='34',
                cost_cents=amount, bid_cents=11000000, bid_grant_cents=5600, mismatch=False)


def balance(**changes):
    return dict(dict(action='balance', account_id=AID, company_id='34', day=DAY, time='12:00',
                     reference='独立账户后台日结单', balance='199999.99', version=0), **changes)


def split(**changes):
    return dict(dict(action='split', account_id=AID, company_id='34', day='2026-12-13',
                     cost_cents=10000000, grant='105.70', standard='18.34', version=0,
                     reference='正式推广明细'), **changes)


class AdMonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'days.json'
        self.days = {(NOW.date() - timedelta(days=n)).isoformat(): [entry(),entry(BID)] for n in range(1,8)}
        env = patch.dict(os.environ, dict(ERP_AGENT_FILE=str(self.path), ERP_AGENT_READER='preview',
                                         ERP_REBATE_AGENT_ID='90'), clear=True)
        env.start()
        self.addCleanup(env.stop)
        clock = patch.object(desk, '_now', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        ads.init(self.db)
        desk.init(self.db)
        self.db.commit()
        self.save()

    def save(self):
        self.path.write_text(json.dumps({'version':1,'agent_id':90,'days':self.days}))

    def report(self, who=VIEW, **args):
        return desk.handle(self.db, who, 'GET', args)

    def write(self, data, who=ADMIN):
        with self.db:
            return desk.handle(self.db, who, 'POST', data)

    def one(self, who=VIEW, **args):
        return next(r for r in self.report(who, **args)['rows'] if r['account_id'] == AID)

    def test_local_daily_reads_exactly_one_closed_date(self):
        with patch.dict(os.environ, {'ERP_LOCAL_CONTEXT':'acceptance'}):
            day = self.report(ADMIN, kind='day')['summary']
            self.assertEqual((day['start'], day['end'], day['reported_days'], day['known_cents']),
                             ('2026-12-13','2026-12-13',1,20000000))
            with self.assertRaises(PermissionError):
                self.report(VIEW, kind='day')
            scoped = dict(ADMIN, ad_scoped=True)
            with self.assertRaises(PermissionError):
                self.report(scoped, kind='week_current')
            self.days.pop('2026-12-13')
            self.save()
            missing = self.report(ADMIN, kind='day')['summary']
            self.assertIsNone(missing['known_cents'])
            self.assertEqual(missing['missing_days'], ['2026-12-13'])
        with self.assertRaises(PermissionError):
            self.report(ADMIN, kind='day')

    def test_local_week_progress_monday_and_partial_week(self):
        with patch.dict(os.environ, {'ERP_LOCAL_CONTEXT':'acceptance'}):
            empty = self.report(ADMIN, kind='week_current')
            self.assertEqual(empty['summary']['days'], 0)
            self.assertEqual(empty['rows'], [])
            self.assertIsNone(empty['summary']['end'])
            self.days['2026-12-14'] = [entry(amount=0)]
            self.days['2026-12-16'] = [entry(amount=99)]
            self.save()
            with patch.object(desk, '_now', return_value=NOW+timedelta(days=3)):
                report = self.report(ADMIN, kind='week_current', day='2026-12-17')['summary']
            self.assertEqual((report['start'],report['end'],report['known_cents'],report['reported_days']),
                             ('2026-12-14','2026-12-16',99,2))
            self.assertEqual(report['missing_days'], ['2026-12-15'])
            self.assertIsNone(report['total_cents'])

    def test_two_accounts_strictly_below_and_no_wallet_sharing(self):
        self.write(balance())
        self.write(balance(account_id=BID, balance='200000'))
        a,b = self.report()['rows']
        self.assertEqual((a['avg_cents'], a['threshold_cents']), (10000000,20000000))
        self.assertIs(a['alert'], True)
        self.assertIs(b['alert'], False)
        self.assertEqual(b['balance_cents'], 20000000)
        self.assertNotIn('reference', json.dumps(self.report()))
        self.assertEqual(self.one(ADMIN)['balance_reference'], '独立账户后台日结单')
        self.assertEqual(self.db.execute('SELECT count(*) FROM ad_wallets').fetchone()[0],0)

    def test_rational_threshold_not_the_rounded_average(self):
        for r in self.days.values():
            r[0]['cost_cents'] = 0
        self.days['2026-12-12'][0]['cost_cents'] = 1
        self.save()
        self.write(balance(balance='0'))
        row = self.one()
        self.assertEqual((row['diff_cents'], row['avg_cents']), (-1,0))
        self.assertIs(row['alert'], True)
        self.days['2026-12-12'][0]['cost_cents'] = 0
        self.save()
        self.assertIs(self.one()['alert'], False)

    def test_stale_and_missing_never_report_sufficient(self):
        self.write(balance(time='08:14'))
        self.assertIsNone(self.one()['alert'])
        self.assertEqual(self.one()['status'],'余额过期')
        self.days['2026-12-12'][0]['cost_cents'] = None
        self.save()
        r = self.one()
        self.assertEqual(r['reported_days'],6)
        self.assertIsNone(r['diff_cents'])
        self.assertIsNone(r['avg_cents'])
        self.assertIsNone(self.report()['summary']['total_cents'])
        self.assertEqual(self.report()['summary']['known_cents'],130000000)
        self.days['2026-12-12'].pop(0)
        self.save()
        self.assertEqual(self.one()['missing'], ['2026-12-12'])
        self.assertIsNone(self.one()['alert'])

    def test_change_in_owner_or_mismatch_suppresses_warning(self):
        self.write(balance())
        self.days['2026-12-12'][0]['company_id'] = '908'
        self.save()
        row = self.one()
        self.assertIsNone(row['alert'])
        self.assertIsNone(row['diff_cents'])
        self.assertIsNone(row['avg_cents'])
        self.assertIsNone(row['threshold_cents'])
        self.assertTrue(row['changed'])
        self.assertEqual(row['total_cents'],70000000)
        self.days['2026-12-13'][0]['mismatch'] = True
        self.save()
        with self.assertRaises(ValueError):
            self.write(split())
        self.days[DAY] = [entry()]
        self.days[DAY][0]['company_id'] = '908'
        self.save()
        self.assertIsNone(self.one()['balance_cents'])

    def test_unassigned_amount_never_counted_as_verified_or_used_for_comparisons(self):
        for change in (dict(mismatch=True), dict(customer=''), dict(customer='不同名称')):
            self.days['2026-12-13'][0] = dict(entry(amount=3123), **change)
            self.save()
            row = self.one()
            self.assertTrue(row['mismatch'])
            self.assertEqual(row['customer'], '归属待核')
            self.assertEqual(row['pending_days'], ['2026-12-13'])
            self.assertEqual(row['pending_cents'], 3123)
            self.assertEqual(row['known_cents'], 60003123)
            self.assertEqual(self.report()['summary']['total_cents'], 130003123)
            self.assertIsNone(row['diff_cents'])
            self.assertIsNone(row['alert'])
            self.assertIsNone(row['avg_cents'])
            self.assertIsNone(row['threshold_cents'])
            self.assertFalse(self.one(ADMIN)['editable_split'])

    def test_channels_remain_independent_and_split_rechecked(self):
        self.write(split())
        x = self.one()['latest']
        self.assertEqual((x['total_cents'],x['grant_cents'],x['non_grant_cents'],x['standard_cents']),
                         (10000000,10570,9989430,1834))
        self.assertEqual(x['bid_grant_cents'],5600)
        self.assertEqual(x['bid_non_grant_cents'], x['bid_cents']-5600)
        self.assertIsNone(x['bill_grant_mf'])
        self.assertIsNone(self.one()['grant_cents'])
        self.days['2026-12-13'][0]['cost_cents'] += 5
        self.save()
        self.assertTrue(self.one()['obsolete'])
        self.assertIsNone(self.one()['latest']['non_grant_cents'])

    def test_official_full_domain_and_bid_balance_are_not_interchangeable(self):
        day = '2026-12-13'
        raw = dict(agent_id=90, advertiser_id=int(AID), advertiser_name='某账户', company_name='某企业',
                   company_id=34, stat_cost=450, roi2_cost=10000000, cash_cost=400, grant_cost=50,
                   yes_roi2_cost=10000000, yes_roi2_grant_cost=1200, yes_roi2_cash_cost=9998800,
                   total_balance_valid=500, monitor_observed_at=NOW.isoformat(timespec='seconds'))
        def capture(**changes):
            snap = dict(day=day,agent_id=90,bids=[dict(raw,**changes)],bills=[])
            self.days[day][0] = agent_feed.project([snap],90)['days'][day][0]
            self.save()
            return self.one()
        r = capture()
        self.assertEqual(r['latest']['grant_source'],'方舟昨日全域')
        self.assertEqual((r['latest']['grant_cents'],r['latest']['non_grant_cents']),(1200,9998800))
        self.assertEqual(r['latest']['bid_balance_cents'],500)
        self.assertIsNone(r['alert'])
        self.assertIsNone(r['balance_cents'])
        self.assertIsNone(r['latest']['standard_cents'])
        with self.assertRaises(ValueError):
            self.write(split())
        self.write(split(grant=''))
        self.assertEqual(self.one()['latest']['standard_cents'],1834)
        self.assertEqual(self.one()['latest']['grant_cents'],1200)
        self.assertIsNone(capture(yes_roi2_cost=2)['latest']['grant_cents'])
        self.assertEqual(self.one()['split_issues'],{day:'sum_mismatch'})
        self.assertEqual(self.report()['summary']['split_issue_accounts'],1)
        self.assertEqual(capture(yes_roi2_cash_cost=1,yes_roi2_cost=1201)['latest']['roi2_split_issue'],'daily_mismatch')
        self.assertEqual(capture(roi2_split_issue='sum_mismatch')['latest']['roi2_split_issue'],'sum_mismatch')
        for stamp in ('2026-12-12T12:15:00+08:00','2026-12-14T12:16:00+08:00','invalid',None):
            r = capture(monitor_observed_at=stamp)
            self.assertIsNone(r['latest']['bid_balance_cents'])
            self.assertIsNone(r['latest']['grant_cents'])

    def test_period_scope_missing_empty_days_and_crossing_month(self):
        w = desk.summary(self.db,VIEW,'week',DAY)
        self.assertEqual((w['start'],w['end'],w['accounts'],w['total_cents']),
                         ('2026-12-07','2026-12-13',2,140000000))
        self.assertNotIn(AID,json.dumps(w))
        self.assertEqual(w['bid_grant_cents'],5600 * 14)
        self.assertEqual(w['bid_non_grant_cents'],(11000000-5600)*14)
        self.assertIsNone(w['grant_cents'])
        self.days['2026-12-11']=[]
        del self.days['2026-12-08']
        self.save()
        w = desk.summary(self.db,ADMIN,'week',DAY)
        self.assertEqual((w['reported_days'],w['missing_days']),(5,['2026-12-08','2026-12-11']))
        self.assertEqual(w['known_cents'],100000000)
        self.assertIsNone(w['total_cents'])
        m = desk.summary(self.db,ADMIN,'month','2024-03-01')
        self.assertEqual((m['start'],m['end'],m['days']),('2024-02-01','2024-02-29',29))
        self.assertIsNone(m['known_cents'])
        self.assertEqual(desk.summary(self.db,ADMIN,'week','2026-01-05')['start'],'2025-12-29')

    def test_permissions_and_untrusted_input(self):
        for who in (dict(VIEW,name='other'), dict(ADMIN,ad_scoped=True), dict(ADMIN,role='customer')):
            with self.assertRaises(PermissionError):
                self.report(who)
        with self.assertRaises(PermissionError):
            self.write(balance(),VIEW)
        with patch.dict(os.environ,ERP_DEMO='1'),self.assertRaises(PermissionError):
            self.report()
        with patch.dict(os.environ,ERP_AI_READER='owner'),self.assertRaises(PermissionError):
            self.report(ADMIN)
        with patch.dict(os.environ,ERP_REBATE_AGENT_ID='91'),self.assertRaises(ValueError):
            self.report(ADMIN)
        for args in ({'day':'2026-12-15'}, {'day':'2026-02-29'}, {'kind':'year'}, {'force':'1'}):
            with self.assertRaises(ValueError):
                self.report(**args)
        for bad in (balance(time='12:16'),balance(account_id='999'),balance(company_id='77'),
                    balance(reference=' '),balance(balance=-1),balance(balance='1.234'),
                    split(grant='100000.01'),split(cost_cents=True),split(grant='',standard=''),
                    split(extra=True),split(_actor='alias'),split(version=True)):
            with self.assertRaises(ValueError):
                self.write(bad)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM qc_monitor_evidence').fetchone()[0],0)

    def test_revisions_and_day_close(self):
        self.write(split())
        with self.assertRaises(ValueError):
            self.write(split())
        self.assertEqual(self.write(split(version=1,grant='0'))['version'],2)
        self.assertEqual(self.one()['latest']['grant_cents'],0)
        self.db.executescript("CREATE TABLE fin_control(id INTEGER,closed_through TEXT);"
                              "INSERT INTO fin_control VALUES(1,'2026-12-13');")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write(split(version=2))
        self.assertEqual(self.db.execute('SELECT count(*) FROM qc_monitor_evidence').fetchone()[0],2)

    def test_wallet_evidence_requires_actual_single_account_sync(self):
        with self.db:
            ads.account(self.db,dict(account_id=AID,product='巨量千川',client='某企业',
                                     wallet_id='W',start_date='2026-01-01'))
            ads.wallet_snapshot(self.db,dict(wallet_id='W',date=DAY,balance=0,
                                             observed_at='2026-12-14T09:00:00+08:00'))
        self.assertIsNone(self.one()['balance_cents'])
        cfg=dict(accounts=[dict(id=AID,product='巨量千川',balance_endpoint='qianchuan',wallet='W')],
                 qianchuan_balance=dict(records='.',balance='balance',unit='yuan'))
        rows = advertiser_sync.collect(cfg,'balance','offline',
            fetcher=lambda *a: dict(code=0,data=dict(advertiser_id=AID,balance='0.50')), clock=lambda:NOW)
        advertiser_sync.apply_rows(self.db, rows,'balance',False)
        self.assertIsNone(self.one()['balance_cents'])
        advertiser_sync.apply_rows(self.db, rows,'balance',True)
        self.assertEqual(self.one()['balance_cents'],50)
        with self.db:
            ads.account(self.db,dict(account_id=BID,client='某企业',wallet_id='W',start_date='2026-01-01'))
        self.assertIsNone(self.one()['balance_cents'])

    def test_verified_commerce_separate_from_bid_and_full_domain(self):
        bid = dict(agent_id=90, advertiser_id=int(AID), advertiser_name='某账户', company_name='某企业',
                   company_id=34, stat_cost=450, roi2_cost=200, cash_cost=400, grant_cost=50)
        bill = dict(first_agent_id=90, adv_id=int(AID), company_id=34, attribution_date=DAY,
                    cost=130501, grant_cost=40301, no_grant_cost=90200, unique_key='redacted')
        def capture(bills):
            return agent_feed.project([dict(day=DAY, bids=[bid], bills=bills, agent_id=90)],90)['days'][DAY][0]
        r = capture([bill,dict(bill,unique_key='another')])
        self.assertEqual((r['bill_grant_mf'],r['bill_non_grant_mf']), (80602,180400))
        self.assertEqual((r['bid_grant_cents'],r['cost_cents']),(50,200))
        self.assertNotIn('unique_key',r)
        self.assertNotIn('grant_cents',r)
        self.assertNotIn('bill_grant_mf',capture([dict(bill,company_id=11)]))
        with self.assertRaises(ValueError):
            capture([bill,bill])
        with self.assertRaises(ValueError):
            capture([dict(bill,cost=1)])


class TestPreview(unittest.TestCase):
    def test_monthly_preview_and_access(self):
        from test_qc_workbook import make, monthly
        case=AdMonitorTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        book=make(('样例',monthly(),'visible'))
        data=dict(action='monthly_preview',content=book)
        before=case.db.total_changes
        self.assertEqual(desk.handle(case.db,ADMIN,'POST',data)['sheets'],['样例'])
        self.assertEqual(before,case.db.total_changes)
        with self.assertRaises(PermissionError):
            desk.handle(case.db,VIEW,'POST',data)
        with self.assertRaises(ValueError):
            desk.handle(case.db,ADMIN,'POST',dict(data,confirm=True))
