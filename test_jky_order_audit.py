"""Offline only. All business identifiers, costs and prices here are fabricated."""
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

import jky_order_audit as a
from qa.local_jky_check import Workstation

UID=a.source_key(a.api.SALES,'123','456')
NO='JK-001'
WEB='000000000000000000019'
ITEM=dict(subTradeId='456',sourceTradeNo=WEB, sourceSubtradeNo='0007',goodsNo='T1',specId='0001',
          goodsName='体验商品',barcode='0000019',specName='2件', unit='套',tradeGoodsUnit='套',
          sellPrice=Decimal('11.23'),sellTotal=Decimal('22.46'), cost=0,sellCount=2,actualSendCount=2,
          isGift=0,isPlatGift=0,isFit=0,customerPrice='99',receiverPhone='private')
ORDER=dict(tradeId=123,tradeNo=NO,onlineTradeNo=WEB,warehouseCode='A',isDelete=0,tradeStatus=9090,
           chargeCurrencyCode='CNY',localCurrencyCode='CNY',stockoutNo='OUT-1',goodsDetail=[ITEM])
SAMPLE=dict(time='2026-12-21 00:00:00', rows=[dict(line_id=UID,order_no=NO,sku='T1',goods_name='体验商品',
                                                 qty=2,status='9090',sale_cents=2246)])
OTHER=dict(skuId='0001',goodsNo='T1',skuBarcode='0000019',unitName='套')
DOC=dict(billNo=NO,warehouseCode='A',goodsdocNo='OUT-1',redStatus=1,inouttype='201',financeBillStatus=21,
         goodsDocDetailList=[dict(OTHER,sourceDetailId=456,quantity=2,cuPrice='7.567',cuValue='15.134')])
BUY=dict(OTHER,orderNum='PUR001',id='008',vendCode='V-03',quantity=3,revwStatus=20,isGift=0,
         currencyCode='CNY',taxPrice=Decimal('5.10'))
LINK={UID:dict({k:BUY[k] for k in ('orderNum','id','vendCode')},evidence_ref='F-101')}
DATA=dict(trades=[ORDER],docs={NO:[DOC]},offers=[dict(OTHER,vendorNo='V-03',price='4.95')],
          stock=[dict(OTHER,warehouseCode='A',costPrice='8.00')],purchases=[BUY],time=SAMPLE['time'])


def payload(data,**opts):
    return dict(result=dict(data=data),code=200,**opts)


def check(evidence,links=LINK):
    return a.verify(SAMPLE,evidence,links)['rows'][0]


