"""Restock must use uninterrupted order coverage and never turn stale stock into advice."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from qa import local_operations as ops


class LocalRestockTest(TestCase):
    def _run(self, stamp, archive, feature='补货建议'):
        meta=dict(start='2026-12-01 00:00:00',end='2026-12-24 23:59:59',
                  coverage=dict(days=9,expected=24,since='2026-12-18',archive=archive))
        parts=[dict(skuId=str(i),warehouseId='1',warehouseName='A 仓',goodsNo=sku,goodsName=sku,
                    skuBarcode='',skuName='标品',displaySpec='',unitName='件',useQuantity=3)
               for i,sku in enumerate(('HAVE','NONE'),1)]
        doc=dict(end=stamp,rows=[{},{}])
        fields='sku,inventory_warehouse_name,warehouse_name,qty,source_platform,ordered_at,status'
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(':memory:')) as db:
            root=Path(tmp)
            (root/'stock.json').touch()
            db.execute('CREATE TABLE lines ('+fields+')')
            db.executemany('INSERT INTO lines VALUES(?,?,?,?,?,?,?)',[
                ('HAVE','A 仓','中转仓',15,'平台1','2026-12-04 12:00:00','9090'),
                ('HAVE','A 仓','中转仓',10,'平台1','2026-12-20 12:00:00','9090'),
                ('HAVE','A 仓','中转仓',5,'平台1','2026-12-21 12:00:00','6000'),
            ])
            with patch.object(ops.wms,'_open') as opened, patch.object(ops.stock,'_read',return_value=doc), \
                 patch.object(ops.stock,'_stock',return_value={'rows':parts}), \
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

    def test_fresh_stock_with_unverified_archive_still_blocks(self):
        rows,out=self._run('2026-12-25 13:00:00',False)
        self.assertEqual(out['summary']['blocked'],'归档订单尚未核齐')
        self.assertIsNone(rows['HAVE']['suggested'])

    def test_valid_inputs_allow_estimate_without_promoting_missing_sales_to_zero(self):
        rows,out=self._run('2026-12-25 13:00:00',True)
        self.assertNotIn('blocked',out['summary'])
        self.assertEqual(rows['HAVE']['target'],20)
        self.assertEqual(rows['HAVE']['suggested'],17)
        self.assertIsNone(rows['NONE']['sold'])
        self.assertIsNone(rows['NONE']['suggested'])
