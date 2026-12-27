"""No credentials or network. Validate single-date standard promotion reads."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import qc_collect as qc
import oauth_profile
from test_qc_collect import FakeResponse, _make_bid


DAY = '2026-12-13'
CONFIG = dict(account_ids=['1001'], unit='yuan')
PATH = 'v1.0/qianchuan/report/advertiser/get'


class StandardReport(unittest.TestCase):
    def setUp(self):
        self.requests=[]
        patcher=patch.object(qc, '_beijing_today', return_value=dt.date(2026,12,15))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)

    def api(self,path,params):
        self.requests.append((path,params))
        if path == '2/agent/advertiser/select':
            return dict(advertiser_ids=[1001,1002],page_info=dict(page=1,total_number=2,total_page=1))
        if path == '2/agent/adv/bidding/list/query':
            rows=[dict(_make_bid(90,aid),yes_cost=200,yes_roi2_cost=123) for aid in (1001,1002)]
            return dict(data=rows,page_info=dict(has_more=False,cursor=0))
        if path == '2/agent/adv/cost_report/list/query':
            return dict(list=[],page_info=dict(page=1,total_number=0))
        self.assertEqual(path,PATH)
        self.assertEqual(params['start_date'],DAY)
        self.assertEqual(params['end_date'],DAY)
        self.assertEqual(json.loads(params['fields']),['stat_cost'])
        self.assertEqual(json.loads(params['filtering'])['marketing_goal'],'ALL')
        return dict(list=[dict(advertiser_id=params['advertiser_id'],stat_cost='12.39',date=DAY)])

    def test_allowlist_day_amount_and_persistence(self):
        original = qc.fetch_day(DAY,90,self.api)
        self.assertEqual(len(self.requests),3)
        self.assertNotIn('standard_cents', original['bids'][0])
        self.requests.clear()
        snapshot = qc.fetch_day(DAY,90,self.api,standard_report=CONFIG)
        self.assertEqual(len(self.requests),4)
        self.assertEqual(self.requests[-1][1]['advertiser_id'],1001)
        first,other=snapshot['bids']
        self.assertEqual((first['stat_cost'],first['roi2_cost'],first['standard_cents']), (1000,400,1239))
        self.assertNotIn('standard_cents',other)
        qc.save_day_snapshot(self.state,snapshot)
        saved=json.loads((self.state/'days'/(DAY+'.json')).read_text())
        self.assertEqual(saved['bids'][0]['standard_day'],DAY)
        self.assertEqual(saved['bids'][0]['standard_cents'],1239)

    def test_zero_fen_amounts_and_bad_scope(self):
        self.assertEqual(qc._standard_amount({'stat_cost':0},1001,DAY,'yuan'),0)
        self.assertEqual(qc._standard_amount({'stat_cost':123},1001,DAY,'fen'),123)
        for config in (dict(account_ids=[1001],unit='yuan'),dict(CONFIG,account_ids=[]),
                       dict(CONFIG,account_ids=['1001','1001']),dict(CONFIG,unit='auto'),dict(CONFIG,url='url')):
            with self.assertRaises(qc.CollectError):
                qc.fetch_day(DAY,90,self.api,standard_report=config)
        self.assertFalse(self.requests)
        with self.assertRaises(qc.CollectError):
            qc.fetch_day(DAY,90,self.api,standard_report=dict(CONFIG,account_ids=['2002']))
        self.assertEqual(len(self.requests),3)

    def test_invalid_or_partial_result_never_used(self):
        for data in (dict(stat_cost=None),dict(stat_cost=True),dict(stat_cost='1.001'),dict(stat_cost=-1),
                     dict(stat_cost=3,advertiser_id='1002'),dict(stat_cost=4,stat_date='2026-12-12'),
                     dict(list=[]),dict(list=[dict(stat_cost=3)]*2),dict(yes_cost=22),
                     dict(stat_cost=4,page_info=dict(total_number=2)),dict(list=[dict(stat_cost=5)],stat_cost=5)):
            with self.assertRaises(qc.CollectError):
                qc._standard_amount(data,1001,DAY,'yuan')

    def test_read_failure_bounded_and_preserves_main_metrics(self):
        def unavailable(path,params):
            if path == PATH:
                self.requests.append((path,params))
                raise qc.CollectError('rejected')
            return self.api(path,params)
        snapshot = qc.fetch_day(DAY,90,unavailable,standard_report=dict(CONFIG,account_ids=['1001','1002']))
        self.assertEqual(len(self.requests),4)
        for row in snapshot['bids']:
            self.assertEqual(row['roi2_cost'],400)
            self.assertEqual(row['standard_issue'],'unavailable')
            self.assertNotIn('standard_cents',row)

    def many(self, fail=None):
        ids = list(range(1001, 1128))
        self.config = dict(account_ids=list(map(str, ids)), unit='fen', require_all=True)
        self.called = []
        def api(path, params):
            if path == '2/agent/advertiser/select':
                page = params['page']
                return dict(advertiser_ids=ids[(page-1)*100:page*100],
                            page_info=dict(page=page,total_number=len(ids),total_page=2))
            if path == '2/agent/adv/bidding/list/query':
                batch = json.loads(params['filtering'])['advertiser_ids']
                return dict(data=[_make_bid(90,aid) for aid in batch],
                            page_info=dict(has_more=False,cursor=0))
            if path == '2/agent/adv/cost_report/list/query':
                return dict(list=[],page_info=dict(page=1,total_number=0))
            self.assertEqual(path, PATH)
            aid = params['advertiser_id']
            self.called.append(aid)
            if aid == fail:
                raise qc.CollectError('failure')
            return dict(advertiser_id=aid,date=DAY,stat_cost=aid-1001)
        return api

    def test_three_batches_do_not_round_or_omit_zero(self):
        api = self.many()
        snap = qc.fetch_day(DAY,90,api,standard_report=self.config)
        self.assertEqual(self.called, list(range(1001,1128)))
        self.assertEqual([r['standard_cents'] for r in snap['bids']],list(range(127)))
        self.assertEqual(qc.standard_coverage(snap,self.config),dict(
            accounts=127,requested=127,verified=127,batches=3,all_accounts=True,owner_conflicts=0))
        snap['bills'] = [dict(adv_id=1001,company_id=999,first_agent_id=90,attribution_date=DAY)]
        self.assertEqual(qc.standard_coverage(snap,self.config)['verified'],126)

    def test_late_failure_preserves_previous_daily_file(self):
        api = self.many()
        original = qc.fetch_day(DAY,90,api,standard_report=self.config)
        qc.save_day_snapshot(self.state,original)
        target = self.state/'days'/(DAY+'.json')
        before = target.read_bytes()
        api = self.many(fail=1125)
        def http(method,path,params,*args,**kwargs):
            return api(path,params)
        with patch.object(qc.mo,'_PROFILE',oauth_profile.get_profile('qianchuan')), \
                patch.object(qc,'_load_agent_config',return_value=(90,self.config)), \
                patch.object(qc,'_get_valid_access_token',return_value='fixture'), \
                patch.object(qc,'_verify_agent_authorization'), patch.object(qc,'_http_call',side_effect=http):
            with self.assertRaisesRegex(qc.CollectError,'未替换'):
                qc.run_collect(DAY,state_dir=self.state,min_request_interval=0)
        self.assertEqual(self.called,list(range(1001,1126)))
        self.assertEqual(target.read_bytes(),before)
        self.assertFalse((target.parent/'history').exists())

    def test_require_all_stops_on_a_new_account_before_supplemental_calls(self):
        api = self.many()
        self.config['account_ids'].pop()
        with self.assertRaisesRegex(qc.CollectError,'未覆盖'):
            qc.fetch_day(DAY,90,api,standard_report=self.config)
        self.assertFalse(self.called)
        for cfg in (dict(self.config,require_all='true'),
                    dict(self.config,account_ids=list(map(str,range(1,202))))):
            with self.assertRaises(qc.CollectError):
                qc._standard_config(cfg)

    def test_secure_config_and_http_get_only(self):
        cfg=self.state/'agent.json'
        cfg.write_text(json.dumps(dict(agent_id=90,standard_report=CONFIG)))
        os.chmod(cfg,0o600)
        self.assertEqual(qc._load_agent_config(cfg),(90,CONFIG))
        with patch('qc_collect.http.client.HTTPSConnection') as tls, patch('qc_collect.time.sleep') as wait:
            tls.return_value.getresponse.side_effect=[
                FakeResponse(b'{"code":0,"data":{"stat_cost":45.67}}'),FakeResponse(b'',status=429)]
            data=qc._http_call('GET',PATH,{'start_date':DAY,'end_date':DAY},{})
            self.assertEqual(qc._standard_amount(data,1001,DAY,'yuan'),4567)
            method,url=tls.return_value.request.call_args.args
            self.assertEqual(method,'GET')
            self.assertEqual(urlsplit(url).path,'/open_api/'+PATH+'/')
            self.assertEqual(parse_qs(urlsplit(url).query),dict(start_date=[DAY],end_date=[DAY]))
            with self.assertRaises(qc.CollectError):
                qc._http_call('GET',PATH,{},{})
            with self.assertRaises(qc.CollectError):
                qc._http_call('POST',PATH,{},{})
            with self.assertRaises(qc.CollectError):
                qc._http_call('GET','v1.0/invalid',{},{})
            self.assertEqual(tls.call_count,2)
            wait.assert_not_called()
