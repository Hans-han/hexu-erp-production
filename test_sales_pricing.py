"""No external data: contract comparisons, historical amounts and cost snapshots."""
import unittest

import sales_desk as desk
import sales_pricing
import test_sales_batch as batch
import test_sales_desk as fx
import test_sales_price_sheet as sheet


class Pricing(unittest.TestCase):
    def setUp(self):
        self.b = b = batch.Batch()
        b.setUp()
        self.addCleanup(b.doCleanups)
        self.f = b.f

    def write(self,action,who=fx.FIN,**kwargs):
        with self.f.db:
            return desk.handle(self.f.db,who,'POST',dict(action=action,version=self.f.read('rules')['version'],**kwargs))

    def contract(self,**kw):
        data = dict(client='下游',sku='GOOD01',starts=fx.DAY,ends=fx.DAY,supply=1600,sale=2600,
                    supply_ref='上游合同-A',sale_ref='下游合同-B')
        self.write('contract_price',**dict(data,**kw))

    def costs(self,**kw):
        data = dict(client='下游',basis='unit',freight=120,packing=10,other=5,note='仓配约定')
        self.write('cost_rule',**dict(data,**kw))

    def test_contract_permission_validation_and_date(self):
        for fn in (self.contract,self.costs):
            with self.assertRaises(PermissionError):
                fn(who=fx.OPS)
        for opts in (dict(supply_ref=' '),dict(sale_ref=''),dict(sale=True),dict(supply=-1),
                     dict(starts='2026-11-08'),dict(ends='不合法')):
            with self.assertRaises(ValueError):
                self.contract(**opts)
        self.contract()
        with self.assertRaisesRegex(ValueError,'重叠'):
            self.contract(starts='2026-11-06')
        self.assertNotIn('contracts',self.f.read(who=fx.OPS))
        self.assertNotIn('cost_rules',self.f.read('rules',fx.OPS))
        self.assertEqual(len(self.f.read('rules')['contracts']),1)
        with self.assertRaisesRegex(ValueError,'无适用 SKU 合同'):
            self.f.line(sku='NEW',note='其他货号')

    def test_check_and_freeze_contract_price(self):
        self.contract()
        for opts in ({},dict(confirm_variance=True),dict(note='优惠'),dict(confirm_variance=1,note='优惠')):
            with self.assertRaises(ValueError):
                self.f.line(**opts)
        self.f.line(who=fx.FIN,confirm_variance=True,note='下游优惠')
        row=self.f.read()['line']
        check=row['price_check']
        self.assertEqual((row['price_source'],check['delta'],check['reason'],check['actor']),
                         ('合同价',-200,'下游优惠',fx.FIN['name']))
        self.assertTrue(check['confirmed'])
        self.assertNotIn('price_check',self.f.read(who=fx.OPS)['line'])
        self.contract(supply=2100,sale=2000)
        self.f.line(note='更新订单备注')
        self.assertEqual(self.f.read()['line']['price_check'],check)
        with self.assertRaisesRegex(ValueError,'供货价与合同不符'):
            self.f.line(supply=1601)
        self.f.line(supply=1601,confirm_variance=True,note='临时调整')
        self.assertIn('对下价与合同不符',self.f.read()['line']['price_check']['issues'])

    def test_staff_match_activity_and_original(self):
        self.b.publish(dict(self.b.base,sale_cents=7800))
        self.contract()
        self.f.write('rule',client='下游',sku='GOOD01',supply=1600,sale=2500)
        staff=dict(who=fx.OPS,freight=None,packing=None,other=None)
        with self.assertRaisesRegex(ValueError,'对下价与合同不符'):
            self.f.line(sale=2500,**staff)
        with self.assertRaises(PermissionError):
            self.f.line(sale=2500,note='越权',confirm_variance=True,**staff)
        self.f.write('rule',client='下游',sku='GOOD01',supply=1600,sale=2600,starts=fx.DAY,ends=fx.DAY)
        self.costs()
        self.f.line(**staff)
        line=self.f.read()['line']
        self.assertEqual(line['price_check']['issues'],[])
        self.assertEqual(line['price_check']['delta'],0)
        self.assertTrue(line['price_source'].startswith('活动价'))
        self.assertEqual(line['freight'],360)
        self.assertNotIn('cost_check',self.f.read(who=fx.OPS)['line'])

    def test_unverified_not_confirmed_and_manual_followup(self):
        with self.assertRaisesRegex(ValueError,'原单销售金额'):
            self.f.line(confirm_variance=False)
        self.f.line()
        check=self.f.read()['line']['price_check']
        self.assertIsNone(check['contract'])
        self.assertFalse(check['confirmed'])
        self.f.line(confirm_variance=True,note='优惠券')
        self.assertTrue(self.f.read()['line']['price_check']['confirmed'])

    def test_cost_match_override_freeze_and_disable(self):
        self.costs()
        self.costs(brand='品牌',freight=222)
        scope=dict(client='下游',brand='品牌',platform='平台1',business_type='代发')
        self.costs(**scope,freight=200,basis='line')
        self.f.write('rate',platform='平台1',bps=100)
        self.f.line(freight=None,packing=None,other=None,business_type='代发')
        after=self.f.read()
        self.assertEqual(after['totals']['margin'],7800-4800-78-200-10-5)
        self.assertEqual(after['line']['cost_check']['rule']['basis'],'line')
        self.costs(**scope,freight=300,basis='line')
        self.f.line(freight=200,packing=10,other=5)
        self.assertEqual(self.f.read()['line']['cost_check'],after['line']['cost_check'])
        with self.assertRaisesRegex(ValueError,'覆盖内部成本'):
            self.f.line()
        self.f.line(note='实报实销')
        self.assertEqual(self.f.read()['line']['cost_check']['overrides'],['freight','packing','other'])
        with self.assertRaises(ValueError):
            self.write('remove_cost_rule',**scope)
        self.write('remove_cost_rule',**scope,confirmed=True)
        self.f.line(apply_costs=True)
        self.assertEqual(self.f.read()['line']['freight'],666)

    def test_cost_conflict_invalid_inputs_and_batch_rollback(self):
        for opts in (dict(client=''),dict(basis='wrong'),dict(packing=True),dict(other=-1)):
            with self.assertRaises(ValueError):
                self.costs(**opts)
        self.costs()
        self.costs(client='',brand='品牌')
        with self.assertRaisesRegex(ValueError,'同级冲突'):
            self.f.line(freight=None,packing=None,other=None)
        self.costs(brand='品牌')
        self.contract()
        items=[batch.payload(row) for row in self.b.rows()]
        with self.assertRaisesRegex(ValueError,'与合同不符'):
            self.b.submit([items[0],dict(items[1],supply=1800)],note='核对',confirm_variance=True)
        self.assertFalse(self.f.read('report')['rows'])
        self.b.submit(items,note='优惠券',confirm_variance=True,business_type='代发')
        result=self.f.read('report')['rows']
        self.assertEqual(len(result),2)
        self.assertTrue(all(r['business_type']=='代发' and r['freight']==360 and r['price_check']['confirmed']
                            for r in result))

    def test_sheet_checks_before_and_during_save(self):
        upload=sheet.Sheet()
        upload.setUp()
        self.addCleanup(upload.doCleanups)
        self.f=upload.q.f
        self.contract()
        result=upload.preview(upload.a)
        self.assertIn('供货价与合同不符',result['items'][0]['issues'])
        with self.assertRaisesRegex(ValueError,'供货价与合同不符'):
            upload.confirm(result)
        self.costs(business_type='代销')
        upload.a[6]='16.00'
        result=upload.preview(upload.a)
        self.assertEqual(result['items'][0]['issues'],[])
        upload.confirm(result,business_type='代销')
        self.assertEqual(self.f.read()['line']['packing'],30)


