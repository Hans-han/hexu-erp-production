"""Isolated HTTP round-trips. No tax provider or actual receipt is contacted."""
import json
import unittest

import test_sales_finance as support
from business_desks import COLLECTION


class Corrections(unittest.TestCase):
    def setUp(self):
        self.case = f = support.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.invoice()
        self.proof = dict(confirmed=True, evidence='红字凭据-TEST')

    def credit(self, **changes):
        args = dict(self.proof, mode='difference', out_no='OUT-001', credit_no='rd-1', amount=1500, qty=0)
        self.case.sale('invoice_correct', **dict(args, **changes))

    def apply(self, amount=6300, **changes):
        name = self.case.source[0]['goods_name']
        args = dict(title_id=1, kind='专票', name=name, incoming=name, amount=amount,
                    in_qty=3, in_amount=4800, in_no='IN-001', out_qty=3)
        self.case.sale('invoice', **dict(args, **changes))

    def issue(self, amount=6300, **changes):
        args = dict(title_id=1, kind='专票', name=self.case.source[0]['goods_name'], amount=amount,
                    qty=3, out_no='OUT-002', confirmed=True)
        index=changes.get('index',0)
        inv=self.case.line(index)['line']['invoice']
        if inv and not inv.get('handoff'):
            self.case.sale('invoice_handoff',index,reference='TEST-R-'+str(self.case.line(index)['version']),**self.proof)
        self.case.sale('invoice_issued', **dict(args, **changes))

    def test_credit_and_recalculate_sales_pool_no_duplicate_or_private_fields(self):
        f = self.case
        f.admit()
        r = f.entry(f.ops)
        f.ops.call(COLLECTION, dict(action='claim', item=r['item'], version=r['version']))
        original = f.groups()['out']
        f.confirm(original)
        f.refund(1500)
        self.assertEqual(f.entry()['status'], '需复核')
        self.assertEqual(f.line()['adjustment'], dict(reduction=1500, prior_balance=5200,
                         suggested=3700, maximum=5200, excess=0))
        f.admit(amount=3700, expected=400)
        old_version = f.line()['version']
        self.credit()
        line = f.line()['line']
        self.assertEqual(line['invoice_status'], '已核红字差额')
        self.assertEqual(line['invoice']['issued']['amount'], 7800)
        self.assertEqual(line['invoice']['effective'], dict(amount=6300, qty=3))
        self.assertEqual(line['invoice']['credits'][0]['actor'], 'employee4')
        self.credit(version=old_version, expected=409)
        self.credit(expected=400)
        self.assertFalse(f.entry()['active'])
        f.admit(amount=5201, expected=400)
        f.admit(amount=3700)
        self.assertEqual(f.entry()['balance'], 3700)
        self.assertEqual(f.entry()['owner'], 'employee5')
        self.assertEqual(f.pool()['total'], 1)
        groups = f.groups()
        self.assertFalse(groups['out']['verified'])
        self.assertEqual(groups['out']['amount'], 7800)
        self.assertEqual(groups['credit']['amount'], 1500)
        f.confirm(original, expected=400)
        for g in groups.values():
            f.confirm(g)
        self.assertTrue(all(g['verified'] for g in f.groups().values()))
        for viewer in (f.ops, f.editor, f.preview):
            data = json.dumps(f.line(who=viewer), ensure_ascii=False)
            self.assertNotIn('RD-1', data)
            self.assertNotIn(self.proof['evidence'], data)
            self.assertNotIn('adjustment', data)
        f.collect(1200)
        f.refund(500)
        self.credit(credit_no='Rd-1', amount=500, expected=400)
        self.credit(credit_no='RD-2', amount=500)
        self.assertEqual(f.line()['adjustment']['suggested'], 2000)
        f.admit(amount=2000, received=0, expected=400)
        f.admit(amount=2000, received=1200)
        self.assertEqual((f.entry()['received'], f.entry()['balance']), (1200, 2000))

    def test_finance_only_strict_matching_and_closing(self):
        f = self.case
        f.refund(1500)
        for who in (f.ops, f.editor, f.preview):
            for action in ('invoice_correct', 'invoice_handoff', 'invoice_review', 'invoice_withdraw'):
                f.sale(action, who=who, expected=403, **self.proof)
        for change in (dict(confirmed=False), dict(evidence=' '), dict(amount=1499), dict(qty=1),
                       dict(credit_no='in-001'), dict(credit_no='Out-001'), dict(mode='full'),
                       dict(out_no='OUT-002'), dict(amount=True), dict(mode='other')):
            self.credit(expected=400, **change)
        f.sale('invoice_review', expected=400, **self.proof)
        f.sale('invoice_withdraw', expected=400, **self.proof)
        self.assertFalse(f.line()['line']['invoice'].get('credits'))
        with f.db:
            f.db.execute('UPDATE fin_control SET closed_through=?', (support.FIRST,))
        self.credit(expected=409)

    def test_full_reversal_replacement_keeps_original_and_rejects_reuse(self):
        f = self.case
        f.admit()
        f.refund(1500)
        self.credit(mode='full', amount=7800, qty=3)
        self.assertEqual(f.line()['line']['invoice_status'], '冲销后待重开')
        self.credit(mode='full', amount=7800, qty=3, expected=400)
        f.admit(amount=3700, expected=400)
        self.apply()
        self.issue(out_no='Out-001', expected=400)
        self.issue(out_no='RD-1', expected=400)
        self.issue()
        line = f.line()['line']
        self.assertEqual(line['invoice_status'], '三方一致')
        self.assertEqual(line['invoice']['issued']['amount'], 6300)
        self.assertEqual(line['invoice_history'][0]['issued']['out_no'], 'out-001')
        self.assertNotIn('invoice_history', f.line(who=f.ops)['line'])
        groups = {r['number']:r['amount'] for r in f.report()['invoice_groups']}
        self.assertEqual(groups, {'IN-001':4800, 'OUT-001':7800, 'RD-1':7800, 'OUT-002':6300})
        f.admit(amount=3700)
        self.assertEqual(f.entry()['balance'], 3700)

    def test_full_refund_cannot_reverse_paid_receipts(self):
        f = self.case
        f.admit()
        f.collect(5200)
        f.refund(7800)
        self.credit(mode='full', amount=7800, qty=3)
        data = f.line()
        self.assertEqual(data['line']['invoice_status'], '已全额冲销')
        self.assertEqual(data['adjustment']['excess'], 5200)
        f.admit(amount=0, received=5200, expected=400)
        self.assertEqual(f.entry()['received'], 5200)
        self.assertFalse(f.entry()['active'])

    def test_full_return_and_multi_line_credit(self):
        f = self.case
        f.invoice(1)
        for index in (0, 1):
            f.sale('after', index, who=f.ops, ticket=0, kind='退货退款', qty=3, day=support.TODAY,
                   state='已确认', refund=7800, note='全退', tracking='退回', carrier='快递')
            self.credit(index=index, mode='full', amount=7800, qty=3)
        group = f.groups()['credit']
        self.assertEqual((group['amount'],group['count']), (15600,2))
        f.confirm(group)
        self.assertTrue(f.groups()['credit']['verified'])

    def test_cancelled_refund_recheck_and_handoff_withdrawal(self):
        f = self.case
        ticket = dict(who=f.ops, kind='仅退款', qty=1, day=support.TODAY, refund=100, note='售后核实')
        f.sale('after', ticket=0, state='处理中', **ticket)
        f.sale('invoice_review', expected=400, **self.proof)
        f.sale('after', ticket=1, state='已取消', **ticket)
        f.sale('invoice_review', **self.proof)
        self.assertEqual(f.line()['line']['invoice_status'], '三方一致')
        f.sale('invoice_review', expected=400, **self.proof)
        self.credit(mode='full', amount=7800, qty=3)
        self.apply(amount=7800)
        f.sale('invoice_handoff', reference='T-1', **self.proof)
        self.assertEqual(f.line()['line']['invoice_status'], '已交接待回票')
        f.sale('invoice_handoff', reference='T-2', expected=400, **self.proof)
        f.refund(1500)
        self.apply(expected=400)
        f.sale('invoice_withdraw', **self.proof)
        self.assertIsNone(f.line()['line']['invoice'])
        self.assertTrue(all(g['issue'] for g in f.report()['invoice_groups']))
        self.assertEqual(f.line()['line']['invoice_history'][1]['handoff']['reference'],'T-1')
        self.apply()
        f.sale('invoice_handoff', reference='t-1', expected=400, **self.proof)
        f.sale('invoice_handoff', reference='T-2', **self.proof)
        self.issue()
        self.assertEqual(f.line()['line']['invoice_status'], '三方一致')

    def test_credit_and_outgoing_cannot_be_reused_as_incoming_on_reissue_or_other_line(self):
        f = self.case
        f.refund(1500)
        self.credit(mode='full', amount=7800, qty=3)
        pending = f.line()
        for number in ('rd-1', 'Out-001'):
            self.apply(in_no=number, expected=400)
        self.assertEqual(f.line()['version'], pending['version'])
        self.assertEqual(f.line()['line']['invoice'], pending['line']['invoice'])
        self.apply()
        self.issue()
        # The original is now historical and the second line is in another month.
        name = f.source[1]['goods_name']
        for number in ('RD-1', 'out-001', 'out-002'):
            self.apply(index=1, amount=7800, name=name, incoming=name, in_no=number, expected=400)
        self.assertIsNone(f.line(1)['line']['invoice'])
        self.assertEqual(f.line()['line']['invoice_status'], '三方一致')

    def test_outgoing_cannot_use_another_lines_incoming_number_even_after_withdrawal(self):
        f = self.case
        name = f.source[1]['goods_name']
        self.apply(index=1, amount=7800, name=name, incoming=name, in_no='IN_002')
        self.issue(index=1, amount=7800, name=name, out_no='IN-001', expected=400)
        self.assertIsNone(f.line(1)['line']['invoice']['issued'])
        f.sale('invoice_withdraw', 1, **self.proof)
        self.credit(mode='full', amount=7800, qty=3)
        self.apply(amount=7800)
        self.issue(amount=7800, out_no='in_002', expected=400)
        self.issue(amount=7800, out_no='inA002')
        self.assertEqual(f.line()['line']['invoice_status'], '三方一致')
