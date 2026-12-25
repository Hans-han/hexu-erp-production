"""Local-only operations endpoints: manufactured snapshots and a temporary ticket ledger."""
import json
import os
import sqlite3
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

from qa import local_operations as ops
import test_local_wms as fixtures


class Operations(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.LogisticsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.monthly()
        self.path=self.fixture.path
        self.root=self.path.parent
        self.stock=self.root/'stock.json'
        self.items=[dict(ownerId='1',skuId='8',warehouseId='1',warehouseName='一仓',skuBarcode='008',
                         goodsName='测试品',goodsNo='F3',skuName='10ml',unitName='件',useQuantity=1),
                    dict(ownerId='1',skuId='9',warehouseId='2',warehouseName='二仓',skuBarcode='009',
                         goodsName='测试辅料',goodsNo='F4',skuName='20ml',unitName='件',useQuantity=0,
                         goodsCreateTime='2026-12-02 11:00:00')]
        self.write_stock()
        env=patch.dict(os.environ,ERP_LOCAL_CALENDAR='1',ERP_DB=str(self.root/'unused.sqlite3'))
        env.start()
        self.addCleanup(env.stop)

    def write_stock(self):
        self.stock.write_text(json.dumps(dict(end=self.fixture.end,rows=self.items)))
        self.stock.chmod(0o600)

    def read(self,feature,**opt):
        return ops.report(self.root,self.path,dict(feature=feature,**opt))

    def test_read_only_real_fields(self):
        for feature in ops.PRODUCTS:
            data=self.read(feature)
            self.assertEqual(data['total'],2)
            self.assertEqual(len(data['rows']),2)
            first=self.read(feature,query='008')['rows'][0]
            self.assertEqual(first['created_at'],'')
            other=self.read(feature,warehouse='二仓')['rows'][0]
            self.assertEqual(other['created_at'],'2026-12-02 11:00:00')
        self.stock.unlink()
        self.assertEqual(self.read('产品管理')['state'],'unconfigured')

    def test_partial_window_is_not_zero_sold(self):
        with patch.dict(os.environ,ERP_LOCAL_CALENDAR=''):
            self.assertIsNone(self.read('补货建议')['rows'][0]['sold'])
            self.assertIsNone(self.read('补货建议')['rows'][0]['suggested'])
            self.assertIsNone(self.read('全平台补货建议',floor='15')['rows'][0]['suggested'])
        self.assertIsNone(self.read('补货建议')['rows'][0]['sold'])
        self.fixture.start=self.fixture.start[:10]+' 00:00:00'
        rows=[self.fixture.row(1,sku='F3',barcode='008',ordered_at=self.fixture.start),
              self.fixture.row(2,'5010',sku='F3',ordered_at=self.fixture.start)]
        self.fixture.old(*rows)
        self.assertEqual(self.read('补货建议',query='F3')['rows'][0]['sold'],2)
        self.assertIsNone(self.read('补货建议',query='F3')['rows'][0]['suggested'])
        # Exact per-warehouse and per-unit inputs, including only orders not already reserved.
        evidence=self.root/'restock-supply.json'
        payload=dict(format='restock-supply.v1',stock_as_of=self.fixture.end,rows=[
            dict(owner_id='1',warehouse_id='1',sku_id='8',unit='件',lead_days=3,
                 unreserved_pending=4,arrivals=[dict(line='CG01-1',eta='2026-12-26',qty=5),
                                               dict(line='CG02-1',eta='2026-12-28',qty=90)],
                 evidence='隔离样本-已核待发与采购在途')])
        def save():
            payload['stock_sha256']=ops.restock.fingerprint(ops.stock._stock(ops.stock._read(self.stock)))
            evidence.write_text(json.dumps(payload))
            evidence.chmod(0o600)
        save()
        row=self.read('补货建议',query='F3')['rows'][0]
        self.assertEqual((row['sold'],row['target'],row['pending'],row['on_time'],row['later'],row['suggested']),
                         (2,20,4,5,90,18))
        self.assertEqual(self.read('全平台补货建议',query='F3',days='2')['rows'][0]['suggested'],8)
        payload['rows'][0]['unit']='盒'
        save()
        self.assertIsNone(self.read('补货建议',query='F3')['rows'][0]['suggested'])
        payload['rows'][0]['unit']='件'
        payload['rows'][0]['arrivals'].append(payload['rows'][0]['arrivals'][0])
        save()
        self.assertIn('不通过核验',self.read('补货建议')['summary']['blocked'])
        payload['rows'][0]['arrivals'].pop()
        payload['stock_as_of']='2026-12-20 00:00:00'
        save()
        self.assertIn('未对应当前库存',self.read('补货建议')['summary']['blocked'])
        payload['stock_as_of']=self.fixture.end
        self.items.append(dict(self.items[0],warehouseId='3',warehouseName='三仓',useQuantity=100))
        self.write_stock()
        self.assertIn('未对应当前库存',self.read('补货建议')['summary']['blocked'])
        save()
        rows=self.read('全平台补货建议',query='F3')['rows']
        self.assertEqual([(r['warehouses'],r['suggested']) for r in rows],[(['一仓'],18),(['三仓'],None)])

    def test_task_and_shipping_filters(self):
        original=self.path.read_bytes()
        for feature in ops.ORDERS:
            data=self.read(feature,limit='1')
            self.assertEqual(len(data['rows']),1)
            self.assertNotIn('cost',str(data['rows'][0]['items']))
            self.assertNotIn('不得泄露',str(data))
            self.assertNotEqual(data['rows'][0]['key'],self.read(feature,limit='1',offset='1')['rows'][0]['key'])
        self.assertEqual(self.read('订单管理',query='F6')['rows'][0]['qty'],4)
        self.assertEqual(self.read('运营待办')['total'],2)
        self.assertEqual(self.read('订单规则',status='审核中')['total'],1)
        for state, number in [('待审核','S-1'), ('审核中','S-2')]:
            filtered = self.read('平台订单',status=state)
            self.assertEqual(filtered['statuses'][state], 1)
            self.assertEqual(filtered['total'], 1)
            self.assertEqual(filtered['rows'][0]['order_no'], number)
        self.assertFalse(any(r['candidate'] for r in self.read('订单标发')['rows']))
        self.assertEqual(original,self.path.read_bytes())
        self.fixture.old(self.fixture.row(1,'1010'))
        self.assertEqual(self.read('平台订单')['statuses']['审核中'], 0)

    def test_only_real_local_tickets(self):
        absent=self.read('售后订单')
        self.assertEqual(absent['state'],'unconfigured')
        self.assertEqual(absent['summary'],dict(platform_source='not_connected',local_ticket_count=None))
        ledger=self.root/'after.sqlite3'
        with sqlite3.connect(ledger) as db:
            db.execute('CREATE TABLE sd_lines(line_id TEXT, payload TEXT)')
            r=self.fixture.row(3)
            db.execute('INSERT INTO sd_lines VALUES (?,?)',(r['line_id'],json.dumps(dict(source=r,tickets=[
                dict(kind='退货',qty=1,refund=125,state='处理中',day='2026-12-22',note='私人备注',tracking='私有单号')]))))
        db.close()
        ledger.chmod(0o600)
        with patch.dict(os.environ,ERP_DB=str(ledger)):
            page=self.read('售后订单')
            self.assertEqual(page['rows'][0]['refund'],125)
            self.assertNotIn('私',str(page))
            self.assertEqual(page['summary'],dict(platform_source='not_connected',local_ticket_count=1))
            filtered=self.read('售后订单',query='无匹配')
            self.assertEqual(filtered['total'],0)
            self.assertEqual(filtered['summary']['local_ticket_count'],1)
            with sqlite3.connect(ledger) as db:
                db.execute('DELETE FROM sd_lines')
            empty=self.read('售后订单')
            self.assertEqual(empty['summary'],dict(platform_source='not_connected',local_ticket_count=0))
            self.assertEqual(empty['state'],'ready')
            self.assertEqual(empty['rows'],[])

    def test_creation_calendar_file_boundaries_and_conflicting_codes(self):
        file=self.root/'product-times.json'
        def save(*rows):
            file.write_text(json.dumps(dict(format='goods-times.v1',rows=rows)))
            file.chmod(0o600)
        one=dict(sku='F3',barcode='008',created_at='2026-11-02 12:20:00')
        save(one)
        filtered=self.read('产品管理',created_from='2026-11-02',created_to='2026-11-02',limit='1')
        self.assertEqual(filtered['total'],1)
        self.assertEqual(filtered['rows'][0]['sku'],'F3')
        self.assertEqual(self.read('产品管理',created_missing='1')['total'],0)
        self.assertEqual(self.read('产品管理',created_from='2026-11-03')['total'],1)
        for bad in ((one,one),(dict(one,barcode='009'),),(dict(one,created_at='2099-11-02 12:20:00'),),
                    (one,dict(one,sku='F5'))):
            save(*bad)
            self.assertEqual(self.read('产品管理',created_missing='1')['rows'][0]['sku'],'F3')
            self.assertEqual(self.read('产品管理',created_to='2026-12-01')['total'],0)
        save(one,dict(one,sku='F4',barcode='009'))
        self.assertEqual(self.read('产品管理',created_missing='1')['rows'][0]['status'],'资料冲突')
        for args in (dict(created_from='2026-02-30'),dict(created_from='2026-01-02',created_to='2026-01-01'),
                     dict(created_to='2026-01-01',created_missing='1')):
            with self.assertRaises(ValueError):
                self.read('产品管理',**args)
        file.chmod(0o644)
        with self.assertRaises(ValueError):
            self.read('产品管理')

    def test_sales_export_never_extrapolated_to_calendar(self):
        self.fixture.start=self.fixture.start[:10]+' 00:00:00'
        self.fixture.old(self.fixture.row(3,ordered_at=self.fixture.start))
        with patch.dict(os.environ,ERP_LOCAL_EXPORT='1'):
            for feature in ('补货建议','全平台补货建议'):
                row=self.read(feature,query='F3')['rows'][0]
                self.assertIsNone(row['sold'])
                self.assertIsNone(row['target'])
                self.assertIsNone(row['suggested'])

    def test_validation(self):
        for args in (dict(offset='-2'),dict(limit='999'),dict(status=['已审核']),dict(days='0'),dict(path='file')):
            with self.assertRaises(ValueError):
                self.read('平台订单',**args)
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='reports'),self.assertRaises(PermissionError):
            self.read('订单管理')


class OperationsHTTP(unittest.TestCase):
    def test_local_admin_only_and_browser_query_shape(self):
        site=fixtures.LocalEndpointTests()
        site.setUp()
        self.addCleanup(site.doCleanups)
        password=site.open()
        base='/api/local-operations?'
        self.assertEqual(site.client.request(base+'feature=x')['status'],403)
        site.client.call('/api/login',dict(username=site.local.FULL_USER,password=password))
        for feature in ops.ORDERS|ops.PRODUCTS|{'售后订单'}:
            params=dict(feature=feature,query='',warehouse='',status='',days=7,floor=0,offset=0,limit=50)
            if feature=='产品管理':
                params.update(created_from='2026-12-01',created_to='2026-12-24')
            data=site.client.call(base+urlencode(params))
            self.assertIn('rows',data)
            self.assertIn(data['state'],('ready','stale','unconfigured'))
        self.assertEqual(site.client.request(base+'feature=x&feature=y')['status'],400)
        self.assertEqual(site.client.request(base,'POST','{}')['status'],403)
        with patch.object(site.server.staff_modules,'selection',return_value=['sales','trade']):
            self.assertEqual(site.client.request(base)['status'],403)


if __name__=='__main__':
    unittest.main()