class PricingHttp(unittest.TestCase):
    def test_pricing_and_rule_actions_through_sales_desk(self):
        import test_sales_finance as http
        f=http.SalesFinance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        path=http.SALES
        contract=dict(action='contract_price',version=f.fin.call(path)['version'],client='客户甲',
                      sku='SKU1',supply=1600,sale=2600,starts=http.FIRST,ends=http.SECOND,
                      supply_ref='供货凭据-001',sale_ref='下游凭据-002')
        f.ops.call(path,contract,expected=403)
        f.fin.call(path,contract)
        rules=f.fin.call(path)
        self.assertEqual(rules['contracts'][0]['supply_ref'],contract['supply_ref'])
        f.fin.call(path,dict(action='cost_rule',version=rules['version'],client='客户甲',
                             platform='平台',basis='unit',freight=30,packing=50,other=0,note='仓配约定'))
        data=dict(client='客户甲',sku='SKU1',brand='品牌',platform='平台',sale=2600,supply=1600,
                  apply_costs=True,note='凭据优惠',confirm_variance=True)
        f.sale('line',**dict(data,supply=1500,confirm_variance=False),expected=400)
        f.sale('line',**data)
        line=f.line()['line']
        self.assertEqual(line['packing'],150)
        self.assertTrue(line['price_check']['confirmed'])
        self.assertNotIn('price_check',f.line(who=f.ops)['line'])
        self.assertNotIn('contracts',f.ops.call(path))

class PromotionalGiftNote(unittest.TestCase):
    def test_keeps_gift_note_separate_from_main_item_and_all_other_audits(self):
        row = dict(goods_name='（限时多送小样）精华组合', spec='组合',
                   trade_spec='颜色:共到手45ml+眼油1g;尺码:如图',
                   gift=0, barcode='BAR-1', trade_sku='BAR-1', sku='SKU-1',
                   sale_cents=8200, source_sale_unit_cents=8200, qty=1, unit='个')
        issue = '交易规格与商品规格不一致'
        self.assertTrue(sales_pricing.promotional_gift_note(row))
        self.assertEqual(sales_pricing.source_issues(row), [])
        for changes in (dict(trade_sku='OTHER'), dict(spec='30ml'), dict(goods_name='普通精华'),
                        dict(trade_spec='颜色:白色;尺码:45ml'), dict(gift=1)):
            changed=dict(row, **changes)
            self.assertFalse(sales_pricing.promotional_gift_note(changed))
            self.assertIn(issue, sales_pricing.source_issues(changed))
        problems=sales_pricing.source_issues(dict(row, trade_unit='盒', source_sale_unit_cents=8100,
                                                  combo_sku='PARENT'))
        self.assertEqual(len(problems),3)
        self.assertNotIn(issue,problems)
