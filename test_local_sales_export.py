"""Regression checks for optional Jackyun export columns. Never use actual customer records."""
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from qa import month_export as source


def address(i):
    return (chr(64+i//26) if i>=26 else '')+chr(65+i%26)


def sample(path,extra):
    day=datetime(2025,2,1)
    first=(day-datetime(1899,12,30)).days
    header=['收货地址','手机']+list(source.FIELDS)+['备注']*10+[name for name in extra if name not in source.FIELDS]
    data={'收货地址':'private', '手机':'private','订单编号':'T001','网店订单号':'000001','订单状态':'已完成',
          '货品编号':'1','货品名称':'测试商品','数量':'1','金额':'10','单价':'10','应收合计':'10',
          '发货时间':str(first+0.75), '付款时间':str(first+0.5),**extra}
    xml=ET.Element('worksheet',xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main')
    table=ET.SubElement(xml,'sheetData')
    for n,vals in enumerate([header,[data.get(k,'') for k in header]],start=1):
        row=ET.SubElement(table,'row')
        for i,val in enumerate(vals):
            if n>1 and not val:continue
            ET.SubElement(ET.SubElement(row,'c',r=address(i)+str(n)),'v').text=val
    with ZipFile(path,'w') as book:
        book.writestr('xl/worksheets/sheet1.xml',ET.tostring(xml))
    return source.parse(path,str(day),str(day+timedelta(days=29)),path.parent)


class SalesExport(unittest.TestCase):
    def test_partial_columns_do_not_convert_payment_or_shipment_to_order_time(self):
        with TemporaryDirectory() as folder:
            parsed=sample(Path(folder)/'test.xlsx',{'付款时间':'45689.5'})
            self.assertEqual(parsed['rows'][0]['ordered_at'],'')
            self.assertEqual(parsed['deliveries'][0]['signed_at'],'')
            self.assertNotIn('private',str(parsed))

    def test_added_columns_and_leading_zero(self):
        with TemporaryDirectory() as folder:
            day=(datetime(2025,2,1)-datetime(1899,12,30)).days
            result=sample(Path(folder)/'test.xlsx',{'下单时间':str(day+0.25),'签收时间':str(day+1),
                '审核时间':str(day+0.5),'审核状态':'处理完成','物流状态':'未开通物流轨迹'})
            row,=result['rows']
            delivery,=result['deliveries']
            self.assertEqual(row['web_order_no'],'000001')
            self.assertEqual(row['ordered_at'],'2025-02-01 06:00:00')
            self.assertEqual(delivery['signed_at'],'2025-02-02 00:00:00')
            self.assertEqual(delivery['audited_at'],'2025-02-01 12:00:00')
            self.assertEqual(delivery['source_logistics'],'未开通物流轨迹')
            self.assertNotIn('private',str(result))

    def test_no_transfer_of_customer_or_id_across_variants(self):
        from unittest.mock import patch
        from qa.order_line_identity import Index
        with TemporaryDirectory() as folder:
            file=Path(folder)/'sales.xlsx'
            fields={'规格':'20ml','网店子订单号':'1001','货品条码':'0123','单位':'瓶','赠品':'否'}
            raw=sample(file,fields)['rows'][0]
            old=dict(raw,ordered_at='2025-02-04 10:52:59',source_client='甲公司',line_id='JKY-'+'1'*64)
            with patch.object(source,'known',return_value=(Index([old]),{})):
                valid=sample(file,{**fields,'商品行 ID':old['line_id']})['rows'][0]
                self.assertEqual((valid['source_client'],valid['line_id']),('甲公司',old['line_id']))
                for changed in (dict(规格='30ml'),dict(网店子订单号='1002'),dict(货品条码='0124'),
                                dict(单位='盒'),dict(网店订单号=''),dict(赠品='是')):
                    fresh=sample(file,{**fields,**changed})['rows'][0]
                    self.assertNotEqual(fresh['line_id'],old['line_id'])
                    self.assertFalse(fresh.get('source_client'))
                    with self.assertRaises(ValueError):
                        sample(file,{**fields,**changed,'商品行 ID':old['line_id']})

    def test_no_disambiguation_by_amount_or_row_position(self):
        from qa.order_line_identity import Index
        row=dict(order_no='S1',web_order_no='W1',sku='S',goods_name='商品',spec='10g',
                 qty=1,sale_cents=9900,gift=0)
        first=dict(row,line_id='first',web_sub_order_no='01')
        second=dict(row,line_id='second',web_sub_order_no='02',sale_cents=10000)
        for items in ([first,second],[second,first]):
            index=Index(items)
            self.assertIsNone(index.resolve(row))
            self.assertIs(index.resolve(dict(row,web_sub_order_no='01')),first)
            self.assertIs(index.resolve(row,'first'),first)
            with self.assertRaises(ValueError):
                index.resolve(row,'second')
        self.assertIsNone(Index([first,dict(second,web_sub_order_no='')]).resolve(dict(row,web_sub_order_no='01')))

    def test_reject_out_of_window(self):
        with TemporaryDirectory() as folder,self.assertRaisesRegex(ValueError,'超出所选范围'):
            sample(Path(folder)/'test.xlsx',{'下单时间':'45000'})
