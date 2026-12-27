"""Offline regression tests for the requested window vs. days actually collected."""
from contextlib import closing
import datetime as dt
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import order_snapshot as snap
import sales_cards
import sales_desk
import sales_evidence
import sales_performance
from qa import local_operations, local_wms
from test_invoice_source_review import line


class CoverageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'orders-partial.sqlite3'
        for mock in (patch.dict(os.environ, ERP_JKY_ORDERS_FILE=str(self.path), ERP_LOCAL_CONTEXT='acceptance'),
                     patch.object(snap, '_now', return_value=dt.datetime(2026, 12, 4, 9)),
                     patch('socket.socket.connect', side_effect=AssertionError('不得联网'))):
            mock.start()
            self.addCleanup(mock.stop)
        self.row = line()
        self.end = '2026-12-03 23:59:59'
        snap.publish(self.path, dict(start='2026-12-01 00:00:00', end=self.end,
                                    observed_at='2026-12-04 00:03:00', rows=[self.row]))

    def coverage(self, days, since, missing):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE coverage(days,expected,since,missing,archive)')
            db.execute('INSERT INTO coverage VALUES(?,3,?,?,1)', (days, since, missing))

    def summary(self):
        return sales_evidence.read(self.path, dict(source='jackyun', view='evidence'))

    def test_missing_tail_despite_recent_publish(self):
        self.coverage(2, '2026-12-04', '["2026-12-03"]')
        page = snap.page(self.path, until='2026-12-03')
        self.assertEqual(page['state'], 'stale')
        self.assertEqual(page['end'], self.end)
        self.assertIsNone(page['day_order_count'])
        self.assertEqual(page['total'], 1)
        self.assertEqual(snap.page(self.path, until='2026-12-02')['day_order_count'], 1)
        window = {}
        key = self.row['line_id']
        live = sales_desk._sources([key], window=window)[key]
        self.assertTrue(live['stale'] and window['stale'])
        self.assertIn('截止日尚未采集', sales_desk._hold(dict(source=live['row']), live))
        for result in (page, window, live, self.summary(), self.summary()):
            self.assertEqual(result['coverage_state'], 'missing_tail')
            self.assertEqual(result['coverage_end'], '2026-12-02 23:59:59')
            self.assertEqual(result['coverage_missing_days'], 1)
        self.assertEqual(self.summary()['state'], 'stale')
        self.assertIn('仅供历史参考', sales_cards._read(self.path, None, 0)[2])
        self.assertEqual(sales_performance._source('2026-12-02', '2026-12-04')[1]['state'], 'stale')
        for report in (local_wms.read(self.path, {}),
                       local_operations.report(self.path.parent, self.path, {'feature': '运营计划'})):
            self.assertEqual((report['state'], report['coverage_end']), ('stale', '2026-12-02 23:59:59'))

    def test_last_day_is_required_even_if_the_previous_day_is_under_24_hours_old(self):
        self.coverage(2, '2026-12-04', '["2026-12-03"]')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE snapshot SET end='2026-12-03 08:00:00', observed_at='2026-12-03 08:03:00'")
        with patch.object(snap, '_now', return_value=dt.datetime(2026, 12, 3, 9)):
            self.assertEqual(snap.page(self.path)['state'], 'stale')
            self.assertTrue(sales_desk._source(self.row['line_id'])['stale'])

    def test_middle_gap_does_not_hide_current_tail_or_report_a_false_zero(self):
        self.coverage(2, '2026-12-02', '["2026-12-01"]')
        page = snap.page(self.path, until='2026-12-01')
        self.assertIsNone(page['day_order_count'])
        self.assertEqual((page['state'], page['coverage_state'], page['coverage_end']),
                         ('ready', 'partial', self.end))
        self.assertEqual(snap.page(self.path, until='2026-12-03')['day_order_count'], 0)

    def test_complete_and_ordinary_windows_still_age_with_the_clock(self):
        self.assertEqual(snap.page(self.path)['coverage_state'], 'window')
        self.coverage(3, '2026-12-01', '[]')
        page = snap.page(self.path)
        self.assertEqual((page['state'], page['coverage_state'], page['coverage_end']),
                         ('ready', 'complete', self.end))
        self.assertEqual(self.summary()['state'], 'ready')
        with patch.object(snap, '_now', return_value=dt.datetime(2026, 12, 5)):
            self.assertEqual(self.summary()['state'], 'stale')

    def test_corrupt_coverage_never_claims_freshness(self):
        self.coverage(2, '2026-12-01', '["2026-12-03"]')
        page = snap.page(self.path, until='2026-12-03')
        self.assertEqual((page['state'], page['coverage_state']), ('stale', 'invalid'))
        self.assertIsNone(page['coverage_end'])
        self.assertIsNone(page['day_order_count'])
        self.assertTrue(sales_desk._source(self.row['line_id'])['stale'])

