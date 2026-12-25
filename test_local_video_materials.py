from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

from qa import local_video_materials as lib


class FangzhouReference(TestCase):
    def test_exact_day_scope_and_denominator_is_not_returned(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            (root/lib.BLOB).touch()
            valid=dict(day='2026-12-23',source_url=lib.SOURCE_URL,scope='fangzhou_video_library',
                       first_cents=800,quality_cents=350,overlap_cents=250,
                       first_rows=3,quality_rows=2,accounts=2)
            with patch.object(lib.local_qc_reports,'_private',return_value=json.dumps(valid).encode()):
                self.assertEqual(lib.report(root,dict(day='2026-12-23')),dict(valid,state='ready'))
                self.assertEqual(lib.report(root,dict(day='2026-12-24'))['state'],'missing')
                with self.assertRaises(ValueError):
                    lib.report(root,dict(day='2026-12-23',account='1'))
            for fields in (dict(overlap_cents=351),dict(first_cents=True),dict(scope='all_promotion'),
                           dict(source_url='https://example.invalid'),dict(first_rows=0)):
                with self.subTest(fields=fields),patch.object(lib.local_qc_reports,'_private',
                            return_value=json.dumps(dict(valid,**fields)).encode()):
                    self.assertEqual(lib.report(root,dict(day='2026-12-23'))['state'],'invalid')
