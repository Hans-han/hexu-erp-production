import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import os

from qa import fangzhou_material_refresh as adapter
from qa import local_video_materials as video


DAY='2025-05-21'


class MaskedCheckTest(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env=patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance'},clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.folder=Path(temp.name).resolve()/'validation-20250521-live/data/jky-private'
        self.folder.mkdir(mode=0o700,parents=True)
        (self.folder/'orders-partial.sqlite3').touch(mode=0o600)
        ledger=self.folder/'orders-partial-acceptance/local.sqlite3'
        ledger.parent.mkdir(mode=0o700)
        ledger.touch(mode=0o600)
        self.path=self.folder/f'fangzhou-material-{DAY}.json'
        rows=[dict(account_id='11,22',material_id='33',first=True,quality=True,cost_cents=40),
              dict(account_id='11',material_id='44',first=True,quality=False,cost_cents=30)]
        doc=dict(day=DAY,source_url=video.SOURCE_URL,scope=video.SCOPE,rows=rows,captured_at=DAY+'T10:30:00+08:00')
        self.before=json.dumps(doc).encode()
        self.path.write_bytes(self.before)
        self.path.chmod(0o600)
        ads=self.folder/'ads.json'
        ads.write_text(json.dumps(dict(source='qianchuan_agent',days={DAY:[
            [aid,'测试账户','3','公司',1000,False] for aid in ('11','22')]})))
        ads.chmod(0o600)
        self.a,self.b=map(adapter.digest,rows)
        self.payload=dict(day=DAY,captured_at=DAY+'T11:30:00+08:00',first=[[self.b,42],[self.a,52]],quality=[[self.a,52]])

    def test_exact_identity_and_overlap_with_reordered_rows(self):
        self.assertEqual(adapter.digest(dict(account_id='22,11',material_id='33')),self.a)
        dry=adapter.run(self.folder,self.payload)
        self.assertEqual((dry['matched'],dry['first_cents'],dry['quality_cents'],dry['overlap_cents']),(2,94,52,52))
        self.assertFalse(dry['reference_ready'])
        self.assertEqual(self.before,self.path.read_bytes())
        result=adapter.run(self.folder,self.payload,commit=True)
        self.assertTrue(result['committed'])
        self.assertNotEqual(self.before,self.path.read_bytes())
        adapter.run(self.folder,self.payload,commit=True)
        self.assertEqual([f.read_bytes() for f in self.folder.glob('fangzhou-history-*')],[self.before])

    def test_refuse_transfers_truncated_digests_duplicates_and_mismatches(self):
        bad=adapter.digest(dict(account_id='22',material_id='33'))
        for pair in ([self.a[:12],52],[self.a,53],[self.a,42.5],[self.a,True],[bad,52]):
            with self.assertRaises(ValueError):
                adapter.run(self.folder,dict(self.payload,quality=[pair]),commit=True)
        for change in (dict(first=[[self.a,52]]),dict(first=self.payload['first']*2),
                       dict(captured_at=DAY+'T09:30:00+08:00'),dict(quality=[]),
                       dict(first=[[self.a,52],[self.b,29]])):
            with self.assertRaises(ValueError):
                adapter.run(self.folder,dict(self.payload,**change),commit=True)
        self.assertEqual(self.before,self.path.read_bytes())
        self.assertFalse(list(self.folder.glob('fangzhou-history-*')))
