"""Acceptance-only fixtures. No network or private source files."""
import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_read
import live_compact_ads
from qa import local_qc_reports as qc
from test_qc_workbook import make,monthly

ROW = ['12','测试账户','34','回款方',1200,False]
DAY = '2026-12-02'
EXPORT = {'source':'qianchuan_agent','days':{DAY:[ROW]}}


class TestLocalQC(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        patcher=patch.dict(os.environ, {'ERP_LOCAL_CONTEXT':'acceptance','ERP_REBATE_AGENT_ID':''})
        patcher.start()
        self.addCleanup(patcher.stop)

    def file(self,name,content):
        path=self.folder/name
        path.write_bytes(content if isinstance(content,bytes) else json.dumps(content).encode())
        path.chmod(0o600)
        return path

    def test_account_projection_preserves_omissions(self):
        data={**EXPORT,'days':dict(EXPORT['days'], **{'2026-11-24':[ROW]})}
        self.file('ads.json',data)
        with qc.proxy_feed(self.folder) as ready:
            self.assertTrue(ready)
            file=Path(os.environ['ERP_AGENT_FILE'])
            feed=agent_read.load()
            row=feed['days'][DAY][0]
            self.assertNotIn('bid_cents',row)
            self.assertNotIn('agent_id',feed)
            self.assertEqual(live_compact_ads.project(feed),EXPORT)
            import live_sources
            status=next(r for r in live_sources.status(dict(role='admin',name='localadmin'),False)
                        if r['channel']=='qianchuan_spend')
            self.assertEqual((status['count'],status['as_of']),(1,DAY))
            self.assertIn('无竞价分项',status['state'])
        self.assertFalse(file.exists())

    def test_missing_does_not_fabricate(self):
        with qc.proxy_feed(self.folder) as ready:
            self.assertFalse(ready)
        self.assertEqual(qc.brand_spend(self.folder),{'state':'missing','account_source':{'state':'not_imported'}})

    def test_duplicate_and_wrong_access(self):
        self.file('ads.json',{'source':'qianchuan_agent','days':{DAY:[ROW,ROW]}})
        with self.assertRaises(ValueError), qc.proxy_feed(self.folder):
            self.fail()
        self.file('ads.json',EXPORT).chmod(0o644)
        with self.assertRaises(ValueError), qc.proxy_feed(self.folder):
            self.fail()
        self.file('ads.json',EXPORT)
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='reports'), self.assertRaises(ValueError),qc.proxy_feed(self.folder):
            self.fail()

    def test_launcher_quality_problem_allows_empty_fallback_not_conflicting_feed(self):
        self.file('ads.json',b'invalid data')
        for extra in (False,True):
            if extra:
                self.file('daily.json',EXPORT)
            with qc.proxy_feed(self.folder,strict=False) as ready:
                self.assertFalse(ready)
                self.assertNotIn('ERP_AGENT_FILE',os.environ)
            with self.assertRaises(ValueError),qc.proxy_feed(self.folder):
                self.fail()

    def test_scoped_raw_feed(self):
        row=dict(zip(qc.ACCOUNT_KEYS,ROW),bid_cents=155,bid_grant_cents=5,extra='discard')
        feed={'version':1,'agent_id':88,'days':{DAY:[row]}}
        self.file('daily.json',feed)
        with qc.proxy_feed(self.folder) as ready:
            self.assertTrue(ready)
            result=agent_read.load()
            self.assertNotIn('extra',result['days'][DAY][0])
            self.assertEqual(result['days'][DAY][0]['bid_grant_cents'],5)
            self.assertEqual(os.getenv('ERP_REBATE_AGENT_ID'),'88')
        row.update(agent_id=77)
        self.file('daily.json',feed)
        with self.assertRaises(ValueError), qc.proxy_feed(self.folder):
            self.fail()

    def test_brand_book_checks_totals_and_preserves_missing(self):
        sheet=monthly(12).replace('12/1/26','2026-12-01')
        extra='<row><c r="B6" t="str"><v>主体乙</v></c><c t="str"><v>品牌甲</v></c><c r="G6"><v>0</v></c></row>'
        sheet=sheet.replace('<row><c r="B4"',extra+'<row><c r="B4"')
        for valid in (True, False):
            source=sheet if valid else sheet.replace('<v>78</v>','<v>77</v>')
            self.file('brand-spend.xlsx',base64.b64decode(make(('十二月',source,'visible'))))
            data=qc.brand_spend(self.folder,start='2026-12-01',end='2026-12-31')
            if valid:
                self.assertEqual(data['totals'],[7800,0])
                self.assertEqual(data['rows'][0]['cents'],[7800,None])
                self.assertEqual(data['rows'][1]['cents'],[None,0])
                self.assertNotIn('advertiser_id',data['rows'][0])
            else:
                self.assertEqual(data,dict(state='invalid',account_source={'state':'not_imported'},workbook_state='invalid'))

    def test_blank_excel_date_and_excel_precedence(self):
        fields=['2026-12-01','2026-12-02']
        lines=[[*qc.qc_workbook.HEADER,*fields],
               ['甲主体','甲牌','','','','17',''],
               ['总计','','','','','17','0']]
        workbook=qc._brand_rows('\n'.join('\t'.join(row) for row in lines),*fields)
        self.assertEqual(workbook['days'],fields[:1])
        data=qc._combine_brand_days(workbook,{
            fields[0]:({('误配','乙牌'): 2400},dict(source='account',mapped=1,accounts=1)),
            fields[1]:({},dict(source='account',mapped=0,accounts=2,estimated=1,estimates={'甲牌':8900}))
        },*fields)
        self.assertEqual(data['totals'],[1700,None])
        self.assertEqual(data['rows'],[dict(payer='甲主体',brand='甲牌',cents=[1700,None])])
        self.assertEqual(data['evidence'][fields[0]],{'source':'excel'})
        self.assertEqual(data['evidence'][fields[1]]['estimates'],{'甲牌':8900})

    def test_brand_accounts_require_exact_id_for_verified_amount(self):
        candidates=[ROW,['13','账户甲','34','回款方',1300,False],
                    ['14','账户乙','34','回款方',1500,True]]
        self.file('ads.json',{'source':'qianchuan_agent','days':{DAY:candidates}})
        self.file('qc-daily-mapping.json',{'version':2,'by_account':{'13':[dict(payer='回款方',brand='核准牌',company_id='34',valid_from=DAY,valid_to=DAY,evidence_ref='本地测试证据')]},
                                               'by_customer':{'回款方':'估算牌'}})
        target=self.folder/'data'
        target.mkdir(mode=0o700)
        (self.folder/'qc-daily-mapping.json').rename(target/'qc-daily-mapping.json')
        with patch.object(qc,'ROOT',self.folder), patch.object(qc,'PRIVATE',self.folder):
            groups, proof=qc._brand_account_days(self.folder,DAY,DAY)[DAY]
        self.assertEqual(groups,{('回款方','核准牌'):1300})
        self.assertEqual((proof['mapped'],proof['estimated'],proof['accounts']), (1,1,3))
        self.assertEqual(proof['estimates'],{'估算牌':1200})
        self.assertEqual((proof['account_cents'],proof['unassigned_cents'],proof['mismatches']),(4000,2700,1))

    def test_account_id_switch_checks_effective_dates_and_both_payer_fields(self):
        later='2026-12-03'
        end='2026-12-04'
        rows={DAY:[ROW],later:[['12','账户','35','新回款方',2000,False]],
              end:[['12','账户','35','新回款方',3000,False]]}
        self.file('ads.json',{'source':'qianchuan_agent','days':rows})
        folder=self.folder/'data'
        folder.mkdir(mode=0o700)
        def config(*entries):
            target=self.file('t.json',dict(version=2,by_customer={'新回款方':'同名待核'},by_account={'12':list(entries)}))
            target.replace(folder/'qc-daily-mapping.json')
        old=dict(payer='回款方',brand='旧牌',company_id='34',valid_from=DAY,valid_to=later,evidence_ref='旧主体归属单')
        new=dict(payer='新回款方',brand='新牌',company_id='35',valid_from=later,valid_to=end,evidence_ref='新主体归属单')
        with patch.object(qc,'ROOT',self.folder),patch.object(qc,'PRIVATE',self.folder):
            config(old)
            pending=qc.brand_spend(self.folder,start=DAY,end=end)
            self.assertEqual(pending['totals'],[1200,None,None])
            self.assertEqual((pending['account_daily'][later]['account_cents'],
                              pending['account_daily'][later]['mismatches']),(2000,1))
            self.assertEqual(pending['account_daily'][end]['outside_term'],1)
            config(old,new)
            overlap=qc.brand_spend(self.folder,start=DAY,end=end)
            self.assertEqual(overlap['totals'],[1200,None,3000])
            self.assertEqual(overlap['account_daily'][later]['mismatches'],1)
            config(dict(old,valid_to=DAY),new)
            clean=qc.brand_spend(self.folder,start=DAY,end=end)
            self.assertEqual(clean['totals'],[1200,2000,3000])
            self.assertEqual(clean['account_daily'][later]['unassigned_cents'],0)

    def test_account_source_states_independent_of_brand_book(self):
        with patch.object(qc,'PRIVATE',self.folder):
            self.assertEqual(qc.brand_spend(self.folder)['account_source']['state'],'not_imported')
            self.file('ads.json',b'invalid data')
            self.assertEqual(qc.brand_spend(self.folder)['account_source']['state'],'invalid')
            other=self.file('daily.json',EXPORT)
            self.assertEqual(qc.brand_spend(self.folder)['account_source']['state'],'duplicate')
            other.unlink()
            self.file('ads.json',EXPORT)
            self.assertEqual(qc.brand_spend(self.folder,start=DAY,end=DAY)['account_source'],
                             dict(state='ready',first=DAY,last=DAY))
            self.assertEqual(qc.brand_spend(self.folder,start='2026-12-06',end='2026-12-08')['account_source']['state'],
                             'out_of_range')

    def test_brand_account_amount_remains_visible_without_mapping_or_with_invalid_excel(self):
        other='2026-12-03'
        mixed=[ROW,['13','账户甲','34','回款方',None,False]]
        self.file('ads.json',{'source':'qianchuan_agent','days':{DAY:mixed,other:[
            ['13','账户甲','34','回款方',None,False]]}})
        self.file('brand-spend.xlsx',b'not-a-valid-workbook')
        with patch.object(qc,'ROOT',self.folder), patch.object(qc,'PRIVATE',self.folder):
            data=qc.brand_spend(self.folder,start=DAY,end=other)
        self.assertEqual(data['workbook_state'],'invalid')
        self.assertEqual(data['totals'],[None,None])
        self.assertEqual(data['rows'],[])
        self.assertEqual(data['account_daily'][DAY]['account_cents'],1200)
        self.assertEqual(data['account_daily'][DAY]['unassigned_cents'],1200)
        self.assertEqual(data['account_daily'][DAY]['unknown'],1)
        self.assertIsNone(data['account_daily'][other]['account_cents'])
        self.assertIsNone(data['account_daily'][other]['unassigned_cents'])

    def test_brand_workbook_and_account_never_sum_same_day(self):
        book=dict(state='ready',days=[DAY],totals=[1700],rows=[dict(payer='甲',brand='乙',cents=[1700])])
        proof=dict(source='account',account_cents=1800,known=2,accounts=3,unassigned_cents=1000,
                   mapped=1,unknown=1,mismatches=0,mapping_state='ready')
        data=qc._combine_brand_days(book,{DAY:({('甲','乙'):800},proof)},DAY,DAY)
        self.assertEqual(data['totals'],[1700])
        self.assertEqual(data['rows'],book['rows'])
        self.assertEqual(data['account_daily'][DAY]['account_cents'],1800)
        self.assertEqual(data['evidence'][DAY],{'source':'excel'})


    def test_intake_trims_and_drops_unrelated_fields(self):
        from qa import qc_intake as intake
        raw = json.dumps({**EXPORT,'other':'unused','days':dict(EXPORT['days'],**{'2026-11-24':[ROW],'2026-12-25':[ROW]})}).encode()
        with self.assertRaises(ValueError):
            intake.save_report(json.dumps({**EXPORT,'days':{DAY:[ROW,ROW]}}).encode(),self.folder)
        self.assertEqual(list(self.folder.iterdir()),[])
        message=intake.save_report(raw,self.folder)
        self.assertIn('1 天、1 条',message)
        self.assertEqual(json.loads(qc._private(self.folder/'ads.json',intake.LIMIT)),EXPORT)
        with self.assertRaises(FileExistsError):
            intake.save_report(raw,self.folder)
        with qc.proxy_feed(self.folder) as ok:
            self.assertTrue(ok)
            self.assertEqual(live_compact_ads.project(agent_read.load()),EXPORT)

    def test_intake_origin_and_one_time(self):
        import http.client
        from threading import Thread
        from qa import qc_intake as intake
        with intake.listener(self.folder) as server:
            thread=Thread(target=server.serve_forever,kwargs={'poll_interval':0.01},daemon=True)
            thread.start()
            try:
                def send(origin, content=EXPORT):
                    with_client=http.client.HTTPConnection(server.host,timeout=3)
                    try:
                        with_client.request('POST',server.route,json.dumps(content),
                            {'Content-Type':'application/json','Origin':origin})
                        response=with_client.getresponse()
                        self.assertNotIn(ROW[1],response.read().decode())
                        return response.status
                    finally:
                        with_client.close()
                origin='http://'+server.host
                self.assertEqual(send('http://127.0.0.1:1'),403)
                self.assertEqual(send(origin,{}),400)
                self.assertFalse(server.done)
                self.assertEqual(send(origin),200)
                self.assertTrue(server.done)
                self.assertEqual(send(origin),403)
            finally:
                server.shutdown()
                thread.join()
