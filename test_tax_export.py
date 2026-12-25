"""Exercise the tax upload file from authenticated, isolated ERP requests."""
import base64
from decimal import Decimal
import io
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import zipfile

import staff_modules
import tax_export
import tax_workbook
import test_invoice_export as internal
import test_sales_finance as fixture


class TaxExport(unittest.TestCase):
    def setUp(self):
        self.book = internal.Workbook()
        self.addCleanup(self.book.doCleanups)
        self.book.setUp()
        self.f = self.book.f
        self.f.sale('title', title='模拟企业购买方', tax='TEST'+'1'*14)

    def payload(self, *ids, **changes):
        f = self.f
        entries = [dict(line_id=f.source[i]['line_id'], code='1'*19, unit='件', rate='13',
                        spec='30ml') for i in (ids or (0,))]
        return dict(dict(action='tax_export', version=f.fin.call(fixture.SALES)['version'],
                         seller='模拟销售方', confirmed=True, mode='reference', template='',
                         entries=entries), **changes)

    def send(self, data, expected=200, who=None):
        return (who or self.f.fin).call(fixture.SALES, data, expected=expected)

    def ready(self):
        self.book.apply(title_id=2)
        self.f.confirm(self.f.groups()['in'])

    def test_both_kinds_serial_amount_and_handoff(self):
        self.book.apply(title_id=2)
        self.book.apply(1, title_id=2, kind='普票')
        self.f.confirm(self.f.groups()['in'])
        req = self.payload(0, 1)
        first = self.send(req)
        self.assertIn('仅供核对', first['filename'])
        self.assertEqual(first['total_cents'], 15600)
        self.assertEqual(first['serials'], self.send(req)['serials'])
        self.assertEqual(len(set(first['serials'])), 2)
        blank = base64.b64encode(tax_workbook.build([])).decode()
        other = self.send(self.payload(1, 0, mode='template', template=blank))
        self.assertEqual(other['serials'], first['serials'][::-1])
        self.assertEqual(req['version'], self.payload()['version'])
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(other['content']))) as book:
            def records(n):
                root = ET.fromstring(book.read('xl/worksheets/sheet%d.xml' % n))
                self.assertFalse(root.findall('.//{*}f'))
                return [[''.join(c.itertext()) for c in row] for row in root.findall('.//{*}row')][-2:]
            basic, detail = records(1), records(2)
            for sheet in (basic, detail):
                self.assertEqual([r[0] for r in sheet], other['serials'])
            self.assertEqual([r[1] for r in basic], ['普通发票', '增值税专用发票'])
            self.assertIn('TEST'+'1'*14, basic[0])
            self.assertEqual(detail[0][1:9], ['商品2','1'*19,'30ml','件','3','26','78.00','0.13'])
        self.send(self.payload(mode='template', template=first['content']), 400)
        self.f.sale('invoice_handoff', reference=first['serials'][0], evidence='交接存档', confirmed=True)
        self.send(req, 400)
        self.send(self.payload(1, 0), 400)
        self.assertEqual(self.send(self.payload(1))['serials'], first['serials'][1:])

    def test_missing_classification_returns_only_a_draft(self):
        self.book.apply(title_id=2)
        self.book.apply(1, title_id=2, kind='普票')
        self.f.confirm(self.f.groups()['in'])
        blank = base64.b64encode(tax_workbook.build([])).decode()
        complete = self.send(self.payload(0,1))
        self.assertIs(complete['draft'], False)
        self.assertEqual(complete['missing_codes'], 0)
        self.assertNotIn('草稿', complete['filename'])
        for mode in ('general','template','reference'):
            with self.subTest(mode=mode):
                req = self.payload(0,1,mode=mode,template=blank if mode == 'template' else '')
                del req['entries'][0]['code']
                req['entries'][1]['code'] = '0012345678901234567'
                result = self.send(req)
                self.assertIs(result['draft'], True)
                self.assertEqual(result['missing_codes'], 1)
                self.assertIn('待补码草稿', result['filename'])
                self.assertEqual(result['serials'], complete['serials'])
                self.assertEqual(result['total_cents'], 15600)
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(result['content']))) as book:
                    sheet = ET.fromstring(book.read('xl/worksheets/sheet2.xml'))
                    by_cell = {c.get('r'): ''.join(c.itertext()) for c in sheet.findall('.//{*}c')}
                    self.assertIn('待补码草稿', by_cell['A1'])
                    self.assertEqual(by_cell['C4'], '')
                    self.assertEqual(by_cell['C5'], '0012345678901234567')
                    self.assertEqual(by_cell['H4'], '78.00')
                req['entries'][1]['code'] = ''
                self.assertEqual(self.send(req)['missing_codes'], 2)
                self.assertEqual(self.payload()['version'], req['version'])
        self.assertEqual(self.send(self.payload(0,1))['serials'], complete['serials'])

    def test_optional_exact_catalogue_lookup(self):
        key = ('SKU1','商品1','30ml')
        catalog = {key: '0012345678901234567'}
        self.assertEqual(tax_export.resolve_tax_code(*key), '')
        self.assertEqual(tax_export.resolve_tax_code(*key, catalog=catalog), catalog[key])
        self.assertEqual(tax_export.resolve_tax_code('SKU1','商品1','50ml',catalog=catalog), '')
        self.assertEqual(tax_export.resolve_tax_code(*key, '2'*19, catalog=catalog), '2'*19)
        with self.assertRaises(ValueError):
            tax_export.resolve_tax_code(*key, catalog={key:'9'*19})

    def test_only_reviewed_downstream_data(self):
        product = dict(sku='JKY:1:12',code='SKU1',barcode='1001',name='库存商品名',owner='厂',spec='30ml')
        with patch('invoice_match.catalog',return_value=[product]):
            self.f.sale('alias_review', product=product, supplier='上家甲', incoming='进项品名',
                        ledger='台账品名', outgoing='下游专用品名',reason='核对合同和条码',confirmed=True)
            self.book.apply(title_id=2, incoming='进项品名', name='下游专用品名')
            self.f.confirm(self.f.groups()['in'])
            file = self.send(self.payload())
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(file['content']))) as book:
            xml = ''.join(book.read(n).decode() for n in book.namelist())
            self.assertIn('下游专用品名', xml)
            for hidden in ('进项品名','库存商品名','台账品名','上家甲','供货价','模拟销售方','商品1',
                           'JKY-','SIM-1','=1+2','00000000000000001234','48.00'):
                self.assertNotIn(hidden, xml)

    def test_access_stale_or_altered_input(self):
        self.ready()
        data = self.payload()
        for who in (self.f.ops, self.f.editor, self.f.preview):
            self.send(data, 403, who)
        for modules in ([], ['sales'], ['finance'], ['sales','finance']):
            self.assertEqual(staff_modules.permits(modules, fixture.SALES, {}, data), len(modules)==2)
        for change in (dict(confirmed=False), dict(seller='模拟企业购买方'), dict(version=data['version']-1),
                       dict(entries=[]), dict(entries=data['entries']*2), dict(entries=data['entries']*51),
                       dict(mode='template'), dict(template='123'), dict(amount=1)):
            self.send(dict(data, **change), 400)
        for change in (dict(amount=1), dict(rate='0'),dict(rate='3'),dict(code='0'*19),
                       dict(code='1'*18),dict(code='9'*19),dict(code=None),dict(code=123),
                       dict(code='invalid'),dict(code=' '),dict(unit=''),dict(name='未审核的品名')):
            self.send(dict(data,entries=[dict(data['entries'][0],**change)]),400)

    def test_affected_whole_invoice_even_outside_selection(self):
        self.book.apply(title_id=2)
        self.send(self.payload(), 400)
        self.f.confirm(self.f.groups()['in'])
        self.send(self.payload())
        self.book.apply(1,title_id=2)
        self.send(self.payload(), 400)

    def test_ineligible_and_incomplete_batch(self):
        self.ready()
        with patch('tax_workbook.build',side_effect=AssertionError('must reject entire batch')):
            self.send(self.payload(0,1),400)
            self.f.refund(100)
            self.send(self.payload(),400)
            self.f.invoice(1)
            self.send(self.payload(1),400)

    def test_tax_id_and_price(self):
        self.book.apply()
        self.f.confirm(self.f.groups()['in'])
        self.send(self.payload(),400)
        price = tax_export._price(Decimal('100.00'),3)
        self.assertEqual((price*3).quantize(Decimal('.01')),Decimal('100.00'))
        self.assertLessEqual(len(format(price,'f')),16)