class Check(unittest.TestCase):
    def test_separate_prices_and_long_ids(self):
        row=check(DATA)
        self.assertEqual((row['web_order_no'],row['sub_no'],row['stockout_no']),(WEB,'0007','OUT-1'))
        self.assertEqual([row[k] for k in ('sale','total','supply','cost','cost_raw','stock_cost','supply_ref')],
                         ['11.23','22.46','5.10','7.567','0','8.00','4.95'])
        self.assertEqual(row['notes'],[])
        self.assertEqual(row['purchase_link'],dict(order_no='PUR001',line_ref='008',supplier_code='V-03',
                                                   unit_price='5.10',unit='套',basis='CNY_tax_inclusive',evidence_ref='F-101'))
        legacy=check(DATA,{UID:{k:v for k,v in LINK[UID].items() if k!='evidence_ref'}})
        self.assertNotIn('purchase_link',legacy)
        without=check(DATA,{})
        self.assertNotIn('purchase_link',without)
        self.assertEqual(without['supply_ref'],'4.95')
        self.assertNotIn('private',json.dumps(row))
        self.assertTrue(row['amount_checked'])

    def test_partial_snapshot_does_not_infer_prices(self):
        row=a.snapshot(SAMPLE)['rows'][0]
        self.assertEqual(row['total'],'22.46')
        self.assertFalse(row['web_order_no'])
        self.assertIsNone(row['sale'])
        self.assertIsNone(row['supply'])
        self.assertIsNone(row['cost'])

    def test_missing_evidence_never_uses_current_or_raw_cost(self):
        row=check(dict(DATA,docs={}),{})
        self.assertIsNone(row['cost'])
        self.assertIsNone(row['supply'])
        self.assertEqual(row['cost_raw'],'0')
        self.assertEqual(row['stock_cost'],'8.00')
        self.assertEqual(row['supply_ref'],'4.95')
        self.assertEqual(len(row['notes']),2)

    def test_merged_headers_do_not_inherit(self):
        row=check(dict(DATA,trades=[dict(ORDER,onlineTradeNo='AA,BB',goodsDetail=[dict(ITEM,sourceTradeNo='')])]))
        self.assertFalse(row['web_order_no'])
        row=check(dict(DATA,trades=[dict(ORDER,goodsDetail=[dict(ITEM,sourceTradeNo=None)])]))
        self.assertEqual(row['web_order_no'],WEB)
        row=check(dict(DATA,trades=[dict(ORDER,onlineTradeNo='011,007')]))
        self.assertEqual(row['web_order_no'],WEB)

    def test_reject_wrong_or_duplicate_order_and_changed_goods(self):
        for batch in ([],[ORDER,ORDER],[dict(ORDER,isDelete=1)],[dict(ORDER,tradeNo='other')],
                      [dict(ORDER,goodsDetail=[ITEM,ITEM])],[dict(ORDER,goodsDetail=[dict(ITEM,goodsNo='T2')])],
                      [dict(ORDER,goodsDetail=[dict(ITEM,subTradeId='0456')])]):
            with self.assertRaises(ValueError):
                check(dict(DATA,trades=batch))

    def test_bad_issue_ineligible(self):
        for fields in [dict(billNo='other'),dict(warehouseCode='B'),dict(redStatus=2),
                       dict(inouttype=205),dict(financeBillStatus=20),dict(financeBillStatus=30),
                       dict(goodsdocNo='OUT2'),dict(goodsDocDetailList=DOC['goodsDocDetailList']*2)]:
            self.assertIsNone(check(dict(DATA,docs={NO:[dict(DOC,**fields)]}))['cost'])
        for fields in [dict(cuValue='7'),dict(quantity=3),dict(unitName='件'),dict(skuId=1),
                       dict(skuBarcode='19'),dict(sourceDetailId=123)]:
            d=dict(DOC,goodsDocDetailList=[dict(DOC['goodsDocDetailList'][0],**fields)])
            self.assertIsNone(check(dict(DATA,docs={NO:[d]}))['cost'])

    def test_no_purchase_from_mismatched_vendor_currency_or_duplicate(self):
        for fields in [dict(id='8'),dict(orderNum='xx'),dict(vendCode='X'),dict(currencyCode='USD'),
                       dict(revwStatus=1),dict(isGift=1),dict(quantity=1),dict(unitName='件'),dict(skuId='2'),
                       dict(goodsNo='另货号'),dict(taxPrice=0)]:
            self.assertIsNone(check(dict(DATA,purchases=[dict(BUY,**fields)]))['supply'])
        self.assertIsNone(check(dict(DATA,purchases=[BUY,BUY]))['supply'])
        self.assertIsNone(check(dict(DATA,offers=DATA['offers']*2))['supply_ref'])

    def test_suspicious_sales_and_gift_cannot_be_clean(self):
        for fields in [dict(tradeGoodsUnit='件'),dict(isGift=1),dict(isFit=1),dict(actualSendCount=1),
                       dict(sellCount=3),dict(sellTotal='0.00'),dict(sellPrice=None)]:
            row=check(dict(DATA,trades=[dict(ORDER,goodsDetail=[dict(ITEM,**fields)])]))
            self.assertTrue(row['notes'])
            self.assertIsNone(row['cost'])
        self.assertIsNone(check(dict(DATA,trades=[dict(ORDER,chargeCurrencyCode='JPY')]))['sale'])

    def test_queries_are_bounded_and_never_write(self):
        calls=[]
        def read(method,p):
            calls.append(method)
            if method==a.api.SALES:
                self.assertEqual((p['tradeNo'],p['scrollId']),(NO,''))
                self.assertNotIn('receiver',p['fields'])
                return payload(dict(trades=[ORDER]))
            if method==a.OUT:
                self.assertEqual(p['billNo'],NO)
                return payload(DOC)
            if method==a.VENDOR:
                self.assertEqual(p['skuBarcodeLeft'],'0000019')
                return payload(dict(data=DATA['offers']))
            if method==a.api.STOCK:
                return payload(dict(goodsStockQuantity=DATA['stock']),subCode='0030010042',msg='查询成功')
            if method==a.TYPES:
                return payload([])
            if method==a.LIST:
                self.assertEqual(p['skuIds'],'0001')
                return payload([])
            if method==a.PURCHASE:
                self.assertEqual(p['orderNums'],'PUR001')
                return payload(dict(purchOrder=DATA['purchases']))
            raise AssertionError('unexpected method')
        row=a.collect(SAMPLE,read,LINK)['rows'][0]
        self.assertEqual(row,check(dict(DATA,checked_barcodes={'0000019'})))
        self.assertEqual(len(calls),7)
        for bad in [[],['X']*2,['1','2','3','4','5','6'],['A,B'],['*']]:
            with self.assertRaises(ValueError):
                a.orders_request(bad)
        with self.assertRaises(ValueError):
            a.api._send_read('erp.salesgoodsskuprice.create',{}, {},20,4096)

    def test_permission_errors_not_zeros(self):
        def read(method,p):
            if method==a.api.SALES:
                return payload(dict(trades=[ORDER]))
            return dict(code=0,subCode='0130020310',msg='private')
        doc=a.collect(SAMPLE,read)
        self.assertEqual(len(doc['issues']),5)
        self.assertNotIn('private',json.dumps(doc))
        self.assertIsNone(doc['rows'][0]['cost'])
        with self.assertRaises(ValueError):
            a._data(payload(dict(noPrivilegeItem=['cost'])))
        with self.assertRaises(ValueError):
            a._data(payload([],subCode='0030010042',msg='错误'))

    @patch('http.client.HTTPSConnection',side_effect=AssertionError('network'))
    def test_demo_is_separate_and_never_uses_sales_lines(self,_):
        ui=Workstation(a.verify(SAMPLE,DATA))
        init=ui.handle('read',{})
        params=dict(kind='quote',target_cents=3005,start=init['tomorrow'],end=init['end'])
        first=ui.handle('preview',params)
        self.assertNotIn(WEB,json.dumps(first))
        self.assertNotIn(UID,json.dumps(first))
        self.assertTrue(first['simulation_only'])
        self.assertEqual(ui.handle('simulate',dict(token=first['token']))['after_cents'],3005)
        self.assertEqual(init['rows'],ui.handle('read',{})['rows'])
        for cmd,p in [('simulate',dict(token=first['token'])),('preview',dict(params,order=NO)),
                      ('preview',dict(params,kind='cost')),('write',params)]:
            with self.assertRaises(ValueError):
                ui.handle(cmd,p)


