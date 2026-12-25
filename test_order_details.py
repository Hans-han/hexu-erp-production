"""Offline sales projections. Only fabricated merchandise, prices and source IDs."""
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import unittest

import jackyun_api
import jky_history
import order_snapshot as snap
import sales_performance
import sales_scope
import test_order_reader as reader
import test_sales_batch as batches


class OrderDetails(unittest.TestCase):
    setUp = reader.OrderReaderTests.setUp
    collect = reader.OrderReaderTests.collect

    def test_business_fields_keep_distinct_sources_and_exclude_private_data(self):
        order = reader.sample(1, warehouseName='总仓', warehouseCode='0008', shopTypeCode='WEB',
                              onlineTradeNo='0099', orderNo='PRIVATE-SHIP', customerPrice='9999',
                              tradeStatusExplain='平台确认完成', sellerMemo='PRIVATE-MEMO')
        item = order['goodsDetail'][0]
        item.update(sourceSubtradeNo='000056', platCode='SHOP', isFit='0', cateName='风扇',
                    specName='常规', tradeGoodsSpec='两件', tradeGoodsName='交易品名',
                    tradeGoodsNo='009', inventoryWarehouseName='逻辑仓', unit='个', tradeGoodsUnit='包',
                    sellPrice=Decimal('7.00'), customerPrice='12.99', sellTotal=14,
                    shareFavourableAfterFee='13.98', customerTotal=20, isGift=1,
                    customerTradeNo='PRIVATE-OTHER', goodsMemo='PRIVATE-MEMO', cost='PRIVATE-COST')
        report = self.collect(reader.reply([order]))
        request, = self.requests
        jackyun_api._check_scope(jackyun_api.SALES, request)
        fields = set(request['fields'].split(','))
        self.assertTrue({'warehouseCode','warehouseName','tradeStatusExplain','assemblyGoodsDetail',
                         'tradeOrderAssemblyGoodsDtoList','goodsDetail.isFit','goodsDetail.tradeGoodsSpec',
                         'goodsDetail.inventoryWarehouseName','goodsDetail.customerPrice',
                         'goodsDetail.sourceSubtradeNo'} <= fields)
        self.assertNotRegex(request['fields'], '(?i)cost|memo|receiver|address|phone|payer|payment|freight')
        row, = report['rows']
        expected = dict(order_no='JK-00001', web_order_no='0099', web_sub_order_no='000056',
                        status='9090', status_name='平台确认完成', spec='常规', trade_spec='两件',
                        sku='SKU-10', trade_sku='009', trade_goods_name='交易品名', goods_name='静音风扇',
                        goods_type='普通货品', gift=1, category='风扇', warehouse_name='总仓',
                        warehouse_code='0008', inventory_warehouse_name='逻辑仓', unit='个', trade_unit='包',
                        platform_code='SHOP', source_platform='', source_sale_unit_cents=700,
                        source_customer_unit_cents=1299, amount_cents=2000, sale_cents=1400, allocated_cents=1398)
        self.assertEqual({k:row[k] for k in expected}, expected)
        snap.publish(self.path, report)
        self.assertNotIn(b'PRIVATE', self.path.read_bytes())
        for term in ('000056', '交易品名', '两件', '逻辑仓', 'JK-00001\t0099'):
            self.assertEqual(snap.page(self.path, term)['rows'], [row])
        self.assertEqual(snap.page(self.path, 'JK-00001\t000056')['total'], 0)

    def test_no_ambiguous_main_number_or_false_currency_conversion(self):
        orders = []
        for i, (num, price) in enumerate([('11;12', '1.01'), ('-', '0'), ('0', '1.111'),
                                         ('12,13', -1), ('', True), (None, 5)]):
            order = reader.sample(i, onlineTradeNo='11,12', shopTypeCode='WEB', tradeStatusExplain='-',
                                  chargeCurrencyCode='USD' if i==5 else 'CNY')
            order['goodsDetail'][0].update(sourceTradeNo=num, sourceSubtradeNo='0004', customerPrice=price)
            orders.append(order)
        result = self.collect(reader.reply(orders))
        self.assertEqual([r['source_customer_unit_cents'] for r in result['rows']], [101,0,None,None,None,None])
        for r in result['rows']:
            self.assertEqual((r['web_order_no'],r['web_sub_order_no'],r['platform_code']), ('','0004','WEB'))
            self.assertEqual(r['status_name'],'已完成')
            self.assertIsNone(r['source_sale_unit_cents'])
        for invalid in (False, '10', -1, 0.1, 10**14):
            row = dict(result['rows'][0], source_customer_unit_cents=invalid)
            with self.assertRaises(ValueError):
                snap.publish(self.path, dict(result, rows=[row]))

    def test_bundle_evidence_never_creates_or_reprices_lines(self):
        parent = dict(tradeId=1, subTradeId='1', goodsNo='KIT', goodsName='凉爽套装', memo='PRIVATE')
        child = dict(tradeId='1', subTradeId=1, goodsNo='SKU-10', goodsName='静音风扇', sellCount=999,
                     assemblyGoodsDelivery={'batchNo':'PRIVATE'})
        order = reader.sample(1, assemblyGoodsDetail=json.dumps([parent]), tradeOrderAssemblyGoodsDtoList=child)
        item = order['goodsDetail'][0]
        item.update(isFit=1, sellTotal=15, sellPrice='7.50')
        order['goodsDetail'].append(dict(item, subTradeId=2, isFit=0))
        other = reader.sample(2, assemblyGoodsDetail=[dict(parent,tradeId=2)])
        other['goodsDetail'][0].update(goodsNo='KIT', goodsName='凉爽套装', isFit=1)
        report = self.collect(reader.reply([order, other]))
        a, b, c = report['rows']
        self.assertEqual((a['goods_type'],a['combo_role'],a['combo_sku'],a['combo_name']),
                         ('组合装子件','child','KIT','凉爽套装'))
        self.assertEqual((a['qty'], a['sale_cents'], a['source_sale_unit_cents']), (2,1500,750))
        self.assertEqual((b['goods_type'], b['combo_role'], b['combo_name']), ('普通货品','',''))
        self.assertEqual((c['goods_type'], c['combo_role'], c['combo_sku']), ('组合装母件','parent','KIT'))
        snap.publish(self.path,report)
        self.assertNotIn(b'PRIVATE',self.path.read_bytes())
        self.assertEqual(snap.page(self.path,'凉爽套装')['total'],2)

    def test_ambiguous_or_bad_bundle_evidence_does_not_relabel_a_product(self):
        parent = dict(subTradeId=1, goodsNo='KIT', goodsName='错误的组合')
        child = dict(subTradeId=1, goodsNo='SKU-10')
        cases = [
            ('{bad', child), ([dict(parent,tradeId='another')],child),
            ([parent,dict(parent,goodsName='另一个组合')],child),
            ([parent],dict(child,subTradeId=9)), ([],{}), ([parent],dict(child,goodsNo='OTHER'))]
        orders = []
        for i, (parents, children) in enumerate(cases):
            order = reader.sample(i, assemblyGoodsDetail=parents, tradeOrderAssemblyGoodsDtoList=children)
            order['goodsDetail'][0].update(isFit=1, tradeGoodsName='交易名')
            orders.append(order)
        report = self.collect(reader.reply(orders))
        self.assertEqual(len(report['rows']),len(orders))
        for row in report['rows']:
            self.assertFalse(row['combo_name'] or row['combo_sku'])
        self.assertEqual([r['combo_role'] for r in report['rows']], ['child']*3 + ['']*3)
        self.assertEqual(report['rows'][4]['goods_type'], '组合装')

    def test_v4_filter_scope_and_history_upgrade_preserve_existing_fields(self):
        versions = {}
        order = reader.sample(1, onlineTradeNo='0009', warehouseName='一仓', customerName='甲公司')
        order['goodsDetail'][0].update(sellPrice=5, customerPrice='6.99', sellTotal=10)
        report = self.collect(reader.reply([order]),archive=versions)
        snap.publish(self.path,report)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE snapshot SET format=?', (snap.V4_FORMAT,))
            db.execute('ALTER TABLE lines RENAME TO v5')
            db.execute('CREATE TABLE lines AS SELECT '+','.join(snap.V4_COLUMNS)+',words FROM v5')
        page = snap.page(self.path,'JK-00001\t0009',client='甲公司',until='2026-12-14')
        prior, = page['rows']
        self.assertEqual((prior['source_sale_unit_cents'],prior['source_customer_unit_cents']), (500,None))
        self.assertEqual((prior['warehouse_name'],prior['status_name']), ('','已完成'))
        self.assertEqual(page['sales_coverage']['unknown_sales'],0)
        key, = versions
        modified, number, (row,) = versions[key]
        old = {k:row[k] for k in snap.V4_COLUMNS}
        self.assertEqual(snap.source_signature(old),snap.source_signature(row))
        self.assertTrue(snap.source_matches(old,row))
        self.assertFalse(snap.source_matches(row,dict(row,warehouse_name='二仓')))
        self.assertNotEqual(snap.prefill_signature(old),snap.prefill_signature(row))
        path = Path(self.path).with_name('history.sqlite3')
        jky_history.record(path,'sample',dict(report,rows=[old]),{key:(modified,number,[old])})
        changed = dict(row,source_sale_unit_cents=None)
        with self.assertRaises(ValueError):
            jky_history.record(path,'sample',dict(report,rows=[changed]),{key:(modified,number,[changed])})
        self.assertEqual(jky_history.read(path,dict(order_no=number))['rows'][0]['source_sale_unit_cents'],500)
        jky_history.record(path,'sample',report,versions)
        self.assertEqual(jky_history.read(path,dict(order_no=number))['rows'],[row])


