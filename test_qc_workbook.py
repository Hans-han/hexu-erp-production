"""Synthetic XML only. No customer reports or external requests."""
import base64
from datetime import date
from io import BytesIO
import unittest
from zipfile import ZipFile

from qc_workbook import read_book


def make(*sheets,epoch=False):
    manifest=[]
    links=[]
    f=BytesIO()
    with ZipFile(f,'w') as z:
        for n,(name,xml,state) in enumerate(sheets):
            path=f'worksheets/sheet{n}.xml'
            manifest.append(f'<sheet name="{name}" r:id="id{n}" state="{state}"/>')
            links.append(f'<Relationship Type="excel/worksheet" Id="id{n}" Target="{path}"/>')
            z.writestr('xl/'+path,'<worksheet><sheetData>'+xml+'</sheetData></worksheet>')
        z.writestr('xl/workbook.xml',f'<workbook xmlns:r="relationships"><workbookPr date1904="{int(epoch)}"/><sheets>'+
                   ''.join(manifest)+'</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships>'+''.join(links)+'</Relationships>')
        z.writestr('xl/sharedStrings.xml','<sst><si><t>回款主体</t></si><si><t>品牌</t></si></sst>')
    return base64.b64encode(f.getvalue()).decode()


def monthly(month=6,epoch=False):
    serial=(date(2026,month,2)-date(1904,1,1) if epoch else date(2026,month,2)-date(1899,12,30)).days
    return f"""
    <row><c t="str"><v>无关信息</v></c></row>
    <row><c r="B2" t="s"><v>0</v></c><c t="s"><v>1</v></c><c t="str"><v>总计</v></c>
    <c t="str"><v>日均消耗</v></c><c t="str"><v>消耗差</v></c>
    <c><v>{serial}</v></c><c t="inlineStr"><is><t>{month}/1/26</t></is></c><c r="Z2"/></row>
    <row><c r="B3" t="str"><v>主体甲</v></c><c t="str"><v>品牌甲</v></c>
    <c><f>SUM(G3:H3)</f><v>78.00000000000001</v></c><c><f>AVERAGE(G3:H3)</f></c>
    <c r="H3"><v>7.8E+1</v></c></row>
    <row><c r="B4" t="str"><v>千川总计</v></c><c r="D4"><v>78</v></c>
    <c r="G4"><v>0</v></c><c r="H4"><f>SUM(H3:H3)</f><v>78</v></c></row>
    <row><c r="B5" t="str"><v>无关账户</v></c></row>"""


class MonthlyBook(unittest.TestCase):
    def test_visible_and_hidden(self):
        x=read_book(make(('账户','<row><c t="str"><v>账户名称</v></c></row>','visible'),
                         ('隐藏',monthly(5),'hidden'),('六月',monthly(),'visible'),('七月',monthly(7),'visible')))
        self.assertEqual((x['sheets'],x['skipped'],x['cached']),(['六月','七月'],1,4))
        lines=x['text'].splitlines()
        self.assertEqual(len(lines),6)
        self.assertEqual(lines[0].split('\t')[-2:],['2026-06-02','6/1/26'])
        self.assertEqual(lines[1],'主体甲\t品牌甲\t78.00\t\t\t\t78.00')
        self.assertEqual(lines[2],'千川总计\t\t78.00\t\t\t0.00\t78.00')
        for word in ('SUM','AVERAGE','无关','账户','2026-05'):
            self.assertNotIn(word,x['text'])

    def test_date1904(self):
        x=read_book(make(('月表',monthly(7,True),'visible'),epoch=True))
        self.assertIn('2026-07-02',x['text'])

    def test_bad_amount_and_uncalculated(self):
        for bad in ('','<v>78.555</v>'):
            xml=monthly().replace('<v>78.00000000000001</v>',bad)
            with self.assertRaisesRegex(ValueError,'缓存|保留到分'):
                read_book(make(('测试',xml,'visible')))

    def test_invalid_input(self):
        for bad in ('',123,'AAA!',make(('隐藏',monthly(),'veryHidden')),make(('甲','<row>','visible')),
                    make(('测试',monthly().replace('H3"><v>','J3"><v>'),'visible'))):
            with self.assertRaises(ValueError):
                read_book(bad)
