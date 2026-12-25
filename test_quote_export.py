import unittest
from qa.quote_export import check

class QuoteExport(unittest.TestCase):
 def test_customer_scope_and_variants(self):
  rule={'状态':'已生效','作废时间':'','货品状态':'未修改','有效时间（起）':'','有效时间（止）':'','客户编号':'C','货品编号':'001','销售渠道':'A','规格':'30ml×2','报价':'19.00','货品条码':'B'}
  sale=dict(rule,订单状态='发货在途',赠品='否',单价='19')
  def label(x,qs=None):
   return check(qs or [rule],[x])[2][0][1]
  self.assertEqual(label(sale),'一致')
  self.assertEqual(label(dict(sale,单价='23.94')),'价差')
  self.assertEqual(label(dict(sale,客户编号='')),'待确认客户')
  self.assertEqual(label(dict(sale,客户编号='D')),'客户无报价')
  self.assertEqual(label(dict(sale,销售渠道='B')),'无对应商品报价')
  self.assertEqual(label(dict(sale,规格='30ml×3')),'无对应商品报价')
  self.assertEqual(label(sale,[rule,rule]),'多份报价')
  self.assertFalse(check([rule],[dict(sale,订单状态='已取消-被拆分'),dict(sale,赠品='是')])[2])
  with self.assertRaises(ValueError):check([dict(rule,**{'有效时间（起）':'2026-12-01'})],[sale])
