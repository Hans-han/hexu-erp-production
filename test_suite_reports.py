"""Offline production-profile collector, report and invalidation checks."""
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import full_runtime as runtime
import sales_reader
import suite_reports as jobs
from test_order_reader import END, reply, sample


class SuiteReports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.raw = self.root/'input.sqlite3'
        self.now = datetime.fromisoformat(END)+timedelta(minutes=1)
        for ctx in (patch.dict(os.environ, clear=True, ERP_FULL_SUITE='1', ERP_COMPACT_ONLY='1',
                               ERP_DB=str(self.root/'erp.db'), ERP_JKY_ORDERS_FILE=str(self.raw)),
                    patch.object(jobs.fin, '_now', return_value=self.now),
                    patch.object(jobs.snap, '_now', return_value=self.now),
                    patch.object(runtime, '_versions', {}), patch.object(runtime, '_checked', 0),
                    patch('socket.socket.connect', side_effect=AssertionError('no external calls'))):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.source = runtime.folder()/'orders.sqlite3'
        self.collect('19.50')

    def collect(self, payment):
        rows = [sample(1, payment=payment, mainPostid='0001'), sample(2, payment='15', tradeStatus=1010)]
        sales_reader.refresh(self.raw, lambda _: reply(rows), datetime.fromisoformat(END), group_read=True)

    def test_sales_to_private_pages_and_repeat(self):
        out = jobs.run()
        self.assertEqual(out['state'], 'ready')
        self.assertEqual(out['rows'], {'orders-match':2, 'orders-receiving':1, 'orders-wms':2})
        doc = jobs.cached(self.source, jobs.MATCH, dict(scope='receiving', limit='10', keyword='', status='all', offset='0'))
        self.assertEqual(doc['receiving']['due_cents'], 1950)
        self.assertEqual(doc['counts']['matched'], 0)
        self.assertEqual(jobs.cached(self.source, jobs.WMS, {})['tracking_known'], 1)
        self.assertEqual(jobs.cached(self.source, jobs.MATCH, {})['total'], 2)
        self.assertTrue(doc['prepared_at'])
        for path in self.source.parent.glob('*.cache'):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn('PRIVATE-MOBILE',path.read_text())
        ino = self.source.stat().st_ino
        runtime._versions.clear()
        self.assertEqual(jobs.run(),out)
        self.assertEqual(self.source.stat().st_ino,ino)
        self.assertEqual(os.environ['ERP_JKY_ORDERS_FILE'],str(self.raw))

    def test_brand_report_respects_mapping_revision_and_filters(self):
        day = jobs.local_qc_reports.datetime.now(jobs.local_qc_reports.timezone(timedelta(hours=8))).date().isoformat()
        ad = self.root/'daily.json'
        ad.write_text(json.dumps(dict(source='qianchuan_agent', days={day:[['12','测试账户','34','回款方',1200,False]]})))
        mapping = self.root/'config.json'
        mapping.write_text(json.dumps(dict(version=2,by_customer={},by_account={
            '12':[dict(payer='回款方',brand='甲牌',company_id='34',valid_from=day,valid_to=day,evidence_ref='测试证据')]})))
        ad.chmod(0o600)
        mapping.chmod(0o600)
        os.environ.update(ERP_AGENT_FILE=str(ad), ERP_QC_DAILY_MAPPING=str(mapping))
        self.assertEqual(jobs.run()['rows']['orders-brands'],1)
        doc=jobs.cached(self.source,jobs.BRANDS,{})
        self.assertEqual(doc['totals'],[1200])
        self.assertEqual(doc['rows'][0]['brand'],'甲牌')
        self.assertIsNone(jobs.cached(self.source,jobs.BRANDS,dict(offset='0')))
        mapping.touch()
        self.assertIsNone(jobs.cached(self.source,jobs.BRANDS,{}))

    def test_no_other_filter_or_route_can_hit_a_default(self):
        jobs.run()
        for args in (dict(status='review'),dict(offset='1'),dict(limit='10'),dict(keyword='ABC'),
                     dict(scope='receiving'),dict(day='2026-12-14'),dict(history='1'),dict(unknown='')):
            self.assertIsNone(jobs.cached(self.source,jobs.MATCH,args))
        self.assertIsNone(jobs.cached(self.source,jobs.WMS,dict(evidence='tracking')))
        self.assertIsNone(jobs.cached(self.source,'/api/local-stats',{}))
        os.environ['ERP_UNIFIED_ADMIN']='1'
        self.assertIsNone(jobs.cached(self.source,jobs.MATCH,{}))
        with self.assertRaises(ValueError):
            jobs.run()

    def test_expiry_and_independent_source_revisions(self):
        jobs.run()
        with patch.object(time,'time',return_value=time.time()+jobs.TTL+1):
            self.assertIsNone(jobs.cached(self.source,jobs.WMS,{}))
        link = runtime.folder()/jobs.LINKS
        link.write_text('{}')
        link.chmod(0o600)
        self.assertIsNone(jobs.cached(self.source,jobs.MATCH,{}))
        self.assertIsNotNone(jobs.cached(self.source,jobs.WMS,{}))
        jobs._target(self.source,'wms').write_text('broken')
        self.assertIsNone(jobs.cached(self.source,jobs.WMS,{}))
        jobs.run()
        self.source.touch()
        self.assertIsNone(jobs.cached(self.source,jobs.WMS,{}))
        self.assertIsNone(jobs.cached(self.source,jobs.MATCH,{}))

    def test_no_parallel_pass_and_partial_results(self):
        root=runtime.private_folder()
        with open(root/'.reports.lock','w') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.assertEqual(jobs.run()['state'],'busy')
        with patch.object(jobs.local_wms,'read',side_effect=ValueError):
            out=jobs.run()
        self.assertEqual(out['failed'],['orders-wms'])
        self.assertEqual(out['state'],'partial')
        self.assertIsNotNone(jobs.cached(self.source,jobs.MATCH,{}))
        self.assertIsNone(jobs.cached(self.source,jobs.WMS,{}))

    def test_unsafe_sources_and_crossing_finance_expiry(self):
        os.environ['ERP_JKY_INVENTORY_FILE']=str(self.root/'stock')
        (self.root/'stock').symlink_to(self.raw)
        self.assertEqual(jobs.run()['failed'],['stock.json'])
        self.assertFalse((runtime.folder()/'stock.json').exists())
        src=dict(state='ready',observed_at=str(self.now-timedelta(days=1,seconds=1)))
        self.assertFalse(jobs._valid(dict(rows=[],total=0,sources=dict(sales=src)),'match'))
        self.assertEqual(json.loads(jobs._target(self.source,'match').read_text())['report']['total'],2)

