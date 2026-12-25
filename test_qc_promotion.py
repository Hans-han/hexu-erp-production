"""Synthetic, local-only account exports and publishing to stdout."""
import base64
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_feed
import qc_promotion as promotion
from test_agent_feed import _bid, ADV_1, ADV_2, AGENT_ID, COMP_1
from test_qc_workbook import make

DAY = '2026-12-13'
HEAD = '日期,投放账户ID,标准推广-非赠款消耗,全域推广-赠款消耗,标准推广-赠款消耗,全域推广-非赠款消耗,昨日全域推广消耗,本月总消耗'
LINE = f'{DAY},{ADV_1},10.21,2.00,3.79,18.00,333,222'
STD = '日期,账户 ID,标准推广赠款消耗（元）,标准推广-非赠款消耗(元)'
ALL = '日期,广告主ID,全域推广赠款消耗,全域推广非赠款消耗'


def snapshot(**extra):
    first = dict(_bid(ADV_1,COMP_1,9999,2000,8000,1999), **extra)
    return dict(agent_id=AGENT_ID, day=DAY, bids=[first,_bid(ADV_2,COMP_1,0,0,0,0)], bills=[])


class DailyPromotion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.csv = self.folder/(DAY+'.csv')
        self.xlsx = self.folder/(DAY+'.xlsx')

    def join(self, data, **extra):
        if isinstance(data, str):
            self.csv.write_text(data,encoding='utf-8-sig')
        elif data:
            self.xlsx.write_bytes(data)
        feed = agent_feed.project([snapshot(**extra)],AGENT_ID)
        self.assertEqual(promotion.apply(feed,self.folder),[])
        return {r['advertiser_id']:r for r in feed['days'][DAY]}

    def test_reordered_screenshot_labels_sum_each_pair_never_yesterday_or_bidding(self):
        row = self.join(HEAD+'\n'+LINE)[ADV_1]
        self.assertEqual((row['standard_cents'],row['standard_grant_cents'],row['standard_non_grant_cents']),
                         (1400,379,1021))
        self.assertEqual((row['cost_cents'],row['roi2_grant_cents'],row['roi2_non_grant_cents']),
                         (2000,200,1800))
        self.assertEqual((row['bid_cents'],row['bid_grant_cents']), (9999,1999))
        self.assertEqual((row['promotion_day'],row['roi2_day']),(DAY,DAY))
        self.assertEqual((row['promotion_source'],row['roi2_source']),('qianchuan_daily',)*2)
        rows = self.join(HEAD+'\n'+LINE+f'\n{DAY},{ADV_2},0,0,0,0,123,456')
        self.assertEqual(rows[ADV_2]['standard_cents'],0)
        self.assertEqual(rows[ADV_2]['roi2_non_grant_cents'],0)

    def test_standard_only_keeps_true_yesterday_metadata_and_unknowns(self):
        text=STD+f'\n{DAY},{ADV_1},0.00,0.00'
        row = self.join(text, monitor_observed_at='2026-12-14T08:30:00+08:00',
                        yes_roi2_cost=2000,yes_roi2_cash_cost=1933,yes_roi2_grant_cost=67)[ADV_1]
        self.assertNotIn('roi2_source', row)
        self.assertNotIn('roi2_day', row)
        self.assertEqual(row['roi2_grant_cents'],67)
        self.assertEqual(row['standard_grant_cents'],0)
        rows = self.join(text)
        self.assertNotIn('roi2_grant_cents',rows[ADV_1])
        self.assertNotIn('standard_cents',rows[ADV_2])

    def test_official_api_and_supplement_are_independent(self):
        row = self.join(ALL+f'\n{DAY},{ADV_1},2,18',standard_cents=1400,standard_day=DAY)[ADV_1]
        self.assertEqual(row['promotion_source'],'qianchuan_standard_api')
        self.assertEqual(row['standard_cents'],1400)
        self.assertNotIn('standard_grant_cents',row)
        self.assertEqual(row['roi2_source'],'qianchuan_daily')
        row = self.join(HEAD+'\n'+LINE, standard_day=DAY, standard_cents=1400)[ADV_1]
        self.assertEqual(row['promotion_source'],'qianchuan_daily')
        self.assertEqual(row['standard_cents'],1400)
        row = self.join(HEAD+'\n'+LINE, standard_day=DAY, standard_cents=1399)[ADV_1]
        self.assertNotIn('standard_cents',row)
        self.assertEqual(row['promotion_issue'],'daily_mismatch')
        self.assertEqual(row['roi2_grant_cents'],200)
        row = self.join(HEAD+'\n'+LINE, standard_day=DAY, standard_issue='unavailable')[ADV_1]
        self.assertEqual(row['standard_cents'],1400)
        self.assertNotIn('promotion_issue',row)

    def test_conflicting_full_domain_split_withholds_only_affected_amounts(self):
        row = self.join(HEAD+'\n'+LINE.replace('18.00','18.01'))[ADV_1]
        self.assertNotIn('roi2_grant_cents',row)
        self.assertEqual(row['roi2_split_issue'],'daily_mismatch')
        self.assertEqual(row['cost_cents'],2000)
        self.assertEqual(row['standard_cents'],1400)
        row = self.join(HEAD+'\n'+LINE, monitor_observed_at='2026-12-14T08:30:00+08:00',
                        yes_roi2_cost=2000,yes_roi2_cash_cost=1933,yes_roi2_grant_cost=67)[ADV_1]
        self.assertNotIn('roi2_grant_cents',row)
        self.assertEqual(row['roi2_split_issue'],'daily_mismatch')

    def test_optional_standard_never_falls_back_to_stat_cost(self):
        row = self.join(None, yes_cost=111, yes_grant_cost=5, yes_cash_cost=106)[ADV_1]
        self.assertNotIn('standard_cents',row)
        row = self.join(None, standard_day='2026-12-12',standard_cents=111)[ADV_1]
        self.assertNotIn('standard_cents',row)
        for invalid in (None, True, -5, '100', 2**53):
            row = self.join(None,standard_day=DAY,standard_cents=invalid)[ADV_1]
            self.assertNotIn('standard_cents',row)
            self.assertEqual(row['cost_cents'],2000)
        row = self.join(None, standard_day=DAY,standard_cents=0)[ADV_1]
        self.assertEqual(row['standard_cents'],0)

    def test_joined_rows_in_account_monitor(self):
        import ad_monitor
        from datetime import datetime
        when = datetime.fromisoformat('2026-12-14T09:30:00+08:00')
        row = self.join(STD+f'\n{DAY},{ADV_1},3.79,10.21',standard_day=DAY,standard_cents=1400,
                        monitor_observed_at='2026-12-14T08:30:00+08:00',yes_roi2_cost=2000,
                        yes_roi2_cash_cost=1800,yes_roi2_grant_cost=200)[ADV_1]
        data = ad_monitor._details(row,None,DAY,when)
        self.assertEqual((data['standard_cents'],data['standard_grant_cents'],data['standard_non_grant_cents']),
                         (1400,379,1021))
        self.assertEqual((data['total_cents'],data['grant_cents'],data['non_grant_cents']),(2000,200,1800))
        self.assertEqual(data['grant_source'],'方舟昨日全域')
        row = self.join(HEAD+'\n'+LINE)[ADV_1]
        data = ad_monitor._details(row,None,DAY,when)
        self.assertEqual(data['grant_source'],'千川当日明细')
        self.assertEqual(data['standard_source'],'千川当日明细')

    def test_reject_date_account_company_agent_precision_and_duplicates_atomically(self):
        ok = HEAD+'\n'+LINE
        for bad in [ok.replace(DAY,'2026-12-12'),ok.replace(ADV_1,'9988'),
                    ok+'\n'+LINE,ok.replace('10.21','10.211'),ok.replace('2.00',''),
                    ok.replace('3.79','-1'),ok.replace('3.79','=A1+B2'),
                    ok.replace('标准推广-非赠款消耗','昨日标准推广-非赠款消耗'),
                    ok.replace('标准推广-赠款消耗','标准推广-非赠款消耗'),
                    ok.replace('日期','时间范围'),HEAD+',全域推广消耗\n'+LINE+',19.99',
                    HEAD+',公司ID\n'+LINE+',999',HEAD+',代理商ID\n'+LINE+',111',
                    ok+'\n'+LINE.replace(ADV_1,'9999')]:
            with self.subTest(bad=bad):
                self.csv.write_text(bad,encoding='utf-8')
                feed = agent_feed.project([snapshot()],AGENT_ID)
                before=copy.deepcopy(feed)
                self.assertEqual(promotion.apply(feed,self.folder), [DAY])
                self.assertEqual(feed,before)

    def test_xlsx_date_serial_and_exact_account(self):
        head = '<row>'+''.join(f'<c t="str"><v>{v}</v></c>' for v in STD.split(','))+'</row>'
        stamp = (promotion.date.fromisoformat(DAY)-promotion.date(1899,12,30)).days
        cols = f'<row><c><v>{stamp}</v></c><c t="str"><v>{ADV_1}</v></c><c><v>4.56</v></c><c><v>5</v></c></row>'
        def file(body):
            return base64.b64decode(make(('推广',head+body,'visible')))
        row=self.join(file(cols))[ADV_1]
        self.assertEqual(row['standard_cents'],956)
        for bad in (cols.replace(' t="str"',''),cols.replace('<v>4.56','<f>2+2.56</f><v>4.56')):
            self.xlsx.write_bytes(file(bad))
            self.assertEqual(promotion.apply(agent_feed.project([snapshot()],AGENT_ID),self.folder),[DAY])

    def test_duplicate_files_and_symlinks_are_not_read(self):
        self.csv.write_text(HEAD+'\n'+LINE,encoding='utf-8')
        self.xlsx.write_bytes(b'not a workbook')
        feed = agent_feed.project([snapshot()],AGENT_ID)
        before = copy.deepcopy(feed)
        self.assertEqual(promotion.apply(feed,self.folder), [DAY])
        self.xlsx.unlink()
        self.csv.rename(self.folder/'unrelated')
        self.csv.symlink_to(self.folder/'unrelated')
        self.assertEqual(promotion.apply(feed,self.folder), [DAY])
        self.assertEqual(feed,before)

    def test_main_publication(self):
        cfg = self.folder/'agent.json'
        days = self.folder/'days'
        days.mkdir()
        cfg.write_text(json.dumps(dict(agent_id=AGENT_ID)))
        (days/(DAY+'.json')).write_text(json.dumps(snapshot()))
        self.csv.write_text(HEAD+'\n'+LINE,encoding='gb18030')
        with patch.object(agent_feed,'DAYS_DIR',str(days)), patch.object(agent_feed,'AGENT_CONFIG_PATH',str(cfg)), \
                patch.dict(os.environ, ERP_QC_PROMOTION_DIR=str(self.folder)), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(agent_feed.main(),0)
        row=next(r for r in json.loads(out.getvalue())['days'][DAY] if r['advertiser_id']==ADV_1)
        self.assertEqual(row['standard_cents'],1400)
