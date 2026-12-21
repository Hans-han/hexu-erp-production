"""Candidate detection never posts a bill or allows a claim before finance review."""
import json
import unittest
from urllib.parse import urlencode

from business_desks import COLLECTION
import test_sales_finance as fixture


class ReceivableCandidates(unittest.TestCase):
    def setUp(self):
        self.f = fixture.SalesFinance()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def read(self, who=None, expected=200, **filters):
        return (who or self.f.fin).call(COLLECTION+'?'+urlencode(dict(view='candidates', **filters)),
                                        expected=expected)

    def verify_prices(self):
        for i, row in enumerate(self.f.source):
            self.f.sale('line', i, client='客户甲', brand='品牌', sku=row['sku'], platform='平台',
                        sale=2600, supply=1650, freight=310, packing=50, other=0, note='财务核定销售差额',
                        confirm_variance=True, signature=self.f.line(i)['live']['signature'])

    def test_only_finance_can_review_and_only_confirmed_debt_is_claimable(self):
        f = self.f
        self.assertEqual(self.read()['total'], 0)  # price variance not yet confirmed
        self.verify_prices()
        for who in (f.ops, f.editor, f.preview):
            self.read(who, expected=403)
        self.assertEqual(self.read(f.admin)['total'], 2)
        self.assertEqual(self.read(brand='其他品牌')['total'], 0)
        self.assertEqual(self.read(client='其他客户')['total'], 0)
        row, = self.read(q='ｓｋｕ １')['rows']
        self.assertEqual((row['order_no'], row['net'], row['status'], row['received']),
                         ('SIM-1', 7800, '回款待核', None))
        self.assertFalse({'item','balance','owner','principal','supply','evidence'} & set(row))
        self.assertEqual(f.pool(f.ops)['total'], 0)
        f.ops.call(COLLECTION, dict(action='claim', item='S'+row['line_id'], version=''), expected=409)
        f.admit(confirmed=False, expected=400)
        self.assertEqual(self.read()['total'], 2)
        f.admit()
        self.assertEqual(self.read()['total'], 1)
        entry = f.entry(f.ops)
        self.assertEqual(entry['balance'], 5200)
        f.ops.call(COLLECTION, dict(action='claim', item=entry['item'], version=entry['version']))
        f.editor.call(COLLECTION, dict(action='claim', item=entry['item'], version=entry['version']), expected=409)
        fresh = f.entry(f.editor)
        f.editor.call(COLLECTION, dict(action='claim', item=fresh['item'], version=fresh['version']), expected=400)
        self.assertEqual(f.entry()['owner'], 'employee5')
        f.collect(5200)
        self.assertEqual(self.read(q='SIM-1')['total'], 0)
        self.assertEqual(f.pool(f.ops, filter='open')['total'], 0)

    def test_effective_refunds_pending_tickets_and_closure(self):
        f = self.f
        self.verify_prices()
        f.refund(3200)
        row, = self.read(q='商品1')['rows']
        self.assertEqual((row['refund'], row['net']), (3200, 4600))
        f.sale('after', 1, who=f.ops, ticket=0, kind='退货退款', qty=3, day=fixture.TODAY,
               state='处理中', refund=7800, note='退货待核')
        self.assertEqual(self.read()['total'], 1)
        f.sale('after', 1, who=f.ops, ticket=1, kind='退货退款', qty=3, day=fixture.TODAY,
               state='已确认', refund=7800, carrier='测试', tracking='TEST-1', note='全退')
        self.assertEqual(self.read()['total'], 1)
        with f.db:
            f.db.execute('UPDATE fin_control SET closed_through=?', (fixture.FIRST,))
        self.assertEqual(self.read()['total'], 0)

    def test_pending_warehouse_review_suspends_candidates_and_stale_admission(self):
        f = self.f
        self.verify_prices()
        f.sale('after', who=f.ops, ticket=0, kind='退货退款', qty=1, day=fixture.TODAY,
               state='已确认', refund=2600, carrier='测试', tracking='IN1', note='退货一件')
        self.assertEqual(self.read(q='SIM-1')['rows'][0]['net'], 5200)
        f.sale('return_submit', who=f.ops, ticket=1, qty=1, tracking='IN1', received_on=fixture.TODAY,
               reference='IN-01-1', warehouse='仓库', confirmed=True)
        self.assertEqual(self.read(q='SIM-1')['total'], 0)
        f.admit(expected=400)
        f.sale('return_decide', request_id=1, decision='approved', evidence='核准依据', confirmed=True)
        self.assertEqual(self.read(q='SIM-1')['total'], 1)
        f.admit()
        self.assertEqual(f.entry()['balance'], 5200)

    def test_external_bill_even_if_duplicated_and_changed_snapshot(self):
        f = self.f
        self.verify_prices()
        f.financial_snapshot(duplicate=True)
        row, = self.read()['rows']
        self.assertEqual(row['order_no'], 'SIM-2')
        f.publish([f.source[0], dict(f.source[1], status='4121')])
        self.assertEqual(self.read()['total'], 0)
        f.path.with_name('financial.json').write_text('{')
        self.assertTrue(self.read()['warning'])

    def test_net_payment_hides_full_and_caps_partial(self):
        f = self.f
        self.verify_prices()
        with f.db:
            for i, amount in enumerate((7800,1400)):
                f.db.execute("""INSERT INTO cd_proofs(ref,item,payer,payee,paid_on,amount,evidence,actor,registered)
                            VALUES(?,?,'客户甲','收款方',?,?,'银行凭证','财务',?)""",
                            ('TEST-'+str(i), 'S'+f.source[i]['line_id'], fixture.TODAY, amount, fixture.TODAY))
        row, = self.read()['rows']
        self.assertEqual((row['order_no'], row['received']), ('SIM-2', 1400))
        self.assertEqual(f.line(1)['received'], 1400)
        f.admit(1, amount=6400, received=1400, company='其他收款方', expected=400)
        f.admit(1, amount=6401, received=1400, expected=400)
        f.admit(1, amount=6400, received=1400)
        self.assertEqual(self.read()['total'], 0)
        self.assertEqual(f.entry()['balance'], 6400)

    def test_dual_pending_is_excluded_and_restricted_modules_cannot_read(self):
        f = self.f
        self.verify_prices()
        with f.db:
            f.db.execute('UPDATE fin_control SET dual=1')
        self.assertIn('pending_approval', f.admit(submit_for_review=True))
        self.assertEqual(self.read()['total'], 1)
        self.assertEqual(f.pool()['total'], 0)
        with f.db:
            f.db.execute('INSERT INTO staff_module_settings VALUES(?,?,?)',
                         (4,json.dumps(['collection', 'finance']),1))
        self.read(expected=403)


if __name__ == '__main__':
    unittest.main()
