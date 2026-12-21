"""Offline contract checks for the pending-invoice finance workbook."""
import base64
import io
import json
import unittest
import xml.etree.ElementTree as ET
import zipfile

import invoice_export
import test_sales_finance as fixture


def rows(result):
    binary = base64.b64decode(result['content'], validate=True)
    with zipfile.ZipFile(io.BytesIO(binary)) as book:
        sheet = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
        if sheet.findall('.//{*}f'):
            raise AssertionError('Unexpected Excel formulas')
        return [[''.join(cell.itertext()) for cell in row] for row in sheet.findall('.//{*}row')]


class Workbook(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def apply(self, index=0, **changes):
        name = self.f.source[index]['goods_name']
        args = dict(title_id=1, kind='专票', name=name, incoming=name, amount=7800, in_qty=3,
                    in_amount=4800, in_no='00000000000000001234', out_qty=3, note='=1+2')
        self.f.sale('invoice', index, **dict(args, **changes))

    def export(self, **changes):
        query = dict(start=fixture.FIRST, end=fixture.SECOND)
        return invoice_export.build(self.f.db, dict(query, **changes), dict(finance=True))

    def test_full_scope_precise_cells_and_cross_period_verification(self):
        self.apply()
        self.apply(1)
        before = self.f.db.total_changes
        doc = self.export(segment=1)
        self.assertEqual(self.f.db.total_changes, before)
        self.assertEqual((doc['count'], doc['unchecked'], doc['total_cents']), (2,2,15600))
        self.assertTrue(doc['filename'].endswith('.xlsx'))
        header, first, second = rows(doc)
        self.assertEqual(len(header), len(first))
        self.assertEqual(first[1:6], ['模拟抬头','ZZ1234567890','专票','商品1','3'])
        self.assertEqual(float(first[6]), 78)
        self.assertEqual(first[14:17], ['=1+2','00000000000000001234','待财务核对'])
        self.assertEqual(second[9], 'SIM-2')
        self.f.confirm(self.f.groups()['in'])
        one = self.export(end=fixture.FIRST)
        self.assertEqual((one['count'], one['unchecked']), (1,0))
        self.assertEqual(rows(one)[1][16], '已核对')
        self.assertEqual(self.export(q='sim-2')['count'], 1)
        self.assertEqual(self.export(q='未匹配')['content'], '')

    def test_no_duplicate_after_handoff_or_issue(self):
        self.apply()
        self.f.sale('invoice_handoff', reference='REF-1', confirmed=True, evidence='交接存档')
        self.f.invoice(1)
        result = self.export()
        self.assertEqual(result['excluded'], {'已交接':1, '已登记实票':1})
        self.assertEqual((result['count'], result['content'], result['total_cents']), (0,'',0))

    def test_credit_or_closed_period_and_changed_order(self):
        self.apply()
        self.apply(1, in_no='IN-002')
        self.f.refund(100)
        self.assertEqual(self.export()['excluded'], {'申请需复核':1})
        with self.f.db:
            self.f.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        self.f.publish([self.f.source[0],dict(self.f.source[1],status='4121')])
        self.assertEqual(self.export()['excluded'], {'已关账':1, '待核原单':1})

    def test_changed_incoming_group_and_scope(self):
        self.apply()
        self.f.confirm(self.f.groups()['in'])
        self.apply(1)
        self.assertEqual(self.export(end=fixture.FIRST)['excluded'], {'进项整票异常':1})
        with self.assertRaises(PermissionError):
            invoice_export.build(self.f.db, {}, dict(finance=False))

    def test_more_than_one_batch(self):
        self.apply()
        f = self.f
        line = json.loads(f.db.execute('SELECT payload FROM sd_lines WHERE day=?',(fixture.FIRST,)).fetchone()[0])
        copies, source = [], list(f.source)
        for i in range(1000):
            key = 'JKY-'+format(i,'064x')
            line['source'] = dict(line['source'],line_id=key,order_no=str(i).zfill(20))
            copies.append((key,fixture.FIRST,json.dumps(line,ensure_ascii=False)))
            source.append(line['source'])
        with f.db:
            f.db.executemany('INSERT INTO sd_lines VALUES(?,?,?)', copies)
        f.publish(source)
        result = self.export()
        self.assertEqual(result['excluded'], {'未申请或已撤回':1})
        self.assertEqual((result['count'],result['total_cents']), (1001,1001*7800))
        exported = rows(result)[1:]
        self.assertEqual(len(set(row[11] for row in exported)), 1001)
        self.assertEqual(exported[0][9], '0'*20)
