import unittest
from qa import catalog_match as cm,catalog_prices as cp,jky_catalog_read as reader
import order_snapshot as snap

class Catalog(unittest.TestCase):
 def setUp(self):
  self.r=dict(sku='A',goods_name='品',spec='30ml×2',barcode='',source_brand='',order_no='1',line_id='x',
              web_order_no='W',qty=1,status='1',gift=0,source_client='甲',source_shop_key=snap.source_key('jackyun.sale.export','channel','乙'),ordered_at='2026-12-01 12:00:00',source_sale_unit_cents=500)
  self.v=dict(goodsNo='A',goodsName='品',skuName='30ml×2',skuId='10',brandName='品牌')
 def test_exact(self):
  for override in ({'spec':'30ml×3'},{'barcode':'unknown'},{'source_brand':'其他'},{'goods_name':'品B'},{'combo_role':'parent'}):
   self.assertEqual(cm.calculate([dict(self.r,**override)],[self.v],[self.v])['matched_orders'],0)
  self.assertEqual(cm.calculate([self.r],[self.v],[self.v,self.v])['matched_orders'],0)
  self.assertEqual(cm.calculate([self.r,dict(self.r,line_id='y',sku='')],[self.v],[self.v])['matched_orders'],0)
 def test_name_alert(self):
  x=dict(self.r,goods_name='乙牌商品')
  v=dict(self.v,goodsName='乙牌商品',brandName='甲牌')
  data=cm.calculate([x],[v],[v])
  self.assertEqual(cm.audit_names([x],data,['甲牌','乙牌']),{('甲牌','乙牌'):1})
  self.assertEqual(data['records']['x']['brand'],'甲牌')
 def test_quote_is_not_price(self):
  quote=dict(quotationStatusExplain='已生效',customerName='乙',customerCode='C',mode='按规格报价',channelId='0',expirydateBegin='2026-11-01',items=[dict(self.v,quotedPrice='7')])
  matched=cm.calculate([self.r],[self.v],[self.v])['records']
  price=dict(self.v,currencyCode='CNY',isCurrentActive=1,price1=9)
  def check(q,p):
   return cp.join([self.r],matched,p,[q],{'price1':'零售价'})
  row=check(quote,[price])['lines']['x']
  self.assertNotIn('suggestions',row)
  order=dict(tradeNo='1',onlineTradeNo='W',tradeStatus=1,isDelete=0,customerCode='C',tradeTime=self.r['ordered_at'],
             items=[dict(goodsNo='A',specId=10,specName=self.r['spec'],sellCount=1,isGift=0,sellPrice=5)])
  def lookup(o=order,q=quote):
   return cp.join([self.r],matched,[],[q],{},[o])['lines'].get('x',{}).get('suggestions',[])
  self.assertFalse(lookup()[0]['same'])
  self.assertFalse(lookup(dict(order,customerCode='D')))
  self.assertFalse(lookup(dict(order,onlineTradeNo='Z')))
  self.assertFalse(lookup(q=dict(quote,channelId='7')))
  self.assertFalse(lookup(dict(order,items=order['items']*2)))
  self.assertEqual(row['reference']['零售价'],'9')
  self.assertNotIn('x',check(dict(quote,expirydateEnd='2026-11-30'),[price,price])['lines'])
 def test_quote_errors(self):
  self.assertEqual(reader.page(lambda *_:dict(code=0,msg='未查询到符合条件的报价单或报价单货品'),reader.QUOTE,{}),([] ,{}))
  with self.assertRaises(ValueError):reader.page(lambda *_:dict(code=0,msg='failed'),reader.QUOTE,{})

class ReadTransport(unittest.TestCase):
 def test_catalog_requests_are_fixed_origin_bounded_and_metered(self):
  from unittest.mock import patch
  from qa import jky_budget as meter
  with patch.object(reader.api,'gateway') as gateway,patch.object(reader.api,'_body',return_value=b'x'),patch.object(meter,'budget',return_value=dict(day='2026-12-27')) as budget,patch.object(meter,'check',side_effect=lambda _,doc,day:doc):
   reply=gateway.return_value.getresponse.return_value
   reply.status=200
   reply.getheader.side_effect=lambda k,default:default
   reply.read.return_value=b'{"code":200,"result":{"data":[]}}'
   self.assertEqual(reader._read({},reader.QUOTE,{},history=True)['code'],200)
   budget.assert_called_once_with(reader.ROOT,action='reserve',history=True)
   self.assertEqual(gateway.return_value.request.call_args.args[:2],('POST',reader.api.PATH))
   reply.status=302
   with self.assertRaises(OSError):reader._read({},reader.QUOTE,{})
   reply.status=200
   for raw in (b'',b'{"code":200,"code":200}',b'{"value":NaN}'):
    reply.read.return_value=raw
    with self.assertRaises(ValueError):reader._read({},reader.QUOTE,{})
   with self.assertRaises(ValueError):reader._read({},'oms.customerQuotation.add',{})
