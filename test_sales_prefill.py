"""Derived finance drafts against synthetic Jackyun snapshots, with no writes on read."""
import datetime as dt
import unittest
from unittest.mock import patch

import order_snapshot
import sales_desk as desk
import test_sales_batch as fixtures
import test_sales_desk as fx
from test_invoice_export import rows as xlsx_rows


class Suggestions(unittest.TestCase):
    def setUp(self):
        self.batch = fixtures.Batch()
        self.batch.setUp()
        self.addCleanup(self.batch.doCleanups)
        self.desk = self.batch.f
        self.db = self.batch.db
        self.row = dict(self.batch.base, source_client='下游', source_brand='品牌', source_platform='平台1',
                        source_sale_unit_cents=2600, sale_cents=7800, source_shop_key='JKY-'+'c'*64)
        self.batch.publish(self.row)

    def price(self, supply=1600, sale=2600, **kw):
        self.desk.write('rule', client='下游', sku='GOOD01', supply=supply, sale=sale, **kw)

    def post(self, action, **kwargs):
        with self.db:
            return desk.handle(self.db,fx.FIN,'POST',dict(action=action, version=self.desk.read('rules')['version'],
                                                          **kwargs))

    def contract(self, **opts):
        fields = dict(client='下游',sku='GOOD01',starts=fx.DAY,ends=fx.DAY,supply=1600,sale=2600,
                      supply_ref='供货合同',sale_ref='客户合同')
        self.post('contract_price', **dict(fields,**opts))

    def suggestion(self):
        line = self.desk.read()['suggestion']
        batch, = self.batch.rows()
        source, = self.desk.read('source',fx.FIN)['snapshot']['rows']
        self.assertEqual(line, batch['suggestion'])
        self.assertEqual(line, source['suggestion'])
        for k in ('client','brand','platform','sku'):
            self.assertEqual(line[k], batch[k])
        return line

    def test_priority_and_sheet_with_no_postings(self):
        self.price(1200,2800)
        self.price(starts=fx.DAY,ends=fx.DAY)
        self.price(1900,3000,starts='2026-11-08',ends='2026-11-09')
        self.contract()
        writes = self.db.total_changes
        hint = self.suggestion()
        self.assertEqual((hint['supply'],hint['sale'],hint['sources']['sale']),(1600,2600,'活动价'))
        self.assertEqual((hint['missing'],hint['conflicts']),([],[]))
        book = self.post('price_sheet_template')
        _, item = xlsx_rows(book)
        self.assertEqual(item[2:8],['下游','品牌','平台1','3','16.00','26.00'])
        checked = self.post('price_sheet_preview',format='xlsx',content=book['content'])
        self.assertEqual(checked['items'][0]['issues'],[])
        self.assertEqual(self.db.total_changes,writes)
        self.assertFalse(self.desk.read('report')['rows'])
        self.desk.line(prefill_signature=hint['signature'],confirm_variance=False)
        self.assertNotIn('suggestion',self.desk.read())
        self.assertNotIn('suggestion',self.batch.rows()[0])
        self.assertNotIn('suggestion',self.desk.read('source')['snapshot']['rows'][0])
        self.assertIsNone(self.desk.read()['line']['invoice'])
        self.assertFalse(self.desk.read()['line'].get('receivable'))

    def test_contract_or_exact_sale_only_never_use_retail_allocated_or_terminal(self):
        hint = self.suggestion()
        self.assertEqual((hint['sale'],hint['supply'],hint['missing']),(2600,None,['供货价']))
        self.contract()
        self.assertEqual(self.suggestion()['sources']['supply'],'合同价')
        self.batch.publish(dict(self.row,source_client='',source_sale_unit_cents=None))
        no_customer = self.suggestion()
        self.assertEqual((no_customer['client'],no_customer['supply'],no_customer['sale']),('',None,2600))
        for total in (None,7801):
            self.batch.publish(dict(self.row,source_client='',source_sale_unit_cents=None,
                                    allocated_cents=6000,amount_cents=8400,sale_cents=total))
            hint = self.suggestion()
            self.assertIsNone(hint['sale'])
            self.assertIsNone(hint['supply'])
            self.assertTrue(hint['conflicts'])

    def test_issue_flags_and_excel_leave_price_blank(self):
        self.batch.publish(dict(self.row, source_sale_unit_cents=2800))
        hint = self.suggestion()
        self.assertIsNone(hint['sale'])
        self.assertIn('吉客云单价与商品销售金额不一致',hint['conflicts'])
        self.assertTrue(hint['batch_block'])
        with self.assertRaisesRegex(ValueError,'单价与商品销售金额'):
            self.desk.line(confirm_variance=False)
        with self.assertRaisesRegex(ValueError,'单价与商品销售金额'):
            self.batch.submit([fixtures.payload(self.batch.rows()[0])],confirm_variance=True,note='仅确认')
        self.contract(supply=1850)
        self.price(sale=2700)
        hint = self.suggestion()
        self.assertIn('客户价目与合同不一致',hint['conflicts'])
        self.assertIn('对下合计与原单销售金额不一致',hint['conflicts'])
        self.assertEqual(xlsx_rows(self.post('price_sheet_template'))[1][6:8],['',''])

    def test_partial_source_allows_individual_correction_but_no_batch(self):
        self.price()
        self.batch.publish(dict(self.row,sku=''))
        hint = self.suggestion()
        self.assertEqual((hint['client'],hint['brand'],hint['sale']),('下游','品牌',2600))
        self.assertIn('货号',hint['missing'])
        self.assertIsNone(hint['supply'])
        self.assertIn('单独核对',self.batch.rows()[0]['block'])
        self.desk.line(prefill_signature=hint['signature'],note='补货号',confirm_variance=False)
        result = self.desk.read()['line']
        self.assertEqual((result['sku'],result['source']['sku']),('GOOD01',''))

    def test_metadata_change_needs_fresh_review(self):
        self.price()
        old = self.suggestion()
        batch = fixtures.payload(self.batch.rows()[0])
        book = self.post('price_sheet_template')
        self.batch.publish(dict(self.row, source_client='其他客户'))
        with self.assertRaisesRegex(ValueError,'预填资料已变化'):
            self.desk.line(prefill_signature=old['signature'])
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.batch.submit([batch])
        checked = self.post('price_sheet_preview',format='xlsx',content=book['content'])
        self.assertIn('导出后原单已变化',checked['items'][0]['issues'])
        self.assertIsNone(self.suggestion()['supply'])
        self.assertFalse(self.desk.read('report')['rows'])

    def test_reviewed_assignment_wins_and_unrelated_order_cannot_inherit_it(self):
        self.batch.publish(dict(self.row, source_client='吉客云客户'))
        self.price()
        entry = fixtures.payload(self.batch.rows()[0])
        self.post('batch_assign', confirmed=True,note='客户归属表',
                  rows=[{k:v for k,v in entry.items() if k not in ('supply','sale')}])
        hint = self.suggestion()
        self.assertEqual((hint['client'],hint['sources']['client'],hint['supply']),('下游','本行已确认',1600))
        self.assertIn('吉客云客户「吉客云客户」与本行已确认值「下游」不一致',hint['conflicts'])
        self.assertFalse(self.desk.read('report')['rows'])
        self.batch.publish(dict(self.row,qty=1))
        self.assertIn('原单已变',self.suggestion()['conflicts'][0])

    def test_shop_only_supplies_unique_live_platform_not_customer(self):
        self.desk.line()
        other = dict(self.batch.other,source_shop_key=self.row['source_shop_key'],sku='OTHER',goods_name='另一个商品')
        self.batch.publish(self.row,other)
        def read_other():
            return desk.handle(self.db,fx.FIN,'GET',dict(view='line',line_id=other['line_id']))['suggestion']
        hint = read_other()
        self.assertEqual((hint['client'],hint['platform'],hint['sources']['platform']),('','平台1','同店已核价'))
        prior = fixtures.payload(next(r for r in self.batch.rows() if r['line_id']==other['line_id']))
        book = self.post('price_sheet_template',q='NO2')
        self.batch.publish(dict(self.row,status='5010'),other)
        self.assertEqual(read_other()['platform'],'')
        with self.assertRaisesRegex(ValueError,'预填资料已变化'):
            self.post('line',**dict(prior, sku='OTHER',signature=order_snapshot.source_signature(other),
                                    prefill_signature=hint['signature']))
        with self.assertRaisesRegex(ValueError,'依据已变化'):
            self.batch.submit([prior],note='确认证据')
        checked = self.post('price_sheet_preview',format='xlsx',content=book['content'])
        self.assertIn('导出后原单已变化',checked['items'][0]['issues'])
        self.batch.publish(self.row,dict(other,source_shop_key=''))
        self.assertEqual(read_other()['platform'],'')
        third = dict(self.row,order_no='NO3',line_id='JKY-'+'1'*64,source_platform='平台2')
        self.batch.publish(self.row,other,third)
        self.batch.submit([fixtures.payload(next(r for r in self.batch.rows() if r['order_no']=='NO3'),
                                            platform='平台2')],note='合同确认')
        self.assertIn('同一店铺对应多个平台',read_other()['conflicts'])
        self.assertEqual(read_other()['platform'],'')

    def test_raw_client_and_brand_beat_other_lines_and_conflicts_cannot_batch(self):
        self.price()
        self.desk.line()
        other = dict(self.row,line_id=self.batch.other['line_id'],source_client='另一客户',
                     source_brand='新品牌',source_platform='')
        self.batch.publish(self.row,other)
        def read():
            return next(r for r in self.batch.rows() if r['line_id']==other['line_id'])
        batch = read()
        hint = batch['suggestion']
        self.assertEqual((hint['client'],hint['platform'],hint['brand']),('另一客户','','新品牌'))
        self.assertIsNone(hint['supply'])
        self.assertIn('吉客云客户「另一客户」与同单客户「下游」不一致',hint['conflicts'])
        self.assertIn('吉客云品牌「新品牌」与同货号和品名品牌「品牌」不一致',hint['conflicts'])
        self.assertIn('冲突',batch['block'])
        pending, = self.desk.read('source',fx.FIN,pricing='pending')['snapshot']['rows']
        self.assertEqual(pending['suggestion']['batch_block'],batch['block'])
        self.assertEqual(self.desk.read('batch',fx.FIN,summary='1',pricing='pending')['ids'],[])
        with self.assertRaisesRegex(ValueError,'冲突'):
            self.batch.submit([fixtures.payload(batch)],note='确认')
        self.desk.write('rule',client='另一客户',sku='GOOD01',supply=1800,sale=2600)
        self.assertEqual(read()['suggestion']['supply'],1800)
        self.batch.publish(self.row,dict(other,order_no='NO2',source_platform='平台2'))
        batch = read()
        self.assertEqual((batch['client'],batch['brand'],batch['platform']),('另一客户','新品牌','平台2'))
        self.assertIn('品牌',batch['block'])
        with self.assertRaisesRegex(ValueError,'品牌'):
            self.batch.submit([fixtures.payload(batch,client='另一客户',platform='平台2',supply=1800)])
        book = self.post('price_sheet_template',q='NO2')
        self.assertEqual(xlsx_rows(book)[1][2:8],['另一客户','新品牌','平台2','3','',''])
        preview = self.post('price_sheet_preview',format='xlsx',content=book['content'])
        self.assertIn('归属冲突',''.join(preview['items'][0]['issues']))

    def test_finance_only_and_unavailable_lines_have_no_suggestions(self):
        self.price()
        for user in (fx.OPS, fx.VIEW):
            self.assertNotIn('suggestion',self.desk.read('source',user)['snapshot']['rows'][0])
            self.assertNotIn('suggestion',self.desk.read('line',user))
        with patch.object(order_snapshot,'_now',return_value=dt.datetime(2026,11,9,10)):
            self.assertNotIn('suggestion',self.desk.read())
            self.assertNotIn('suggestion',self.batch.rows()[0])
        for opts in (dict(status='5010'),dict(status='4121'),dict(gift=1)):
            self.batch.publish(dict(self.row,**opts))
            self.assertNotIn('suggestion',self.desk.read())
            self.assertNotIn('suggestion',self.batch.rows()[0])

    def test_price_and_contract_queries_are_page_bounded(self):
        self.price()
        self.contract()
        self.batch.publish(*[dict(self.row,line_id='JKY-'+format(i,'064x'),order_no='TEST'+str(i))
                             for i in range(50)])
        queries=[]
        self.db.set_trace_callback(queries.append)
        page=self.desk.read('source')['snapshot']['rows']
        self.db.set_trace_callback(None)
        self.assertEqual(len(page),50)
        self.assertTrue(all(not row['suggestion']['missing'] for row in page))
        self.assertEqual(sum('FROM sd_contract_prices' in q for q in queries),1)
        self.assertEqual(sum('FROM sd_rules' in q for q in queries),1)


