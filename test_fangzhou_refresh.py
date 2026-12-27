"""Replay export windows without touching Downloads, a live service, or the real ledger."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from qa import fangzhou_refresh as intake
from qa.fangzhou_days import FILE, TZ
from test_fangzhou_spend_import import ACCOUNT, row, save


class RefreshTest(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.dst = self.root / 'validation-20250302-live/data/jky-private'
        self.dst.mkdir(parents=True, mode=0o700)
        (self.dst/'orders-partial.sqlite3').touch(mode=0o600)
        self.src = self.root / 'Downloads'
        self.src.mkdir()
        self.projection = self.dst / FILE
        self.original = self.dst / 'ads.json'
        self.original.write_text(json.dumps(dict(source='qianchuan_agent', days={
            '2025-03-01': [[ACCOUNT,'甲店','1234567890','甲公司',300,False]]})))
        self.original.chmod(0o600)
        self.now = datetime(2025, 3, 2, 16, 0, tzinfo=TZ)
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def trio(self, minutes=0, day='2025-03-02', amounts=(1, 2, 3), shift=0):
        files = []
        for i, (label, cost) in enumerate(zip(intake.sheets._SOURCES.values(), amounts)):
            stamp = self.now - timedelta(hours=2) + timedelta(minutes=minutes+i+(shift if i==2 else 0))
            filename = '营销投放数据-' + label + '-账户列表-' + str(int(stamp.timestamp()*1000)) + '_12.xlsx'
            file = self.src / filename
            save(file,[row(日期=day,消耗=cost)])
            files.append(file)
        return files

    def run_cycle(self):
        return intake.refresh(self.dst, self.src, now=self.now)

    def seed(self):
        self.trio(5, day='2025-03-01')
        self.trio()
        self.run_cycle()
        return self.projection.read_bytes()

    def test_replay_anchor_and_duplicate_retry(self):
        raw = self.original.read_bytes()
        self.trio(10, day='2025-03-01')
        file = self.trio()[1]
        file.rename(file.with_name(file.stem+' (1).xlsx'))
        file.write_bytes(b'not a workbook')
        summary = self.run_cycle()
        self.assertEqual((summary['accounts'], summary['full_cents'], summary['standard_cents']), (1,300,300))
        self.assertTrue(summary['updated'])
        self.assertEqual(summary['materials'], 'missing')
        self.assertFalse(self.run_cycle()['updated'])
        self.assertEqual(raw, self.original.read_bytes())
        self.assertFalse(list(self.dst.glob('fangzhou-history-promotion-*')))

    def test_newer_set_backs_up_and_old_replay_cannot_regress(self):
        old = self.seed()
        latest = self.trio(27, amounts=(2,3,4))
        self.assertEqual(self.run_cycle()['full_cents'], 500)
        self.assertEqual([x.read_bytes() for x in self.dst.glob('fangzhou-history-promotion-*')], [old])
        for file in latest:
            file.unlink()
        report = self.run_cycle()
        self.assertFalse(report['updated'])
        self.assertEqual(report['full_cents'],500)

    def test_partial_or_overlapping_set_is_rejected(self):
        old = self.seed()
        files = self.trio(28, shift=18)
        with self.assertRaises(ValueError):
            self.run_cycle()
        files[-1].unlink()
        with self.assertRaises(ValueError):
            self.run_cycle()
        self.assertEqual(old, self.projection.read_bytes())

    def test_different_customer_or_changed_cost_on_anchor_rejected(self):
        old = self.seed()
        for f in self.trio(25):
            save(f,[row(日期='2025-03-02',公司ID=1234567891)])
        with self.assertRaises(ValueError):
            self.run_cycle()
        self.assertEqual(old, self.projection.read_bytes())

    def test_no_writes_outside_private_live_workspace_or_on_link(self):
        with self.assertRaises(ValueError):
            intake.refresh(self.src, self.src, now=self.now)
        with patch.dict(os.environ, ERP_FULL_SUITE='1'), self.assertRaises(ValueError):
            self.run_cycle()
        f,g,_ = self.trio()
        f.unlink()
        f.symlink_to(g)
        with self.assertRaises(OSError):
            self.run_cycle()
        self.assertFalse(self.projection.exists())

    def test_does_not_claim_historical_data_is_today(self):
        self.trio(day='2025-03-01')
        self.assertFalse(self.run_cycle()['today'])
