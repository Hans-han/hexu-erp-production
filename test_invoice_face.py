"""Incoming face evidence across periods and the outgoing application boundary."""
import json
import unittest
from unittest.mock import patch

import invoice_export
import test_invoice_batch as batch
import test_invoice_export as workbook
import test_sales_finance as fixture


class IncomingFace(unittest.TestCase):
    def setUp(self):
        self.b = batch.InvoiceBatch()
        self.addCleanup(self.b.doCleanups)
        self.b.setUp()
        self.f = self.b.f
        self.entries = [dict(e, in_no=('in-001', 'IN-001')[i], in_amount=amount,
                             in_face_amount=9600, in_face_reason='供应商按组合分配货款',
                             in_face_confirmed=True)
                        for i, (e, amount) in enumerate(zip(self.b.entries, (4700, 4900)))]
        self.entries[0].update(in_qty=2, receipt_qty=4, receipt_ref='入库单-001',
                               in_diff_confirmed=True, in_diff_reason='箱规与实收件数不同')

    def confirm_suppliers(self, suppliers=('模拟供应商甲', '模拟供应商甲')):
        products = [dict(sku=f'JKY:1:{i}', code=row['sku'], barcode=f'100{i}',
                         name=row['goods_name'], owner='样例货主', spec='')
                    for i, row in enumerate(self.f.source)]
        pp = patch('invoice_match.catalog', return_value=products)
        pp.start()
        self.addCleanup(pp.stop)
        for i, (product, supplier) in enumerate(zip(products, suppliers)):
            if supplier:
                name = self.f.source[i]['goods_name']
                self.f.sale('alias_review', i, product=product, supplier=supplier,
                            incoming=name, ledger=name, outgoing=name, reason='核对模拟供应商票据', confirmed=True)

    def test_no_supplier_or_partial_evidence_rejected_without_writes(self):
        for suppliers in [(None,None), ('甲', None), ('甲', '乙')]:
            with self.subTest(suppliers=suppliers):
                self.confirm_suppliers(suppliers)
                before = self.b.state()
                with self.assertRaisesRegex(ValueError, '供应商'):
                    self.b.submit(self.entries)
                self.post('invoice_batch', self.entries, expected=400)
                self.assertEqual(self.b.state(), before)

    def test_legacy_face_without_supplier_cannot_be_reused(self):
        self.confirm_suppliers()
        self.b.submit(self.entries)
        with self.f.db:
            for entry in self.entries:
                key = entry['line_id']
                line = json.loads(self.f.db.execute('SELECT payload FROM sd_lines WHERE line_id=?',
                                                     (key,)).fetchone()[0])
                line['invoice']['in_face'].pop('supplier')
                self.f.db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?',
                                  (json.dumps(line, ensure_ascii=False),key))
        group = self.f.groups()['in']
        self.assertFalse(group['verified'])
        self.assertIn('供应商',group['issue'])
        self.assertEqual(self.f.line()['line']['invoice_status'], '需复核')
        self.assertEqual(self.book()['count'],0)
        self.f.sale('invoice_handoff', confirmed=True, reference='R1', evidence='交接单', expected=400)

    def post(self, action, entries, who=None, expected=200):
        return (who or self.f.fin).call(fixture.SALES, dict(action=action, entries=entries,
                                             version=self.f.report()['version']), expected=expected)

    def book(self):
        return invoice_export.build(self.f.db, dict(start=fixture.FIRST, end=fixture.FIRST),
                                    dict(finance=True))

    def test_finance_review_and_issue_cross_period(self):
        self.confirm_suppliers()
        self.post('invoice_batch', self.entries, self.f.ops, 403)
        self.assertEqual(self.post('invoice_batch', self.entries)['count'], 2)
        group = self.f.groups()['in']
        self.assertEqual((group['amount'], group['count'], group['verified'], group['actor']),
                         (9600, 2, True, 'employee4'))
        original = self.f.line()['line']
        inv = original['invoice']
        self.assertEqual((original['source']['qty'], inv['in_qty'], inv['receipt_qty'], inv['out_qty']),
                         (3, 2, 4, 3))
        self.assertEqual((inv['in_amount'], inv['amount'], inv['in_face']['amount']), (4700, 7800, 9600))
        self.assertEqual(inv['in_face']['day'], fixture.TODAY)
        self.assertEqual(inv['flags'], [])
        self.assertIsNone(self.f.line(0, self.f.ops)['line']['invoice'])
        book = self.book()
        self.assertEqual((book['count'], book['unchecked'], book['total_cents']), (1, 0, 7800))
        header, values = workbook.rows(book)
        report = dict(zip(header, values))
        self.assertEqual(report['收货凭证号'], '入库单-001')
        self.assertEqual(report['整票金额差异说明'], '供应商按组合分配货款')
        self.assertEqual(float(report['行金额差额（元）']), -1)
        self.assertEqual(float(report['差异票面总额（元）']), 96)
        handoff = [dict(line_id=e['line_id'], confirmed=True, evidence='交接清单', reference=f'D-{i}')
                   for i, e in enumerate(self.entries)]
        self.post('invoice_handoff_batch', handoff)
        outgoing = [dict(line_id=e['line_id'], title_id=1, confirmed=True, qty=3, amount=7800,
                         name=e['incoming'], kind=('专票','普票')[i], out_no=f'O-{i}')
                    for i, e in enumerate(self.entries)]
        self.post('invoice_issued_batch', [outgoing[0], dict(outgoing[1], amount=7801)], expected=400)
        self.assertFalse(self.f.line()['line']['invoice']['issued'])
        self.post('invoice_issued_batch', outgoing)
        self.assertEqual(self.f.line()['line']['invoice']['issued']['qty'], 3)
        self.assertTrue(self.f.groups()['in']['verified'])

    def test_failures_are_atomic(self):
        self.confirm_suppliers()
        before = self.b.state()
        a, b = self.entries
        for patch in [dict(in_amount=4901), dict(in_no='IN-002'), dict(in_face_amount=9599),
                      dict(in_face_confirmed=1), dict(in_face_reason=''), dict(in_face_reason='不同原因'),
                      dict(in_amount=-1), dict(in_amount=True), dict(in_face_amount=2**53),
                      dict(receipt_qty=1), dict(receipt_ref='无数量'), dict(receipt_qty=-1, receipt_ref='单号'),
                      dict(receipt_qty=2, receipt_ref='单号'), dict(receipt_qty=True, receipt_ref='单号'),
                      dict(incoming='别的商品'), dict(line_id=a['line_id']), dict(in_face={})]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.b.submit([a, dict(b, **patch)])
            self.assertEqual(self.b.state(), before)
        with self.assertRaises(ValueError):
            self.b.submit([a])
        self.assertEqual(self.b.state(), before)

    def test_withdrawal_invalidates_others_and_prevents_appending(self):
        self.confirm_suppliers()
        self.b.submit(self.entries)
        self.f.sale('invoice_withdraw', 1, confirmed=True, evidence='核实未开票，重新审核')
        group = self.f.groups()['in']
        self.assertFalse(group['verified'])
        self.assertTrue(group['issue'])
        self.assertEqual(self.book()['count'], 0)
        self.f.sale('invoice_handoff', confirmed=True, reference='R1', evidence='交接单', expected=400)
        self.f.sale('invoice_issued', title_id=1, kind='专票', name='商品1', qty=3, amount=7800,
                    confirmed=True, out_no='O1', expected=400)
        with self.assertRaisesRegex(ValueError, '不能重复或追加'):
            self.b.submit([dict(self.b.entries[1], in_no='In-001')])
        self.f.sale('invoice_withdraw', 0, confirmed=True, evidence='撤回同票剩余申请')
        self.b.submit(self.entries)
        self.assertTrue(self.f.groups()['in']['verified'])

    def test_no_reallocation_even_if_total_remains_equal(self):
        self.confirm_suppliers()
        self.b.submit(self.entries)
        with self.f.db:
            for e, amount in zip(self.entries, (4750, 4850)):
                row = self.f.db.execute('SELECT payload FROM sd_lines WHERE line_id=?', (e['line_id'],)).fetchone()
                line = json.loads(row[0])
                line['invoice']['in_amount'] = amount
                self.f.db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?',
                                  (json.dumps(line, ensure_ascii=False), e['line_id']))
        self.assertFalse(self.f.groups()['in']['verified'])
        self.assertEqual(self.book()['count'], 0)

    def test_independent_receipt_single_row(self):
        info = dict(kind='专票', title_id=1, name='商品1', amount=7800, out_qty=3,
                    in_no='N-001', in_qty=3, incoming='商品1', in_amount=4800,
                    receipt_qty=0, receipt_ref='签收记录-01')
        self.f.sale('invoice', **info, expected=400)
        info.update(in_diff_confirmed=True, in_diff_reason='尚未入库')
        self.f.sale('invoice', **dict(info, in_amount=4700), expected=400)
        self.f.sale('invoice', **info)
        inv = self.f.line()['line']['invoice']
        self.assertEqual((inv['receipt_qty'], inv['in_qty'], inv['receipt_ref']), (0, 3, '签收记录-01'))
        self.assertFalse(self.f.groups()['in']['verified'])
        self.f.confirm(self.f.groups()['in'])
        self.assertTrue(self.f.groups()['in']['verified'])


if __name__ == '__main__':
    unittest.main()
