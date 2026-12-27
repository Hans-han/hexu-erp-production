"""Synthetic local inputs only. No service or persistent ERP ledger."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from qa.quote_console_audit import audit


def envelope(rows):
    return dict(code=200,subCode='',msg='',result=dict(data=rows,noPrivilegeItem=None,
            desensitizationItem=[],pageInfo=None))


class QuoteAudit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.web = self.root/'quotes.json'
        self.headers = self.root/'head.json'
        self.details = self.root/'detail.json'
        self.line = dict(客户报价单号='private-order',客户编号='private-client',销售渠道='',
                          状态='已生效',货品状态='未修改',货品编号='sku',货品条码='0001',
                          规格='10ml*2',单位='件',报价='12.00')
        self.line.update({'有效时间（起）':'2026-01-01 01:00:00','有效时间（止）':'','作废时间':''})
        self.header = dict(customerCode='private-client',quotationModeExplain='按规格报价',
                tradeQuotation=dict(quotationNo='private-order',quotationId='123',quotationStatus=2,
                    quotationStatusExplain='已生效',isDelete=0,channelName='',
                    expirydateBegin='2026-01-01 01:00:00',expirydateEnd=None,invalidTime=None))
        self.item = dict(quotationId='123',id=1,goodsNo='sku',skuName='10ml*2',barcode='0001',
                         unit='件',quotedPrice=12,editStatusExplain='未修改')
        self.save()

    def save(self):
        self.web.write_text(json.dumps(dict(quotes=[self.line])))
        self.headers.write_text(json.dumps(envelope([self.header])))
        self.details.write_text(json.dumps(envelope([self.item])))

    def compare(self):
        return audit(self.web,self.headers,self.details)

    def test_counts_only_and_no_assumptions(self):
        old = {p:p.read_bytes() for p in self.root.iterdir()}
        result = audit(self.web,self.headers)
        self.assertEqual(result['header_matches'],1)
        self.assertEqual(result['dated_variant_lines'],1)
        self.assertIsNone(result['detail_counts'])
        for row in (result,self.compare()):
            self.assertFalse(row['approval_authorized'] or row['complete_coverage_verified'])
            self.assertNotIn('private',json.dumps(row))
        self.assertEqual(self.compare()['detail_counts']['variant']['price_equal'],1)
        self.assertEqual(old,{p:p.read_bytes() for p in self.root.iterdir()})

    def test_uncertain_period_and_status(self):
        self.line['有效时间（起）']=''
        self.header['tradeQuotation']['expirydateBegin']=None
        self.save()
        result=self.compare()
        self.assertEqual((result['missing_start_lines'],result['dated_variant_lines']),(1,0))
        for patch in (dict(quotationStatus=1),dict(isDelete=1),dict(invalidTime='2026-02-01 01:00:00'),
                      dict(expirydateBegin='2026-02-30 00:00:00'),dict(expirydateBegin='2026-06-01 00:00:00',
                      expirydateEnd='2026-05-01 00:00:00'),dict(quotationNo='未知')):
            altered=deepcopy(self.header)
            altered['tradeQuotation'].update(patch)
            self.headers.write_text(json.dumps(envelope([altered])))
            with self.assertRaises(ValueError):
                self.compare()

    def test_customer_date_or_channel_mismatch_prevents_line_pair(self):
        for name in ('客户编号','销售渠道','有效时间（止）'):
            self.web.write_text(json.dumps(dict(quotes=[{**self.line,name:'2026-08-01 00:00:00'}])))
            result=self.compare()
            self.assertEqual(result['header_differences'],1)
            self.assertEqual(result['detail_counts']['variant']['price_equal'],0)

    def test_refuse_duplicate_or_untrusted(self):
        for patch in (dict(noPrivilegeItem=['field']),dict(desensitizationItem=['hidden']),
                      dict(data=[]),dict(data=[self.header,self.header]),dict(pageInfo={'total':0})):
            bad=envelope([self.header])
            bad['result'].update(patch)
            self.headers.write_text(json.dumps(bad))
            with self.assertRaises(ValueError) as error:
                self.compare()
            self.assertNotIn('private',str(error.exception))
        self.save()
        self.details.write_text(json.dumps(envelope([self.item,self.item])))
        with self.assertRaises(ValueError):
            self.compare()
        self.save()
        self.web.write_text(json.dumps(dict(quotes=[self.line,self.line])))
        with self.assertRaises(ValueError):
            self.compare()

    def test_reject_mask_and_ambiguous_price(self):
        for price in ('未知',None,0,'0.0001'):
            self.item.update(quotedPrice=price,sellPrice='12')
            self.save()
            self.assertEqual(self.compare()['detail_counts']['variant']['price_unverified'],1)
        self.item['quotedPrice']='12.01'
        self.save()
        self.assertEqual(self.compare()['detail_counts']['variant']['price_different'],1)
        self.item['skuName']='10ml*3'
        self.save()
        self.assertEqual(self.compare()['detail_counts']['web_unpaired'],1)
        self.item['goodsNo']='sku***'
        self.save()
        with self.assertRaises(ValueError):
            self.compare()

    def test_goods_only_comparison_cannot_confirm_variant_cost_or_tax(self):
        self.header.update(quotationModeExplain='按货品报价')
        self.item.update(barcode=None,costPriceSource=1,taxRate=0,taxFee=0,sellPrice=18)
        self.line.update(货品条码='',规格='')
        self.save()
        counts = self.compare()['detail_counts']
        self.assertEqual(counts['variant']['paired_lines'],0)
        self.assertEqual(counts['goods_only']['price_equal'],1)
        self.assertEqual(counts['cost_source_flags'],1)
        self.assertEqual(counts['positive_cost_prices'],0)
        self.assertEqual(counts['zero_tax_rates'],1)
        self.assertEqual(counts['sell_quoted_differences'],1)
        ambiguous = dict(self.item,id=2,skuName='other')
        self.details.write_text(json.dumps(envelope([self.item,ambiguous])))
        self.assertEqual(self.compare()['detail_counts']['goods_only']['paired_lines'],0)
        self.item.update(unit='其他')
        self.save()
        self.assertEqual(self.compare()['detail_counts']['goods_only']['paired_lines'],0)

    def test_reject_invalid_detail_and_unknown_mode(self):
        for change in [dict(isDelete=1),dict(isGift=1),dict(tradeQuotationLadderPriceDtoList=[{}])]:
            self.details.write_text(json.dumps(envelope([dict(self.item,**change)])))
            with self.assertRaises(ValueError):
                self.compare()
        self.header['quotationModeExplain']='unknown'
        self.save()
        self.assertEqual(self.compare()['detail_counts']['api_unpaired'],1)

    def test_nested_detail_and_path_guards(self):
        self.details.write_text(json.dumps(envelope([dict(self.header,tradeQuotationGoodsDtoList=[self.item])])))
        self.assertEqual(self.compare()['detail_counts']['variant']['price_equal'],1)
        link=self.root/'link.json'
        link.symlink_to(self.headers)
        with self.assertRaises(ValueError):
            audit(self.web,link)
        self.headers.write_text('{"code":200,'+self.headers.read_text()[1:])
        with self.assertRaises(ValueError):
            self.compare()


if __name__=='__main__':
    unittest.main()
