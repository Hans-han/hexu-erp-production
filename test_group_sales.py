import json
import unittest
import group_sales
import trade
import test_sales_desk as source
from business_desks import run, SALES


class Groups(unittest.TestCase):
    def setUp(self):
        self.f=source.DeskTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.db=self.f.db
        trade.init(self.db)
        self.f.line()
        self.g=dict(code='G1',name='本团',client='下游',brand='品牌',
                    starts_at=source.DAY+'T14:00:00', ends_at=source.DAY+'T22:00:00',
                    mechanism='含税',items=[dict(sku='GOOD01',name='正装',warehouse='仓',
                    supply_cents=2600,cost_cents=1600)])
        trade.create_group(self.db,self.g)

    def get(self,**changes):
        return run(self.db,dict(source.FIN,ad_scoped=False),SALES,'GET',dict(dict(view='group',group='G1'),**changes),{})

    def test_live_projection(self):
        self.assertEqual(self.get()['net'],7800)
        self.f.ticket(state='已确认',carrier='物流',tracking='X1234')
        r=self.get()
        self.assertEqual((r['orders'],r['net'],r['refund'],r['in_qty']),(1,5200,2600,1))
        self.assertFalse(r['rows'][0]['price_diff'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM tr_orders').fetchone()[0],0)
        self.assertEqual(self.get(view='line',line_id=source.LINE)['line']['group_match']['code'],'G1')
        self.f.publish(status='5010')
        self.assertEqual(self.get()['rows'],[])

    def test_legacy_group_name_mismatch_and_cancelling_source_block_rollup(self):
        self.assertEqual(self.get()['net'],7800)
        self.db.execute("UPDATE tr_items SET name='非原商品' WHERE group_code='G1'")
        self.assertEqual(self.get()['orders'],0)
        row=self.get(view='line',line_id=source.LINE)['line']
        self.assertIn('品名不符',row['group_match']['status'])
        self.db.execute("UPDATE tr_items SET name='正装' WHERE group_code='G1'")
        self.assertEqual(self.get()['orders'],1)
        self.f.publish(status='4121')
        self.assertEqual(self.get()['orders'],0)
        self.assertIn('取消中',self.get(view='line',line_id=source.LINE)['line']['hold'])

    def test_long_client_name_requires_full_match_after_search(self):
        legal='公'*100+'司甲'
        self.f.line(client=legal,note="按合同调整客户全称")
        trade.create_group(self.db,dict(self.g,code='LONG',client=legal))
        trade.create_group(self.db,dict(self.g,code='OTHER',client='公'*100+'司乙'))
        self.assertEqual(self.get(group='LONG')['orders'],1)
        self.assertEqual(self.get(group='OTHER')['orders'],0)

    def test_match_after_first_three_thousand_lines_and_avoid_cross_brand(self):
        saved=json.loads(self.db.execute('SELECT payload FROM sd_lines').fetchone()[0])
        records=[]
        for i in range(3001):
            key='JKY-'+format(i,'064x')
            saved['source'].update(line_id=key,order_no='UNMATCHED-'+str(i))
            saved['brand']='其他' if i%2 else '品牌'
            records.append((key,source.DAY,json.dumps(saved,ensure_ascii=False)))
        self.db.executemany('INSERT INTO sd_lines VALUES(?,?,?)', records)
        result=self.get()
        self.assertEqual((result['orders'],result['net']),(1,7800))
        self.assertEqual(result['rows'][0]['line_id'],source.LINE)

    def test_skip_uncertain(self):
        with self.assertRaises(PermissionError):
            group_sales.report(self.db,source.VIEW,dict(group='G1'))
        trade.create_group(self.db,dict(self.g,code='G2',brand='其他'))
        self.assertEqual(self.get()['orders'],1)
        trade.create_group(self.db,dict(self.g,code='G3',starts_at=source.DAY+'T14:00:01'))
        self.assertEqual(self.get()['orders'],1)
        trade.create_group(self.db,dict(self.g,code='G4'))
        self.assertEqual(self.get()['orders'],0)
        self.assertIn('冲突',self.get(view='line',line_id=source.LINE)['line']['group_match']['status'])


class BoundGroups(unittest.TestCase):
    get = Groups.get

    def setUp(self):
        import os
        from unittest.mock import patch
        from test_inventory_catalog import item
        self.f=source.DeskTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.db=self.f.db
        trade.init(self.db)
        self.db.execute("CREATE TABLE erp_settings(key TEXT PRIMARY KEY,value TEXT)")
        self.db.execute("INSERT INTO erp_settings VALUES('mode','production')")
        self.f.line()
        self.path=self.f.source.with_name('inventory.json')
        env=patch.dict(os.environ,ERP_JKY_INVENTORY_FILE=str(self.path))
        env.start()
        self.addCleanup(env.stop)
        self.stock=item(1,4,goodsNo='GOOD01',goodsName='正装',skuBarcode='0000123',quantityId='2')
        self.g=dict(code='G1',name='排期',client='下游',brand='品牌',
                    starts_at=source.DAY+'T14:00:00',ends_at=source.DAY+'T22:00:00',mechanism='含税')
        self.upload(self.stock)

    def upload(self,*rows,age=0):
        import inventory_catalog as inv
        import jackyun_report
        from datetime import timedelta
        time=(inv.now()-timedelta(hours=age)).strftime(inv.TIME_FORMAT)
        snap=inv.merge_snapshot(None,dict(start=time,end=time,observed_at=time,rows=list(rows)))
        jackyun_report.publish(self.path,snap)

    def group(self,stock=None,code='G1',use_id=False):
        s=stock or self.stock
        binding={k:s[k] for k in ('ownerId','warehouseId','skuId','quantityId','unitName')}
        item=dict(sku=s['skuId'] if use_id else s['skuBarcode'],name='正装 默认规格',
                  warehouse=s['warehouseName'],jackyun_binding=binding,supply_cents=2600,cost_cents=1600)
        trade.create_group(self.db,dict(self.g,code=code,items=[item]))

    def match(self):
        return self.get(view='line',line_id=source.LINE)['line']['group_match']

    def test_goods_no_one_spec_several_warehouses_only_one_plan(self):
        second=dict(self.stock,warehouseName='另一仓',warehouseId='44',quantityId='44')
        self.upload(self.stock,second)
        self.group()
        self.assertEqual(self.get()['orders'],1)
        self.assertEqual(self.match()['warehouse'],self.stock['warehouseName'])
        self.group(second,'G2',use_id=True)
        self.assertIn('档期冲突',self.match()['status'])
        self.assertEqual(self.get()['orders'],0)

    def test_binding_without_barcode(self):
        stock=dict(self.stock,skuBarcode='')
        self.upload(stock)
        self.group(stock,use_id=True)
        self.assertEqual(self.get()['orders'],1)

    def test_cross_owner_stale_changed_and_missing_binding_never_auto_assign(self):
        self.group()
        for field,value in (('ownerId','999'),('quantityId','33'),('warehouseId','88'),
                            ('skuId','42'),('skuBarcode','SWAP'),('unitName','套'),
                            ('warehouseName','其他仓'),('goodsName','正装改款')):
            with self.subTest(field=field):
                self.upload(dict(self.stock,**{field:value}))
                self.assertEqual(self.get()['orders'],0)
                self.assertNotIn('code',self.match())
        self.upload(self.stock,age=5)
        self.assertIn('过期',self.match()['status'])
        self.path.unlink()
        self.assertEqual(self.get()['orders'],0)

    def test_ambiguous_goods_no_or_cross_warehouse_variants(self):
        self.group()
        for changes in (dict(skuId='88',skuBarcode='B'),dict(skuBarcode='B'),dict(goodsNo='OTHER'),
                        dict(skuId='88',goodsNo='OTHER'),dict(skuName='其他规格')):
            with self.subTest(changes=changes):
                other=dict(self.stock,warehouseId='44',quantityId='44',**changes)
                self.upload(self.stock,other)
                self.assertEqual(self.get()['orders'],0)
                self.assertIn('不唯一',self.match()['status'])

    def test_raw_goods_number_cannot_hit_irrelevant_barcode(self):
        s=dict(self.stock,skuBarcode='GOOD01',goodsNo='ANOTHER')
        self.upload(s)
        self.group(s)
        self.assertEqual(self.get()['orders'],0)
