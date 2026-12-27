"""Synthetic pending receipts, original Jackyun column order and time formats."""
from datetime import datetime
from pathlib import Path
import json
import stat
import tempfile
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree as XML
from zipfile import ZipFile

from qa import pending_receipts as receipts, real_finance_evidence as finance


class PendingReceipts(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.header=self.folder/'header.xlsx'
        self.detail=self.folder/'detail.xlsx'
        self.output=self.folder/receipts.FILE
        self.when='2020-12-03 08:12:03'
        common=['IN-001','采购入库',self.when,'','华东一仓','S-001','00000000123456789001','','S-001',
                '测试渠道','测试供方','测试公司']
        tail=['测试员工','','','','','','备注']
        serial=(datetime.fromisoformat(self.when)-datetime(1899,12,30)).total_seconds()/86400
        self.head=common+['未成本核算','否','结算等待']+tail
        self.item=common+tail+['0001','洗面奶','120g','00009','','件','2','0.0','2.0','0.0','','']
        self.item[2]=str(serial)
        self.row=dict(order_no=common[5],web_order_no=common[6],sku=self.item[19],goods_name=self.item[20],
                      spec=self.item[21],barcode=self.item[22],unit=self.item[24],qty=2,warehouse_name=common[4],
                      ordered_at='2020-12-02 11:11:11',gift=0,sale_cents=2000)
        self.key=(common[5],common[6],self.item[19],self.item[21],2)
        self.refs=SimpleNamespace(lines={self.key:[dict(订单状态='已完成',销售渠道=common[9])]},
                                  units={('0001','洗面奶','120g','00009','2'):{'件'}})
        self.build()

    def sheet(self,path,headers,rows,formula=False):
        document=XML.Element('worksheet')
        data=XML.SubElement(document,'sheetData')
        for n,fields in enumerate([headers]+rows,1):
            row=XML.SubElement(data,'row',r=str(n))
            for i,field in enumerate(fields):
                col=chr(65+i) if i<26 else 'A'+chr(i-26+65)
                numeric=headers==receipts.DETAILS and n>1 and col in ('C','AA','AB','AC')
                c=XML.SubElement(row,'c',r=col+str(n),t='n' if numeric else 'inlineStr')
                if formula and n==2 and col=='AC':
                    XML.SubElement(c,'f').text='1+1'
                if numeric:
                    XML.SubElement(c,'v').text=field
                else:
                    XML.SubElement(XML.SubElement(c,'is'),'t').text=field
        with ZipFile(path,'w') as z:
            z.writestr('xl/workbook.xml','<workbook/>')
            z.writestr('xl/worksheets/sheet1.xml',XML.tostring(document,encoding='utf-8'))

    def build(self,*,headers=None,items=None,formula=False):
        self.sheet(self.header,receipts.HEADERS,[self.head] if headers is None else headers)
        self.sheet(self.detail,receipts.DETAILS,[self.item] if items is None else items,formula)

    def publish(self):
        receipts.publish(self.header,self.detail,self.folder)

    def stats(self,*rows):
        return receipts.read(self.folder,dict(enumerate(rows)),self.refs)

    def test_zero_remainder_has_no_cost_and_projection_has_no_plaintext(self):
        self.assertIn(receipts.FILE,finance.INPUTS)
        self.assertEqual(self.stats(self.row),dict(state='missing'))
        originals=[p.read_bytes() for p in (self.header,self.detail)]
        self.publish()
        self.assertEqual([p.read_bytes() for p in (self.header,self.detail)],originals)
        report=self.stats(self.row)
        self.assertEqual(report['state'],'ready')
        self.assertEqual((report['matched'],report['requires_costing'],report['waiting']),(1,1,1))
        self.assertEqual((report['matched_zero'],report['matched_remaining_cents'],report['matched_positive']),(1,0,0))
        self.assertEqual((report['purchase_number_lines'],report['has_unit_price']),(0,False))
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode),0o600)
        for word in ['IN-001','测试渠道','测试公司','华东一仓','测试员工','洗面奶',*self.key[:2], 'supply','unit_cost']:
            self.assertNotIn(word,self.output.read_text()+json.dumps(report,ensure_ascii=False))
        self.output.chmod(0o644)
        self.assertEqual(self.stats(self.row),dict(state='invalid'))

    def test_partial_remainder_is_never_divided_into_a_price(self):
        self.item[26:29]=['1.0','1.0','19.95']
        self.build()
        self.publish()
        restored=self.stats(dict(self.row,unit='',barcode=''))
        self.assertEqual((restored['matched_positive'],restored['matched_remaining_cents'],restored['restored']),(1,1995,1))
        self.assertFalse(restored['has_unit_price'])
        self.refs.units[('0001','洗面奶','120g','00009','3')]={'件'}
        self.assertEqual(self.stats(dict(self.row,unit=''))['matched'],0)

    def test_receipt_candidates_require_consistent_line_and_suborder(self):
        self.publish()
        r=dict(self.row,line_id='L1',web_sub_order_no='W1')
        def result(line):
            return receipts.read(self.folder,{line:r},self.refs)
        self.assertEqual(result('L2')['conflicts'],1)
        self.refs.lines[self.key][0]['商品行 ID']='L2'
        self.assertEqual(result('L1')['conflicts'],1)
        self.refs.lines[self.key][0].update({'商品行 ID':'L1','网店子订单号':'W2'})
        self.assertEqual(result('L1')['conflicts'],1)
        self.refs.lines[self.key][0]['网店子订单号']='W1'
        self.assertEqual(result('L1')['matched'],1)

    def test_no_cross_order_or_variant_match(self):
        self.publish()
        for change in [dict(order_no='S-002'),dict(web_order_no='123456789001'),dict(sku='1'),
                       dict(warehouse_name='华东二仓'),dict(goods_name='其他产品'),dict(barcode='9'),
                       dict(spec='120ml'),dict(unit='箱'),dict(qty=1),dict(combo_sku='套装'),dict(gift=1),
                       dict(ordered_at='2020-12-04 00:00:00')]:
            self.assertEqual(self.stats(dict(self.row,**change))['matched'],0,change)
        self.assertEqual(self.stats(self.row,self.row)['ambiguous'],2)
        self.refs.lines[self.key][0]['销售渠道']='另一渠道'
        self.assertEqual(self.stats(self.row)['conflicts'],1)
        self.build(items=[self.item,self.item])
        self.publish()
        self.assertEqual(self.stats(self.row)['ambiguous'],1)

    def test_corrupt_master_or_detail_cannot_replace_cache(self):
        self.publish()
        before=self.output.read_bytes()
        for key,val in [(0,'wrong'),(2,'43000'),(5,'S-002'),(6,'wrong'),(10,'其他供方'),
                        (25,'1'),(26,'-1'),(28,'0.005'),(28,'NaN')]:
            item=self.item.copy()
            item[key]=val
            self.build(items=[item])
            with self.assertRaises(ValueError):self.publish()
        self.build(headers=[self.head,self.head])
        with self.assertRaises(ValueError):self.publish()
        self.build(formula=True)
        with self.assertRaises(ValueError):self.publish()
        self.assertEqual(self.output.read_bytes(),before)


if __name__=='__main__':
    unittest.main()
