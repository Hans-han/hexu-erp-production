"""Sales desk evidence must not mutate orders, physical inventory, or prior periods."""
import unittest

from business_desks import SALES
import sales_adjustments
import trade
import test_sales_finance as fixture


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.SalesFinance()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.db = self.f.db
        self.before = self.raw()

    def raw(self):
        return self.db.execute('SELECT payload FROM sd_lines WHERE day=?',(fixture.FIRST,)).fetchone()[0]

    def group(self,code,sku='SKU1',**changes):
        g=dict(code=code,name='本团'+code,client='客户甲',brand='品牌',
               starts_at=fixture.FIRST+'T11:00:00',ends_at=fixture.SECOND+'T12:00:00',
               mechanism='含税',items=[dict(sku=sku,name='商品1',warehouse='仓'+code,
                                             supply_cents=2600,cost_cents=1600)])
        with self.db:
            trade.create_group(self.db,dict(g,**changes))

    def get(self,code):
        return self.f.fin.call(SALES+'?view=group&group='+code)

    def submit(self,token,**changes):
        data=dict(token=token,evidence='原团凭证',confirmed=True,who=self.f.ops)
        self.f.sale('group_submit',**dict(data,**changes))

    def review(self,action='group_decide',**changes):
        data=dict(request_id=1,decision='approved',evidence='核准依据',confirmed=True)
        self.f.sale(action,**dict(data,**changes))

    def test_single_manual_assignment_reverified_after_plan_change(self):
        self.group('G1')
        self.group('G2')
        self.group('G3',brand='不同品牌')
        self.group('G4',client='不同客户')
        self.group('G5',starts_at=fixture.FIRST+'T12:00:01')
        line=self.f.line()['line']
        self.assertEqual([m['code'] for m in line['group_choices']],['G1','G2'])
        token=line['group_choices'][1]['token']
        self.submit('bad',expected=400)
        self.submit(token,evidence='',expected=400)
        self.submit(token,who=self.f.preview,expected=403)
        self.submit(token)
        self.assertEqual(sales_adjustments.blockers(self.db,fixture.FIRST),1)
        self.assertEqual(self.get('G2')['orders'],0)
        self.review(who=self.f.editor,expected=403)
        self.review()
        self.review(expected=400)
        self.assertTrue(self.get('G2')['rows'][0]['manual'])
        self.assertEqual(self.get('G1')['orders'],0)
        self.assertEqual(sales_adjustments.blockers(self.db,fixture.FIRST),0)
        self.submit(token,expected=400)
        self.assertEqual(self.raw(),self.before)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM tr_orders').fetchone()[0],0)
        with self.db:
            self.db.execute("UPDATE tr_items SET warehouse='仓G1' WHERE group_code='G2'")
        self.assertIn('依据已变化', self.f.line()['line']['group_match']['status'])
        self.assertEqual(self.get('G2')['orders'],0)
        self.f.sale('group_release',request_id=1,evidence='仓库变化',confirmed=True)
        self.assertEqual(self.f.line()['group_history'][0]['state'],'released')
        self.assertEqual(self.get('G1')['orders'],0)

    def test_unbound_alias_requires_other_checker_and_cannot_write_closed_period(self):
        self.group('G1','LOCAL-SKU')
        choice,=self.f.line()['line']['group_choices']
        self.assertTrue(choice['alias'])
        self.submit(choice['token'],who=self.f.fin)
        self.review(expected=403)
        with self.db:
            self.db.execute("UPDATE tr_windows SET ends_at=?",(fixture.SECOND+'T11:00:00',))
        self.review(who=self.f.admin,expected=400)
        self.review(who=self.f.admin,decision='rejected')
        self.submit(self.f.line()['line']['group_choices'][0]['token'])
        self.review(request_id=2)
        self.assertEqual(self.get('G1')['orders'],1)
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        self.f.sale('group_release',request_id=2,evidence='仓库变化',confirmed=True,expected=409)

    def test_physical_receipts_distinct_from_refunds_and_interceptions(self):
        self.group('G1')
        stock = lambda: [tuple(r) for r in self.db.execute('SELECT * FROM tr_stock')]
        before=stock()
        for kind,tracking,amount in [('退货退款','X1',2600),('拦截','X2',1000),('仅退款','',200)]:
            self.f.sale('after',who=self.f.ops,kind=kind,ticket=0,state='已确认',day=fixture.TODAY,
                        qty=1,refund=amount,carrier='快递',tracking=tracking,note='顾客申请')
        group=self.get('G1')
        self.assertEqual((group['expected_return'],group['intercepted'],group['unverified_return']),(1,1,1))
        self.assertEqual(group['verified_return'],0)
        proof=dict(who=self.f.ops,ticket=1,qty=1,tracking='X1',received_on=fixture.TODAY,
                   reference='IN-01-1',warehouse='仓G1',confirmed=True)
        for change in (dict(qty=2),dict(confirmed=False),dict(tracking='X3'),dict(ticket=2),dict(ticket=3),
                       dict(received_on=fixture.FIRST),dict(received_on='2026-12-03')):
            self.f.sale('return_submit',**dict(proof,**change),expected=400)
        self.f.sale('return_submit',**proof)
        self.assertEqual(self.get('G1')['verified_return'],0)
        self.review('return_decide')
        self.f.sale('return_submit',**dict(proof,reference='ｉｎ-01-1'),expected=400)
        self.f.sale('return_submit',**dict(proof,reference='NEW-REF'),expected=400)
        self.assertEqual(self.get('G1')['verified_return'],1)
        self.assertEqual(self.f.line()['line']['unverified_return'],0)
        self.assertEqual(self.get('G1')['net'],4000)
        self.assertEqual(stock(),before)
        self.assertNotIn('evidence',self.f.line(who=self.f.ops)['return_history'][0])

    def test_cross_month_return_receipt_keeps_prior_period_unchanged(self):
        self.group('G1')
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        self.f.sale('adjustment_submit',who=self.f.ops,ticket=0,kind='换货',reference='SWAP',state='已确认',
                    qty=1,refund=0,day=fixture.TODAY,carrier='快递',tracking='A',replacement='B',note='退回后换出')
        self.review('adjustment_decide')
        self.f.sale('return_submit',who=self.f.ops,ticket=1,qty=1,tracking='A',received_on=fixture.TODAY,
                    reference='IN-02-1',warehouse='仓G1',confirmed=True)
        self.review('return_decide')
        self.assertEqual(self.get('G1')['verified_return'],1)
        self.assertEqual(self.get('G1')['out_qty'],1)
        self.assertEqual(self.f.report()['rows'][0]['verified_return'],0)
        self.assertEqual(self.raw(),self.before)
