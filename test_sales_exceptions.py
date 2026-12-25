import unittest
from decimal import Decimal

from qa.sales_exceptions import quote_state

def quote(**changes):
    return dict(状态='已生效', 作废时间='', 货品状态='未修改', 销售渠道='1',
        规格='规格甲', 单位='箱', 货品条码='10', 报价='19.00', 客户报价单号='Q',
        **{'有效时间（起）':'2026-12-01','有效时间（止）':'2027-01-01'}) | changes

def line(**changes):
    return dict(line_id='synthetic', order_no='OA', web_order_no='WA', qty=1, sku='A',
        spec='规格甲', unit='箱', barcode='10', gift=False, status='1010', api_code='C1',
        api_channel='1', source_sale_unit_cents=2394, ordered_at='2026-12-19 09:00:00') | changes

class SalesExceptions(unittest.TestCase):
    def test_valid_quote_uses_order_date_not_todays_date_and_same_currency_values(self):
        self.assertEqual(quote_state(line(),{},None,None,{('C1','A'):[quote()]}),'价差')
        self.assertEqual(quote_state(line(source_sale_unit_cents=1900),{},None,None,{('C1','A'):[quote()]}),'一致')
        self.assertEqual(quote_state(line(ordered_at='2027-01-01 00:00:00'),{},None,None,{('C1','A'):[quote()]}),'报价待核')

    def test_missing_quote_is_intelligible_without_assuming_open_scope(self):
        self.assertEqual(quote_state(line(),{},None,None,{}),'客户无报价')
        self.assertEqual(quote_state(line(),{},None,None,{('C1','OTHER'):[quote()]}),'无对应商品报价')
        self.assertEqual(quote_state(line(api_channel=''),{},None,None,{}),'未核对')
        self.assertEqual(quote_state(line(unit=''),{},None,None,{('C1','A'):[quote()]}),'报价待核')
        self.assertEqual(quote_state(line(gift=True),{},None,None,{}),None)

    def test_web_export_requires_the_exact_order_line_and_same_price(self):
        source={('OA','WA','A','规格甲',Decimal(1)):[{'单价':'23.94','客户编号':'C1','销售渠道':'1'}]}
        price={('C1','A'):[quote()]}
        self.assertEqual(quote_state(line(),{},source,price),'价差')
        self.assertEqual(quote_state(line(api_code='C2'),{},source,price),'未核对')
        self.assertEqual(quote_state(line(source_sale_unit_cents=2393),{},source,price),'未核对')
        self.assertEqual(quote_state(line(),{},{},price),'未核对')
