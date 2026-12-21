"""Current-period sales corrections exercised via the same HTTP boundary as the employee UI."""
import json
import unittest

from business_desks import SALES
import sales_adjustments
import test_sales_finance as fixture


class ClosedOrderTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.SalesFinance()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def freeze(self):
        with self.f.db:
            self.f.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        self.original = self.raw()

    def raw(self):
        return self.f.db.execute('SELECT payload FROM sd_lines WHERE day=?',(fixture.FIRST,)).fetchone()[0]

    def submit(self, **changes):
        fields = dict(ticket=0, day=fixture.TODAY, state='已确认', kind='退货退款', qty=1,
                      note='退回一件', reference='RETURN-CASE', carrier='退货承运方',
                      tracking='TRACK-1', refund=3000, who=self.f.ops)
        return self.f.sale('adjustment_submit', **dict(fields, **changes))

    def decide(self, **changes):
        fields = dict(request_id=1, decision='approved', evidence='财务复核档案', confirmed=True)
        return self.f.sale('adjustment_decide', **dict(fields, **changes))

    def list(self, who=None, expected=200):
        return (who or self.f.fin).call(SALES+'?view=adjustments&start='+fixture.SECOND+'&end='+fixture.TODAY, expected=expected)

    def test_approved_cross_month_invoice_cash_and_balance_preserve_original(self):
        f=self.f
        f.invoice()
        f.admit()
        f.collect(5200)
        self.freeze()
        self.submit()
        self.assertEqual(self.list()['waiting'], 1)
        self.assertEqual(sales_adjustments.blockers(f.db,fixture.FIRST), 0)
        self.assertEqual(sales_adjustments.blockers(f.db,fixture.TODAY), 1)
        self.assertEqual(f.entry()['status'], '需复核')
        self.assertEqual(f.line()['totals']['net'],7800)
        self.decide()
        self.assertEqual(self.list()['reduction'],3000)
        self.assertEqual(f.line()['totals']['net'],4800)
        self.assertEqual(f.line()['adjustment']['excess'],400)
        self.assertTrue(f.line()['line']['invoice']['review'])
        f.admit(amount=0,received=5200,expected=400)
        credit=dict(mode='difference',out_no='OUT-001',credit_no='CREDIT-1',qty=1,amount=3000,
                    confirmed=True,evidence='红字凭证档案')
        f.sale('invoice_correct',**dict(credit,qty=0),expected=400)
        f.sale('invoice_correct',**credit)
        self.assertEqual(f.line()['line']['invoice']['effective'],dict(qty=2,amount=4800))
        self.assertIn('credit',{g['side'] for g in f.line()['invoice_groups']})
        cash=dict(ref='RETURN-01',original='PAY-001',amount=400,received=5200,confirmed=True,
                  paid_on=fixture.TODAY,evidence='退回凭证档案')
        f.sale('receipt_return',**dict(cash,paid_on=fixture.FIRST),expected=409)
        f.sale('receipt_return',**cash)
        f.admit(amount=0,received=4800,days=2,expected=400)
        f.admit(amount=0,received=4800)
        self.assertEqual(sales_adjustments.blockers(f.db,fixture.TODAY), 0)
        self.assertEqual(f.entry()['status'],'已收齐')
        self.assertEqual(f.line()['received'],4800)
        self.assertEqual(f.report()['summary']['net'],7800)
        self.assertEqual(self.raw(), self.original)
        self.assertTrue(f.report()['rows'][0]['has_adjustment'])
        self.assertFalse(f.line()['follow_up'])
        public=json.dumps([f.line(who=f.ops),self.list(f.ops)], ensure_ascii=False)
        self.assertNotRegex(public,'财务复核档案|退回凭证档案|红字凭证档案|PAY-001|CREDIT-1')
        self.assertEqual(f.db.execute('SELECT COUNT(*) FROM sd_adjustment_events').fetchone()[0],4)

    def test_review_permissions_no_self_review_no_replay_or_backdating(self):
        self.submit(expected=400)
        self.freeze()
        self.submit(who=self.f.preview,expected=403)
        self.list(self.f.preview,403)
        self.submit(state='处理中',expected=400)
        self.submit(day=fixture.FIRST,expected=409)
        self.submit(reference='', expected=400)
        self.submit(tracking='',expected=400)
        self.submit(who=self.f.fin)
        self.submit(expected=400)
        self.decide(expected=403)
        self.decide(who=self.f.editor,expected=403)
        self.decide(who=self.f.admin,confirmed=False,expected=400)
        self.decide(who=self.f.admin,decision='rejected')
        self.decide(who=self.f.admin,expected=400)
        self.assertEqual(self.list()['reduction'],0)
        self.assertEqual(sales_adjustments.blockers(self.f.db,fixture.TODAY),0)
        self.submit()
        self.decide(request_id=2)
        self.submit(expected=400)
        self.assertEqual(self.raw(),self.original)
        self.f.admit(amount=5,expected=409)

    def test_disabled_submitter_cannot_obtain_approval(self):
        self.freeze()
        self.submit()
        with self.f.db:
            self.f.db.execute('INSERT INTO erp_disabled_users VALUES(5)')
        self.decide(expected=400)
        self.decide(decision='rejected')
        self.assertEqual(self.raw(), self.original)

    def test_dual_cash_and_adjustment_require_separate_approval(self):
        f=self.f
        control='/api/finance-control'
        def approve():
            row,=f.admin.call(control)['pending']
            f.admin.call(control,dict(action='approve',id=row['id'],version=row['version'],reason='已核实'))
        f.admit()
        f.collect(5200)
        self.freeze()
        self.submit()
        self.decide()
        f.admin.call(control,dict(action='enable',reason='双人审批'))
        cash=dict(ref='RETURN-01',original='PAY-001',amount=400,received=5200,confirmed=True,
                  paid_on=fixture.TODAY,evidence='退回凭证档案')
        f.sale('receipt_return',**cash,submit_for_review=True)
        self.assertEqual(f.entry()['returned'],0)
        approve()
        self.assertEqual(f.entry()['returned'],400)
        f.admit(amount=0,received=4800,submit_for_review=True)
        self.assertEqual(f.entry()['status'],'需复核')
        approve()
        self.assertEqual(f.entry()['status'],'已收齐')
        self.assertEqual(self.raw(), self.original)

    def test_changed_source_prevents_approval_but_not_rejection(self):
        self.freeze()
        self.submit()
        self.f.publish([dict(self.f.source[0],status='5010'),self.f.source[1]])
        self.decide(expected=400)
        self.decide(decision='rejected')
        self.assertEqual(self.raw(),self.original)
        self.assertEqual(self.list()['approved'],0)

    def test_successive_reductions_cannot_exceed_original_or_rewrite_old_terms(self):
        self.f.admit()
        self.freeze()
        self.submit()
        self.decide()
        self.submit(tracking='TRACK-2',reference='R2',expected=400)
        self.f.admit(amount=2200)
        self.submit(tracking='TRACK-2',reference='R2',refund=4801,expected=400)
        self.submit(tracking='TRACK-2',reference='R2',refund=4800)
        self.decide(request_id=2)
        self.f.admit(amount=0)
        self.assertEqual(self.f.entry()['balance'],0)
        self.assertEqual(self.list()['reduction'],7800)
        self.assertEqual(self.f.line()['totals']['net'],0)
        self.assertEqual(self.raw(),self.original)
