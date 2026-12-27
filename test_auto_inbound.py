"""Synthetic direct-receipt and PO matching tests. No API calls."""
from copy import deepcopy
import unittest
import jky_order_audit as audit
from qa.auto_inbound import match
from test_jky_order_audit import SAMPLE,ORDER,DATA,NO,WEB,BUY,UID


class Inbound(unittest.TestCase):
    def setUp(self):
        stamp = SAMPLE['time']
        self.orig=dict(SAMPLE['rows'][0],web_order_no=WEB,web_sub_order_no='0007',ordered_at=stamp,
                       warehouse_code='A',warehouse_name='主仓',unit='套',spec='2件',barcode='0000019',gift=0)
        self.trade=dict(ORDER,tradeTime=stamp)
        self.detail=['R01','采购入库',stamp,'','主仓',NO,WEB,'',NO,'门店','厂家','单位']+['']*7+[
            'T1','体验商品','2件','0000019','PUR001','套','2','0','2','10.20','','']
        self.api=dict(goodsdocNo='R01',billNo=NO,goodsNo='T1',skuName='2件',skuBarcode='0000019',
                      warehouseCode='A',quantity=2,unitName='套',transHasTaxPrice='5.10',
                      transHasTaxAmount='10.20',baceCurrencyWithTaxPrice='5.10',baceCurrencyWithTaxAmount='10.20',
                      currencyCode='CNY',inouttypeName='采购入库',vendCode='V-03',skuId='0001')
        self.buy=dict(BUY,quantity=2)
        self.args=[{NO:[self.orig]},{NO:self.trade},{'R01':[self.detail]},[self.api],[self.buy]]

    def test_verified_purchase(self):
        out,signals=match(*self.args)
        self.assertEqual(signals[NO],dict(receipt=True,has_po=True,unit_price=True))
        self.assertEqual(out[UID],dict(orderNum='PUR001',id='008',vendCode='V-03',evidence_ref='R01'))
        check=audit.verify(dict(SAMPLE,rows=[self.orig]),dict(DATA,trades=[self.trade],purchases=[self.buy]),out)
        self.assertEqual(check['rows'][0]['purchase_link']['unit_price'],'5.10')

    def test_pending_amount_cost_and_source_number_are_not_purchase_orders(self):
        self.detail[23]=''
        self.api.update(sourceBillNo='PUR001',baceCurrencyCostPrice='5.10')
        out,signals=match(*self.args)
        self.assertEqual(out,{})
        self.assertEqual(signals[NO],dict(receipt=True,has_po=False,unit_price=True))
        self.api.update(transHasTaxPrice=0,transHasTaxAmount=0,baceCurrencyWithTaxAmount=0,baceCurrencyWithTaxPrice=0)
        self.assertFalse(match(*self.args)[1][NO]['unit_price'])

    def test_strict_identity(self):
        for k in [5,6,8,19,20,21,22,24,25]:
            args=deepcopy(self.args)
            args[2]['R01'][0][k]='7'
            self.assertFalse(match(*args)[1][NO]['receipt'])
        for field in ('skuId','warehouseCode','skuBarcode','goodsNo','quantity','unitName','billNo','skuName'):
            args=deepcopy(self.args)
            args[3][0][field]='different'
            self.assertFalse(match(*args)[1][NO]['receipt'])

    def test_do_not_accept_ambiguity_unapproved_or_inconsistent_amounts(self):
        for source,key,value in [(3,'transHasTaxAmount','9'),(3,'vendCode','X'),(3,'currencyCode','USD'),
                                 (4,'taxPrice','7'),(4,'isGift',1),(4,'quantity',3),(4,'revwStatus',1)]:
            args=deepcopy(self.args)
            args[source][0][key]=value
            self.assertFalse(match(*args)[0])
        for source in (3,4):
            args=deepcopy(self.args)
            args[source].append(args[source][0])
            self.assertFalse(match(*args)[0])

    def test_cannot_reuse_one_purchase_for_two_orders(self):
        other='JK-002'
        item=dict(self.orig,order_no=other,line_id=audit.source_key(audit.api.SALES,'987','456'))
        self.args[0][other]=[item]
        self.args[1][other]=dict(self.trade,tradeId=987,tradeNo=other)
        detail=self.detail.copy()
        detail[0]='R02'
        detail[5]=detail[8]=other
        self.args[2]['R02']=[detail]
        self.args[3].append(dict(self.api,billNo=other,goodsdocNo='R02'))
        out,signals=match(*self.args)
        self.assertTrue(all(v['unit_price'] for v in signals.values()))
        self.assertFalse(out)
