from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import os

from qa import local_video_materials as lib


class FangzhouReference(TestCase):
    def test_exact_day_scope_and_denominator_is_not_returned(self):
        with TemporaryDirectory() as folder,patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',
                ERP_FULL_SUITE='0',ERP_JKY_ORDERS_FILE=str(Path(folder)/'orders.sqlite3')):
            root=Path(folder)
            (root/lib.BLOB).touch()
            timestamp=datetime.fromisoformat(CAPTURED).timestamp()
            os.utime(root/lib.BLOB,(timestamp,timestamp))
            valid=dict(day='2026-12-23',source_url=lib.SOURCE_URL,scope='fangzhou_video_library',
                       first_cents=800,quality_cents=350,overlap_cents=250,
                       first_rows=3,quality_rows=2,accounts=2)
            with patch.object(lib.local_qc_reports,'_private',return_value=json.dumps(valid).encode()):
                self.assertEqual(lib.report(root,dict(day='2026-12-23')),
                                 dict(valid,state='ready',available_days=['2026-12-23'],
                                      captured_at=CAPTURED,capture_source='file_mtime'))
                self.assertEqual(lib.report(root,dict(day='2026-12-24'))['state'],'missing')
                with self.assertRaises(ValueError):
                    lib.report(root,dict(day='2026-12-23',account='1'))
            for fields in (dict(overlap_cents=351),dict(first_cents=True),dict(scope='all_promotion'),
                           dict(source_url='https://example.invalid'),dict(first_rows=0)):
                with self.subTest(fields=fields),patch.object(lib.local_qc_reports,'_private',
                            return_value=json.dumps(dict(valid,**fields)).encode()):
                    self.assertEqual(lib.report(root,dict(day='2026-12-23'))['state'],'invalid')


DAY='2026-12-23'
CAPTURED=DAY+'T14:05:02+08:00'
ROW=dict(account_id='101',material_id='9007199254740993111',first=True,quality=False,cost_cents=500)


def publish(root,day=DAY,rows=None):
    file=root/('fangzhou-material-'+day+'.json')
    doc=dict(day=day,source_url=lib.SOURCE_URL,scope=lib.SCOPE,rows=[ROW] if rows is None else rows)
    file.write_text(json.dumps(doc))
    file.chmod(0o600)
    return file


