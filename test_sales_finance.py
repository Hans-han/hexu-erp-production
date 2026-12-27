"""Isolated WSGI contracts between order snapshots, invoice checks and collections."""
from datetime import datetime
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from business_desks import COLLECTION, SALES
import jky_financial
import order_snapshot
import test_business_desks
import trade


FIRST, SECOND = '2026-11-30', '2026-12-01'
TODAY = '2026-12-02'
NOW = datetime(2026, 12, 2, 10)


class SalesFinance(unittest.TestCase):
    def setUp(self):
        f = test_business_desks.Desks()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.db, self.admin = f.db, f.client
        for target, attr, value in ((trade, 'today', NOW.date()), (order_snapshot, '_now', NOW),
                                    (jky_financial, '_now', NOW)):
            clock = patch.object(target, attr, return_value=value)
            clock.start()
            self.addCleanup(clock.stop)
        with self.db:
            for uid, role in enumerate(('finance', 'operations', 'editor'), 4):
                self.db.execute("INSERT INTO erp_users SELECT ?,?,password_hash,'editor' FROM erp_users WHERE id=2",
                                (uid, 'employee'+str(uid)))
                if role != 'editor':
                    self.db.execute('INSERT INTO erp_job_roles VALUES(?,?)', (uid, role))
        self.fin, self.ops, self.editor, self.preview = (
            f.login(name) for name in ('employee4', 'employee5', 'employee6', 'preview'))
        self.path = Path(os.environ['ERP_DB']).with_name('sale.sqlite')
        os.environ['ERP_JKY_ORDERS_FILE'] = str(self.path)
        self.source = [
            dict(line_id='JKY-'+str(i)*64, order_no='SIM-'+str(i), sku='SKU'+str(i),
                 goods_name='商品'+str(i), gift=0, ordered_at=day+' 12:00:00', status='9090', qty=3,
                 sale_cents=8000, amount_cents=0, allocated_cents=7400)
            for i, day in enumerate((FIRST, SECOND), 1)]
        self.publish(self.source)
        for i, row in enumerate(self.source):
            self.sale('line', i, client='客户甲', brand='品牌', sku=row['sku'], platform='平台',
                      sale=2600, supply=1600, freight=310, packing=50, other=0,
                      signature=self.line(i)['live']['signature'])
        self.sale('title', title='模拟抬头', tax='ZZ1234567890')

    def publish(self, rows, start=FIRST, end='08:00:00'):
        order_snapshot.publish(self.path, dict(start=start+' 00:00:00', end=TODAY+' '+end,
                                              observed_at=TODAY+' '+end, rows=rows))

    def line(self, index=0, who=None):
        return (who or self.fin).call(SALES+'?view=line&line_id='+self.source[index]['line_id'])

    def sale(self, action, index=0, who=None, expected=200, **data):
        if action != 'invoice_total':
            data['line_id'] = self.source[index]['line_id']
        data.setdefault('version', self.fin.call(SALES)['version'])
        return (who or self.fin).call(SALES, dict(data, action=action), expected=expected)

    def report(self, who=None):
        # Deliberately exclude the second accounting period.
        return (who or self.fin).call(SALES+'?view=report&start='+FIRST+'&end='+FIRST)

    def groups(self):
        report = self.report()
        self.assertEqual(len(report['rows']), 1)
        return {r['side']: r for r in report['invoice_groups']}

    def invoice(self, index=0, *, wait=False):
        name = self.source[index]['goods_name']
        info = dict(title_id=1, kind='专票', name=name, amount=7800)
        self.sale('invoice', index, incoming=name, in_qty=3, in_amount=4800, out_qty=3,
                  in_no='IN-001' if index else 'in-001', **info)
        if wait:return info
        self.handoff_and_record(index,info)

    def handoff_and_record(self,index,info):
        self.sale('invoice_handoff',index,reference='TEST-H-'+str(index),confirmed=True,evidence='交接凭据')
        self.sale('invoice_issued', index, out_no='OUT-001' if index else 'out-001', qty=3,
                  confirmed=True, **info)

    def confirm(self, group, **changes):
        data = {k: group[k] for k in ('side', 'number', 'amount', 'fingerprint')}
        data['confirmed'] = True
        self.sale('invoice_total', **dict(data, **changes))

    def admit(self, index=0, **changes):
        info = dict(bill='AR-001', company='收款方', issued=self.source[index]['ordered_at'][:10],
                    days=1, confirmed=True, evidence='财务留档', amount=5200, received=0)
        return self.sale('receivable', index, **dict(info, **changes))

    def pool(self, who=None, **query):
        return (who or self.fin).call(COLLECTION+'?'+urlencode(dict(query, origin='销售对账')))

    def entry(self, who=None):
        rows = self.pool(who)['rows']
        self.assertEqual(len(rows), 1)
        return rows[0]

    def collect(self, amount, ref='PAY-001', expected=200):
        r = self.entry()
        return self.fin.call(COLLECTION, dict(action='collect', item=r['item'], version=r['version'],
                            ref=ref, payer='客户甲', payee='收款方', paid_on=TODAY, amount=amount,
                            evidence='银行凭据', confirmed=True), expected=expected)

    def refund(self, amount, index=0):
        self.sale('after', index, who=self.ops, ticket=0, kind='仅退款', qty=1, day=TODAY,
                  state='已确认', refund=amount, note='退款')

    def test_whole_invoice_spans_periods_and_rejects_stale_totals(self):
        self.invoice()
        first = self.groups()
        self.confirm(first['in'])
        self.confirm(first['out'])
        self.assertTrue(all(g['verified'] for g in self.groups().values()))
        previous_version = self.report()['version']
        info=self.invoice(1,wait=True)
        self.sale('invoice_handoff',1,confirmed=True,reference='TEST-H-1',evidence='交接凭据',expected=400)
        self.assertEqual(set(self.groups()), {'in', 'out'})
        for side, amount in (('in', 9600), ('out', 15600)):
            if side=='out':
                self.handoff_and_record(1,info)
            group = self.groups()[side]
            self.assertEqual((group['count'], group['amount']), (2, amount))
            self.assertCountEqual(group['orders'], ['SIM-1', 'SIM-2'])
            self.assertTrue(group['changed'])
            self.assertFalse(group['verified'])
            self.assertNotEqual(group['fingerprint'], first[side]['fingerprint'])
            self.confirm(group, version=previous_version, expected=409)
            self.confirm(group, fingerprint=first[side]['fingerprint'], expected=400)
            self.confirm(group, confirmed=False, expected=400)
            self.confirm(group, amount=amount-1, expected=400)
            self.confirm(group, amount=amount+1, expected=400)
            self.assertFalse(self.groups()[side]['verified'])
            self.confirm(group)
            self.confirm(group, expected=400)
            self.assertEqual(self.groups()[side]['actor'], 'employee4')
        self.assertTrue(all(g['verified'] for g in self.groups().values()))
        # A refund outside the visible period must withdraw both whole-ticket checks.
        self.refund(100, index=1)
        for group in self.groups().values():
            self.assertFalse(group['verified'])
            self.assertTrue(group['issue'])
            self.confirm(group, expected=400)
        self.admit(1, expected=400)

    def test_finance_only_writes_and_private_evidence(self):
        self.invoice()
        group = self.groups()['in']
        for who in (self.ops, self.editor, self.preview):
            self.confirm(group, who=who, expected=403)
            self.admit(who=who, expected=403)
        self.assertEqual(self.pool()['total'], 0)
        self.confirm(group, who=self.admin)
        self.admit()
        self.collect(1000)
        for who in (self.ops, self.editor):
            ledger = self.report(who)
            self.assertFalse(ledger.get('invoice_groups'))
            self.assertEqual(self.line(who=who)['line']['receivable'], {'bill': 'AR-001'})
            visible = json.dumps([ledger, self.line(who=who), self.entry(who)], ensure_ascii=False)
            for private in ('财务留档', '银行凭据', 'PAY-001', 'ZZ1234567890', 'in-001', 'out-001'):
                self.assertNotIn(private, visible)
        self.assertNotIn('proofs', self.entry(self.preview))
        self.assertEqual(self.line()['received'], 1000)

    def test_canonical_invoice_number_or_no_confirmation_saved(self):
        self.invoice()
        for group in self.groups().values():
            self.confirm(group, number=' '+group['number']+' ', expected=400)
            self.confirm(group, number=group['number'].lower(), expected=400)
            self.assertFalse(self.groups()[group['side']]['verified'])
        self.assertEqual(self.db.execute(
            "SELECT COUNT(*) FROM sd_changes WHERE action='invoice_total'").fetchone()[0], 0)

    def test_admission_requires_independent_evidence_and_unique_bill(self):
        self.assertEqual(self.pool()['total'], 0)
        for invalid in (dict(amount=0), dict(amount=7801), dict(received=1), dict(confirmed=False),
                        dict(issued='2026-11-29'), dict(days=-1), dict(evidence='')):
            self.admit(expected=400, **invalid)
        with self.db:
            self.db.execute('UPDATE fin_control SET dual=1')
        self.admit(expected=400)
        with self.db:
            self.db.execute('UPDATE fin_control SET dual=0')
        self.admit()
        self.admit(bill='AR-002', expected=400)
        self.admit(1, bill='ＡＲ - ００１', expected=400)
        self.assertEqual(self.pool()['groups'][0]['amount'], 5200)
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?', (SECOND,))
        self.admit(1, bill='AR-002', expected=409)

    def test_partial_receipt_and_refund_revise_one_claim_without_double_counting(self):
        self.admit()
        row = self.entry(self.ops)
        self.ops.call(COLLECTION, dict(action='claim', item=row['item'], version=row['version']))
        self.collect(1500)
        self.assertEqual(self.entry()['balance'], 3700)
        self.refund(3000)
        self.assertEqual(self.entry()['status'], '需复核')
        self.assertFalse(self.pool()['groups'])
        self.collect(100, ref='PAY-002', expected=400)
        self.admit(received=0, amount=3300, expected=400)
        self.admit(received=1500, amount=3301, expected=400)
        self.admit(received=1500, amount=3300, bill='AR-002', expected=400)
        self.admit(received=1500, amount=3300)
        revised = self.entry()
        self.assertEqual((revised['owner'], revised['received'], revised['balance']), ('employee5', 1500, 3300))
        self.assertEqual(self.pool(self.ops, filter='mine')['total'], 1)
        self.collect(3300, ref='PAY-002')
        self.assertEqual(self.pool(self.ops, filter='mine')['total'], 0)
        self.assertEqual(self.entry()['status'], '已收齐')
        self.assertEqual(self.line()['received'], 4800)

    def test_pending_return_temporarily_suspends_collection_but_keeps_ownership(self):
        self.admit()
        row = self.entry(self.ops)
        self.ops.call(COLLECTION, dict(action='claim', item=row['item'], version=row['version']))
        ticket = dict(who=self.ops, kind='仅退款', qty=1, day=TODAY, refund=100, note='待客服核实')
        self.sale('after', ticket=0, state='处理中', **ticket)
        self.assertEqual(self.entry()['status'], '需复核')
        self.assertFalse(self.pool()['groups'])
        self.collect(100, expected=400)
        self.sale('after', ticket=1, state='已取消', **ticket)
        self.assertEqual(self.pool(self.ops, filter='mine')['total'], 1)
        self.assertEqual(self.entry()['balance'], 5200)
        self.assertTrue(self.entry()['active'])

    def test_refund_after_completion_reopens_review_not_collection(self):
        self.admit()
        self.collect(5200)
        self.refund(3000)
        self.assertEqual(self.entry()['status'], '需复核')
        self.assertEqual(self.pool()['counts']['closed'], 0)
        self.assertFalse(self.entry()['active'])
        self.admit(amount=0, received=5200, expected=400)

    def financial_snapshot(self, duplicate=False):
        path = self.path.with_name('financial.json')
        os.environ['ERP_JKY_FINANCE_FILE'] = str(path)
        row = dict.fromkeys(jky_financial.FIELDS)
        row.update(company='收款方', unit='财务往来名称', date=TODAY+' 07:00:00', bill_no='SIM-1',
                   writeoff='未核销', amount_cents=5200)
        rows = [row, dict(row, amount_cents=5100)] if duplicate else [row]
        source = dict(start=TODAY+' 00:00:00', end=TODAY+' 08:00:00', rows=rows)
        path.write_text(json.dumps(dict(format=jky_financial.FORMAT, observed_at=source['end'],
                                        sources=dict(sales=source))))

    def test_late_external_bill_blocks_claim_without_showing_source_to_sales(self):
        self.admit()
        self.financial_snapshot()
        for who in (self.fin, self.ops):
            self.assertEqual(self.entry(who)['status'], '需复核')
            self.assertEqual(self.pool(who)['counts']['free'], 0)
        self.assertNotIn('财务往来名称', json.dumps(self.ops.call(COLLECTION), ensure_ascii=False))

    def test_duplicate_external_numbers_still_block_a_sales_receivable(self):
        self.financial_snapshot(duplicate=True)
        self.assertEqual(self.pool()['source']['duplicates'], 1)
        self.admit(expected=400)
        self.path.with_name('financial.json').unlink()
        os.environ.pop('ERP_JKY_FINANCE_FILE')
        self.admit()
        self.financial_snapshot(duplicate=True)
        self.assertEqual(self.entry()['status'], '需复核')
        r = self.entry(self.ops)
        self.assertFalse(r['active'])
        self.ops.call(COLLECTION, dict(action='claim', item=r['item'], version=r['version']), expected=400)
        self.collect(1500, expected=400)

    def test_archived_order_needs_current_review_to_collect_and_check_invoice(self):
        self.invoice()
        self.admit()
        self.publish([self.source[1]], start=SECOND, end='09:00:00')
        line = self.line()['line']
        self.assertTrue(line['reviewable'])
        self.assertTrue(self.entry()['needs_source_review'])
        self.collect(1500, expected=400)
        self.confirm(self.groups()['in'], expected=400)
        self.sale('recheck', day=TODAY, order_no='SIM-1', confirmed=True, evidence='原单核验',
                  source_hash=line['source_hash'])
        self.assertFalse(self.entry()['needs_source_review'])
        self.confirm(self.groups()['in'])
        self.collect(1500)
        self.assertEqual(self.entry()['balance'], 3700)
        self.path.unlink()
        self.assertFalse(self.entry()['active'])
        self.assertFalse(self.groups()['in']['verified'])
        self.collect(100, ref='PAY-002', expected=400)

    def test_replaced_source_line_is_not_an_archived_order(self):
        self.invoice()
        self.admit()
        replacement = dict(self.source[0], line_id='JKY-'+'b'*64, sku='REPLACED')
        self.publish([replacement, self.source[1]], start=SECOND, end='09:00:00')
        line = self.line()['line']
        self.assertFalse(line['reviewable'])
        self.assertTrue(line['hold'])
        self.assertFalse(self.entry()['active'])
        self.assertEqual(self.pool(self.ops)['counts']['free'], 0)
        self.confirm(self.groups()['in'], expected=400)
        self.collect(1000, expected=400)
