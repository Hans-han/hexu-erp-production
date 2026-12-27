"""Offline Jackyun page budget, fixed-window resume and publication checks."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import order_snapshot as snap
import sales_delivery
import sales_reader as reader
from test_order_reader import sample, reply


END = datetime(2026,12,17,18,0,0)
START = END - timedelta(days=1) + reader.SECOND
STAMP = lambda d: d.strftime(snap.TIME_FORMAT)


class SalesResume(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root/'orders.sqlite3'
        self.resume = self.root/'orders.sqlite3.resume'
        clock = patch.object(snap,'_now',return_value=END+timedelta(minutes=2))
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.calls = []
        self.records = []
        self.totals = True
        self.before = reader.refresh(self.file,lambda _: reply([sample(700,gmtModified=STAMP(START))]),START)
        self.backup = self.file.read_bytes()

    def populate(self, n):
        # One order precisely at both ends of each six-hour interval.
        for i in range(n):
            for hour in (0,6,12,18):
                modified = END - timedelta(hours=hour,seconds=i*21599//max(n-1,1))
                self.records.append(sample(10000*hour+i,gmtModified=STAMP(modified)))
        self.records[0]['isDelete'] = True
        self.records[1]['goodsDetail'] = []

    def fetch(self,params):
        self.calls.append(params)
        assert len(self.calls)<=20 and params['pageSize']<=200
        assert params['scrollId']==('PRIVATE-CURSOR' if params['pageIndex'] else '')
        assert set(params['fields'].split(','))==set(snap.FIELDS) | set(sales_delivery.FIELDS)
        rows=[r for r in self.records if params['startModified']<=r['gmtModified']<=params['endModified']]
        start=params['pageIndex']*params['pageSize']
        meta={'totalResults':len(rows)} if self.totals else {}
        return reply(rows[start:start+params['pageSize']],scrollId='PRIVATE-CURSOR',**meta)

    def refresh(self,app='PRIVATE-KEY'):
        self.calls.clear()
        return reader.refresh(self.file,self.fetch,self.clock.return_value-timedelta(minutes=2),
                              segment_hours=6,application=app)

    def test_4004_orders_resume_after_six_hours_including_both_edges(self):
        self.populate(1001)
        first=self.refresh()
        self.assertEqual(len(self.calls),20)
        self.assertEqual((first['state'],first['total']),('pending',3001))
        self.assertEqual(self.file.read_bytes(),self.backup)
        self.assertEqual(self.resume.stat().st_mode&0o777,0o600)
        self.assertNotIn(b'PRIVATE',self.resume.read_bytes())
        self.assertNotIn(b'tradeId',self.resume.read_bytes())
        self.clock.return_value += timedelta(hours=6)
        final=self.refresh()
        self.assertEqual((final['start'],final['end'],final['total'],final['excluded_orders']),
                         (STAMP(START),STAMP(END),4002,2))
        self.assertEqual(len(self.calls),6)
        self.assertFalse(self.resume.exists())
        self.assertNotIn(b'PRIVATE',self.file.read_bytes())
        self.assertEqual(snap.page(self.file,q=self.records[-1]['tradeNo'])['total'],1)

    def test_progress_is_a_timestamp_only_and_does_not_replace_the_window(self):
        self.populate(3)
        with patch.object(reader,'MAX_CALLS',2):
            self.assertEqual(self.refresh()['state'],'pending')
        written = END.replace(tzinfo=snap.BJ).timestamp()
        os.utime(self.file,(written-60,written-60))
        os.utime(self.resume,(written,written))
        result = snap.page(self.file)
        self.assertEqual(result.pop('resume_at'),STAMP(END))
        self.assertEqual(result,self.before)
        self.clock.return_value += timedelta(hours=49)
        self.assertNotIn('resume_at',snap.page(self.file))
        self.clock.return_value -= timedelta(hours=49)
        self.resume.chmod(0o640)
        self.assertNotIn('resume_at',snap.page(self.file))
        self.resume.unlink()
        self.resume.symlink_to(self.file)
        self.assertNotIn('resume_at',snap.page(self.file))

    def test_cursor_only_source_uses_eof_and_newest_copy_once(self):
        self.populate(4)
        self.records += [dict(self.records[k],gmtModified=STAMP(START),isDelete=False,
                              goodsDetail=sample(0)['goodsDetail'],tradeNo='OLD') for k in (0,4)]
        self.totals=False
        with patch.object(reader,'PAGE_SIZE',2),patch.object(reader,'MAX_CALLS',5):
            self.assertEqual(self.refresh()['state'],'pending')
            for _ in range(5):
                result=self.refresh()
                if result['state']!='pending':
                    break
        self.assertEqual((result['total'],result['excluded_orders']),(14,2))
        self.assertEqual(snap.page(self.file,q='OLD')['total'],0)

    def test_corrupt_incompatible_and_expired_states_never_publish_a_partial(self):
        self.populate(2)
        with patch.object(reader,'MAX_CALLS',2):
            self.refresh()
            self.resume.write_bytes(self.resume.read_bytes()[:-3])
            with self.assertRaisesRegex(ValueError,'续采校验'):
                self.refresh()
            self.assertEqual(self.file.read_bytes(),self.backup)
            self.assertFalse(self.resume.exists())
            self.refresh()
            self.refresh(app='PRIVATE-DIFFERENT')
            self.assertEqual(self.calls[0]['endModified'],STAMP(END))
            self.clock.return_value+=timedelta(days=4)
            self.refresh(app='PRIVATE-DIFFERENT')
            self.assertEqual(self.calls[0]['endModified'],STAMP(END+timedelta(days=4)))
        self.assertEqual(self.file.read_bytes(),self.backup)

    def test_drift_duplicates_errors_expiry_and_prior_snapshot(self):
        self.populate(4)
        self.records.append(self.records[-1])
        with self.assertRaisesRegex(ValueError,'重复'):
            self.refresh()
        self.assertEqual(self.file.read_bytes(),self.backup)
        self.records.pop()
        checkpoint=self.resume.read_bytes()
        with self.assertRaises(TimeoutError):
            with patch.object(self,'fetch',side_effect=TimeoutError):
                self.refresh()
        self.assertEqual(self.resume.read_bytes(),checkpoint)
        original=self.fetch
        def drift(request):
            res=original(request)
            if request['pageIndex']:
                res['result']['data']['totalResults']+=1
            return res
        with patch.object(reader,'PAGE_SIZE',2),patch.object(self,'fetch',side_effect=drift):
            with self.assertRaisesRegex(ValueError,'总数'):
                self.refresh()
        with patch('jackyun_api.call') as api, redirect_stdout(io.StringIO()):
            reader.run(SimpleNamespace(until=STAMP(END)))
            api.assert_not_called()
        self.assertEqual(self.file.read_bytes(),self.backup)
        self.assertEqual(self.refresh()['total'],14)

    def test_adaptive_segment_and_request_deadline(self):
        self.populate(4)
        self.records.extend(sample(300000+i,gmtModified=STAMP(END-timedelta(hours=i)))
                            for i in (1,2,3,4,5))
        with patch.object(reader,'MAX_CALLS',4), patch.object(reader,'PAGE_SIZE',2):
            for _ in range(6):
                result=self.refresh()
                self.assertLessEqual(len(self.calls),4)
                if result['state']!='pending':
                    break
        self.assertEqual(result['total'],19)
        (self.root/'app.json').write_text(json.dumps(dict(app_key='SECRET',app_secret='PRIVATE')))
        args=SimpleNamespace(cli=None,until=STAMP(END+timedelta(minutes=3)),output=str(self.file),hours=24)
        def expire(*a,**kw):
            self.clock.return_value+=timedelta(hours=1)
            return reply([])
        with patch.dict(os.environ,CREDENTIALS_DIRECTORY=str(self.root)), patch('jackyun_api.call',side_effect=expire) as api:
            with self.assertRaisesRegex(ValueError,'查询上限'):
                reader.run(args)
            self.assertEqual(api.call_count,1)
        self.assertEqual(snap.page(self.file)['total'],19)
