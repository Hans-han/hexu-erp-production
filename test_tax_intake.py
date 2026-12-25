"""Synthetic attachments and notes. Nothing is written to the ERP ledger."""
import base64
import io
from itertools import permutations
import unittest
import zipfile

import jobs
import tax_intake as intake
import tax_workbook


CODE = '0001112223334445556'


def attachment(raw, name='虚拟资料.xlsx'):
    return dict(name=name, content=base64.b64encode(raw).decode())


def change(raw, changes):
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(result,'w') as book:
        for part in source.namelist():
            value = source.read(part)
            for key, old, new in changes:
                if key == part:
                    assert old in value
                    value = value.replace(old,new)
            book.writestr(part,value)
    return result.getvalue()


class Intake(unittest.TestCase):
    def test_header_and_order_do_not_decide_meaning(self):
        fields = [('计量单位','瓶'),('商品和服务税收分类编码',CODE),('货号','AA-120'),('税率（%）','13%')]
        for ordered in permutations(fields):
            headings, values = zip(*ordered)
            text = '\t'.join(headings)+'\n'+'\t'.join(values)
            self.assertEqual(intake.parse(dict(text=text)), [dict(source='粘贴第2行',issues=[],
                fields=dict(unit='瓶',code=CODE,sku='AA-120',rate='13%'))])

    def test_chat_vertical_and_inline(self):
        for s in ('单位 件　税率 13%　税收分类编码 '+CODE+'\nSKU AA-120\n销方名称 模拟销方有限公司',
                  '税率13%单位件税收分类编码'+CODE+'SKU:AA-120销方：模拟销方有限公司',
                  '单位\t件\t税率\t13%\nSKU\tAA-120\n销方\t模拟销方有限公司\n税收编码\t'+CODE,
                  '销方：模拟销方有限公司；SKU AA-120，13%，单位件，税收分类编码 '+CODE):
            self.assertEqual(intake.parse(dict(text=s)), [dict(source='粘贴第1行', issues=[],
                fields=dict(unit='件',code=CODE,sku='AA-120',rate='13%',seller='模拟销方有限公司'))])

    def test_separate_records_no_positional_carry(self):
        notes = ('税率13%\n订单号 X-03\nSKU AB-1\n\n'
                 '单位：瓶，订单号 X-04，SKU AB-2\n订单号 X-05 专票 3件 6%\n'
                 '购买方税号：TEST00000000000001，购方：模拟甲公司\n价税合计：￥2,340.00元，单价 780 元')
        first, second, third = intake.parse(dict(text=notes))
        self.assertEqual(first['fields'],dict(order='X-03',sku='AB-1',rate='13%'))
        self.assertEqual(second['fields'],dict(order='X-04',sku='AB-2',unit='瓶'))
        self.assertEqual(second['source'],'粘贴第5行')
        self.assertEqual(third['fields'],dict(order='X-05',buyer='模拟甲公司',tax_id='TEST00000000000001',
             kind='专票',quantity='3',unit='件',rate='6%',amount='2340.00',price='780'))
        self.assertFalse(third['issues'])

    def test_conflicts_and_unknowns_not_silent(self):
        for s in ('SKU AA 税率13% 税率6%', 'SKU,税率,税点\n001,13%,6%',
                  '抬头:乙方\n购买方:甲方', '备注：不清楚', '销方税号：TEST00000000000001',
                  'SKU,税率,是否含税\n001,13%,否', 'SKU,单位\n001,=A1+B2'):
            with self.subTest(s=s):
                row, = intake.parse(dict(text=s))
                self.assertTrue(row['issues'])
                self.assertNotIn('tax_id',row['fields'])

    def test_multi_file_multisheet(self):
        # Use the two data sheets in a synthetic tax layout, in addition to two CSV encodings.
        basic = '<row r="4"><c r="A4" t="inlineStr"><is><t>001</t></is></c><c r="F4" t="inlineStr"><is><t>买方甲</t></is></c></row>'
        detail = '<row r="4"><c r="A4" t="inlineStr"><is><t>001</t></is></c><c r="C4" t="inlineStr"><is><t>'+CODE+'</t></is></c><c r="I4"><v>0.13</v></c></row>'
        data = change(tax_workbook.build([]),[
            ('xl/worksheets/sheet1.xml',b'</sheetData>',(basic+'</sheetData>').encode()),
            ('xl/worksheets/sheet2.xml',b'</sheetData>',(detail+'</sheetData>').encode())])
        parts = intake.parse(dict(text='销方：模拟甲',files=[
            attachment(data),
            attachment('发票流水号,库存品名\n001,商品A'.encode('gb18030'),'示例A.csv'),
            attachment('数量,销售订单号,规格型号\n3,002,30ml'.encode('utf-8-sig'),'示例B.csv')]))
        self.assertEqual([p['fields'] for p in parts], [
            dict(seller='模拟甲'),dict(serial='001',buyer='买方甲'),dict(serial='001',code=CODE,rate='0.13'),
            dict(serial='001',product='商品A'),dict(quantity='3',order='002',spec='30ml')])
        self.assertIn('发票明细信息',parts[2]['source'])
        self.assertIn('示例B.csv',parts[4]['source'])
        self.assertFalse(any(p['issues'] for p in parts))

    def test_reject_invalid_digits_and_active_content(self):
        header=['订单号','税收编码','单价','税率']
        base=jobs.xlsx(header,[['001',CODE,26,0.13]])
        result,=intake.parse(dict(files=[attachment(base)]))
        self.assertEqual(result['fields'], dict(order='001',code=CODE,price='26',rate='0.13'))
        for book in (
            change(base,[('xl/worksheets/sheet1.xml',b'<v>26',b'<f>5+21</f><v>26')]),
            change(base,[('xl/workbook.xml',b'<sheet ',b'<sheet state="hidden" ')]),
            change(base,[('xl/_rels/workbook.xml.rels',b'Target=',b'TargetMode="External" Target=')]),
            jobs.xlsx(header,[['001',1234567890123456789,26,0.13]]),
            jobs.xlsx(header,[[1234,CODE,26,0.13]]),
            b'malformed'):
            with self.assertRaises(ValueError):
                intake.parse(dict(files=[attachment(book)]))
        with self.assertRaises(ValueError):
            intake.parse(dict(text='SKU,税收编码\nAA,1.23E+18'))

    def test_known_exact_identity_and_free_phrases(self):
        known = dict(order=['SIM-0003','ORDER-12'],sku=['AA-120','SKU-2'],product=['氨基酸洁面乳'],
                     buyer=['模拟甲'],tax_id=['TEST00000000000001'])
        samples = {
            '麻烦开专票，AA-120 3支，含税78元，税率13%，订单 SIM-0003':
                dict(kind='专票',sku='AA-120',quantity='3',unit='支',amount='78',rate='13%',order='SIM-0003'),
            'SIM-0003，3件，13%，AA-120，开专票':
                dict(order='SIM-0003',quantity='3',unit='件',rate='13%',sku='AA-120',kind='专票'),
            'ORDER-12 SKU-2 氨基酸洁面乳，模拟甲，TEST00000000000001':
                dict(order='ORDER-12',sku='SKU-2',product='氨基酸洁面乳', buyer='模拟甲',tax_id='TEST00000000000001'),
            '订单号：AA-120，SKU：SIM-0003，销方：模拟甲':
                dict(order='AA-120',sku='SIM-0003',seller='模拟甲'),
        }
        for fragment, fields in samples.items():
            row, = intake.parse(dict(text=fragment),known=known)
            self.assertEqual(row,dict(source='粘贴第1行',fields=fields,issues=[]))
        for fragment in ('AA-1200','XAA-120','TEST00000000000001X','上家 模拟甲'):
            row, = intake.parse(dict(text=fragment),known=known)
            self.assertTrue(row['issues'])
            self.assertFalse(row['fields'])
        known['order'].append('AA-120')
        row, = intake.parse(dict(text='AA-120 3件'), known=known)
        self.assertTrue(row['issues'])
        self.assertNotIn('sku',row['fields'])
        self.assertNotIn('order',row['fields'])

    def test_input_limits(self):
        for data in ({}, {'text':1}, {'text':'1'*30001}, {'files':[{}]*6},
                     {'files':[dict(name='资料.xlsx',content='/*')]},
                     {'files':[attachment(b'x','资料.xls')]},
                     {'files':[attachment(b'x'*(intake.MAX_BYTES+1),'资料.csv')]},
                     {'text':'SKU,税率\n'+'AA,13%\n'*501}):
            with self.assertRaises(ValueError):
                intake.parse(data)
