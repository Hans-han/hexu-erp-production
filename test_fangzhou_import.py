"""Offline Fangzhou import checks with synthetic IDs and a temporary ledger."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from qa import fangzhou_import as ingest, local_video_materials as video


DAY = '2026-12-23'
OTHER = '2026-12-22'
MORNING = DAY+'T09:00:00+08:00'
NOON = DAY+'T12:00:00+08:00'
NIGHT = DAY+'T21:00:00+08:00'


def material(account='111', material_id='7001', *, first=True, quality=False, cost=120):
    return dict(account_id=account, material_id=material_id, first=first,
                quality=quality, cost_cents=cost, name='测试素材')


def export(first=(), quality=()):
    def page(rows):
        return dict(day=DAY, count=len(rows), rows=[dict(row) for row in rows])
    return dict(day=DAY, first=page(first), quality=page(quality))


class MergeReports(TestCase):
    def test_requires_all_pages_of_each_selector(self):
        for label in ('first', 'quality'):
            for count in (2, 0, True, 1.0, -1):
                with self.subTest(label=label, count=count):
                    both=material(quality=True)
                    data=export([both], [both])
                    data[label]['count']=count
                    with self.assertRaises(ValueError):
                        ingest.merge(data)

    def test_report_dates_must_match(self):
        for key in ('first', 'quality'):
            data=export()
            data[key]['day']=OTHER
            with self.subTest(key=key), self.assertRaises(ValueError):
                ingest.merge(data)
        for invalid in ('2026-02-30', '2026-1-1', '../2026-12-23'):
            data=export()
            data['day']=data['first']['day']=data['quality']['day']=invalid
            with self.subTest(day=invalid), self.assertRaises(ValueError):
                ingest.merge(data)

    def test_both_selectors_must_agree_including_labels_and_amount(self):
        both=material(quality=True)
        for wrong in (dict(cost_cents=121), dict(first=False), dict(name='其他素材'),
                      dict(material_id='7002'), dict(account_id='222')):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                ingest.merge(export([both], [dict(both, **wrong)]))
        for bad in (export([both], []), export([], [both]), export([], [material()]),
                    export([material(first=False, quality=True)]),
                    export([material(first=1)]), export([material(), material()])):
            with self.assertRaises(ValueError):
                ingest.merge(bad)

    def test_multi_account_intersection_preserves_one_unsplit_amount(self):
        both=material('222,111', quality=True)
        reverse=dict(both, account_id='111,222')
        first=material('333')
        quality=material('111', '7002', first=False, quality=True, cost=0)
        data=export([both, first], [quality, reverse])
        doc=ingest.merge(data)
        self.assertEqual(doc, dict(day=DAY, source_url=video.SOURCE_URL, scope=video.SCOPE,
                                   rows=[reverse, first, quality]))
        self.assertEqual(data['first']['rows'][0]['account_id'], '222,111')
        with self.assertRaises(ValueError):
            ingest.merge(export([both, reverse], [reverse]))


class PublishReports(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name).resolve()
        order=self.folder/'orders-partial.sqlite3'
        ledger=self.folder/'orders-partial-acceptance'/'local.sqlite3'
        ledger.parent.mkdir(mode=0o700)
        for f in (order, ledger):
            f.touch(mode=0o600)
        env=patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_FULL_SUITE='0',
                       ERP_JKY_ORDERS_FILE=str(order), ERP_DB=str(ledger))
        env.start()
        self.addCleanup(env.stop)
        self.target=self.folder/('fangzhou-material-'+DAY+'.json')
        self.ads=self.folder/'ads.json'
        self.write_ads()

    def write_ads(self, source='qianchuan_agent', day=DAY):
        rows=[[account, '测试账户', '1', '测试客户', 888, account=='444']
              for account in ('111', '222', '333', '444')]
        self.ads.write_text(json.dumps(dict(source=source, days={day:rows})))
        self.ads.chmod(0o600)

    def assert_rejected(self, data):
        before=set(self.folder.iterdir())
        with self.assertRaises(ValueError):
            ingest.publish(self.folder, data)
        self.assertEqual(set(self.folder.iterdir()), before)
        self.assertFalse(self.target.exists())

    def test_multimember_publication_and_repeat(self):
        both=material('222,111', quality=True)
        data=export([both, material('333', cost=15)], [dict(both, account_id='111,222')])
        summary=ingest.publish(self.folder, data)
        self.assertEqual(summary, dict(day=DAY, accounts=3, first_rows=2, quality_rows=1,
                         overlap_rows=1, first_cents=135, quality_cents=120, overlap_cents=120))
        info=self.target.stat()
        self.assertEqual(info.st_mode & 0o777, 0o600)
        self.assertEqual(info.st_nlink, 1)
        actual=video.report(self.folder, dict(day=DAY))
        self.assertEqual(actual['rows'], [dict(both, account_id='111,222'), material('333', cost=15)])
        original=self.target.read_bytes()
        self.assertEqual(ingest.publish(self.folder, data), summary)
        with self.assertRaises(ValueError):
            ingest.publish(self.folder, export([material(cost=999)]))
        self.assertEqual(self.target.stat().st_ino, info.st_ino)
        self.assertEqual(self.target.read_bytes(), original)

    def test_incomplete_and_conflicting_pages_publish_nothing(self):
        data=export([material()])
        data['first']['count']=2
        self.assert_rejected(data)
        data=export([material()])
        data['quality']['day']=OTHER
        self.assert_rejected(data)
        self.assert_rejected(export([material(quality=True)]))

    def test_wrong_ledger_and_unverified_accounts(self):
        for account in ('999', '111,999', '444', '111,444'):
            with self.subTest(account=account):
                self.assert_rejected(export([material(account)]))
        self.write_ads('another_agent')
        self.assert_rejected(export([material()]))

    def test_configured_order_source_must_be_in_the_same_ledger(self):
        with TemporaryDirectory() as other:
            foreign=Path(other).resolve()/'orders-partial.sqlite3'
            foreign.touch(mode=0o600)
            with patch.dict(os.environ, ERP_JKY_ORDERS_FILE=str(foreign)):
                self.assert_rejected(export([material()]))

    def test_other_day_confirms_ledger_membership_but_not_customer_identity(self):
        self.write_ads(day=OTHER)
        self.assertEqual(ingest.publish(self.folder, export([material()]))['accounts'], 1)
        actual=video.report(self.folder, dict(day=DAY))
        self.assertEqual(actual['rows'], [material()])
        self.assertNotIn('测试客户', json.dumps(actual, ensure_ascii=False))

    def test_production_mode_and_noncanonical_folder_rejected(self):
        for delta in (dict(ERP_LOCAL_CONTEXT='reports'), dict(ERP_FULL_SUITE='1')):
            with patch.dict(os.environ, delta):
                self.assert_rejected(export([material()]))
        alias=self.folder/'alias'
        alias.symlink_to(self.folder, target_is_directory=True)
        with self.assertRaises(ValueError):
            ingest.publish(alias, export([material()]))
        self.assertFalse(self.target.exists())

    def test_overlapping_members_and_invalid_amounts_fail_before_publish(self):
        self.assert_rejected(export([material('111,222'), material('222,333')]))
        self.assert_rejected(export([material('111,111')]))
        for cost in (-1, 1.5, True):
            self.assert_rejected(export([material(cost=cost)]))

    def test_empty_both_pages_are_distinct_from_a_missing_day(self):
        self.assertEqual(video.report(self.folder, dict(day=DAY))['state'], 'missing')
        self.assertEqual(ingest.merge(export())['rows'], [])
        self.assertEqual(ingest.publish(self.folder, export()), dict(day=DAY, accounts=0,
                         first_rows=0, quality_rows=0, overlap_rows=0,
                         first_cents=0, quality_cents=0, overlap_cents=0))
        actual=video.report(self.folder, dict(day=DAY))
        self.assertEqual(actual['state'], 'ready')
        self.assertEqual(actual['rows'], [])
        self.assertEqual(actual['available_days'], [DAY])

    def test_explicit_refresh_archives_original_and_noop_retry(self):
        ingest.publish(self.folder, export([material()]), captured_at=MORNING)
        original=self.target.read_bytes()
        data=dict(export([material(cost=300)]), captured_at=NOON)
        with self.assertRaises(ValueError):
            ingest.publish(self.folder, data)
        self.assertEqual(original, self.target.read_bytes())
        for _ in range(2):
            self.assertEqual(ingest.publish(self.folder, data, refresh=True)['first_cents'],300)
        history,=self.folder.glob('fangzhou-history-*.json')
        self.assertEqual(history.read_bytes(),original)
        self.assertEqual(history.stat().st_mode & 0o777,0o600)
        self.assertEqual(video._daily(history,DAY)['captured_at'],MORNING)
        actual=video.report(self.folder, dict(day=DAY))
        self.assertEqual(actual['captured_at'],NOON)
        self.assertEqual(actual['available_days'],[DAY])

    def test_export_mtime_refresh_preserves_file_timestamp_in_history(self):
        def nanos(stamp):
            return int(datetime.fromisoformat(stamp).timestamp())*10**9
        ingest.publish(self.folder, export([material()]),export_mtime_ns=nanos(MORNING))
        ingest.publish(self.folder, export([material(cost=150)]),refresh=True,export_mtime_ns=nanos(NOON))
        history,=self.folder.glob('fangzhou-history-*.json')
        self.assertEqual(video._daily(history,DAY)['captured_at'],MORNING)
        actual=video.report(self.folder,dict(day=DAY))
        self.assertEqual(actual['captured_at'],NOON)
        self.assertEqual(actual['capture_source'],'file_mtime')
        with self.assertRaises(ValueError):
            ingest.publish(self.folder, export([material(cost=200)]),refresh=True,export_mtime_ns=nanos(MORNING))

    def test_stale_missing_or_conflicting_timestamps_leave_previous_untouched(self):
        ingest.publish(self.folder, export([material()]), captured_at=NOON)
        original=self.target.read_bytes()
        data=export([material(cost=160)])
        for value in (None, MORNING, NOON, '9999-01-01T10:00:00+08:00', DAY+'T15:00:00'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                ingest.publish(self.folder,data,refresh=True,captured_at=value)
        with self.assertRaises(ValueError):
            ingest.publish(self.folder,dict(data,captured_at=MORNING),refresh=True,captured_at=NIGHT)
        self.assertEqual(self.target.read_bytes(),original)
        self.assertFalse(list(self.folder.glob('fangzhou-history-*.json')))

    def test_no_failed_validation_can_replace_snapshot(self):
        ingest.publish(self.folder,export([material()]),captured_at=MORNING)
        original=self.target.read_bytes()
        incomplete=export([material(cost=200)])
        incomplete['first']['count']=2
        for bad in (incomplete,export(),export([material(cost=110)]),export([material('999',cost=200)]),
                    export([material(quality=True)]),export([material('111,222'),material('222,333')])):
            with self.assertRaises(ValueError):
                ingest.publish(self.folder,bad,refresh=True,captured_at=NOON)
            self.assertEqual(self.target.read_bytes(),original)
        self.assertFalse(list(self.folder.glob('fangzhou-history-*.json')))
        self.target.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            ingest.publish(self.folder,export([material(cost=300)]),refresh=True,captured_at=NIGHT)
        self.assertEqual(self.target.read_bytes(),b'{}')

    def test_failed_archive_or_replace_leaves_previous_snapshot_readable(self):
        ingest.publish(self.folder,export([material()]),captured_at=MORNING)
        original=self.target.read_bytes()
        updated=export([material(cost=200)])
        real_private=ingest.qc._private
        def corrupt_archive(file,limit):
            return b'{}' if file.name.startswith('fangzhou-history-') else real_private(file,limit)
        with patch.object(ingest.qc,'_private',side_effect=corrupt_archive),self.assertRaises(ValueError):
            ingest.publish(self.folder,updated,refresh=True,captured_at=NOON)
        self.assertEqual(self.target.read_bytes(),original)
        self.assertFalse(list(self.folder.glob('fangzhou-history-*.json')))
        with patch.object(ingest.os,'replace',side_effect=OSError('failed')),self.assertRaises(OSError):
            ingest.publish(self.folder,updated,refresh=True,captured_at=NOON)
        self.assertEqual(self.target.read_bytes(),original)
        self.assertEqual(video.report(self.folder,dict(day=DAY))['captured_at'],MORNING)

    def test_invalid_ad_authorization_source_cannot_refresh(self):
        ingest.publish(self.folder,export([material()]),captured_at=MORNING)
        original=self.target.read_bytes()
        ads=json.loads(self.ads.read_text())
        sample=ads['days'][DAY][0]
        for bad_rows in ([sample,sample], [['111',False]], [[*sample[:-1],None]]):
            ads['days'][DAY]=bad_rows
            self.ads.write_text(json.dumps(ads))
            with self.assertRaises(ValueError):
                ingest.publish(self.folder,export([material(cost=225)]),refresh=True,captured_at=NOON)
            self.assertEqual(self.target.read_bytes(),original)

    def test_concurrent_publishers_cannot_roll_time_back(self):
        ingest.publish(self.folder,export([material()]),captured_at=MORNING)
        def update(args):
            try:
                ingest.publish(self.folder,export([material(cost=args[1])]),refresh=True,captured_at=args[0])
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            accepted=list(pool.map(update,[(NOON,200),(NIGHT,300)]))
        self.assertTrue(accepted[1])
        self.assertEqual(len(list(self.folder.glob('fangzhou-history-*.json'))),sum(accepted))
        self.assertEqual(video.report(self.folder,dict(day=DAY))['captured_at'],NIGHT)
