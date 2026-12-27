"""Offline checks for the isolated, opt-in hourly Qianchuan preview."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import advertiser_sync
import qc_intraday as hourly


NOW = datetime(2026,12,27,10,5,tzinfo=hourly.jobs.CST)
TODAY = NOW.date().isoformat()
YESTERDAY = '2026-12-26'


class Intraday(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.file = root/'intraday'/'intraday.json'
        self.file.parent.mkdir()
        self.ids = [str(180123456789123400+i) for i in range(127)]
        self.cfg = dict(agent_id='90',account_ids=self.ids,unit='yuan',max_requests=129)
        self.feed = dict(version=1,agent_id=90,days={YESTERDAY:[
            dict(advertiser_id=aid,company_id='10',mismatch=False,cost_cents=1) for aid in self.ids]})
        self.source = root/'daily.json'
        self.source.write_text(json.dumps(self.feed))
        self.config = root/'scope.json'
        self.config.write_text(json.dumps(self.cfg))
        self.config.chmod(0o600)
        env = patch.dict(os.environ,dict(ERP_QC_INTRADAY_FILE=str(self.file),
                          ERP_REBATE_AGENT_ID='90', ERP_AGENT_FILE=str(self.source)),clear=True)
        env.start()
        self.addCleanup(env.stop)
        mock = patch.object(advertiser_sync,'fetch',side_effect=AssertionError('no network'))
        self.network = mock.start()
        self.addCleanup(mock.stop)
        self.calls=[]

    def provider(self, endpoint, token, params):
        self.calls.append(endpoint)
        self.assertEqual(params['start_date'],params['end_date'])
        self.assertEqual(params['start_date'],TODAY)
        if endpoint=='intraday_full':
            ids = params['filtering']['advertiser_ids']
            return dict(code=0,data=dict(page_info=dict(has_more=0,count=len(ids)), data=[
                dict(agent_id=90,advertiser_id=i,company_id=10,roi2_cost=101,stat_cost=99999)
                for i in reversed(ids)]))
        self.assertEqual(endpoint,'qianchuan_spend')
        self.assertEqual(params['fields'],['stat_cost'])
        return dict(code=0,data=dict(list=[dict(advertiser_id=params['advertiser_id'],
                                                stat_date=TODAY,stat_cost='0.29')]))

    def tick(self, when=NOW, provider=None):
        return hourly.refresh(self.cfg,self.feed,'fixture',fetcher=provider or self.provider,clock=lambda:when)

    def test_realistic_scope_safely_isolated_and_same_hour_idempotent(self):
        before = self.source.read_bytes()
        self.assertEqual(hourly.status(NOW)['state'],'missing')
        self.assertEqual(hourly.plan(self.cfg,self.feed,NOW)['requests'],129)
        result = self.tick()
        self.assertEqual(result['state'],'current')
        self.assertEqual((result['requested'],result['verified']),(127,127))
        self.assertTrue(result['temporary'])
        self.assertNotIn(self.ids[0],json.dumps(result))
        self.assertNotIn('accounts',result)
        doc = json.loads(self.file.read_text())
        self.assertNotIn('days',doc)
        self.assertNotIn('fixture',self.file.read_text())
        self.assertEqual(self.file.stat().st_mode & 0o777,0o640)
        self.assertEqual(doc['accounts'][self.ids[-1]],dict(company_id='10',full_cents=101,standard_cents=29))
        self.tick(NOW+timedelta(minutes=15))
        self.assertEqual(self.calls.count('intraday_full'),2)
        self.assertEqual(self.calls.count('qianchuan_spend'),127)
        self.assertEqual(self.source.read_bytes(),before)
        self.assertEqual(hourly.status(NOW+timedelta(minutes=90))['state'],'stale')
        self.assertIsNone(hourly.status(NOW+timedelta(days=1))['verified'])
        db=Mock()
        with self.assertRaises(ValueError):
            advertiser_sync.apply_rows(db,[], 'intraday', True)
        db.execute.assert_not_called()

    def test_bad_late_data_does_not_replace_completed_hour(self):
        self.tick()
        before = self.file.read_bytes()
        for error in ('missing','agent','transfer','date','duplicate','precision','pagination','denied'):
            def broken(endpoint,token,params):
                reply=self.provider(endpoint,token,params)
                data=reply['data']
                if endpoint=='intraday_full':
                    if error=='missing':
                        data['data'].pop()
                    if error=='agent':
                        data['data'][0]['agent_id']=91
                    if error=='transfer':
                        data['data'][0]['company_id']=20
                    if error=='duplicate':
                        data['data'][1]=data['data'][0]
                    if error=='pagination':
                        data['page_info']['has_more']=1
                elif str(params['advertiser_id'])==self.ids[-1]:
                    if error=='date':
                        data['list'][0]['stat_date']=YESTERDAY
                    if error=='precision':
                        data['list'][0]['stat_cost']='0.005'
                    if error=='denied':
                        reply['code']=40100
                return reply
            with self.subTest(error=error),self.assertRaises(ValueError):
                self.tick(NOW+timedelta(hours=1),broken)
            self.assertEqual(self.file.read_bytes(),before)

    def test_scope_and_cli_disabled_without_permissions(self):
        for config in (dict(self.cfg,max_requests=128),dict(self.cfg,account_ids=self.ids+['1']),
                       dict(self.cfg,agent_id='91'),dict(self.cfg,account_ids=self.ids[:1]*2)):
            with self.assertRaises(ValueError):
                hourly.collect(config,self.feed,'fixture',fetcher=self.provider,clock=lambda:NOW)
        with self.assertRaises(ValueError):
            hourly.collect(self.cfg,self.feed,'',fetcher=self.provider,clock=lambda:NOW)
        with redirect_stdout(StringIO()),patch.object(hourly.jobs,'now',return_value=NOW):
            args = ['--config',str(self.config)]
            self.assertEqual(hourly.main(args),0)
            self.assertEqual(hourly.main(args+['--collect']),1)
            os.environ['ERP_QC_INTRADAY_ENABLED']='1'
            self.assertEqual(hourly.main(args+['--collect']),1)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.calls,[])
        self.network.assert_not_called()
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(hourly.status(NOW)['state'],'unconfigured')
        with patch.dict(os.environ,ERP_QC_INTRADAY_FILE=str(self.source)):
            self.assertEqual(hourly.status(NOW)['state'],'unavailable')

    def test_cross_midnight_or_tampered_preview_is_unusable(self):
        start = NOW.replace(hour=23,minute=59)
        with self.assertRaises(ValueError):
            hourly.collect(self.cfg,self.feed,'fixture',fetcher=self.provider,
                clock=lambda:start if not self.calls else start+timedelta(minutes=1))
        self.assertEqual(len(self.calls),1)
        self.tick()
        broken = json.loads(self.file.read_text())
        broken['accounts'].pop(self.ids[0])
        self.file.write_text(json.dumps(broken))
        self.assertEqual(hourly.status(NOW)['state'],'unavailable')
        self.assertIsNone(hourly.status(NOW)['verified'])


if __name__=='__main__':
    unittest.main()
