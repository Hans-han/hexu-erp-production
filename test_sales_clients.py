from unittest import TestCase
from pathlib import Path
from qa.sales_clients import cycle,offer,offer_decision,project

class SalesClients(TestCase):
    def test_frequency(self):
        self.assertFalse(cycle(['2026-01-01','2026-01-01','2026-01-10']))
        self.assertEqual(cycle(['2026-01-01','2026-01-11','2026-01-23']),dict(interval=11,due='2026-02-03'))

    def test_one_current_quote(self):
        row=dict(spec='两组',unit='个',barcode='009')
        q=dict(状态='已生效',作废时间='',货品状态='未修改',销售渠道='A',规格='两组',单位='个',货品条码='009',
               报价='19.00',客户报价单号='Q1',**{'有效时间（起）':'2026-01-01','有效时间（止）':''})
        def select(*options):
            return offer(options,row,'A','2026-12-25 09:00:00')
        self.assertEqual(select(q)['cents'],1900)
        self.assertIsNone(select(q,q))
        for k,v in [('有效时间（止）','2026-12-24'),('销售渠道','B'),('单位','箱'),('规格','三组'),('货品条码','001'),('报价','0')]:
            self.assertIsNone(select({**q,k:v}))


    def test_quote_unit_is_required_and_conflicts_are_explained(self):
        q=dict(状态='已生效',作废时间='',货品状态='未修改',销售渠道='A',规格='两组',单位='箱',货品条码='009',
               报价='19.00',客户报价单号='Q1',**{'有效时间（起）':'2026-12-01','有效时间（止）':'2027-01-01'})
        row=dict(spec='两组',unit='箱',barcode='009')
        now='2026-12-25 10:00:00'
        self.assertEqual(offer_decision([q],{**row,'unit':'  '},'A',now),(None,'原单单位待核'))
        self.assertEqual(offer_decision([q],{**row,'unit':'个'},'A',now),(None,'报价单位与原单不符或待核'))
        self.assertEqual(offer_decision([q],{**row,'barcode':''},'A',now),(None,'商品规格或条码不符或待核'))
        self.assertEqual(offer_decision([q,{**q,'报价':'20.00'}],row,'A',now),(None,'多份有效报价，需人工确认'))
        self.assertEqual(offer_decision([q],row,'A','2027-01-01'),(None,'报价未生效、已到期或已作废'))
        self.assertEqual(offer_decision([q,{**q,'单位':'个'}],row,'A',now)[0]['cents'],1900)

    def test_projection_separates_units_and_never_falls_back_to_original_price(self):
        row=dict(void=False,gift=False,qty=1,client='客户',source_client='客户',api_code='A',api_channel='7',
                 order_no='O',web_order_no='WEB',line_id='L',sku='SKU',spec='规格',barcode='009',unit='箱',
                 goods_name='样品',ordered_at='2026-12-01 00:00:00',status_name='已完成',status='9090',
                 source_sale_unit_cents=2599,cost_cents=9999)
        def quote(customer, unit, price):
            return dict(mode='按规格报价',currencyCode='CNY',customerCode=customer,channelId='7',
                        quotationStatusExplain='已生效',expirydateBegin='2020-01-01',
                        quotationNo='Q'+unit,items=[dict(goodsNo='SKU',editStatusExplain='未修改',
                        skuName='规格',unit=unit,barcode='009',quotedPrice=price)])
        rows=[row,{**row,'unit':'个','line_id':'L2'},{**row,'unit':'','line_id':'L3'}]
        quotes=[quote('A','箱','19.00'),quote('B','个','6.00')]
        result=project(None,None,'my_quotes',Path('/unused'),rows,{'my_quotes','orders_excel'},'sample',
                       period={'since':'2026-12-01'},quote_rows=quotes)
        self.assertTrue(result['quote_export'])
        products={p['unit']:p for p in result['customers'][0]['products']}
        self.assertEqual(products['箱']['offer']['cents'],1900)
        self.assertIsNone(products['个']['offer'])
        self.assertIsNone(products['']['offer'])
        self.assertEqual(products['']['quote_reason'],'原单单位待核')
        self.assertNotIn('cost_cents',str(products))
        self.assertEqual(len(set(p['id'] for p in products.values())),3)
        no_export=project(None,None,'my_quotes',Path('/unused'),rows,{'my_quotes'},'sample',
                          period={'since':'2026-12-01'},quote_rows=quotes)
        self.assertFalse(no_export['quote_export'])
