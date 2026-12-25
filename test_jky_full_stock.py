"""The local inventory adapter must preserve identity and remain read-only."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import compact_products
import jackyun_report
import stock_alerts
from qa import jky_full_stock as stock

STAMP = '2020-12-24 16:04:41'
KEY = 'ERP_JKY_INVENTORY_FILE'


class LocalCatalogTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_JKY_INVENTORY_FILE='old')
        env.start()
        self.addCleanup(env.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.sku = dict(ownerId='001',skuId='002',goodsName='护肤品',goodsNo='0000',
                        skuBarcode='003',skuName='20ml',unitName='件')
        self.row = dict(self.sku, warehouseId='01', warehouseName='一仓',
                        currentQuantity=10,useQuantity=7,lockedQuantity=3)
        self.price = dict(self.sku,price1_cents=999,issue='')
        self.reference = dict(state='ready',observed_at=STAMP)

    def save(self, rows, name='stock', end=STAMP, **extra):
        path = self.folder/(name+'.json')
        path.write_text(json.dumps(dict(end=end,rows=rows,**extra)),encoding='utf-8')
        path.chmod(0o600)

    def retail(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        stock.sku_price.init(db)
        return stock.sku_price.read(db,{})

    def test_read_and_cleanup(self):
        old = jackyun_report.load_report
        self.save([self.row,dict(self.row,warehouseId='02',warehouseName='二仓',useQuantity=-1)])
        self.save([self.price],'prices',reference=self.reference)
        with stock.attach(self.folder):
            file = Path(os.environ[KEY])
            first = jackyun_report.load_report(file)
            self.assertEqual(first['end'],STAMP)
            self.assertEqual(len(first['rows']),2)
            self.assertEqual(first['rows'][1]['useQuantity'],-1)
            self.assertIsNone(first['rows'][0]['quantityId'])
            self.assertNotIn('price1_cents', first['rows'][0])
            first['rows'][0]['ownerId']='other'
            self.assertEqual(jackyun_report.load_report(file)['rows'][0]['ownerId'],'001')
            with self.assertRaises(ValueError):
                jackyun_report.load_report(self.folder/'stock.json')
            self.assertEqual(compact_products.catalog({})['total'],1)
            data=self.retail()
            self.assertEqual(data['total'],1)
            self.assertEqual(data['source']['state'],'stale')
            self.assertEqual(data['upstream']['matched'],1)
            self.assertEqual(data['rows'][0]['remote_price'],999)
            self.assertNotIn('price', data['rows'][0])
        self.assertEqual(os.environ[KEY],'old')
        self.assertIs(old,jackyun_report.load_report)
        self.assertIs(old,compact_products.load_report)
        self.assertFalse(file.parent.exists())

    def test_readers_reload_between_two_runs(self):
        original = jackyun_report.load_report
        for code in ('100', '101'):
            self.save([dict(self.row,goodsNo=code)])
            with stock.attach(self.folder):
                self.assertEqual(compact_products.catalog({})['rows'][0]['code'],code)
                self.assertEqual(stock_alerts.load_report(os.environ[KEY])['rows'][0]['goodsNo'],code)
            for reader in (compact_products,stock_alerts,jackyun_report):
                self.assertIs(reader.load_report,original)

    def test_optional_missing_and_invalid_data(self):
        with stock.attach(self.folder):
            self.assertFalse(os.environ.get(KEY))
        for rows in ([self.row]*2,[dict(self.row,useQuantity=True)],
                     [self.row,dict(self.row,ownerId='123')],[dict(self.row,skuId=None)]):
            self.save(rows)
            with stock.attach(self.folder):
                self.assertFalse(os.environ.get(KEY))
        self.save([self.row])
        path=self.folder/'stock.json'
        path.chmod(0o644)
        with stock.attach(self.folder):
            self.assertFalse(os.environ.get(KEY))
        path.rename(self.folder/'old')
        path.symlink_to(self.folder/'old')
        with stock.attach(self.folder):
            self.assertFalse(os.environ.get(KEY))

    def test_no_price_for_wrong_identity_conflict_or_other_batch(self):
        self.save([self.row])
        for rows,end in (([dict(self.price,skuBarcode='000')],STAMP),
                         ([self.price]*2,STAMP),([self.price],'2020-12-24 12:00:00'),
                         ([dict(self.price,price1_cents=True)],STAMP)):
            self.save(rows,'prices',end,reference=self.reference)
            with stock.attach(self.folder):
                self.assertTrue(os.environ.get(KEY))
                self.assertIsNone(self.retail()['rows'][0]['remote_price'])

    def test_never_patches_other_context(self):
        self.save([self.row])
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='reports'):
            with self.assertRaises(ValueError),stock.attach(self.folder):
                self.fail()
