"""Synthetic, local Jackyun review flows. No account, network or external orders."""
import datetime as dt
import json
import unittest
from unittest.mock import patch

import invoice_need
import order_snapshot
import sales_desk
import sales_reader
import test_order_reader as upstream
import test_sales_batch as batches
import test_sales_desk as actors
import test_sales_prefill as pricing
import test_sales_scope as scope
from test_invoice_export import rows as excel_rows


class Review(unittest.TestCase):
    def setUp(self):
        f = self.f = pricing.Suggestions()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.row = dict(f.row,web_order_no='WEB-01',web_sub_order_no='000031',unit='件',trade_unit='件',
                        barcode='00001',spec='30ml',trade_spec='0.03L',trade_sku='GOOD01',goods_type='普通货品')
        self.publish = f.batch.publish
        self.publish(self.row)

    def page(self, **options):
        return self.f.desk.read('source',actors.FIN,pricing='review',**options)['snapshot']

    def test_cross_page_exceptions_only_and_safe_source_projection(self):
        self.f.price()
        rows = [dict(self.row,line_id=f'JKY-{n:064x}',order_no=f'NO-{n:04d}',web_order_no=f'WEB-{n:04d}')
                for n in range(397)]
        for n in range(310,367):
            rows[n]['source_sale_unit_cents']=1100
        rows[385].update(sku='',trade_sku='')
        rows[386].update(source_client='无报价')
        rows[387].update(source_brand='')
        rows[388].update(source_sale_unit_cents=None)
        rows[389].update(gift=1,sku='')
        rows[390].update(status='5010',source_client='')
        rows[391].update(status='4121',source_client='')
        self.publish(*rows)
        self.assertEqual(self.f.desk.read('source')['snapshot']['total'],397)
        changes = self.f.db.total_changes
        first = self.page(until=actors.DAY)
        self.assertEqual((first['pricing'], first['total'], first['order_count'], first['next_offset']),
                         ('review',60,60,50))
        self.assertEqual(first['rows'][0]['order_no'],'NO-0310')
        self.assertTrue(all(r['review_issues']==r['suggestion']['review_issues'] for r in first['rows']))
        self.assertTrue(all('单价' in r['review_issues'][0] for r in first['rows']))
        last = self.page(offset=50)
        self.assertIsNone(last['next_offset'])
        self.assertEqual(len(last['rows']),10)
        self.assertEqual(last['rows'][-3]['sku'],'')
        self.assertIn('货号',''.join(last['rows'][-3]['review_issues']))
        self.assertEqual(self.page(client='下游')['total'],59)
        self.assertEqual(self.page(q='NO-0386 WEB-0386')['rows'][0]['review_issues'],['待补供货价'])
        self.assertFalse(self.page(q='NO-0388')['rows'])
        self.assertEqual(self.f.db.total_changes,changes)
        self.assertFalse(self.f.desk.read('report')['rows'])
        with patch.object(order_snapshot,'_now',return_value=dt.datetime(2026,11,10,8)):
            self.assertEqual(self.page()['total'],0)
        with self.f.db:
            self.f.db.execute('UPDATE fin_control SET closed_through=?',(actors.DAY,))
        self.assertEqual(self.page()['total'],0)

    def test_parent_component_unit_and_spec_conflicts_require_explicit_single_review(self):
        self.f.price()
        for changes, keyword in ((dict(combo_role='parent',goods_type='组合装母件',combo_sku='GOOD01'),'组合装'),
                                  (dict(goods_type='组合装'),'组合装'), (dict(trade_unit='盒'),'单位'),
                                  (dict(trade_sku='OTHER'),'货号'), (dict(trade_spec='30ml×2'),'规格'),
                                  (dict(combo_role='child',goods_type='组合装子件',combo_sku='PACK'),'组合装')):
            self.publish(dict(self.row,**changes))
            out = self.f.desk.read()
            self.assertIn(keyword,''.join(out['variance_issues']))
            self.assertEqual(out['variance_issues'],out['suggestion']['variance_issues'])
            self.assertEqual(self.page()['total'],1)
            self.assertFalse(self.f.desk.read('price_groups')['groups'])
            batch, = self.f.batch.rows()
            self.assertIn(keyword,batch['block'])
            with self.assertRaisesRegex(ValueError,keyword):
                self.f.batch.submit([batches.payload(batch)],confirm_variance=True,note='试图批量核价')
            with self.assertRaisesRegex(ValueError,keyword):
                self.f.desk.line(confirm_variance=False)
        self.f.desk.line(confirm_variance=True,note='组合包装按子件价逐行核实',
                         prefill_signature=out['suggestion']['signature'])
        saved = self.f.desk.read()['line']
        self.assertTrue(saved['price_check']['confirmed'])
        self.assertEqual(saved['source']['combo_sku'],'PACK')
        self.assertEqual(saved['source']['sku'],'GOOD01')
        self.assertEqual(self.page()['total'],0)
        self.f.price(supply=2200)
        self.assertEqual(self.f.desk.read()['line']['supply'],1600)

    def test_exact_trade_barcode_is_an_alias_but_never_normalize_codes_or_skip_other_checks(self):
        self.f.price()
        for barcode in ('00001123456','A-000012','abc/12'):
            self.publish(dict(self.row,trade_sku=barcode,barcode=barcode,trade_spec='规格：0.03 L；'))
            self.assertFalse(self.page()['rows'])
            self.assertFalse(self.f.suggestion()['variance_issues'])
            self.assertEqual(len(self.f.desk.read('price_groups')['groups']),1)
        for value in ('0','000000','-','--','N/A','null','无条码'):
            self.publish(dict(self.row,trade_sku=value,barcode=value))
            self.assertIn('交易货号与商品货号不一致', self.f.suggestion()['variance_issues'])
        for code in ('0001','1','00001-1'):
            self.publish(dict(self.row,trade_sku=code))
            self.assertIn('交易货号与商品货号不一致',self.f.suggestion()['variance_issues'])
        for changes,label in ((dict(trade_spec='规格：30ml×2'),'规格'),
                              (dict(spec='红-30ml',trade_spec='蓝-30ml'),'规格'),
                              (dict(spec='原味',trade_spec='原味 120g×2'),'规格'),
                              (dict(spec='原味100g*2',trade_spec='原味100g+香草100g'),'规格'),
                              (dict(trade_unit='箱'),'单位'),(dict(combo_role='child',combo_sku='PACK'),'组合装')):
            self.publish(dict(self.row,trade_sku=self.row['barcode'],**changes))
            issues=self.f.suggestion()['variance_issues']
            self.assertEqual(len(issues),1)
            self.assertIn(label,issues[0])
            self.assertEqual(self.page()['total'],1)

    def test_exact_inventory_code_prepopulates_and_preserves_empty_original(self):
        self.f.price()
        self.publish(dict(self.row,sku='',trade_sku=self.row['barcode']))
        product=dict(sku='JKY:1:2',code='GOOD01',barcode='00001',spec='30ml',name='正装',owner='合成货主')
        catalog=[product]
        with patch('invoice_match.catalog',return_value=catalog):
            hint = self.f.desk.read()['suggestion']
            self.assertEqual(hint,self.f.batch.rows()[0]['suggestion'])
            self.assertEqual((hint['sku'],hint['supply'],hint['sale']),('GOOD01',1600,2600))
            self.assertIn('条码',hint['sources']['sku'])
            self.assertIn('货号',self.page()['rows'][0]['review_issues'][0])
            catalog.append(dict(product,sku='JKY:2:2',owner='另一货主'))
            changed = self.f.desk.read()['suggestion']
            self.assertFalse(changed['sku'])
            self.assertIsNone(changed['supply'])
            with self.assertRaisesRegex(ValueError,'预填资料已变化'):
                self.f.desk.line(note='核验',prefill_signature=hint['signature'])
            catalog.pop()
            self.f.desk.line(note='按库存条码核实',prefill_signature=hint['signature'],confirm_variance=False)
        saved = self.f.desk.read()['line']
        self.assertEqual((saved['sku'],saved['source']['sku']),('GOOD01',''))

    def test_draft_flags_do_not_create_a_quote_or_move_between_components(self):
        live = self.f.desk.read()['live']
        self.f.post('incoming_draft',line_id=self.row['line_id'],supplier='测试供方',in_no='TEST-01',incoming='正装',
                    in_amount=5400,in_qty=3,signature=live['signature'],invoice_token=live['invoice_token'])
        self.assertIsNone(self.f.suggestion()['supply'])
        group, = self.f.desk.read('price_groups')['groups']
        with self.assertRaisesRegex(ValueError,'进项草稿金额'):
            self.f.post('group_price',group=group['group'],supply=1600,note='人工补价',confirmed=True)
        self.assertFalse(self.f.desk.read('report')['rows'])
        self.f.price()
        hint = self.f.suggestion()
        self.assertEqual(hint['supply'],1600)
        self.assertIn('进项草稿金额',''.join(hint['review_issues']))
        self.assertEqual(self.page()['total'],1)
        with self.assertRaisesRegex(ValueError,'进项草稿金额'):
            self.f.batch.submit([batches.payload(self.f.batch.rows()[0])],note='试图按草稿通过')
        self.assertFalse(self.f.desk.read('price_groups')['groups'])
        for field,value in (('web_sub_order_no','000032'),('combo_sku','SET'),('unit','箱')):
            self.publish(dict(self.row,**{field:value}))
            detail = self.f.desk.read()
            self.assertFalse(detail.get('incoming_draft'))
            self.assertNotEqual(detail['live']['invoice_token'],invoice_need.invoice_token(self.row))

    def test_reuse_verified_shop_brand_across_chunks_but_not_different_platform_codes(self):
        first = dict(self.row,platform_code='A')
        self.publish(first)
        self.f.price()
        self.f.desk.line(confirm_variance=False)
        other = [dict(first,line_id=f'JKY-{n:064x}',order_no=f'NO-{n:04d}',source_brand='',source_platform='')
                 for n in range(582)]
        other[-1]['platform_code']='B'
        self.publish(first,*other)
        row, = self.page()['rows']
        self.assertEqual(row['line_id'],other[-1]['line_id'])
        self.assertEqual(row['review_issues'],['待补销售平台'])
        result=self.f.desk.read('price_groups')
        self.assertEqual(len(result['groups'][0]['orders']),581)
        self.assertEqual(result['blocked'][0]['line_id'],other[-1]['line_id'])
        verified=self.f.desk.read('source',q='NO-0580')['snapshot']['rows'][0]['suggestion']
        self.assertEqual((verified['platform'],verified['brand']),('平台1','品牌'))

    def test_mismatched_stock_prevents_former_batch_or_sheet_from_passing(self):
        self.f.price()
        rows=self.f.batch.rows()
        book=self.f.post('price_sheet_template')
        wrong=dict(sku='JKY:1:2',code='GOOD01',barcode='00002',spec='30ml',name='正装',owner='合成货主')
        with patch('invoice_match.catalog',return_value=[wrong]):
            bad, = self.page()['rows']
            self.assertIn('库存条码不符',bad['review_issues'])
            checked=self.f.post('price_sheet_preview',format='xlsx',content=book['content'])
            self.assertIn('库存条码不符',checked['items'][0]['issues'])
            with self.assertRaisesRegex(ValueError,'库存条码不符'):
                self.f.batch.submit([batches.payload(rows[0])],note='已换条码')
            self.assertFalse(self.f.desk.read('report')['rows'])

    def test_stock_card_by_exact_owner_and_barcode_fills_missing_brand_only(self):
        self.f.db.execute('CREATE TABLE product_library(sku TEXT PRIMARY KEY,name TEXT,brand TEXT)')
        self.f.db.execute("INSERT INTO product_library VALUES('JKY:1:2','正装','档案品牌')")
        self.f.price()
        self.publish(dict(self.row,source_brand=''))
        product=dict(sku='JKY:1:2',code='GOOD01',barcode='00001',spec='30ml',name='正装',owner='合成货主')
        with patch('invoice_match.catalog',return_value=[product]):
            hint=self.f.suggestion()
            self.assertEqual((hint['brand'],hint['sources']['brand']),('档案品牌','库存商品档案'))
            self.assertFalse(self.page()['rows'])
            self.publish(self.row)
            hit, = self.page()['rows']
            self.assertEqual(hit['suggestion']['brand'],'品牌')
            self.assertIn('品牌与库存商品档案不一致',hit['review_issues'])

    def test_reader_to_local_ledger_never_posts_a_parent_twice(self):
        self.f.price()
        source=upstream.sample(7,tradeTime=actors.DAY+' 13:00:00',gmtModified=actors.DAY+' 15:00:00',
            customerName='下游',customerTypeName='企业',warehouseName='仓库甲',platformName='平台1',
            assemblyGoodsDetail=[dict(subTradeId=1,goodsNo='PACK',goodsName='礼盒')],
            tradeOrderAssemblyGoodsDtoList=[dict(subTradeId=1,goodsNo='GOOD01')])
        source['goodsDetail'][0].update(goodsNo='GOOD01',goodsName='正装',brandName='品牌',sellPrice='26',
            sellTotal='78',sellCount=3,customerPrice='89',sourceSubtradeNo='00033',unit='瓶',tradeGoodsUnit='盒')
        sales_reader.refresh(self.f.desk.source,lambda params:upstream.reply([source]),dt.datetime(2026,11,7,16))
        row, = self.page()['rows']
        self.assertEqual((row['combo_role'],row['combo_sku'],row['combo_name']),('child','PACK','礼盒'))
        detail=sales_desk.handle(self.f.db,actors.FIN,'GET',dict(view='line',line_id=row['line_id']))
        hint=detail['suggestion']
        self.assertEqual((hint['supply'],hint['sale']), (1600,2600))
        self.assertEqual(self.f.db.execute('SELECT count(*) FROM sd_lines').fetchone()[0],0)
        values={k:hint[k] for k in ('client','platform','brand','sku','sale','supply')}
        self.f.post('line',**values,line_id=row['line_id'],confirm_variance=True,note='核验按瓶计价',
                    signature=detail['live']['signature'],prefill_signature=hint['signature'])
        saved, = self.f.desk.read('report')['rows']
        self.assertEqual((saved['source']['source_customer_unit_cents'],saved['source']['web_sub_order_no'],
                          saved['source']['warehouse_name'],saved['source']['combo_sku']), (8900,'00033','仓库甲','PACK'))
        self.assertEqual(self.f.desk.read('report')['summary']['net'],7800)
        self.assertNotIn('PRIVATE',str(saved))


