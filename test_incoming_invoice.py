"""End-to-end checks of supplier-only evidence and optional sales issuance."""
import unittest
from unittest.mock import patch

import test_invoice_requests as requests
import test_sales_finance as fixture
from test_invoice_export import rows


class IncomingInvoices(unittest.TestCase):
    def setUp(self):
        self.api = req = requests.Requests()
        self.addCleanup(req.doCleanups)
        req.setUp()
        self.f = req.f

    def receipt(self, i=0, **patch):
        return dict(dict(supplier='独立供方', in_no='IN-1', incoming=self.f.source[i]['goods_name'],
                         in_qty=3, in_amount=4800, confirmed=True), **patch)

    def save(self, i=0, who=None, expected=200, **patch):
        return self.f.sale('incoming_invoice', i, who=who, expected=expected, **self.receipt(i, **patch))

    def test_no_title_retail_receipt_independent_and_export(self):
        f = self.f
        with f.db:
            f.db.execute('DELETE FROM sd_titles')
        f.sale('invoice_need', invoice_need='none')
        self.save(incoming='原厂品名', reason='凭装箱单核准', in_qty=4, receipt_qty=5, receipt_ref='仓库A',
                  in_diff_confirmed=True, in_diff_reason='拆零，实际件数不同')
        loaded = f.line()
        line = loaded['line']
        self.assertIsNone(line['invoice'])
        self.assertEqual(line['invoice_status'], '无需开票')
        self.assertEqual(line['source']['goods_name'], '商品1')
        self.assertEqual(self.api.pool()['counts']['ready']['count'], 0)
        self.assertEqual(self.api.pool(view='invoice_excel')['count'], 0)
        self.assertEqual(loaded['invoice_groups'][0]['number'], 'IN-1')
        g = f.groups()['in']
        self.assertEqual((g['amount'], g['count'], g['verified']), (4800,1,False))
        f.confirm(g)
        self.assertTrue(f.groups()['in']['verified'])
        header, _, first = rows(self.api.pool(view='period_excel'))
        report = dict(zip(header, first))
        self.assertEqual((report['票种'], report['开票核对状态']), ('无需开票', '无需开票'))
        self.assertEqual([report[k] for k in ('上游供应商','进项票品名','进项票号','进项件数','实际收货件数','收货凭证号',
                          '进项整票状态','进项品名核对依据','进项登记人')],
                         ['独立供方','原厂品名','IN-1','4','5','仓库A','整票金额一致','凭装箱单核准','employee4'])
        self.save(correction_reason='重新核对', in_no='IN-2', expected=400)
        self.save(1,expected=400)

    def test_supplier_receipt_search_in_finance_report_and_exports(self):
        self.save(incoming='上游原品名', reason='商品标签')
        for q in ('独立供方', '上游原品名', 'in-1'):
            with self.subTest(q=q):
                report = self.api.pool(view='report', q=q)
                self.assertEqual([r['source']['line_id'] for r in report['rows']], [self.f.source[0]['line_id']])
                self.assertEqual(self.api.pool(view='period_excel', q=q)['count'], 1)
                self.assertEqual(self.api.pool(view='report', q=q, actor=self.f.ops)['matched'], 0)
        self.api.write(entries=self.api.entries[:1])
        self.api.write('invoice_batch', [dict(self.api.approvals[0], incoming='上游原品名')], self.f.fin)
        self.assertEqual(self.api.pool(view='invoice_excel', q='上游原品名')['count'], 1)

    def test_no_need_rejects_sales_and_finance_batches_atomically(self):
        f = self.f
        f.sale('invoice_need', 0, invoice_need='normal')
        f.sale('invoice_need', 1, invoice_need='none')
        self.save(1)
        before = f.report()['version']
        self.api.write(expected=400)
        self.api.write('invoice_batch', self.api.approvals, f.fin, 400)
        self.assertEqual(f.report()['version'], before)
        self.assertIsNone(f.line(0)['line']['invoice'])
        self.assertIsNone(f.line(1)['line']['invoice'])
        self.assertEqual(f.line(1)['line']['incoming_invoice']['in_no'], 'IN-1')

    def test_later_request_and_withdrawal_preserve_verified_incoming(self):
        f = self.f
        self.save(incoming='进货品名', reason='供货合同')
        f.confirm(f.groups()['in'])
        before = f.groups()['in']
        self.api.write(entries=self.api.entries[:1])
        def approve(**changes):
            data = dict(self.api.approvals[0], incoming='进货品名')
            self.api.write('invoice_batch',[dict(data, **changes)],f.fin,400 if changes else 200)
        approve(in_no='OTHER')
        approve(incoming='商品1')
        approve(receipt_ref='新增凭证',receipt_qty=3)
        approve(in_qty=2,in_diff_confirmed=True,in_diff_reason='差异')
        approve()
        self.save(expected=400, correction_reason='审核后', in_no='OTHER')
        self.assertEqual(before, f.groups()['in'])
        header, first = rows(self.api.pool(view='invoice_excel'))
        out = dict(zip(header,first))
        self.assertEqual([out[k] for k in ('上游供应商','核对依据','进项发票品名','申请开票品名')],
                         ['独立供方','供货合同','进货品名','商品1'])
        f.sale('invoice_withdraw', confirmed=True,evidence='客户取消申请')
        self.assertEqual(f.groups()['in'],before)
        self.assertIsNone(f.line()['line']['invoice'])
        self.assertEqual(f.line()['line']['incoming_invoice']['incoming'],'进货品名')

    def test_two_periods_mix_legacy_and_standalone_without_double_counting(self):
        f = self.f
        f.invoice()
        self.save(1,in_no='in-001')
        group = f.groups()['in']
        self.assertEqual((group['count'],group['amount']),(2,9600))
        f.confirm(group)
        f.invoice(1)
        self.assertEqual((f.groups()['in']['count'], f.groups()['in']['amount']), (2,9600))
        self.assertTrue(f.groups()['in']['verified'])
        self.assertEqual(f.groups()['out']['count'],2)

    def test_receipt_correction_history_retries_and_cross_supplier(self):
        f = self.f
        version = f.report()['version']
        self.save(version=version)
        self.save(expected=409, version=version)
        self.save(expected=400)
        self.save(expected=400, correction_reason='重复')
        self.save(expected=400, in_no='SUP-2')
        self.save(1,expected=400,supplier='其他供应商')
        self.save(in_no='SUP-2', correction_reason='第一处笔误')
        self.save(in_no='SUP-3', correction_reason='第二处笔误')
        saved = f.line()['line']['incoming_invoice']
        self.assertEqual([r['in_no'] for r in saved['history']],['IN-1','SUP-2'])
        self.assertNotIn('history',saved['history'][1])
        self.assertEqual(f.groups()['in']['number'],'SUP-3')
        self.assertEqual(f.groups()['in']['count'],1)

    def test_invalid_evidence_roles_and_closed_period(self):
        f = self.f
        before = f.report()['version']
        for patch in [dict(incoming='异名'),dict(supplier=''),dict(in_no='?'),dict(in_qty=True),
                      dict(in_amount=4801),dict(in_amount=True),dict(receipt_qty=4),dict(receipt_ref='单号'),
                      dict(in_qty=2),dict(in_diff_confirmed=True),dict(in_diff_reason='不应有'),
                      dict(receipt_qty=2,receipt_ref='入库凭证'),dict(confirmed=1),dict(confirmed=False)]:
            with self.subTest(patch=patch):
                self.save(expected=400, **patch)
        for actor in (f.ops,f.editor,f.preview):
            self.save(who=actor,expected=403)
        self.assertEqual(f.report()['version'],before)
        self.save()
        self.assertNotIn('incoming_invoice', f.line(who=f.ops)['line'])
        with f.db:
            f.db.execute('UPDATE fin_control SET closed_through=?',(fixture.SECOND,))
        self.save(1,expected=409,in_no='OTHER')

    def test_supplier_number_reserved_for_both_outgoing_and_credit(self):
        f = self.f
        self.save(in_no='OUT-1')
        f.sale('invoice',1,title_id=1,kind='专票',name='商品2',amount=7800,out_qty=3,
               in_no='OTHER', in_qty=3,in_amount=4800,incoming='商品2')
        params = dict(title_id=1,kind='专票',name='商品2',amount=7800,qty=3,confirmed=True)
        f.sale('invoice_handoff',1,reference='TEST-H-X',confirmed=True,evidence='交接凭据')
        f.sale('invoice_issued',1,expected=400,out_no='out-1',**params)
        f.sale('invoice_issued',1,out_no='OUT-2',**params)
        self.save(expected=400,in_no='OUT-2',correction_reason='与实票冲突')
        f.sale('invoice_correct',1,expected=400,mode='full',confirmed=True,evidence='冲红凭证',
               out_no='OUT-2',credit_no='out-1',amount=7800,qty=3)

    def test_receipt_pack_is_distinct_from_invoiced_and_received_counts(self):
        product = dict(sku='JKY:1:12',code='SKU1',barcode='1001',name='精华',owner='供方',spec='30ml×2')
        with patch('invoice_match.catalog', return_value=[product]):
            for name in ('精华30ml×3','精华30毫升 * 03','精华 4 x 0.03L'):
                self.save(expected=400, incoming=name,reason='核对实票')
            self.save(incoming='精华 0.03L × 2', reason='核对实票', in_qty=4, receipt_qty=5,
                      receipt_ref='凭证001', in_diff_confirmed=True, in_diff_reason='记录数量差异')
            saved = self.f.line()['line']['incoming_invoice']
            self.assertEqual((saved['in_qty'],saved['receipt_qty']),(4,5))

    def test_mapping_supplier_and_spec_must_match(self):
        f = self.f
        product = dict(sku='JKY:1:12',code='SKU1',barcode='1001',name='保湿精华',owner='供方',spec='30ml')
        with patch('invoice_match.catalog', return_value=[product]):
            self.save(expected=400, incoming='精华50ml',reason='供货单据')
            self.save(incoming='精华30ml',reason='供货单据')
            fields = dict(product=product,supplier='独立供方',incoming='精华30ml',ledger='精华',
                          outgoing='商品1',reason='规格一致',confirmed=True)
            f.sale('alias_review', expected=400, **dict(fields,supplier='另一家'))
            f.sale('alias_review', expected=400, **dict(fields,incoming='更名'))
            f.sale('alias_review', **fields)
            self.save(expected=400,supplier='其他人',correction_reason='冲突')
            f.sale('alias_remove', confirmed=True)
            self.assertEqual(f.line()['line']['incoming_invoice']['incoming'],'精华30ml')
