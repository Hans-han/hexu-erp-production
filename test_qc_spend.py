"""Cross-check the screenshot columns, material collector, monitor, card and workbook together."""
import base64
import json
import os
import unittest
from unittest.mock import patch

import ad_monitor
import employee_delivery
import employee_managed
import material_feed
import period_delivery
import qc_daily_excel
import qc_material_collect
import qc_promotion
import qc_spend
import test_ad_monitor as fx
import test_qc_daily_excel as workbook
import test_qc_material_collect as videos
import test_rebate_source as statement

DAY = '2026-12-13'
HEADER = ('日期,投放账户ID,标准推广非赠款消耗,全域推广赠款消耗,标准推广赠款消耗,全域推广非赠款消耗,'
          '昨日全域推广消耗,昨日标准推广消耗,本月总消耗')


class PromotionTests(unittest.TestCase):
    save = fx.AdMonitorTests.save
    report = fx.AdMonitorTests.report
    one = fx.AdMonitorTests.one
    write = fx.AdMonitorTests.write

    def setUp(self):
        fx.AdMonitorTests.setUp(self)
        no_external = patch('http.client.HTTPSConnection',side_effect=AssertionError('network'))
        no_external.start()
        self.addCleanup(no_external.stop)
        self.folder = self.path.parent
        os.environ.update(ERP_QC_MATERIAL_FILE=str(self.folder/'video.json'),
                          ERP_REBATE_MAPPING=json.dumps(statement.CFG))
        self.days = {DAY:[fx.entry(amount=10000)]}
        self.days[DAY][0].update(bid_cents=888888, bid_grant_cents=5000)
        self.source = dict(version=1,agent_id=90,days=self.days)
        self.merge()
        self.save()

    def merge(self, gift='3.50', paid='16.50'):
        (self.folder/(DAY+'.csv')).write_text(
            HEADER+f'\n{DAY},{fx.AID},{paid},22.00,{gift},78.00,166.00,500.00,60266.00\n')
        self.assertFalse(qc_promotion.apply(self.source,self.folder))

    def collect(self):
        provider = videos.Provider()
        rows = qc_material_collect.collect(dict(agent_id='90', advertiser_ids=[fx.AID],max_requests=30),
                                           DAY,self.source,get=provider)
        qc_material_collect.publish('90',DAY,rows)
        self.assertEqual(len(provider.calls),8)

    def statement(self, variable, amounts):
        path = str(self.folder/(variable+'.json'))
        raw = statement.HEADER + ''.join(f'{DAY},{fx.AID},{i},{cost},{quality},{first}\r\n'
                                        for i,(cost,quality,first) in enumerate(amounts,1))
        with patch.dict(os.environ, ERP_MATERIAL_FILE=path):
            material_feed.publish(raw.encode(),'test','测试口径',day=DAY)
        os.environ[variable]=path

    def test_same_day_splits_ignore_bid_yesterday_and_month_to_date(self):
        self.days[fx.DAY] = [dict(fx.entry(amount=2300), promotion_day=fx.DAY,
                                  promotion_source='qianchuan_standard_api',standard_cents=730)]
        self.save()
        row = self.one()
        d = row['latest']
        self.assertEqual((d['standard_cents'],d['standard_grant_cents'],d['standard_non_grant_cents']),(2000,350,1650))
        self.assertEqual((d['total_cents'],d['grant_cents'],d['non_grant_cents']),(10000,2200,7800))
        self.assertEqual((d['promotion_cents'],row['today']['promotion_cents']),(12000,3030))
        self.assertEqual((row['today']['standard_cents'],row['today']['standard_grant_cents']),(730,None))
        self.assertTrue(d['standard_official'] and d['grant_official'])
        with self.assertRaisesRegex(ValueError,'标准推广'):
            self.write(fx.split(cost_cents=10000, grant='',standard='10.00'))

    def test_mismatched_day_and_invalid_sums_do_not_silently_inherit_bid_or_yesterday(self):
        source = self.days[DAY][0]
        source.update(promotion_day='2026-12-12',roi2_day='2026-12-12',monitor_observed_at=fx.NOW.isoformat())
        self.save()
        d=self.one()['latest']
        self.assertIsNone(d['grant_cents'])
        self.assertIsNone(d['standard_cents'])
        source.update(promotion_day=DAY,roi2_day=DAY,standard_cents=700,roi2_grant_cents=8800)
        self.save()
        d=self.one()['latest']
        self.assertEqual(d['standard_split_issue'],'sum_mismatch')
        self.assertEqual(d['roi2_split_issue'],'sum_mismatch')
        self.assertIsNone(d['standard_cents'])
        self.assertIsNone(d['grant_cents'])

    def test_only_full_is_not_complete_when_standard_is_positive(self):
        self.collect()
        d = self.one()['latest']
        self.assertEqual((d['full_first_cents'],d['full_quality_cents']),(5550,4999))
        self.assertIsNone(d['first_bps'])
        self.assertIsNone(d['quality_bps'])
        self.statement('ERP_QC_STANDARD_MATERIAL_FILE',[('19.99','是','Y')])
        self.assertIsNone(self.one()['latest']['first_cents'])

    def test_tagged_materials_through_daily_card_and_xlsx(self):
        self.collect()
        self.statement('ERP_QC_STANDARD_MATERIAL_FILE',[('4.50','否','Y'),('10.01','是','N'),('5.49','否','N')])
        d=self.one()['latest']
        self.assertEqual((d['first_cents'],d['quality_cents'],d['overlap_cents']),(6000,6000,3000))
        snapshot=ad_monitor._day_snapshot(self.db,fx.ADMIN,fx.NOW.date()-fx.timedelta(days=1),fx.NOW)
        summary=ad_monitor._day_totals(fx.NOW.date()-fx.timedelta(days=1),fx.NOW,snapshot)
        self.assertEqual((summary['first_bps'],summary['quality_bps'],summary['promotion_cents']),(5000,5000,12000))
        card=employee_delivery.render(period_delivery.card(summary))
        elements=card['body']['elements']
        table=next(el for el in elements if el['tag']=='table')
        amounts={r['v0']:r['v1'] for r in table['rows']}
        self.assertEqual(amounts['首发素材 · 50.00%'],'¥60.00')
        self.assertEqual(amounts['优质素材 · 50.00%'],'¥60.00')
        self.assertEqual(amounts['标准推广'],'¥20.00')
        self.assertEqual(amounts['全域合计'],'¥100.00')
        self.assertNotIn('竞价',json.dumps(card,ensure_ascii=False))
        blob=qc_daily_excel.from_snapshot(fx.NOW,snapshot)
        self.assertEqual(employee_managed._report_bytes(base64.b64encode(blob).decode(),DAY),blob)
        book=workbook.values(blob,2)
        self.assertEqual([book[c+'3'] for c in 'EFGHIJKL'],
                         ['100.00','22.00','78.00','20.00','3.50','16.50','120.00','60.00'])
        self.assertEqual([book[c+'4'] for c in 'MNOP'],['0.5000','60.00','0.5000','30.00'])
        self.assertIn('L4/K4',workbook.cells(blob,2)['M4'].findtext('{*}f'))

    def test_combined_official_statement_not_stacked_against_video(self):
        self.collect()
        self.statement('ERP_QC_TOTAL_MATERIAL_FILE',[('60.00','是','Y'),('60.00','是','N')])
        item=self.one()['latest']
        self.assertEqual((item['first_bps'],item['quality_bps'],item['overlap_cents']),(5000,10000,6000))
        self.days[DAY][0]['mismatch']=True
        self.save()
        self.assertIsNone(self.one()['latest']['quality_bps'])

    def test_same_file_cannot_cover_two_categories_and_zero_channel_is_verifiable(self):
        os.environ.pop('ERP_QC_MATERIAL_FILE')
        self.statement('ERP_QC_STANDARD_MATERIAL_FILE',[('20.00','是','Y')])
        os.environ['ERP_MATERIAL_FILE']=os.environ['ERP_QC_STANDARD_MATERIAL_FILE']
        row=self.days[DAY][0]
        row.update(cost_cents=2000,roi2_grant_cents=0,roi2_non_grant_cents=2000)
        self.save()
        self.assertIsNone(self.one()['latest']['first_bps'])
        del os.environ['ERP_MATERIAL_FILE']
        row.update(cost_cents=0,roi2_non_grant_cents=0)
        self.save()
        latest=self.one()['latest']
        self.assertEqual((latest['full_first_cents'],latest['quality_bps'],latest['promotion_cents']),(0,10000,2000))
        row.update(standard_cents=0,standard_grant_cents=0,standard_non_grant_cents=0)
        self.save()
        latest=self.one()['latest']
        self.assertEqual((latest['first_cents'],latest['quality_cents'],latest['first_bps']),(0,0,None))

    def test_conflicts_exclude_old_evidence_and_locked_total_keeps_checked_split(self):
        row=fx.entry(amount=10000)
        self.days[DAY][0]=row
        self.save()
        checked=fx.split(action='check_split',customer='某企业',cost_cents=10000,grant='22',non_grant='78',
                         standard='20',standard_grant='3.50',standard_non_grant='16.50')
        self.write(dict(action='batch',confirmed=True,rows=[checked]))
        row.update(promotion_source='qianchuan_standard_api',promotion_day=DAY,standard_cents=2000)
        self.save()
        self.write(fx.split(version=1,cost_cents=10000,grant='21',standard=''))
        latest=self.one()['latest']
        self.assertEqual((latest['grant_cents'],latest['standard_grant_cents']),(2100,350))
        row.update(promotion_issue='daily_mismatch',roi2_split_issue='daily_mismatch')
        self.save()
        latest=self.one()['latest']
        self.assertIsNone(latest['standard_cents'])
        self.assertIsNone(latest['grant_cents'])
        self.assertIsNone(latest['promotion_cents'])
        with self.assertRaisesRegex(ValueError,'冲突'):
            self.write(fx.split(version=2,cost_cents=10000,grant='21',standard='20'))

    def test_bps_round_once_weighted_by_cost_zero_and_missing(self):
        self.assertEqual(qc_spend.share(1,32),313)
        self.assertIsNone(qc_spend.share(0,0))
        self.assertIsNone(qc_spend.share(None,200))
        a=dict(promotion_cents=1000,first_cents=1000,quality_cents=0)
        b=dict(promotion_cents=9000,first_cents=0,quality_cents=4500)
        combined=ad_monitor._totals([a,b])
        self.assertEqual((combined['first_bps'],combined['quality_bps']),(1000,4500))
        self.assertIsNone(ad_monitor._totals([a,{}])['first_bps'])
