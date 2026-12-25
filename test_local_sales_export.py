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
    header=['收货地址','手机']+list(source.FIELDS)+['备注']*10+list(extra)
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

    def test_reject_out_of_window(self):
        with TemporaryDirectory() as folder,self.assertRaisesRegex(ValueError,'超出所选范围'):
            sample(Path(folder)/'test.xlsx',{'下单时间':'45000'})
