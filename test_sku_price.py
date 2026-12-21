"""Synthetic ERP retail price checks without credentials or remote writes."""
from datetime import timedelta
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import inventory_catalog as inv
from jackyun_report import publish
import sales_desk
import sku_price
from test_inventory_catalog import item


FIN = dict(name='财务甲', role='finance')
ADMIN = dict(name='内勤', role='admin')


class RetailPriceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'stock.json'
        env = patch.dict(os.environ, dict(ERP_JKY_INVENTORY_FILE=str(self.path)), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE fin_control(id INTEGER PRIMARY KEY, closed_through TEXT)')
        self.db.execute("INSERT INTO fin_control VALUES(1,'')")
        sales_desk.init(self.db)
        self.stock(item(1))

    def stock(self, *rows, age=5):
        stamp = (inv.now()-timedelta(minutes=age)).strftime(inv.TIME_FORMAT)
        publish(self.path, dict(kind='inventory', start=stamp, end=stamp, observed_at=stamp,
                                changed=len(rows), rows=list(rows)))

    def get(self, who=FIN, **changes):
        return sales_desk.handle(self.db, who, 'GET', dict(view='retail', **changes))

    def save(self, row, who=FIN, **changes):
        body = dict(action='retail',version=0,key=row['key'],price=2099,note='统一价目表')
        body.update(changes)
        return sales_desk.handle(self.db, who, 'POST', body)

    def test_across_warehouses_not_by_goods_number(self):
        self.stock(item(1),item(1,quantityId=999,warehouseId='999',useQuantity='50'),
                   item(2,goodsNo=item(1)['goodsNo']))
        initial = self.path.read_bytes()
        data = self.get(q='go-00001')
        self.assertEqual((data['total'],data['priced'],data['blocked']), (2,0,0))
        row = data['rows'][0]
        self.assertEqual(row['warehouses'],2)
        self.assertEqual(self.save(row)['version'],1)
        self.assertEqual(self.get(q=item(1)['skuId'])['rows'][0]['price'],2099)
        self.assertEqual(self.get(q=item(2)['skuBarcode'])['priced'],0)
        with self.assertRaisesRegex(ValueError,'版本'):
            self.save(row, price=9033)
        with self.assertRaisesRegex(ValueError,'未变化'):
            self.save(row, version=1)
        self.save(row, who=ADMIN, price=3033, version=1, note='新价表')
        current = self.get(q='测试商品 1')['rows'][0]
        self.assertEqual((current['old_price'], current['price']), (2099,3033))
        self.assertEqual([(h['actor'],h['note']) for h in current['history']],
                         [('内勤','新价表'),('财务甲','统一价目表')])
        self.assertEqual(self.path.read_bytes(),initial)
        self.assertNotIn('excluded',json.dumps(current))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_lines').fetchone()[0],0)

    def test_barcode_search_does_not_match_the_owner_or_longer_codes(self):
        self.stock(item(1),item(2),item(3,skuBarcode='0000000100'))
        self.assertEqual(self.get(q='00000001')['total'],1)
        self.assertEqual(self.get(q=item(1)['ownerId'])['total'],0)

    def test_conflict_blocked_and_barcode_reassignment(self):
        self.stock(item(1,skuBarcode='A1'),item(2,skuBarcode='Ａ1'),item(3,skuBarcode=''),
                   item(4),item(4,quantityId=99,warehouseId='99',unitName='盒'),
                   item(5,unitName=''),item(6,skuBarcode='002,003'))
        result = self.get()
        self.assertEqual(result['blocked'],6)
        for row in result['rows']:
            with self.assertRaisesRegex(ValueError,'不唯一'):
                self.save(row)
        self.stock(item(1),item(2))
        original = self.get()['rows'][0]
        self.save(original)
        self.stock(item(1,skuBarcode=item(2)['skuBarcode']),item(2,skuBarcode=item(1)['skuBarcode']))
        changed = self.get()
        self.assertTrue(changed['rows'][0]['changed'])
        self.assertEqual(self.get(export='1')['rows'],[])
        with self.assertRaisesRegex(ValueError,'不唯一'):
            self.save(original, version=1, price=3022)
        self.save(changed['rows'][0], version=1, price=3022)
        self.assertIsNone(self.get()['rows'][0]['old_price'])
        self.stock(item(1,ownerId='202',ownerName='另一货主'))
        self.assertEqual(self.get()['rows'][0]['history'],[])

    def test_units_as_verified_do_not_reuse_original_price(self):
        stock = item(1,goodsName='样品 10ml',unitName='ml',skuName='默认规格')
        self.stock(stock)
        row = self.get()['rows'][0]
        self.save(row)
        rule = {k:stock[k] for k in ('ownerId','skuId','goodsNo','skuBarcode')}
        path = self.path.with_name('rules.json')
        path.write_text(json.dumps([dict(rule,capacityMl='10')]))
        os.environ['ERP_JKY_DISPLAY_UNITS_FILE'] = str(path)
        new = self.get()['rows'][0]
        self.assertTrue(new['changed'])
        self.assertNotIn('price',new)
        self.assertEqual([new['detail'][k] for k in ('unitName','displayUnit','displaySpec')],['ml','个','10 ml'])

    def test_stale_unavailable_and_snapshot_change(self):
        row = self.get()['rows'][0]
        with patch.object(sku_price,'_stamp',side_effect=['old','old','new']):
            with self.assertRaisesRegex(ValueError,'已变化'):
                self.save(row)
        self.stock(item(1),age=241)
        self.assertEqual(self.get()['source']['state'],'stale')
        with self.assertRaisesRegex(ValueError,'4 小时'):
            self.save(row)
        with self.assertRaisesRegex(ValueError,'4 小时'):
            self.get(export='1')
        self.path.write_text('bad')
        self.assertEqual(self.get()['source']['state'],'unavailable')
        with self.assertRaisesRegex(ValueError,'请检查'):
            self.save(row)

    def test_retail_only_for_finance_validated_fields(self):
        row = self.get()['rows'][0]
        for who in (dict(FIN,name='Preview'),dict(FIN,ad_scoped=True),dict(FIN,role='viewer'),
                    dict(FIN,role='operations'),dict(FIN,role='editor')):
            with self.assertRaises(PermissionError):
                self.get(who,export='1')
            with self.assertRaises(PermissionError):
                self.save(row,who)
        for v in (None,True,0,-1,1.2,'34',10**13+1):
            with self.assertRaises(ValueError):
                self.save(row,price=v)
        for fields in (dict(note='  '),dict(note='x'*201),dict(key='fake'),dict(actor='other'),
                       dict(note='恶意\n说明'),dict(skuBarcode='123')):
            with self.assertRaises(ValueError):
                self.save(row,**fields)
        self.db.execute("UPDATE fin_control SET closed_through='2099-01-01'")
        with self.assertRaisesRegex(sqlite3.IntegrityError,'会计期间已关闭'):
            self.save(row)
        self.assertEqual(self.get()['version'],0)

    def test_paging_and_filtered_export(self):
        self.stock(*(item(i) for i in range(24)))
        first = self.get()
        rest = self.get(offset=str(first['limit']))
        self.assertEqual(len(rest['rows']),4)
        for version,row in enumerate((first['rows']+rest['rows'])[:22]):
            self.save(row,version=version,price=version+1)
        current = self.get()
        exported = self.get(export='1')
        self.assertEqual(current['revision'],exported['revision'])
        self.assertEqual(len(exported['rows']),22)
        self.assertTrue(all('history' not in row and 'price' in row for row in exported['rows']))
        self.assertEqual(len(self.get(q='GO-00021',export='1')['rows']),1)
        self.assertEqual(self.get(q='GO-00023',export='1')['rows'],[])
        with patch.object(sku_price,'_catalog',side_effect=AssertionError):
            sales_desk.handle(self.db,FIN,'GET',dict(view='rules'))


if __name__=='__main__':
    unittest.main()
