import io
import unittest
import zipfile
from decimal import Decimal
from xml.etree import ElementTree as ET

import tax_workbook as tax


def example(serial='00000000000000000001'):
    return dict(serial=serial, kind='专票', buyer='甲 <测试> & 合作', buyer_tax_id='012345678901234567',
                product='=1+2', code='0012345678901234567', unit='瓶', spec='100ml',
                quantity=3, price=Decimal('3.33333333'), amount=Decimal('10.00'), rate=Decimal('0.13'),
                purchase_total='内部金额不可见', supplier='隐藏供方', sku='内部SKU', note='内部备注')


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        return {name: book.read(name).decode() for name in book.namelist()}


def pack(parts):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as book:
        for name, xml in parts.items():
            book.writestr(name, xml)
    return data.getvalue()


def sheet(n):
    return f'xl/worksheets/sheet{n}.xml'


def cells(parts, n):
    root = ET.fromstring(parts[sheet(n)])
    return {c.get('r'): (c.get('t', 'n'), ''.join(c.itertext())) for c in root.iterfind('.//{*}c')}


class TaxWorkbookTests(unittest.TestCase):
    def test_general_ordinary_invoice_layout(self):
        sale = dict(example('00000000000000000003'), kind='普票', product='清洁用品')
        parts = unpack(tax.build([example(), sale], general=True))
        self.assertNotRegex(''.join(parts.values()), '仅供核对|隐藏供方|内部金额|内部SKU|内部备注|<f>')
        sheet_names = [s.get('name') for s in ET.fromstring(parts['xl/workbook.xml']).findall('.//{*}sheet')]
        self.assertEqual(sheet_names, ['1-发票基本信息', '2-发票明细信息', '3-特定业务信息', '4-附加要素信息'])
        basic, detail, specific, extra = [cells(parts, i) for i in range(1, 5)]
        self.assertEqual([basic[c+'3'][1] for c in 'ABCDEFG'],
                         ['发票流水号','发票类型','特定业务类型','是否含税','受票方自然人标识','购买方名称','购买方纳税人识别号'])
        self.assertEqual([detail[c+'3'][1] for c in 'ABCDEFGHIJKL'],
                         ['发票流水号','项目名称','商品和服务税收编码','规格型号','单位','数量','单价','金额',
                          '税率','折扣金额','是否使用优惠政策','优惠政策类型'])
        self.assertEqual([basic[c+'5'][1] for c in 'ABDE'], [sale['serial'],'普通发票','是','否'])
        self.assertEqual([detail[c+'5'][1] for c in 'ABCIK'],
                         [sale['serial'], sale['product'], sale['code'], '0.13', '否'])
        self.assertEqual(specific['A4'][1], '发票流水号')
        self.assertNotIn('A5', specific)
        self.assertEqual([extra[c+'3'][1] for c in 'ABCD'], ['发票流水号','附加要素名称','数据类型','附加要素内容'])
        self.assertNotIn('A4', extra)
        for invalid in (dict(template=tax.build([]), general=True), dict(general='yes')):
            with self.assertRaises(ValueError):
                tax.build([example()], **invalid)

    def test_reordered_tabs_and_headers(self):
        parts = unpack(tax.build([], general=True))
        manifest = ET.fromstring(parts['xl/workbook.xml'])
        sheets = manifest.find('{*}sheets')
        sheets[0].set('name', '０１．发票基本信息')
        sheets[1].set('name', '发票明细信息')
        sheets[:] = [sheets[i] for i in (2, 1, 3, 0)]
        parts['xl/workbook.xml'] = ET.tostring(manifest, encoding='unicode')
        parts[sheet(1)] = parts[sheet(1)].replace('购买方纳税人识别号', '＊购买方纳税人识别号（统一社会信用代码）')
        parts[sheet(2)] = (parts[sheet(2)].replace('税率</t>', '含税金额（元）</t>')
                           .replace('>金额</t>', '>税率／征收率（必填）</t>')
                           .replace('商品和服务税收编码', '商品与服务税收分类编码'))
        out = unpack(tax.build([example()], pack(parts)))
        self.assertEqual(cells(out, 1)['G4'][1], example()['buyer_tax_id'])
        detail = cells(out, 2)
        self.assertEqual(detail['C4'][1], example()['code'])
        self.assertEqual(detail['H4'][1], '0.13')
        self.assertEqual(detail['I4'][1], '10.00')
        sheets[0].set('name', '1-发票基本信息')
        parts['xl/workbook.xml'] = ET.tostring(manifest, encoding='unicode')
        with self.assertRaises(ValueError):
            tax.build([example()], pack(parts))

    def test_kind_specific_requirements_and_ambiguous_fields(self):
        parts = unpack(tax.build([]))
        first, second = parts[sheet(1)], parts[sheet(2)]
        parts[sheet(1)] = first.replace('<c r="A2"/>', '<c r="K2" t="str"><v>专票必填（限100字符）</v></c>')
        with self.assertRaisesRegex(ValueError, '购买方地址'):
            tax.build([example()], pack(parts))
        self.assertTrue(tax.build([dict(example(), kind='普票')], pack(parts)))
        parts[sheet(1)] = first
        for label, alternative in [('金额','不含税金额'), ('税率','税率（%）'), ('折扣金额','含税金额'),
                                   ('<c r="A2"/>','<c r="D2" t="str"><v>非必填（限３个字符）</v></c>')]:
            parts[sheet(2)] = second.replace(label, alternative)
            with self.subTest(header=alternative), self.assertRaises(ValueError):
                tax.build([example()], pack(parts))

    def test_reference_includes_mark_and_only_authorized_columns(self):
        second = dict(example('00000000000000000002'), kind='普票', product='山茶油')
        parts = unpack(tax.build([example(), second]))
        for xml in parts.values():
            ET.fromstring(xml)
        for i in range(1, 5):
            self.assertIn('仅供核对', parts[sheet(i)])
        self.assertNotRegex(''.join(parts.values()), '隐藏供方|内部金额|内部SKU|内部备注|<f>')
        basic, detail = cells(parts, 1), cells(parts, 2)
        for n, kind in enumerate(('增值税专用发票', '普通发票'), 4):
            self.assertEqual(basic['B'+str(n)], ('inlineStr', kind))
            self.assertEqual(basic['D'+str(n)], ('inlineStr', '是'))
            self.assertEqual(basic['E'+str(n)], ('inlineStr', '否'))
            self.assertEqual(basic['F'+str(n)], ('inlineStr', example()['buyer']))
            self.assertEqual(basic['G'+str(n)], ('inlineStr', example()['buyer_tax_id']))
            self.assertEqual(basic['A'+str(n)], detail['A'+str(n)])
        self.assertEqual(detail['A4'], ('inlineStr', example()['serial']))
        self.assertEqual(detail['B4'], ('inlineStr', '=1+2'))
        self.assertEqual(detail['C4'], ('inlineStr', example()['code']))
        self.assertEqual(detail['D4'], ('inlineStr', '100ml'))
        self.assertEqual(detail['E4'], ('inlineStr', '瓶'))
        self.assertEqual(detail['F4'], ('inlineStr', '3'))
        self.assertEqual(detail['G4'], ('inlineStr', '3.33333333'))
        self.assertEqual(detail['H4'], ('inlineStr', '10.00'))
        self.assertEqual(detail['I4'], ('inlineStr', '0.13'))
        self.assertEqual(detail['K4'], ('inlineStr', '否'))

    def test_real_column_positions_shared_strings_and_different_header_rows(self):
        parts = unpack(tax.build([]))
        parts['xl/workbook.xml'] = parts['xl/workbook.xml'].replace('4-附加要素信息', '4-附加票据信息')
        parts['xl/_rels/workbook.xml.rels'] = parts['xl/_rels/workbook.xml.rels'].replace(
            'Target="worksheets/', 'Target="/xl/worksheets/')
        # Dynamic workbook: old front matter and metadata are dropped, column order is retained.
        parts['xl/sharedStrings.xml'] = '<sst><si><r><t>购买方</t></r><r><t>纳税人名称</t></r></si></sst>'
        parts['docProps/core.xml'] = '<metadata>内部测试备注</metadata>'
        parts[sheet(1)] = '''<worksheet><sheetData>
        <row r="1"><c r="A1" t="inlineStr"><is><t>发票流水号</t></is></c></row>
        <row r="2"><c r="A2" t="inlineStr"><is><t>填表说明仅内部可读，发票流水号</t></is></c></row>
        <row r="4"><c r="A4" t="inlineStr"><is><t>必填（限100字符）</t></is></c></row>
        <row r="5"><c r="A5" t="s"><v>0</v></c>
        <c r="B5" t="str"><v>发票流水号</v></c>
        <c r="C5" t="str"><v>是否含税</v></c>
        <c r="D5" t="str"><v>发票类型</v></c>
        <c r="E5" t="str"><v>购方纳税人识别号</v></c></row>
        <row r="6"><c r="A6" s="1"/></row></sheetData></worksheet>'''
        parts[sheet(2)] = parts[sheet(2)].replace('商品和服务税收编码', '商品与服务税收分类编码')
        out = unpack(tax.build([example()], pack(parts)))
        self.assertNotRegex(''.join(out.values()), '仅供核对|仅内部可读|内部测试备注')
        self.assertIn('4-附加票据信息', out['xl/workbook.xml'])
        basic = cells(out, 1)
        self.assertEqual(basic['A5'][1], '购买方纳税人名称')
        self.assertEqual(basic['A6'][1], example()['buyer'])
        self.assertEqual(basic['B6'][1], example()['serial'])
        self.assertEqual(basic['C6'][1], '是')
        self.assertEqual(basic['E6'][1], example()['buyer_tax_id'])
        self.assertEqual(cells(out, 2)['C4'][1], example()['code'])

    def test_template_fail_closed(self):
        raw = tax.build([])
        self.assertNotIn('仅供核对', unpack(raw)[sheet(1)])
        with self.assertRaisesRegex(ValueError, '参考样表'):
            tax.build([example()], tax.build([example()]))
        for template in (b'', b'PK', b'a'*(tax.MAX_BYTES+1), tax.build([example()])):
            with self.assertRaises(ValueError):
                tax.build([example()], template)
        before = unpack(raw)
        for filename, a, b in (
            (sheet(2), '税率', '其他'),
            (sheet(1), '购买方名称', '发票流水号'),
            (sheet(1), '<c r="A2"/>', '<c r="C2" t="str"><v>必填（限10字符）</v></c>'),
            (sheet(1), '<row r="1"', '<row hidden="1" r="1"'),
            (sheet(2), '<col min="1"', '<col hidden="true" min="1"'),
            (sheet(1), '<c r="A2"/>', '<c r="A2"><f>1+1</f><v>2</v></c>'),
            (sheet(4), '</sheetData>', '<row r="4"><c r="A4"><v>1</v></c></row></sheetData>'),
            (sheet(1), 'r="A3"', 'r="A4"'),
            ('xl/workbook.xml', '<sheets>', '<sheets><sheet name="5-隐藏"/>'),
            ('xl/workbook.xml', 'sheetId="2"', 'sheetId="2" state="veryHidden"'),
            ('xl/workbook.xml', '<workbook', '<!DOCTYPE fa [<!ENTITY p "text">]><workbook'),
            ('xl/_rels/workbook.xml.rels', 'Id="rId1"', 'Id="rId1" TargetMode="External"'),
            ('[Content_Types].xml', 'spreadsheetml.sheet.main', 'sheet.macroEnabled.main'),
        ):
            with self.subTest(file=filename, replacement=b):
                self.assertIn(a, before[filename])
                altered = {**before, filename: before[filename].replace(a, b)}
                with self.assertRaises(ValueError):
                    tax.build([example()], pack(altered))
        for part in ('xl/vbaProject.bin', 'xl/externalLinks/externalLink1.xml', 'xl/worksheets/sheet8.xml'):
            with self.assertRaises(ValueError):
                tax.build([example()], pack({**before, part:'<part/>'}))

    def test_template_specific_required_fields(self):
        parts = unpack(tax.build([]))
        parts[sheet(2)] = parts[sheet(2)].replace('<c r="A2"/>', '<c r="D2" t="str"><v>必填</v></c>')
        raw = pack(parts)
        with self.assertRaisesRegex(ValueError, '规格型号'):
            tax.build([dict(example(), spec='')], raw)
        self.assertEqual(cells(unpack(tax.build([example()], raw)), 2)['D4'][1], '100ml')

    def test_draft_only_relaxes_missing_detail_code_in_mandatory_template(self):
        parts = unpack(tax.build([]))
        parts[sheet(2)] = parts[sheet(2)].replace('商品和服务税收编码', '＊税收分类编码')
        sample = example()
        del sample['code']
        marked = unpack(tax.build([sample], pack(parts)))
        detail = cells(marked, 2)
        self.assertIn('待补码草稿', detail['A1'][1])
        self.assertEqual(detail['C3'][1], '＊税收分类编码')
        self.assertEqual(detail['C4'][1], '')
        self.assertEqual(detail['D4'][1], '100ml')
        cell = ET.fromstring(marked[sheet(2)]).find(".//{*}c[@r='C4']")
        self.assertEqual(len(cell), 0)
        styles = ET.fromstring(marked['xl/styles.xml']).find('{*}cellXfs')
        self.assertEqual(styles[int(cell.get('s'))].get('numFmtId'), '49')
        with self.assertRaisesRegex(ValueError, '草稿'):
            tax.build([example()], pack(marked))
        parts[sheet(2)] = parts[sheet(2)].replace('规格型号', '规格型号（必填）')
        with self.assertRaisesRegex(ValueError, '规格型号'):
            tax.build([dict(sample,spec='')], pack(parts))
        for value in (None, '0'*19, '9'*19, '1'*18, 'a'*19, 1, False, ' '):
            with self.subTest(code=value), self.assertRaises(ValueError):
                tax.build([dict(sample,code=value)], pack(parts))

    def test_draft_does_not_move_a_first_row_header(self):
        parts = unpack(tax.build([]))
        original = ET.fromstring(parts[sheet(2)])
        rows = original.find('{*}sheetData')
        rows[:] = [rows[-1]]
        rows[0].set('r', '1')
        for cell in rows[0]:
            cell.set('r', cell.get('r')[:-1]+'1')
        parts[sheet(2)] = ET.tostring(original, encoding='unicode')
        result = unpack(tax.build([dict(example(),code='')], pack(parts)))
        self.assertIn('待补码草稿', result[sheet(2)])
        detail = cells(result, 2)
        self.assertEqual(detail['A1'][1], '发票流水号')
        self.assertEqual(detail['A2'][1], example()['serial'])
        self.assertEqual(detail['C2'][1], '')

    def test_incompatible_line_values(self):
        for bad in [dict(rate=Decimal(13)), dict(code='1'), dict(kind='特种票'), dict(buyer_tax_id=''),
                    dict(serial='01'), dict(quantity=0), dict(product='名称\x01字'), dict(amount=Decimal('9.98'))]:
            with self.subTest(fields=bad), self.assertRaises(ValueError):
                tax.build([dict(example(), **bad)])
        with self.assertRaisesRegex(ValueError, '流水号'):
            tax.build([example(), example()])
