"""Check the actual OOXML on both tabs without Excel or network dependencies."""
import base64
from datetime import date, datetime, timedelta
import io
import sqlite3
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import ad_monitor
import employee_managed
import period_delivery as job
import qc_daily_excel as excel
import qc_workbook
from test_ad_monitor import AID, BID, entry


def cells(blob, index=1):
    with ZipFile(io.BytesIO(blob)) as book:
        sheet = ET.fromstring(book.read(f'xl/worksheets/sheet{index}.xml'))
    return {cell.get('r'):cell for cell in sheet.iterfind('.//{*}c')}


def values(blob, index=1):
    return {ref:c.findtext('{*}v') or c.findtext('{*}is/{*}t') for ref,c in cells(blob,index).items()}


def account(amount, aid=AID, **extra):
    return dict(entry(aid, amount), **extra)


class QianchuanExcel(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        ad_monitor.init(self.db)
        valid=('2026-01-01','2028-12-31','34','某企业','甲牌','合成验收凭据')
        self.mapping = ({AID:(valid,),BID:(valid,)}, {'某企业':'仅同名不入账'}, 'ready')

    def report(self, days, end='2026-12-02'):
        now = datetime.fromisoformat(end+'T09:30:00+08:00') + job.ONE
        with patch.object(ad_monitor, '_load', return_value=('90',days)), \
                patch.object(excel.qc_daily_mapping, 'load_verified', return_value=self.mapping):
            result = excel.report(self.db,{},now)
            if result is not None:
                encoded = base64.b64encode(result).decode()
                self.assertEqual(employee_managed._report_bytes(encoded,end), result)
            return result

    def test_sample_layout_sum_average_delta_and_roundtrip(self):
        days = {'2026-12-01':[account(121),account(21,BID)],
                '2026-12-02':[account(40),account(11,BID)],
                '2026-12-03':[account(600000)]}
        result = self.report(days)
        self.assertEqual(self.report(days),result)
        grid = values(result)
        self.assertEqual([grid[c+'2'] for c in 'ABCDE'],list(qc_workbook.HEADER))
        self.assertEqual([grid[c+'3'] for c in 'ABCDEFG'],['某企业','甲牌','1.93','0.97','-0.91','0.51','1.42'])
        self.assertEqual([grid[c+'4'] for c in 'ACDE'],['千川总计','1.93','0.97','-0.91'])
        self.assertNotIn('H2',grid)
        self.assertIn('SUM(F3:G3)',cells(result)['C3'].findtext('{*}f'))
        self.assertIn('COUNT(F3:G3)=2',cells(result)['E3'].findtext('{*}f'))
        read = qc_workbook.read_book(base64.b64encode(result).decode())
        self.assertEqual(read['sheets'],['千川12月消耗'])
        self.assertIn('2026-12-02\t2026-12-01',read['text'])
        self.assertIn('某企业\t甲牌\t1.93',read['text'])

    def test_details_split_and_text_ids(self):
        name = '=SUM(D1:D2) <&>\x00'
        current = account(1200,advertiser_name=name,roi2_grant_cents=215,roi2_non_grant_cents=985,
                          monitor_observed_at='2026-12-03T08:00:00+08:00',bid_cents=5499,bid_grant_cents=453,
                          promotion_source='qianchuan_daily',promotion_day='2026-12-02',
                          standard_cents=900,standard_grant_cents=212,standard_non_grant_cents=688)
        result = self.report({'2026-12-02':[current]})
        detail = values(result,2)
        self.assertEqual([detail[c+'3'] for c in 'CDEFGHIJ'],
                         [name[:-1]+' ',AID,'12.00','2.15','9.85','9.00','2.12','6.88'])
        self.assertEqual(detail['E4'],'12.00')
        for ref in ('D3','C3'):
            cell = cells(result,2)[ref]
            self.assertEqual(cell.get('t'),'inlineStr')
            self.assertIsNone(cell.find('{*}f'))
        current['roi2_split_issue']='sum_mismatch'
        issues = values(self.report({'2026-12-02':[current]}),2)
        self.assertIn('分项之和不符',issues['Q3'])
        self.assertEqual(issues['F4'],'待核')

    def test_wait_for_whole_day_and_distinguish_real_zero(self):
        for today in ([],[account(None)],[account(0),account(None,BID)]):
            self.assertIsNone(self.report({'2026-12-02':today,'2026-12-01':[account(150)]}))
        blob = self.report({'2026-12-02':[account(0,bid_cents=None,bid_grant_cents=None)]})
        month = values(blob)
        self.assertEqual([month[c+'3'] for c in 'CDEFG'],['待核','待核','待核','0.00','待核'])
        self.assertEqual([month[c+'4'] for c in 'CDEFG'],['待核','待核','待核','0.00','待核'])
        self.assertEqual(values(blob,2)['I4'],'待核')

    def test_account_override_mismatch_and_missing_brand(self):
        self.mapping[0][AID]=(('2026-12-01','2026-12-02','34','指定主体','指定品牌','合成凭据'),)
        days={'2026-12-02':[account(700,customer='指定主体'),account(150,BID,customer='未匹配')]}
        grid = values(self.report(days))
        self.assertEqual((grid['A3'],grid['B3'],grid['A4'],grid['B4']),('指定主体','指定品牌','归属待核 '+BID,'待核'))
        days['2026-12-02'][0]['mismatch']=True
        result = self.report(days)
        self.assertEqual(values(result)['A3'],'归属待核 '+AID)
        self.assertIn('核对归属',values(result,2)['Q3'])

    def test_name_hint_and_expired_payer_never_become_verified_brand(self):
        self.mapping[0][AID]=(('2026-12-01','2026-12-01','34','某企业','旧牌','合成凭据'),)
        blob=self.report({'2026-12-01':[account(99)],'2026-12-02':[account(200,company_id='35')]})
        detail=values(blob,2)
        self.assertEqual((detail['A3'],detail['B3'],detail['E3']),('某企业','待核','2.00'))
        self.assertIn('核对品牌',detail['Q3'])

    def test_noncomparable_rosters_and_changed_company(self):
        for old in ([account(150,BID)],[account(150,company_id='77')],[account(150,mismatch=True)]):
            blob=self.report({'2026-12-01':old,'2026-12-02':[account(150)]})
            grid=values(blob)
            self.assertEqual(grid['E3'],'待核')
            total_row = 4 if grid['A4']=='千川总计' else 5
            self.assertEqual(grid['E'+str(total_row)],'待核')
        grid=values(self.report({'2026-12-01':[account(110)],'2026-12-02':[account(250),account(50,BID,customer='乙')]}))
        self.assertEqual((grid['E3'],grid['E4'],grid['E5']),('1.40','待核','待核'))
        self.assertEqual(grid['C5'],'4.10')

    def test_first_day_comparison_without_including_previous_month(self):
        result = self.report({'2026-12-31':[account(1550)],'2027-01-01':[account(425)]},'2027-01-01')
        grid = values(result)
        self.assertEqual([grid[c+'3'] for c in 'CDEF'],['4.25','4.25','-11.25','4.25'])
        self.assertNotIn('G2',grid)
        self.assertIn('F3-15.50',cells(result)['E3'].findtext('{*}f'))

    def test_leap_day_and_full_month(self):
        for start,count,last in [(date(2028,2,1),29,'AH'),(date(2026,12,1),31,'AJ')]:
            days={(start+timedelta(days=i)).isoformat():[account(221)] for i in range(count)}
            grid=values(self.report(days,max(days)))
            self.assertEqual(grid['D4'],'2.21')
            self.assertEqual(grid[last+'2'],str((start-date(1899,12,30)).days))
            self.assertEqual(grid['C4'],f'{2.21*count:.2f}')
