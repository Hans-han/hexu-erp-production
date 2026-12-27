"""Replay a three-way matched account set without network or live credentials."""
import json
import os
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_read
from qa import fangzhou_days as ad, local_qc_reports as qc

HISTORY = '2025-03-01'
DAY = '2025-03-02'


class PromotionDayTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        source = self.root/'orders-partial.sqlite3'
        source.touch()
        env = patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_FULL_SUITE='',
                         ERP_JKY_ORDERS_FILE=str(source))
        env.start()
        self.addCleanup(env.stop)
        raw = json.dumps(dict(source='qianchuan_agent',days={
            HISTORY:[['1','a','81','甲',960,False],['2','b','82','乙',0,False]]
        })).encode()
        p = self.root/'ads.json'
        p.write_bytes(raw)
        p.chmod(0o600)
        self.base=qc._feed(raw,HISTORY,DAY)
        self.ads=dict(agent_id='331',days={day:dict(
            observed_from=DAY+'T10:04:00+08:00', observed_to=DAY+'T10:05:00+08:00',accounts={
                '1':dict(live_cents=333,goods_cents=627,standard_cents=40,name='a',customer='甲',company_id='81'),
                '2':dict(live_cents=0,goods_cents=0,standard_cents=0,name='b',customer='乙',company_id='82')
            }) for day in (HISTORY,DAY)})
        self.snap=dict(day=DAY,first_cents=100,quality_cents=20,overlap_cents=20,
                       first_rows=2,quality_rows=1,captured_at=DAY+'T10:01:00+08:00',
                       rows=[dict(account_id='1,2',cost_cents=20),dict(account_id='1',cost_cents=80)])
        self.full = ad.combine(self.base,self.ads)

    def test_both_tags_one_amount_and_correct_denominator(self):
        ref=ad.reference(self.snap,self.full)
        self.assertEqual([ref[k] for k in ('total_cents','full_cents','first_bps','quality_bps','accounts')],
                         [1000,960,1000,200,2])
        self.assertNotIn(DAY,self.base['days'])
        self.assertNotIn('grant_cents',self.full['days'][DAY][0])

    def test_mismatched_day_or_window_or_account(self):
        for captured in [HISTORY+'T10:01:00+08:00',DAY+'T10:23:00+08:00','2025-03-03T00:00:00+08:00']:
            self.assertIsNone(ad.reference(dict(self.snap,captured_at=captured),self.full))
        for scope in ['3','1,3','2']:
            snap=deepcopy(self.snap)
            snap['rows'][0]['account_id']=scope
            self.assertIsNone(ad.reference(snap,self.full))

    def test_anchor_crosscheck_and_no_partial_roster(self):
        for issue in ['cost','missing','owner','negative','window','date']:
            doc=deepcopy(self.ads)
            now=doc['days'][DAY]
            if issue=='cost':doc['days'][HISTORY]['accounts']['1']['goods_cents']+=1
            if issue=='owner':now['accounts']['1']['company_id']='911'
            if issue=='missing':del now['accounts']['2']
            if issue=='negative':now['accounts']['1']['standard_cents']=-1
            if issue=='window':now['observed_to']=DAY+'T11:00:00+08:00'
            if issue=='date':del doc['days'][HISTORY]
            with self.subTest(issue),self.assertRaises(ValueError):
                ad.combine(self.base,doc)

    def test_private_overlay_only_and_replay(self):
        p=self.root/'ads.json'
        before=p.read_bytes()
        files=[Path('账户列表-'+str(int(datetime.fromisoformat(self.ads['days'][DAY][k]).timestamp()*1000))+'_2.xlsx')
               for k in ('observed_from','observed_to','observed_to')]
        parsed=dict(agent_id='331',days={d:v['accounts'] for d,v in self.ads['days'].items()})
        with patch.object(ad.fangzhou_spend_import,'read',return_value=parsed):
            ad.publish(self.root,[files])
            ad.publish(self.root,[files])
            with patch.dict(os.environ,ERP_FULL_SUITE='1'):
                self.assertIs(self.base,ad.mount(self.root,self.base,DAY))
                with self.assertRaises(ValueError):ad.publish(self.root,[files])
            with patch.dict(os.environ,ERP_JKY_ORDERS_FILE='/elsewhere/orders.sqlite3'):
                self.assertIs(self.base,ad.mount(self.root,self.base,DAY))
            self.assertEqual(p.read_bytes(),before)
            with qc.proxy_feed(self.root,start=HISTORY,end=DAY) as ok:
                self.assertTrue(ok)
                self.assertEqual(agent_read.load()['days'][DAY][0]['standard_cents'],40)
                self.assertEqual(ad.with_reference(self.root,self.snap)['promotion_reference']['total_cents'],1000)
        self.assertEqual(len(list(self.root.glob('fangzhou-history-*'))),0)


if __name__=='__main__':
    unittest.main()