class FangzhouDetails(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        env=patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_FULL_SUITE='0',
                       ERP_JKY_ORDERS_FILE=str(self.root/'orders.sqlite3'))
        env.start()
        self.addCleanup(env.stop)

    def read(self,day=DAY):
        return lib.report(self.root,dict(day=day))

    def test_exact_pair_and_dual_label(self):
        records=[ROW,dict(ROW,account_id='102',quality=True,cost_cents=200),
                 dict(ROW,material_id='48',first=False,quality=True,cost_cents=0)]
        file=publish(self.root,rows=records)
        timestamp=datetime.fromisoformat(CAPTURED).timestamp()
        os.utime(file,(timestamp,timestamp))
        publish(self.root,'2026-12-15')
        publish(self.root,'2026-12-26')
        publish(self.root,'2026-12-35')
        report=self.read()
        self.assertEqual(report,dict(state='ready',day=DAY,scope=lib.SCOPE,source_url=lib.SOURCE_URL,
                         captured_at=CAPTURED,capture_source='file_mtime',
                         accounts=2,rows=records,first_rows=2,quality_rows=2,overlap_rows=1,
                         first_cents=700,quality_cents=200,overlap_cents=200,
                         available_days=['2026-12-26',DAY,'2026-12-15']))
        self.assertEqual(self.read('2026-12-25'),dict(state='missing',day='2026-12-25',
                         available_days=report['available_days']))
        publish(self.root,rows=[])
        self.assertEqual(self.read()['accounts'],0)

    def test_capture_timestamp_overrides_file_time_and_invalid_values_do_not_fall_back(self):
        file=publish(self.root)
        original=json.loads(file.read_text())
        file.write_text(json.dumps(dict(original,captured_at=CAPTURED)))
        doc=self.read()
        self.assertEqual(doc['captured_at'],CAPTURED)
        self.assertEqual(doc['capture_source'],'source')
        for value in (None, 0, DAY, DAY+'T12:00:00', DAY+'T06:00:00Z',
                      DAY+'T25:00:00+08:00','2026-12-22T23:00:00+08:00','9999-01-01T00:00:00+08:00'):
            with self.subTest(value=value):
                file.write_text(json.dumps(dict(original,captured_at=value)))
                self.assertEqual(self.read()['state'],'invalid')

    def test_reject_invalid_or_duplicate_data(self):
        for change in (dict(account_id=101),dict(account_id=''),dict(material_id='３'),
                dict(material_id='9.0'),dict(cost_cents=-1),dict(cost_cents=True),dict(cost_cents=2.0),
                dict(cost_cents=2**53),dict(first=1),dict(first=False),dict(quality='false'),
                dict(raw='hidden')):
            with self.subTest(change=change):
                publish(self.root,rows=[dict(ROW,**change)])
                self.assertEqual(self.read(),dict(state='invalid',day=DAY,available_days=[]))
        for change in (dict(quality=True),dict(account_id='102',cost_cents=2**53-1,first=False,quality=True)):
            publish(self.root,rows=[ROW,dict(ROW,**change)])
            self.assertEqual(self.read()['state'],'invalid')
        file=publish(self.root)
        raw=file.read_text()
        for invalid in (raw.replace(DAY,'2026-12-22'),raw.replace(lib.SOURCE_URL,'unknown'),
                        raw.replace(lib.SCOPE,'promotion'),raw.replace('"rows":','"rows":[], "rows":')):
            file.write_text(invalid)
            self.assertEqual(self.read()['state'],'invalid')

    def test_shared_accounts_do_not_split_or_multiply_costs(self):
        records=[dict(ROW,account_id='222,111',quality=True),
                 dict(ROW,account_id='333,444',cost_cents=300),
                 dict(ROW,account_id='111',material_id='48',cost_cents=10)]
        publish(self.root,rows=records)
        report=self.read()
        self.assertEqual(report['accounts'],4)
        self.assertEqual(report['rows'],[dict(records[0],account_id='111,222'),*records[1:]])
        self.assertEqual((report['first_rows'],report['quality_rows'],report['overlap_rows']),(3,1,1))
        self.assertEqual((report['first_cents'],report['quality_cents'],report['overlap_cents']),(810,500,500))

    def test_shared_membership_overlap_and_malformed_ids_rejected(self):
        group=dict(ROW,account_id='111,222')
        for ids in ('111','222,333','222,111','444,444','333,','333,,444','333, 444','333，444'):
            with self.subTest(ids=ids):
                publish(self.root,rows=[group,dict(ROW,account_id=ids,first=False,quality=True)])
                self.assertEqual(self.read(),dict(state='invalid',day=DAY,available_days=[]))

    def test_optional_material_name(self):
        for name in ('素材一 1080p','名'*240):
            publish(self.root,rows=[dict(ROW,name=name)])
            self.assertEqual(self.read()['rows'][0]['name'],name)
        for name in (None,1,'','  ','名'*241,'含\n换行','含\t制表','含\u202e控制符'):
            with self.subTest(name=name):
                publish(self.root,rows=[dict(ROW,name=name)])
                self.assertEqual(self.read()['state'],'invalid')

    def test_private_files_and_no_cross_ledger_fallback(self):
        file=publish(self.root)
        with TemporaryDirectory() as other:
            publish(Path(other))
            with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(Path(other)/'orders.sqlite3')):
                self.assertEqual(self.read(),dict(state='missing',day=DAY,available_days=[]))
        with patch.dict(os.environ,ERP_FULL_SUITE='1'):
            self.assertEqual(self.read()['available_days'],[])
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='reports'):
            self.assertEqual(self.read()['state'],'missing')
        file.chmod(0o644)
        self.assertEqual(self.read()['state'],'invalid')
        file.chmod(0o600)
        file.rename(self.root/'other')
        file.symlink_to(self.root/'other')
        self.assertEqual(self.read()['state'],'invalid')
        self.assertEqual(self.read('2026-12-24')['available_days'],[])

    def test_same_day_has_one_source_and_bad_detail_never_falls_back(self):
        old=self.root/lib.BLOB
        old.write_text(json.dumps(dict(day=DAY,source_url=lib.SOURCE_URL,scope=lib.SCOPE,
                       first_cents=20,quality_cents=0,overlap_cents=0,first_rows=1,quality_rows=0,accounts=1)))
        old.chmod(0o600)
        self.assertNotIn('rows',self.read())
        file=publish(self.root)
        self.assertEqual(self.read()['first_cents'],500)
        self.assertEqual(self.read()['available_days'],[DAY])
        file.write_text('{}')
        self.assertEqual(self.read(),dict(state='invalid',day=DAY,available_days=[]))

    def test_http_checks_roles_before_scanning(self):
        import test_local_wms as fixtures
        site=fixtures.LocalEndpointTests()
        site.setUp()
        self.addCleanup(site.doCleanups)
        publish(site.path.parent)
        password=site.open()
        url='/api/local-video-material-evidence?day='+DAY
        site.client.call(url,expected=403)
        site.client.call('/api/login',dict(username=site.local.FULL_USER,password=password))
        self.assertEqual(site.client.call(url)['rows'],[ROW])
        site.client.call(url+'&day='+DAY,expected=400)
        site.client.call(url+'&account=101',expected=400)
        site.client.call(url,{},expected=403)
        with patch.object(lib,'report',side_effect=AssertionError('未授权读取')):
            with patch.object(site.server.staff_modules,'selection',return_value=['ads']):
                site.client.call(url,expected=403)
            for role,ad in [('sales',False),('viewer',False),('finance',False),('admin',True)]:
                with patch.object(site.server,'session',return_value=dict(name='other',role=role,ad_scoped=ad)):
                    site.client.call(url,expected=403)