class SuggestionHTTP(unittest.TestCase):
    def test_unpriced_sales_account_cannot_read_finance_hint_or_confirm_it(self):
        import test_sales_scope as fx_http
        f = fx_http.SalesScope()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.rows[0].update(source_platform='模拟平台',source_sale_unit_cents=2600,sale_cents=7800)
        f.publish()
        path = fx_http.query('line',line_id=fx_http.ID[0])
        f.client.call(desk.API,dict(action='rule',version=f.client.call(path)['version'],
                                    client='公司0',sku='SKU-0',supply=1551,sale=2600))
        admin = f.client.call(path)
        hint = admin['suggestion']
        self.assertEqual((hint['supply'],hint['sale'],hint['missing'],hint['conflicts']),(1551,2600,[],[]))
        self.assertNotIn('suggestion',f.a.call(path))
        self.assertTrue(all('suggestion' not in r for r in f.a.call(fx_http.query('source'))['snapshot']['rows']))
        f.a.call(fx_http.query('batch'),expected=403)
        values = {k:hint[k] for k in ('client','brand','platform','sku','supply','sale')}
        body = dict(values,action='line',version=admin['version'],line_id=fx_http.ID[0],
                    signature=admin['live']['signature'],prefill_signature=hint['signature'],confirm_variance=False)
        f.a.call(desk.API,body,expected=403)
        f.client.call(desk.API,body)
        self.assertEqual(f.client.call(path)['line']['supply'],1551)
        self.assertNotIn('supply', f.a.call(path)['line'])
