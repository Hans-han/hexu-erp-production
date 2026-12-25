"""Offline invoice-name spreadsheet fixtures."""
import io
import unittest
import zipfile

import jobs
from invoice_import import MAX_BYTES, parse_file


def excel(data):
    return parse_file('品名.XLSX', data)


class ImportNames(unittest.TestCase):
    def test_csv(self):
        for charset in ('gb18030', 'utf-8-sig'):
            data = '十二月开票清单\n货主名称,商品名称,SKU 编码,金额\n甲,"洗面奶,100g",0012,35.5\n'.encode(charset)
            self.assertEqual(parse_file('工作表.CSV',data), [
                dict(row=3, owner='甲', name='洗面奶,100g', sku='0012')])

    def test_minimal(self):
        self.assertEqual(parse_file('1.csv','品名\n\n香皂'.encode()),
                         [dict(row=3, name='香皂', sku='', owner='')])
        self.assertEqual(excel(jobs.xlsx(['货号','产品名称'],[['003','香皂 & 护肤']])) ,
                         [dict(row=2,name='香皂 & 护肤',sku='003',owner='')])

    def test_workbook(self):
        buf = io.BytesIO()
        ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
        with zipfile.ZipFile(buf,'w') as f:
            f.writestr('xl/workbook.xml',f'<workbook xmlns="{ns}" xmlns:r="urn:r"><sheets><sheet r:id="one" state="hidden"/><sheet r:id="two"/></sheets></workbook>')
            f.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="two" Target="/xl/worksheets/sheet7.xml" Type="x/worksheet"/></Relationships>')
            f.writestr('xl/sharedStrings.xml',f'<sst xmlns="{ns}"><si><t>发票品名</t></si><si><r><t>茶</t></r><r><t>叶</t></r><rPh><t>cha</t></rPh></si></sst>')
            f.writestr('xl/styles.xml',f'<styleSheet xmlns="{ns}"><numFmts><numFmt numFmtId="166" formatCode="00000"/></numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="166"/></cellXfs></styleSheet>')
            f.writestr('xl/worksheets/sheet7.xml',f"""<worksheet xmlns="{ns}"><sheetData>
             <row r="2"><c r="B2" t="s"><v>0</v></c><c r="AA2" t="str"><v>SKU</v></c></row>
             <row r="6"><c r="B6" t="s"><v>1</v></c><c r="C6"><f>SUM(A2)</f></c><c r="AA6" s="1"><v>7.0</v></c></row>
             </sheetData></worksheet>""")
        self.assertEqual(excel(buf.getvalue()), [dict(row=6,name='茶叶',sku='00007',owner='')])

    def test_limits(self):
        header = '商品名\n'.encode()
        self.assertEqual(len(parse_file('1.csv',header+b'a\n'*1000)),1000)
        for data, message in [(header+b'a\n'*1001,'1000'), (b' '* (MAX_BYTES+1),'3 MB'),
                              ('品名,品名\nA,B'.encode(),'重复'), ('货号,品名\n12,'.encode(),'第 2 行'),
                              ('品名,sku\na,1.2E+12'.encode(),'科学计数法'), (header,'未找到'),
                              (b'x,y','设置'), (b'','为空')]:
            with self.assertRaisesRegex(ValueError,message):
                parse_file('表.csv',data)
        with self.assertRaisesRegex(ValueError,'第 2 行'):
            excel(jobs.xlsx(['SKU','商品名'], [[1234567890123456,'某商品']]))
        with self.assertRaisesRegex(ValueError,'Excel'):
            excel(b'no workbook')
        with self.assertRaisesRegex(ValueError,'仅支持'):
            parse_file('1.xls',b'x')

    def test_headerless_or_labelled_ab_and_legacy(self):
        x=jobs.xlsx(['别名1','全称1'],[['别名2','全称2']])
        self.assertEqual([(r['name'],r['stock_name']) for r in parse_file('ab.xlsx',x,no_header=True)],
                         [('别名1','全称1'),('别名2','全称2')])
        text='上家发票品名,吉客云商品名称\n代号,清洁乳'.encode()
        self.assertEqual(parse_file('t.csv',text)[0]['stock_name'],'清洁乳')
        self.assertEqual(excel(jobs.xlsx(['发票品名','商品名称'],[['代号','乳液']]))[0]['stock_name'],'乳液')
        with self.assertRaisesRegex(ValueError,'多个'):
            excel(jobs.xlsx(['发票品名','吉客云库存名称','库存全称'],[['别名','甲','乙']]))
