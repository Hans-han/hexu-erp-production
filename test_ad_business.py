"""Read-only daily ad-to-sales comparison with isolated, independently priced orders."""
from datetime import datetime
import unittest
from unittest.mock import patch

import ad_monitor
import ads
import test_sales_performance as fixture
import trade


DAY = fixture.DAY
ACCOUNT = '199000000000000081'
COMPANY = '87'
ADMIN = dict(name='testadmin', role='admin', ad_scoped=False)


class AdBusiness(unittest.TestCase):
    read = fixture.Performance.read
    write = fixture.Performance.write
    line = fixture.Performance.line
    ticket = fixture.Performance.ticket
    publish = fixture.Performance.publish
    original = fixture.Performance.original
    source_rows = fixture.Performance.source_rows

    def setUp(self):
        fixture.Performance.setUp(self)
        ads.init(self.db)
        ad_monitor.init(self.db)
        self.source_rows([dict(self.original(), source_client='下游',sale_cents=7800)])
        self.feed = [dict(advertiser_id=ACCOUNT, customer='下游', company_id=COMPANY, mismatch=False,
                          cost_cents=1000, roi2_day=DAY, roi2_source='qianchuan_daily',
                          roi2_grant_cents=300, roi2_non_grant_cents=700,
                          promotion_day=DAY, promotion_source='qianchuan_daily',
                          standard_cents=400, standard_non_grant_cents=300,standard_grant_cents=100)]
        for obj, value in [('_now',datetime(2026,11,8,12,tzinfo=trade.TZ)),('_load',('90',{DAY:self.feed}))]:
            mock = patch.object(ad_monitor,obj,return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def bind(self, account=ACCOUNT):
        ads.account(self.db, dict(account_id=account,client='下游',wallet_id='W1',start_date=DAY))

    def price(self, **kw):
        self.write('rate',platform='平台1',bps=100)
        self.line(**kw)

    def run_report(self, who=ADMIN, **params):
        args = dict(kind='business',day=DAY,company_id=COMPANY)
        return ad_monitor.handle(self.db,who,'GET',dict(args,**params))

    def blocked(self,message):
        result=self.run_report()
        self.assertIn(message,result['reason'])
        self.assertEqual(set(result),{'day','company_id','reason'})

    def test_only_admin_has_explicit_access_to_comparison(self):
        self.price()
        self.bind()
        for who in [dict(ADMIN,role=r) for r in ['sales','viewer','operations','customer','editor','finance']]+[
                dict(ADMIN,ad_scoped=True),dict(ADMIN,name='preview')]:
            with self.assertRaises(PermissionError):
                self.run_report(who)
        for invalid in (dict(company_id='012'),dict(company_id=''),dict(client='下游')):
            with self.assertRaises(ValueError):
                self.run_report(**invalid)

    def test_verified_sales_margin_covers_same_day_company_and_accounts_only(self):
        self.price()
        self.blocked('未绑定')
        self.bind()
        expected=dict(day=DAY,company_id=COMPANY,accounts={ACCOUNT:1000},paid=1000,
                      net=7800,margin=2562,orders=1,lines=1)
        changes=self.db.total_changes
        self.assertEqual(self.run_report(),expected)
        self.assertEqual(self.db.total_changes,changes)
        self.assertIn('当日尚未结束',self.run_report(day=fixture.TODAY)['reason'])
        self.assertIn('无投放记录',self.run_report(company_id='88')['reason'])
        self.bind('222')
        self.blocked('账户不一致')
        self.feed.append(dict(self.feed[0],advertiser_id='222'))
        self.assertEqual(self.run_report(),dict(expected,accounts={ACCOUNT:1000,'222':1000},paid=2000))

    def test_unpriced_unsettled_missing_cost_and_partial_windows_return_no_totals(self):
        self.bind()
        self.blocked('待核价')
        self.line()
        self.blocked('成本')
        self.ticket()
        self.blocked('售后')
        self.publish()
        self.blocked('快照')

    def test_conflicts_and_incomplete_paid_breakdown_never_expose_sales_amounts(self):
        self.price()
        self.bind()
        self.feed.append(dict(self.feed[0],advertiser_id='222',company_id='77'))
        self.blocked('同名')
        self.feed.pop()
        self.feed[0]['mismatch']=True
        self.blocked('归属冲突')
        self.feed[0]['mismatch']=False
        del self.feed[0]['roi2_grant_cents']
        self.blocked('非赠款')