class RoleReview(unittest.TestCase):
    login=scope.SalesScope.login
    publish=scope.SalesScope.publish
    setUp=scope.SalesScope.setUp

    def test_staff_only_sees_own_source_gaps_across_pages(self):
        for row in self.rows:
            row.update(source_platform='平台',source_sale_unit_cents=2600,sale_cents=7800,source_customer_unit_cents=1234)
        self.rows[0].update(unit='件',trade_unit='箱',combo_name='甲礼盒',combo_sku='SET01',combo_role='child',
                            goods_type='组合装子件',web_sub_order_no='00001234',warehouse_name='一仓')
        self.rows.extend(dict(self.rows[1],line_id=f'JKY-{i:064x}',order_no=f'SECRET-{i}',
                              source_brand='') for i in range(101))
        self.publish()
        self.client.call(scope.API,dict(action='rule',version=self.client.call(scope.query('rules'))['version'],
            client='公司0',sku='SKU-0',supply=1533,sale=2600,note='内部报价'))
        with patch('sales_review.Evidence',side_effect=AssertionError('不应查询财务资料')):
            page=self.a.call(scope.query('source',review='needed',until=scope.DAY))['snapshot']
            line=self.a.call(scope.query('line',line_id=scope.ID[0]))
            self.assertEqual(self.b.call(scope.query('source',review='needed'))['snapshot']['total'],101)
        self.assertEqual((page['review'],page['total'],page['order_count'],page['clients']),('needed',1,1,['公司0']))
        row, = page['rows']
        self.assertEqual(row['review_issues'],line['review_issues'])
        self.assertIn('单位',''.join(row['review_issues']))
        self.assertNotRegex(json.dumps([page,line],ensure_ascii=False),'内部报价|1533|供货|成本|supply|SECRET-|suggestion')
        self.a.call(scope.query('source',pricing='review'),expected=403)
        self.a.call(scope.query('source',review='bad'),expected=400)
        self.client.call(scope.query('source',pricing='review',review='needed'),expected=400)
        self.client.call(scope.query('batch',pricing='review'),expected=400)
        self.a.call(scope.API,dict(action='line',version=line['version'],line_id=scope.ID[0]),expected=403)
        result = self.a.call(scope.query('source',until=scope.DAY))
        book = self.a.call(scope.query('orders_excel',revision=result['version'],until=scope.DAY,
            total=result['snapshot']['total'],observed_at=result['snapshot']['observed_at']))
        header,*items = excel_rows(book)
        item = dict(zip(header,items[0]))
        self.assertEqual([item[k] for k in ('网店子订单号','组合装名称','组合装货号','原单销售单价（元）','终端单价（元）')],
                         ['00001234','甲礼盒','SET01','26.0','12.34'])
        self.assertNotRegex(str([header,items]),'供货|成本|SECRET-|内部报价')