class PriceEvidenceTests(unittest.TestCase):
    def test_account_definitions_kept_distinct_from_deal(self):
        definitions=[dict(priceFieldName='price17',priceTypeName='品牌价'),
                     dict(priceFieldName='price2',priceTypeName='批发价')]
        p=dict(OTHER,goodsNo='T1',price17='99.012345',price2=0,minPrice='9.50',
               currencyCode='CNY',isCurrentActive=1)
        for field in ('price17','minPrice','price51'):
            self.assertIn(field,a.PRICE_FIELDS.split(','))
        self.assertNotIn('costPrice',a.PRICE_FIELDS)
        page=dict(DATA,price=[p,dict(p,currencyCode='USD',price17='909'),
                              dict(p,isCurrentActive=0,price17='919')],definitions=definitions)
        row=check(page,{})
        prices=next(g for g in row['price_groups'] if g['title']=='生效货品价目')
        self.assertEqual({i['label']:i['value'] for i in prices['items']},
                         {'最低售价':'9.50','批发价':'0','品牌价':'99.012345'})
        self.assertIsNone(row['supply'])
        self.assertEqual(row['sale'],'11.23')

    def test_zero_unsettled_and_wrong_document_are_not_costs(self):
        line=dict(DOC['goodsDocDetailList'][0],cuPrice=0,cuValue=0)
        for doc in [dict(DOC,financeBillStatus=19),dict(DOC,goodsDocDetailList=[line])]:
            row=check(dict(DATA,docs={NO:[doc]}))
            self.assertIsNone(row['cost'])
            self.assertTrue(any(g['title'].startswith('销售出库') for g in row['price_groups']))
        row=check(dict(DATA,docs={NO:[dict(DOC,billNo='OTHER')]}))
        self.assertFalse(any(g['title'].startswith('销售出库') for g in row['price_groups']))

    def test_quote_and_warehouse_ambiguity(self):
        row=check(dict(DATA,offers=DATA['offers']+[dict(OTHER,vendorNo='V-04',price='10',noTaxPrice='9')],
                       stock=DATA['stock']+[dict(OTHER,warehouseCode='B',costPrice='8.01',useQuantity=3)]),{})
        self.assertIsNone(row['supply_ref'])
        self.assertIsNone(row['supply'])
        self.assertEqual(row['stock_cost'],'8.00')
        self.assertEqual(len([g for g in row['price_groups'] if g['title'].startswith('当前报价')]),2)
        inventory=next(g for g in row['price_groups'] if g['title'].startswith('分仓库存'))
        self.assertEqual(len(inventory['items']),2)
        self.assertEqual(inventory['items'][1]['note'],'可用 3')

    def test_observed_success_is_method_specific(self):
        page=payload(DOC,subCode='0033100001',msg='查询成功！')
        self.assertEqual(a._data(page,a.OUT),DOC)
        for invalid,method in [(page,a.LIST),(dict(page,msg='拒绝'),a.OUT),
                               (dict(page,result=dict(data=DOC,noPrivilegeItem=['cuPrice'])),a.OUT)]:
            with self.assertRaises(ValueError):
                a._data(invalid,method)

    def test_empty_supplier_list_and_uncosted_movement(self):
        def read(method,p):
            if method==a.api.SALES:
                return payload({'trades':[ORDER]})
            if method==a.OUT:
                return payload([dict(DOC,financeBillStatus=1)],subCode='0033100001',msg='查询成功！')
            if method==a.api.STOCK:
                return payload({'goodsStockQuantity':[dict(OTHER,warehouseCode='A',useQuantity=-4)]})
            if method==a.VENDOR:
                return payload([],subCode='0030010042',msg='查询成功')
            return payload([])
        report=a.collect(SAMPLE,read)
        self.assertFalse(report['issues'])
        row=report['rows'][0]
        self.assertEqual(row['offer_count'],0)
        self.assertIsNone(row['cost'])
        self.assertIn('尚未完成成本核算',str(row['notes']))
        self.assertIn('可用 -4',str(row['price_groups']))

    def test_expanded_collection(self):
        def fetch(method,params):
            if method==a.api.SALES:
                self.assertIn('goodsDetail.customerPrice',params['fields'])
                self.assertIn('goodsDetail.assessmentCostLocal',params['fields'])
                return payload({'trades':[dict(ORDER,goodsDetail=[dict(ITEM,customerPrice='12.22')])]})
            if method==a.OUT:
                self.assertEqual(params['goodsDocNo'],'OUT-1')
                return payload(DOC)
            if method==a.LIST:
                return payload([dict(OTHER,price7='16.28',currencyCode='CNY',isCurrentActive=1)])
            if method==a.TYPES:
                self.assertEqual(params,{'bizData':'{}'})
                return payload({'pricetypelist':[dict(priceFieldName='price7',priceTypeName='品牌价')]})
            if method==a.VENDOR:
                return payload(dict(data=[dict(OTHER,skuBarcode='00000190',vendorNo='Y',price='527')]+DATA['offers']))
            if method==a.api.STOCK:
                return payload(dict(goodsStockQuantity=DATA['stock']))
            raise AssertionError(method)
        report=a.collect(SAMPLE,fetch)
        row=report['rows'][0]
        self.assertEqual(row['supply_ref'],'4.95')
        self.assertNotIn('527',str(row['price_groups']))
        all_prices={item['label']:item['value'] for g in row['price_groups'] for item in g['items']}
        self.assertEqual((all_prices['品牌价'],all_prices['终端单价'],all_prices['出库成本单价']),('16.28','12.22','7.567'))


if __name__=='__main__':
    unittest.main()
