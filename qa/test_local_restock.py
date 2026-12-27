"""Restock must use uninterrupted order coverage and never turn stale stock into advice."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import json
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from qa import local_operations as ops


class LocalRestockTest(TestCase):
    def _run(self, stamp, archive, feature='补货建议', *, evidence=True, lead=0, pending=0, arrivals=None, changed=False, sales_spec='标品', combo=''):
        meta=dict(start='2026-12-01 00:00:00',end='2026-12-24 23:59:59',
                  coverage=dict(days=9,expected=24,since='2026-12-18',archive=archive))
        parts=[dict(ownerId='1',currentQuantity=3,lockedQuantity=0,skuId=str(i),warehouseId='1',warehouseName='A 仓',goodsNo=sku,goodsName=sku,
                    skuBarcode='code'+sku,skuName='标品',displaySpec='',unitName='件',useQuantity=3)
               for i,sku in enumerate(('HAVE','NONE'),1)]
        doc=dict(end=stamp,rows=[{},{}])
        fields='sku,inventory_warehouse_name,warehouse_name,qty,source_platform,ordered_at,status,barcode,spec,unit,combo_role,combo_sku'
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(':memory:')) as db:
            root=Path(tmp)
            (root/'stock.json').touch()
            catalog=dict(rows=parts,end=stamp)
            if evidence:
                path=root/ops.restock.NAME
                path.touch(mode=0o600)
                payload=dict(format='restock-supply.v1',stock_as_of=stamp,stock_sha256=ops.restock.fingerprint(catalog),
                    rows=[dict(owner_id='1',warehouse_id='1',sku_id='1',unit='件',lead_days=lead,
                               unreserved_pending=pending,arrivals=arrivals or [],evidence='已核对进销存')])
                path.write_text(json.dumps(payload))
                if changed:
                    parts[0]['useQuantity']=1
            db.execute('CREATE TABLE lines ('+fields+')')
            db.executemany("INSERT INTO lines VALUES(?,?,?,?,?,?,?,'codeHAVE','标品','件','','')",[
                ('HAVE','A 仓','中转仓',15,'平台1','2026-12-04 12:00:00','9090'),
                ('HAVE','A 仓','中转仓',10,'平台1','2026-12-20 12:00:00','9090'),
                ('HAVE','A 仓','中转仓',5,'平台1','2026-12-21 12:00:00','6000'),
            ])
            db.execute('UPDATE lines SET spec=?,combo_role=? WHERE sku=?',(sales_spec,combo,'HAVE'))
            with patch.object(ops.wms,'_open') as opened, patch.object(ops.stock,'_read',return_value=doc), \
                 patch.object(ops.stock,'_stock',return_value=catalog), \
                 patch.object(ops.snap,'_now',return_value=datetime(2026,12,25,14)):
                opened.return_value.__enter__.return_value=SimpleNamespace(summary=meta,db=db,columns=fields)
                rows,out=ops._stock(root,Path('orders-partial.sqlite3'),feature,14,6)
                return {row['sku']:row for row in rows},out

    def test_stale_stock_does_not_recommend_even_with_floor(self):
        for feature in ('补货建议','全平台补货建议'):
            with self.subTest(feature=feature):
                rows,out=self._run('2026-12-24 16:04:41',False,feature)
                self.assertEqual(out['summary']['days'],7)
                self.assertEqual(out['summary']['matched'],1)
                self.assertEqual(rows['HAVE']['sold'],10)
                self.assertEqual(rows['HAVE']['available'],3)
                self.assertTrue(all(x['target'] is None and x['suggested'] is None for x in rows.values()))

    def test_missing_sources_shown_together_with_primary_reason_preserved(self):
        rows,out=self._run('2026-12-24 16:04:41',False,evidence=False)
        self.assertEqual(out['summary']['blocked'],'库存快照超过 4 小时')
        self.assertEqual(out['summary']['blockers'],[
            '库存快照超过 4 小时','归档订单尚未核齐','库存快照早于销量统计截止',
            '未取得已核待发、采购在途和交期'])
        self.assertIsNone(rows['HAVE']['suggested'])

    def test_unit_and_combo_scopes_show_reason_without_promoting_to_stock(self):
        for args,reason in ((dict(sales_spec='标品×2'),'规格'),(dict(combo='parent'),'组合装')):
            rows,out=self._run('2026-12-25 13:00:00',True,**args)
            self.assertEqual(rows['HAVE']['status'],'仓库或规格待核')
            self.assertIn(reason,rows['HAVE']['scope_issue'])
            self.assertIsNone(rows['HAVE']['suggested'])
            self.assertNotIn('scope_issue',rows['NONE'])

    def test_fresh_stock_with_unverified_archive_still_blocks(self):
        rows,out=self._run('2026-12-25 13:00:00',False)
        self.assertEqual(out['summary']['blocked'],'归档订单尚未核齐')
        self.assertIsNone(rows['HAVE']['suggested'])

    def test_unverified_inbound_or_changed_stock_never_generates_advice(self):
        for kwargs in (dict(evidence=False),dict(changed=True)):
            with self.subTest(kwargs=kwargs):
                rows,out=self._run('2026-12-25 13:00:00',True,**kwargs)
                self.assertTrue(out['summary']['blocked'])
                self.assertIsNone(rows['HAVE']['suggested'])

    def test_lead_time_pending_and_arrivals_counted_once(self):
        arrivals=[dict(line='A1',qty=5,eta='2026-12-27'),dict(line='A2',qty=80,eta='2027-01-11')]
        rows,_=self._run('2026-12-25 13:00:00',True,lead=7,pending=4,arrivals=arrivals)
        self.assertEqual(rows['HAVE']['target'],30)
        self.assertEqual(rows['HAVE']['suggested'],26)

    def test_valid_inputs_allow_estimate_without_promoting_missing_sales_to_zero(self):
        rows,out=self._run('2026-12-25 13:00:00',True)
        self.assertNotIn('blocked',out['summary'])
        self.assertEqual(rows['HAVE']['target'],20)
        self.assertEqual(rows['HAVE']['suggested'],17)
        self.assertIsNone(rows['NONE']['sold'])
        self.assertIsNone(rows['NONE']['suggested'])