class AssignmentIdentity(unittest.TestCase):
    setUp = batches.Attribution.setUp
    mapped = batches.Attribution.mapped
    assign = batches.Attribution.assign

    def test_enriched_legacy_assignment_stays_valid_without_rewriting_it(self):
        original = dict(self.f.base, web_order_no='0001')
        self.f.publish(original)
        self.assign(self.mapped())
        stored, = self.db.execute('SELECT source_hash FROM sd_reviewed_assignments').fetchone()
        self.assertEqual(stored,snap.source_signature(original))
        self.f.publish(dict(original,web_sub_order_no='0002',goods_type='普通货品',unit='瓶',trade_unit='瓶'))
        self.assertEqual(self.f.f.read()['assignment']['client'],'下游')
        self.assertEqual(self.f.f.read('source')['snapshot']['rows'][0]['client_source'],'reviewed')
        self.assertFalse(self.f.rows()[0]['block'])
        self.f.f.line()
        self.assertEqual(self.f.f.read()['line']['source']['web_sub_order_no'],'0002')

    def test_approved_identity_only_allows_enriching_previously_empty_values(self):
        original = dict(self.f.base,web_order_no='0001',web_sub_order_no='0002',unit='瓶',trade_unit='瓶',
                        trade_sku='GOOD01',goods_type='普通货品',source_salesperson='销售')
        self.f.publish(original)
        self.assign(self.mapped())
        item, = self.f.rows()
        self.assertEqual(item['source_signature'],item['assignment']['source_hash'])
        signature = self.f.f.read()['live']['signature']
        scope = sales_scope.Scope('销售',frozenset({'平台1'}))
        enriched = dict(original,trade_spec='5ml',warehouse_name='总仓')
        self.f.publish(enriched)
        self.assertEqual(self.f.f.read()['assignment']['client'],'下游')
        self.assertEqual(snap.page(self.f.f.source,ledger=self.db,scope=scope)['total'],1)
        for change in (dict(web_sub_order_no='0003'),dict(web_sub_order_no=''),dict(unit='包'),
                       dict(trade_sku='OTHER'),dict(goods_type='组合装子件',combo_role='child')):
            with self.subTest(change=change):
                self.f.publish(dict(original, **change))
                self.assertNotIn('assignment',self.f.f.read())
                self.assertEqual(self.f.f.read('source')['snapshot']['rows'][0]['client'],'')
                self.assertEqual(snap.page(self.f.f.source,ledger=self.db,scope=scope)['total'],0)
                self.assertIn('原单已变',self.f.rows()[0]['block'])
                report = sales_performance.read(self.db,{'view':'performance','day':original['ordered_at'][:10]})
                self.assertEqual(report['rows'][0]['client'],'')
                with self.assertRaisesRegex(ValueError,'已经更新'):
                    self.f.f.line(signature=signature)
        self.f.publish(dict(original,web_sub_order_no='0003'))
        with self.assertRaisesRegex(ValueError,'已确认的归属'):
            self.f.f.line()
        self.assertEqual(self.db.execute('SELECT count(*) FROM sd_lines').fetchone()[0],0)

    def test_same_item_moving_between_sets_requires_fresh_confirmation(self):
        original = dict(self.f.base,combo_role='child',combo_sku='A',combo_name='甲组合',goods_type='组合装子件')
        approved = snap.assignment_hash(original)
        for field, value in (('combo_role','parent'),('combo_sku','B'),('combo_name','乙组合')):
            changed = dict(original,**{field:value})
            self.assertFalse(snap.assignment_matches(changed,approved))
            self.assertFalse(snap.source_matches(original,changed))
