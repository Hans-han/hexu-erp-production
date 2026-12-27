"""Offline guards for automatic stock joins. No requests or user ledger."""
from contextlib import closing
import csv
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from qa import local_operations as ops, restock_catalog as master, local_restock_evidence as proof
from qa import local_sync


class StockSources(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.stock=dict(ownerId='01',warehouseId='002',warehouseName='东仓',skuId='03',
                        skuName='10g',skuBarcode='000012',unitName='盒',goodsName='日用品',goodsNo='001',
                        currentQuantity=5,useQuantity=2,lockedQuantity=3,purchasingQuantity=6)
        self.end='2026-12-25 13:00:00'
        self.goods=dict(goodsNo='001',skuId='03',skuBarcode='000012',goodsName='日用品',
                        skuName='10g',isBlockup=0,isPackageGood=0)
        self.unit=dict(goodsNo='001',skuId='03',skuBarcode='000012',unitName='盒',isCurrentActive=1)
        self.write('stock.json',dict(end=self.end,rows=[self.stock]))
        self.references()
        self.arrivals=[
            [self.end,'01','002','03','盒','001','000012','10g','5','2','3','4','3','6','E1',
             'A','2026-12-26','5'],
            [self.end,'01','002','03','盒','001','000012','10g','5','2','3','4','3','6','E1',
             'B','2026-12-29','1']]
        self.export()

    def write(self,name,data):
        path=self.root/name
        path.write_text(json.dumps(data))
        path.chmod(0o600)

    def references(self,duplicate=False):
        stamp=datetime.now(master.jackyun_api.BEIJING).isoformat()
        self.write(master.GOODS,dict(observed_at=stamp,rows=[self.goods]* (2 if duplicate else 1)))
        self.write(master.UNITS,dict(observed_at=stamp,rows=[self.unit]))

    def export(self):
        path=self.root/proof.EXPORT
        with path.open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.writer(stream)
            writer.writerows([(*proof.BASE,*proof.ARRIVAL),*self.arrivals])
        path.chmod(0o600)

    def report(self,*,feature='补货建议',tspec='',trade='',unit='',barcode='',combo=''):
        meta=dict(start='2026-12-18 00:00:00',end='2026-12-24 23:59:59',
                  coverage=dict(since='2026-12-18',archive=True))
        cols=('sku,inventory_warehouse_name,warehouse_name,barcode,spec,unit,source_platform,qty,'
              'combo_role,combo_sku,goods_name,trade_sku,trade_spec,trade_unit,ordered_at,status')
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE lines ('+cols+')')
            db.executemany('INSERT INTO lines VALUES ('+','.join('?'*16)+')',[
                ('001','东仓','',barcode,'10g',unit,'平台',10,combo,'','日用品',trade,tspec,'','2026-12-20 00:00:00','9090'),
                ('001','东仓','','000012','10g','盒','平台',4,'','','日用品','','','','2026-12-20 00:00:00','9090')])
            with patch.object(ops.wms,'_open') as opened,patch.object(ops.snap,'_now',return_value=datetime(2026,12,25,14)):
                opened.return_value.__enter__.return_value=SimpleNamespace(summary=meta,db=db,columns=cols)
                rows,out=ops._stock(self.root,self.root/'orders-partial.sqlite3',feature,7,0)
                return rows[0],out['summary']

    def test_restore_then_sum_duplicate_channels_once(self):
        for feature in ('补货建议','全平台补货建议'):
            row,summary=self.report(feature=feature)
            self.assertEqual((row['sold'],row['pending'],row['on_time'],row['later'],row['suggested']),(14,4,5,1,17))
            self.assertEqual((summary['restored_items'],summary['restored_lines'],summary['supply_verified']),(1,1,1))
            self.assertEqual(row['purchasing'],6)
            self.assertEqual(self.report(unit='盒',barcode='000012')[1]['restored_items'],0)

    def test_reject_trade_differences_and_incomplete_sources(self):
        for kw in [dict(tspec='10g×2'),dict(trade='02'),dict(unit='套'),dict(barcode='12'),dict(combo='套装')]:
            with self.subTest(kwargs=kw):
                self.assertIsNone(self.report(**kw)[0]['suggested'])
        self.references(duplicate=True)
        self.assertIsNone(self.report()[0]['suggested'])
        self.goods['isPackageGood']=1
        self.references()
        self.assertIsNone(self.report()[0]['suggested'])

    def test_inbound_needs_exact_total_and_deadlines(self):
        for index,value in [(16,'2026-12-20'),(15,'A'),(1,'1'),(2,'2'),(11,''),(9,'1'),(17,'3')]:
            old=self.arrivals[1][index]
            self.arrivals[1][index]=value
            self.export()
            with self.subTest(index=index):
                self.assertIsNone(self.report()[0]['suggested'])
            self.arrivals[1][index]=old
        self.arrivals.pop()
        self.export()
        self.assertIsNone(self.report()[0]['suggested'])

    def test_delta_carries_supply_aggregate_but_never_uses_it_as_eta(self):
        source=dict(self.stock,quantityId='004',ownerName='测试',purchasingQuantity='7',reserveQuantity=5)
        response=dict(code=200,result=dict(data=dict(totalResults=1,goodsStockQuantity=[source])))
        with patch.object(ops.snap,'_now',return_value=datetime(2026,12,25,13,10)):
            self.assertEqual(local_sync.stock_delta(self.root,lambda params: response),1)
        doc=json.loads((self.root/'stock.json').read_text())
        self.assertEqual(doc['rows'][0]['purchasingQuantity'],7)
        self.assertEqual(doc['rows'][0]['reserveQuantity'],5)
        for row in self.arrivals:
            row[0]=doc['end']
        self.export()
        row,summary=self.report()
        self.assertIsNone(row['suggested'])
        self.assertIsNone(row['on_time'])
        self.assertEqual(summary['supply_verified'],0)
        self.assertIn('不一致',row['supply_issue'])
