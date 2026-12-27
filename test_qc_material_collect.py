"""No network or business fixtures. Validate plan coverage, video labels and snapshot boundaries."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from urllib.parse import parse_qs, urlsplit

import qc_material_collect as qc


DAY = '2024-02-29'
AID = '190000000000000031'
CFG = dict(agent_id='92', advertiser_ids=[AID], max_requests=40)


def feed(cents=10000, **extra):
    return dict(version=1,agent_id=92,days={DAY:[dict(
        dict(advertiser_id=AID, cost_cents=cents, mismatch=False),**extra)]})


def plan(number, amount):
    return dict(ad_info=dict(id=number),stats_info=dict(stat_cost=amount))


def video(number, amount):
    return dict(material_info=dict(material_type='VIDEO',video_material=dict(material_id=number)),
                stats_info=dict(stat_cost_for_roi2=amount))


def page(rows, name, number, **meta):
    count = len(rows)
    info = dict(page=number,page_size=100,total_number=count,total_page=(count+99)//100)
    info.update(meta)
    return dict(code=0,data={'page_info':info, name:rows[(number-1)*100:number*100]})


class Provider:
    def __init__(self):
        self.calls = []
        self.plans = {('VIDEO_PROM_GOODS','SMART_BID_CUSTOM'):[plan(1,'70.00')],
                      ('LIVE_PROM_GOODS','SMART_BID_CONSERVATIVE'):[plan(2,30)]}
        self.labels = {(1,qc.FIRST):[video(11,Decimal('25.50')),video(12,10)],
                       (1,qc.QUALITY):[video(12,10),video(13,'19.99')],
                       (2,qc.FIRST):[video(11,20)],(2,qc.QUALITY):[video(11,20)]}

    def __call__(self, endpoint, params):
        self.calls.append((endpoint,params))
        filters = params['filtering']
        if endpoint==qc.PLANS:
            key = params['marketing_goal'], filters['smart_bid_type']
            return page(self.plans.get(key,[]),'ad_list',params['page'])
        if endpoint==qc.MATERIAL:
            tag, = filters['analysis_type']
            return page(self.labels.get((params['ad_id'],tag),[]),'ad_material_infos',params['page'])
        raise AssertionError('Unexpected endpoint')


class QcVideoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'video.json'
        env = patch.dict(os.environ,{'ERP_QC_MATERIAL_FILE':str(self.path),'ERP_REBATE_AGENT_ID':'92'},clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.get = Provider()
        no_live_calls = patch('http.client.HTTPSConnection',side_effect=AssertionError('No network'))
        self.http = no_live_calls.start()
        self.addCleanup(no_live_calls.stop)

    def run_job(self, cents=10000):
        return qc.collect(CFG,DAY,feed(cents),get=self.get)

    def test_both_goals_strategies_and_independent_video_queries(self):
        row = self.run_job()[AID]
        self.assertEqual(row,dict(plans=2,full_cents=10000,first_cents=5550,quality_cents=4999,overlap_cents=3000))
        self.assertEqual(len(self.get.calls),8)
        for endpoint,args in self.get.calls:
            self.assertEqual(args['advertiser_id'],int(AID))
            self.assertEqual(args['page_size'],100)
            if endpoint==qc.PLANS:
                self.assertEqual(args['start_time'],DAY+' 00:00:00')
                self.assertEqual(args['end_time'],DAY+' 23:59:59')
                self.assertEqual(args['fields'],['stat_cost'])
                if args['marketing_goal']=='VIDEO_PROM_GOODS':
                    self.assertEqual(args['filtering']['status'],'ALL_INCLUDE_DELETED')
            else:
                self.assertEqual(args['fields'],['stat_cost_for_roi2'])
                filt=args['filtering']
                self.assertEqual((filt['start_date'],filt['end_date']),(DAY,DAY))
                self.assertEqual((filt['material_type'],filt['material_status']),('VIDEO','ALL'))
                self.assertIn(filt['analysis_type'],[[qc.FIRST],[qc.QUALITY]])

    def test_full_page_and_empty_tag_are_not_missing(self):
        self.get.plans={('VIDEO_PROM_GOODS','SMART_BID_CUSTOM'):[plan(1,'1.01')]+[plan(i,0) for i in range(2,102)]}
        self.get.labels={(1,qc.FIRST):[video(i,'0.01') for i in range(1,102)]}
        row = self.run_job(101)[AID]
        self.assertEqual(row['plans'],101)
        self.assertEqual((row['first_cents'],row['quality_cents'],row['overlap_cents']),(101,0,0))
        self.assertEqual([k for k,p in self.get.calls if p['page']==2],[qc.PLANS,qc.MATERIAL])

    def test_empty_plan_list_even_for_zero_is_not_a_confirmed_zero(self):
        self.get.plans.clear()
        self.assertEqual(self.run_job(0),{})
        self.assertEqual(self.get.calls,[])
        with self.assertRaises(ValueError):
            self.run_job()
        self.assertFalse(any(k==qc.MATERIAL for k,_ in self.get.calls))

    def test_an_inactive_account_does_not_block_others_or_unverify_spend(self):
        incoming = feed()
        incoming['days'][DAY].append(dict(advertiser_id='1234',cost_cents=0,mismatch=False))
        rows = qc.collect(dict(CFG,advertiser_ids=[AID,'1234']),DAY,incoming,get=self.get)
        self.assertEqual(set(rows),{AID})
        qc.publish('92',DAY,rows)
        self.assertIsNone(qc.lookup('92',DAY,'1234',0))

    def test_stop_before_material_calls_on_plan_mismatch_or_duplicates(self):
        with self.assertRaises(ValueError):
            self.run_job(9999)
        self.get.plans[('LIVE_PROM_GOODS','SMART_BID_CUSTOM')]=[plan(1,70)]
        with self.assertRaises(ValueError):
            self.run_job()
        self.assertFalse(any(k==qc.MATERIAL for k,_ in self.get.calls))

    def test_mismatch_overflow_duplicate_and_invalid_video(self):
        for items in ([video(12,'9.99')],[video(14,'35')],[video(11,1),video(11,1)],
                      [video(11,'2.001')],[video(11,None)],[video(11,True)],
                      [dict(video(11,1),advertiser_id=78)],[dict(video(11,1),ad_id=79)]):
            with self.subTest(items=items),self.assertRaises(ValueError):
                self.get.labels[1,qc.QUALITY]=items
                self.run_job()

    def test_pagination_gaps_errors_and_budget(self):
        for response in (dict(code=40100),page([plan(1,100)],'ad_list',1,total_number=2),
                         page([],'ad_list',2),page([],'ad_list',1,total_page=3)):
            with self.assertRaises(ValueError):
                qc.collect(CFG,DAY,feed(),get=lambda *a:response)
        with self.assertRaises(ValueError):
            qc.collect(dict(CFG,max_requests=5),DAY,feed(),get=self.get)
        self.assertEqual(len(self.get.calls),5)

    def test_no_requests_without_confirmed_scope_and_closed_day(self):
        for raw in (feed(None),feed(mismatch=True),dict(feed(),agent_id=42),feed(advertiser_id='23')):
            with self.assertRaises(ValueError):
                qc.collect(CFG,DAY,raw,get=self.get)
        with self.assertRaises(ValueError):
            qc.collect(CFG,datetime.now(qc.CN).date().isoformat(),feed(),get=self.get)
        with self.assertRaises(ValueError):
            qc.collect(dict(CFG,advertiser_ids=[AID,AID]),DAY,feed(),get=self.get)
        self.assertEqual(self.get.calls,[])

    def test_full_roster_three_batches_and_no_partial_last_batch(self):
        ids = [str(int(AID)+i) for i in range(127)]
        cfg = dict(CFG,advertiser_ids=ids,require_all=True,max_requests=1200)
        source = feed()
        source['days'][DAY] = [dict(advertiser_id=a,cost_cents=10000,mismatch=False) for a in ids]
        plan = qc.run_schedule(cfg,source,day=DAY)
        self.assertEqual(plan['days'],[dict(day=DAY,query_accounts=127,batches=3,minimum_requests=762)])
        self.assertEqual(plan['requests'],0)
        self.assertFalse(self.path.exists())
        result = qc.run_schedule(cfg,source,day=DAY,enabled=True,get=self.get)
        self.assertEqual(result['requests'],127*8)
        self.assertEqual(result['days'][0]['verified'],127)
        self.assertEqual(set(json.loads(self.path.read_text())['days'][DAY]),set(ids))
        saved = self.path.read_bytes()
        self.get.calls.clear()
        def deny_last(endpoint,params):
            if params['advertiser_id']==int(ids[-1]):
                return dict(code=40100)
            return self.get(endpoint,params)
        with self.assertRaises(ValueError):
            qc.run_schedule(cfg,source,day=DAY,enabled=True,get=deny_last)
        self.assertEqual(len(self.get.calls),126*8)
        self.assertEqual(self.path.read_bytes(),saved)
        with self.assertRaises(ValueError):
            qc.run_schedule(dict(cfg,max_requests=800),source,day=DAY,enabled=True,get=self.get)
        self.assertEqual(self.path.read_bytes(),saved)
        for bad in (dict(cfg,advertiser_ids=ids[:-1]),dict(cfg,advertiser_ids=ids+[ids[0]]),
                    dict(cfg,require_all='yes'),dict(cfg,advertiser_ids=[str(i) for i in range(1,202)])):
            with self.assertRaises(ValueError):
                qc.run_schedule(bad,source,day=DAY)

    def test_bounded_backfill_uses_existing_verified_rows_and_skips_unknown_days(self):
        days = [(datetime.now(qc.CN).date()-timedelta(days=i)).isoformat() for i in range(1,9)]
        source = feed()
        source['days'] = {d:feed()['days'][DAY] for d in days}
        del source['days'][days[2]]
        good = self.run_job()
        qc.publish('92',days[1],good)
        qc.publish('92',days[3],{AID:dict(good[AID],full_cents=11000)})
        before = self.path.read_bytes()
        self.get.calls.clear()
        self.assertEqual(len(qc.run_schedule(CFG,source)['days']),1)
        plan = qc.run_schedule(CFG,source,backfill_from=days[-1])
        self.assertEqual([info['day'] for info in plan['days']],[days[0],days[3],days[4]])
        self.assertEqual(plan['blocked_days'],[days[2]])
        self.assertEqual(plan['pending_days'],[days[5],days[6]])
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(self.get.calls,[])
        result = qc.run_schedule(CFG,source,backfill_from=days[-1],enabled=True,get=self.get)
        self.assertEqual(result['requests'],24)
        self.assertEqual(qc.lookup('92',days[3],AID,10000)['first_cents'],5550)
        self.assertIsNone(qc.lookup('92',days[5],AID,10000))
        self.assertEqual([r['day'] for r in qc.run_schedule(CFG,source,backfill_from=days[-1])['days']],
                         [days[0],days[5],days[6]])

    def test_backfill_retries_resume_without_requerying_a_verified_day(self):
        today = datetime.now(qc.CN).date()
        days = [(today-timedelta(days=i)).isoformat() for i in (1,2)]
        source = feed()
        source['days'] = {d:feed()['days'][DAY] for d in days}
        cfg = dict(CFG,max_requests=8)
        def repair():
            return qc.run_schedule(cfg,source,enabled=True,backfill_from=days[-1],get=self.get)
        first = repair()
        self.assertEqual(first['pending_days'],[days[1]])
        self.assertEqual(first['requests'],8)
        retry = repair()
        self.assertEqual(retry['pending_days'],[])
        self.assertEqual(retry['days'][0]['query_accounts'],0)
        self.assertEqual(retry['requests'],8)
        self.assertEqual(repair()['requests'],0)
        self.assertEqual(len(self.get.calls),16)

    def test_lookup_scoped_cached_cross_day_merge_and_tamper(self):
        self.assertIsNone(qc.lookup('92',DAY,AID,10000))
        rows = self.run_job()
        qc.publish('92',DAY,rows)
        expected = dict(first_cents=5550, quality_cents=4999, overlap_cents=3000)
        self.assertEqual(qc.lookup(92,DAY,AID,10000),expected)
        self.assertEqual(self.path.stat().st_mode & 0o777,0o640)
        for params in [('93',DAY,AID,10000),('92',DAY,AID,9999),('92',DAY,'12',10000),
                       ('92','2024-03-01',AID,10000),('92',DAY,AID,None)]:
            self.assertIsNone(qc.lookup(*params))
        qc.publish('92',DAY,{'12':rows[AID]})
        qc.publish('92','2024-03-01',rows)
        self.assertEqual(qc.lookup('92',DAY,'12',10000),expected)
        self.assertEqual(qc.lookup('92',DAY,AID,10000),expected)
        with self.assertRaises(ValueError):
            qc.publish('93',DAY,rows)
        raw=json.loads(self.path.read_text())
        raw['days'][DAY][AID]['quality_cents'] += 1
        self.path.write_text(json.dumps(raw))
        self.assertIsNone(qc.lookup('92',DAY,AID,10000))
        with self.assertRaises(ValueError):
            qc.publish('92',DAY,rows)

    def test_cli_off_by_default_and_failure_atomic(self):
        config = self.path.with_name('config.json')
        config.write_text(json.dumps(CFG))
        source = self.path.with_name('feed.json')
        source.write_text(json.dumps(feed()))
        os.environ['ERP_AGENT_FILE']=str(source)
        args = ['--config',str(config),'--day',DAY]
        with redirect_stdout(io.StringIO()), patch.object(qc,'_get',side_effect=self.get),patch('time.sleep'):
            self.assertEqual(qc.main(args),0)
            self.assertEqual(self.get.calls,[])
            self.assertFalse(self.path.exists())
            self.assertEqual(qc.main(args+['--collect']),0)
            before=self.path.read_bytes()
            self.get.labels[2,qc.QUALITY]=[video(11,2)]
            self.assertEqual(qc.main(args+['--collect']),1)
            self.assertEqual(self.path.read_bytes(),before)

    def test_only_https_get_token_in_header_no_redirect_or_secret_in_snapshot(self):
        os.environ['ERP_QC_MATERIAL_TOKEN']='local-only-fixture'
        self.http.side_effect=None
        conn=self.http.return_value
        def respond(method,url,headers):
            self.assertEqual(method,'GET')
            self.assertEqual(headers['Access-Token'],'local-only-fixture')
            self.assertNotIn('local-only-fixture',url)
            target=urlsplit(url)
            args={k:(v[0] if k in ('marketing_goal','start_time','end_time') else json.loads(v[0]))
                  for k,v in parse_qs(target.query).items()}
            obj=self.get(target.path,args)
            conn.getresponse.return_value=Mock(status=200,read=Mock(return_value=json.dumps(obj,default=str).encode()))
        conn.request.side_effect=respond
        with patch('time.sleep'):
            rows=qc.collect(CFG,DAY,feed())
        qc.publish('92',DAY,rows)
        self.assertNotIn('local-only-fixture',self.path.read_text())
        self.assertNotIn('material_id',self.path.read_text())
        self.assertEqual({c.args[0] for c in self.http.call_args_list},{'api.oceanengine.com'})
        conn.request.side_effect=None
        conn.getresponse.return_value=Mock(status=302)
        with self.assertRaises(ValueError):
            qc._get(qc.PLANS,{})
        with self.assertRaises(ValueError):
            qc._get('/other',{})


if __name__=='__main__':
    unittest.main()
