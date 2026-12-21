"""Synthetic offline sales windows. No external services or credentials."""
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import jky_history as hist
import order_snapshot as snap
from sales_reader import refresh
from test_order_reader import sample,reply

START='2026-12-14 00:00:00'
END='2026-12-14 23:59:59'
NOW=dt.datetime(2026,12,15,20)
APP='PRIVATE-TEST-APP'


class History(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file=Path(folder.name)/'history'
        self.current=Path(folder.name)/'current'
        clock=patch.object(snap,'_now',return_value=NOW)
        self.clock=clock.start()
        self.addCleanup(clock.stop)

    def read(self,number='JK-00001',**params):
        return hist.read(self.file,dict(order_no=number,**params))

    def save(self,*orders,start=START,end=END):
        archived={}
        part=snap.collect(start,end,lambda _:reply(list(orders)),archive=archived)
        hist.record(self.file,APP,part,archived)

    def test_stable_latest_by_modification_replaces_lines_and_preserves_tombstones(self):
        sku=sample(1)['goodsDetail'][0]
        self.save(sample(1,gmtModified='2026-12-14 11:45:00',goodsDetail=[sku,dict(sku,subTradeId='2')]))
        self.assertEqual(self.read()['total'],2)
        self.save(sample(1,gmtModified='2026-12-14 12:00:00',goodsDetail=[dict(sku,sellCount=5)]))
        self.save(sample(1,gmtModified='2026-12-14 05:00:00'))
        self.assertEqual(self.read()['total'],1)
        self.assertEqual(self.read()['rows'][0]['qty'],5)
        self.save(sample(1,gmtModified='2026-12-14 12:00:01',isDelete=True))
        self.save(sample(1,gmtModified='2026-12-14 06:00:00'))
        self.assertEqual(self.read()['match'],'excluded')
        self.assertFalse(self.read()['rows'])
        self.assertIsNone(self.read()['total'])
        self.assertNotIn(b'PRIVATE',self.file.read_bytes())

    def test_conflict_blocks_whole_segment_and_wrong_application_rejected(self):
        self.save(sample(1))
        with self.assertRaises(ValueError):
            self.save(sample(2),sample(1,tradeStatus=5010))
        self.assertEqual(self.read()['rows'][0]['status'],'9090')
        self.assertEqual(self.read('JK-00002')['match'],'missing')
        with self.assertRaises(ValueError):
            hist.backfill(self.file,'wrong',self.fail,START,END,2)
        self.assertEqual(self.read()['total'],1)

    def test_gaps_latest_visibility_stale_and_no_partial_resume(self):
        fetch=Mock(return_value=reply([],totalResults=0))
        result=hist.backfill(self.file,APP,fetch,START,END,2)
        self.assertEqual(result,dict(state='pending',calls=2,gaps=1))
        self.assertEqual(self.read()['gaps'],[dict(start=START,end='2026-12-14 11:59:59')])
        self.assertTrue(self.read()['pending'])
        result=hist.backfill(self.file,APP,fetch,START,END,2)
        self.assertEqual(result,dict(state='complete',calls=2,gaps=0))
        self.assertEqual([c.args[0]['startModified'][11:] for c in fetch.call_args_list],
                         ['18:00:00','12:00:00','06:00:00','00:00:00'])
        self.assertFalse(self.read()['pending'])
        self.assertEqual(hist.backfill(self.file,APP,self.fail,START,END,1)['calls'],0)
        self.clock.return_value+=dt.timedelta(days=1)
        self.assertEqual(self.read()['state'],'stale')

    def test_budget_split_without_skipping_rows_or_persisting_raw_data(self):
        def fetch(req):
            self.assertEqual(set(req['fields'].split(',')),set(snap.FIELDS))
            lower,upper=map(snap.date_time,(req['startModified'],req['endModified']))
            if (upper-lower)>dt.timedelta(hours=3):
                return reply([],totalResults=250)
            return reply([sample(i,gmtModified=req['startModified']) for i in range(1,31)],totalResults=30)
        def backfill():
            return hist.backfill(self.file,APP,fetch,START,'2026-12-14 05:59:59',1)
        self.assertEqual(backfill()['state'],'pending')
        self.assertEqual(self.read()['match'],'missing')
        self.assertEqual(backfill()['state'],'pending')
        self.assertEqual(backfill()['state'],'complete')
        self.assertEqual(self.read()['modified_at'],'2026-12-14 03:00:00')
        self.assertEqual(self.read()['total'],1)
        self.assertNotIn(b'PRIVATE',self.file.read_bytes())

    def test_archive_on_existing_job_no_extra_calls_and_untouched_rolling_snapshot(self):
        fetch=Mock(return_value=reply([sample(1)],totalResults=1))
        stored=refresh(self.current,fetch,snap.date_time(END),application=APP,history=self.file)
        self.assertEqual(fetch.call_count,1)
        self.assertEqual(stored['rows'],self.read()['rows'])
        before=self.current.read_bytes()
        hist.backfill(self.file,APP,lambda _:reply([],totalResults=0),
                      '2026-12-10 00:00:00','2026-12-10 05:59:59',1)
        self.assertEqual(self.current.read_bytes(),before)
        self.assertEqual(self.read()['gap_count'],1)
        with self.assertRaises(ValueError):
            refresh(self.current,self.fail,snap.date_time(END),application=APP,history=self.current)

    def test_missing_or_partial_cursor_never_archived(self):
        versions={}
        with self.assertRaises(ValueError):
            snap.collect(START,END,lambda _:reply([sample(1)],totalResults=2),page_size=1,archive=versions)
        self.assertEqual(versions,{})
        with self.assertRaises(ValueError):
            hist.backfill(self.file,APP,lambda _:reply([sample(1)],totalResults=4),START,END,10)
        self.assertEqual(self.read()['match'],'missing')
        self.assertTrue(self.read()['pending'])

    def test_exact_lookup_ambiguous_order_no_and_limits(self):
        self.assertEqual(self.read()['state'],'unconfigured')
        with self.assertRaises(ValueError):
            hist.read(self.file,{})
        for number in ('',None,1234,'   ',' A','\n'):
            with self.assertRaises(ValueError):
                self.read(number)
        self.save(sample(1),sample(2,tradeNo='JK-00001'))
        self.assertEqual(self.read()['match'],'ambiguous')
        self.assertFalse(self.read()['rows'])
        self.assertEqual(self.read('00001')['match'],'missing')
        with self.assertRaises(ValueError):
            self.read(offset=-1)
        self.file.write_bytes(b'invalid')
        self.assertEqual(self.read()['state'],'error')

    def test_http_join_both_files_with_exact_order(self):
        import os
        import test_business_desks as desks
        import test_jky_settlement as settlement
        import jky_settlement
        fixture=desks.Desks()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.save(sample(1),sample(2))
        second=self.file.with_suffix('.json')
        page=settlement.response([settlement.document(order='JK-00001')])
        with patch.object(jky_settlement.fin,'_now',return_value=settlement.NOW):
            self.assertEqual(jky_settlement.refresh(second,settlement.CONFIG,settlement.listen(page)),1)
        os.environ.update(ERP_JKY_HISTORY_FILE=str(self.file),ERP_JKY_SETTLEMENT_FILE=str(second))
        path='/api/trade/orders?source=jackyun&view='
        for who in (fixture.client,fixture.login('preview')):
            for view in ('history','settlement'):
                url=path+view+'&order_no=JK-00001'
                got=who.call(url)
                self.assertEqual((got['order_no'],got['total']),('JK-00001',1))
                self.assertNotIn('PRIVATE',str(got))
                self.assertNotIn('must-discard',str(got))
                who.call(url+'&order_no=JK-00002',expected=400)
                who.call(path+view+'&order_no=',expected=400)
            who.call(path+'history',expected=400)
            self.assertEqual(who.call(path+'history&order_no=00001')['match'],'missing')
            self.assertEqual(who.call(path+'settlement&order_no=00001')['total'],0)

    def test_line_pagination(self):
        details=[dict(sample(1)['goodsDetail'][0],subTradeId=i) for i in range(26)]
        self.save(sample(1,goodsDetail=details))
        first,last=self.read(),self.read(offset='25')
        self.assertEqual(first['next_offset'],25)
        self.assertEqual(last['next_offset'],None)
        self.assertEqual(len({r['line_id'] for r in first['rows']+last['rows']}),26)
