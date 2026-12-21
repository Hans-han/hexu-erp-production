"""WSGI regression for sales receivables, net cash and proof-backed returns."""
import json
import unittest
from urllib.parse import urlencode

from business_desks import SALES,COLLECTION
import test_sales_finance as fixture


class CashTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.SalesFinance()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.admit()

    def refund(self,**changes):
        default=dict(ref='RETURN-01', original='PAY-001', amount=400, received=5200, confirmed=True,
                     paid_on=fixture.TODAY, evidence='退回凭证档案')
        self.f.sale('receipt_return',**dict(default,**changes))

    def balances(self,client='客户甲'):
        return self.f.fin.call(COLLECTION+'?'+urlencode(dict(view='balances', client=client)))['groups']

    def test_report_matches_pool_and_excess_is_not_net_against_another_debt(self):
        f=self.f
        r=f.entry(f.ops)
        f.ops.call(COLLECTION,dict(action='claim',item=r['item'],version=r['version']))
        f.collect(5200)
        f.refund(3000)
        f.admit(index=1,bill='AR-002',amount=7500)
        self.assertEqual(self.balances('另一客户'),[])
        g,=self.balances()
        self.assertEqual((g['balance'],g['excess'],g['pending'],g['count']),(7500,400,1,2))
        report=f.report(f.ops)['rows'][0]['collection']
        self.assertEqual((report['owner'],report['received'],report['balance'],report['excess']),
                         ('employee5',5200,None,400))
        self.refund()
        self.assertEqual(self.balances()[0]['returned'],400)
        self.assertEqual(f.report()['rows'][0]['collection']['status'],'需复核')
        f.admit(amount=0,received=4800)
        c=f.report(f.ops)['rows'][0]['collection']
        self.assertEqual((c['balance'],c['status'],c['owner'],c['received']),(0,'已收齐','employee5',4800))
        self.assertEqual(self.balances()[0]['pending'],0)
        self.assertEqual(self.balances()[0]['balance'],7500)

    def test_partial_full_return_with_history_and_no_secret_exposure(self):
        f=self.f
        f.collect(5200)
        f.refund(7800)
        self.refund(amount=2500)
        self.assertEqual(f.line()['cash_receipts'][0]['available'],2700)
        self.refund(received=2700,amount=2700,ref='RETURN-02',who=f.admin)
        f.admit(amount=0,received=0)
        r=f.entry()
        self.assertEqual((r['gross_received'],r['returned'],r['received'],r['balance']),(5200,5200,0,0))
        self.assertEqual([p['original'] for p in r['returns']],['PAY-001','PAY-001'])
        self.assertEqual(f.line()['cash_receipts'][0]['amount'],5200)
        self.assertEqual(f.db.execute("SELECT COUNT(*) FROM sd_changes WHERE action='receipt_return'").fetchone()[0],2)
        self.assertEqual(f.db.execute("SELECT COUNT(*) FROM cd_events WHERE kind='sales_return'").fetchone()[0],2)
        for role in (f.ops,f.editor):
            for response in (f.line(who=role), f.entry(role),f.report(role)):
                self.assertNotRegex(json.dumps(response,ensure_ascii=False),'RETURN-0|PAY-001|退回凭证档案')
        self.refund(ref='RETURN-03',amount=1,received=0,expected=400)

    def test_rejects_invalid_stale_duplicate_and_cross_line(self):
        f=self.f
        f.collect(5200)
        self.refund(expected=400)
        f.refund(3000)
        for role in (f.ops,f.editor,f.preview):
            self.refund(who=role,expected=403)
        for change in (dict(ref='pay-001'),dict(original='UNKNOWN'),dict(amount=401),dict(confirmed=False),
                       dict(amount=True),dict(evidence=''),dict(received=5199),dict(payer='其他'),
                       dict(paid_on=fixture.FIRST),dict(paid_on='2026-12-03')):
            self.refund(expected=400,**change)
        f.admit(index=1,bill='AR-002')
        self.refund(index=1,received=0,expected=400)
        self.refund(amount=100)
        self.refund(ref='ｒｅｔｕｒｎ-０１',received=5100,amount=300,expected=400)
        self.refund(ref='RETURN-02',received=5100,amount=301,expected=400)
        self.assertEqual(f.line()['received'],5100)
        self.assertEqual(f.db.execute('SELECT COUNT(*) FROM cd_returns').fetchone()[0],1)

    def test_dual_control_closed_period(self):
        f=self.f
        f.collect(5200)
        f.refund(3000)
        with f.db:
            f.db.execute('UPDATE fin_control SET dual=1')
        self.assertTrue(f.line()['return_locked'])
        self.refund(expected=400)
        with f.db:
            f.db.execute('UPDATE fin_control SET dual=0, closed_through=?',(fixture.FIRST,))
        self.refund(expected=409)
        self.assertEqual(f.line()['received'],5200)

    def test_invoice_needs_review_before_return(self):
        f=self.f
        f.invoice()
        f.collect(5200)
        f.refund(3000)
        self.refund(expected=400)
        self.assertEqual(f.line()['cash_returns'],[])

    def test_each_original_has_separate_limit(self):
        f=self.f
        f.collect(120)
        f.collect(5080,ref='PAY-002')
        f.refund(3000)
        self.refund(amount=121,expected=400)
        self.refund(amount=120)
        self.refund(received=5080,amount=1,ref='R2',expected=400)
        self.refund(received=5080,amount=280,original='pay-002',ref='R2')
        self.assertEqual(f.line()['received'],4800)
        self.assertEqual(f.entry()['excess'],0)

    def test_over_3000_rows_are_batched_in_stable_order_both_with_and_without_search(self):
        f=self.f
        raw=json.loads(f.db.execute('SELECT payload FROM sd_lines WHERE day=?',(fixture.FIRST,)).fetchone()[0])
        raw.pop('receivable')
        records=[]
        for i in range(3000):
            key='JKY-'+format(i,'064x')
            raw['source'].update(line_id=key,order_no='ARCHIVE-'+str(i))
            records.append((key,fixture.FIRST,json.dumps(raw,ensure_ascii=False)))
        with f.db:
            f.db.executemany('INSERT INTO sd_lines VALUES(?,?,?)',records)
        url=SALES+'?view=report&start='+fixture.FIRST+'&end='+fixture.FIRST
        ids=set()
        for i in range(4):
            out=f.fin.call(url+'&segment='+str(i))
            self.assertEqual((out['matched'],out['batch_size'],out['segment']),(3001,1000,i))
            self.assertEqual(len(out['rows']),1000 if i<3 else 1)
            ids.update(r['source']['line_id'] for r in out['rows'])
        self.assertEqual(len(ids),3001)
        summary_url=url.replace('view=report','view=period_summary')
        all_rows=f.fin.call(summary_url)
        self.assertEqual((all_rows['matched'],all_rows['held'],all_rows['included']),(3001,3000,1))
        self.assertEqual(all_rows['summary']['net'],out['summary']['net'])
        self.assertNotIn('rows',all_rows)
        held=f.fin.call(summary_url+'&q=archive-')
        self.assertEqual((held['matched'],held['held'],held['summary']),(3000,3000,None))
        self.assertEqual(f.fin.call(summary_url+'&q=no-match')['matched'],0)
        self.assertEqual(out['rows'][0]['collection']['balance'],5200)
        same=f.fin.call(url+'&segment=3&'+urlencode({'q':'客户甲'}))
        self.assertEqual(same['rows'],out['rows'])
        f.fin.call(url+'&segment=4',expected=400)
        f.fin.call(url+'&segment=-1',expected=400)
        f.publish(f.source+[json.loads(record[2])['source'] for record in records])
        full=f.fin.call(summary_url+'&'+urlencode({'q':'客户甲'}))
        self.assertEqual((full['included'],full['held']),(3001,0))
        self.assertEqual(full['summary'],dict(gross=7800*3001,net=7800*3001,refund=0,supply_total=4800*3001))

    def test_unverified_external_amounts_are_unknown_not_zero(self):
        f=self.f
        f.financial_snapshot()
        groups=f.fin.call(COLLECTION+'?view=balances')['groups']
        external=next(r for r in groups if r['origin']=='吉客云')
        self.assertEqual(external['known'],0)
        for name in ('balance','gross_received','returned','received','excess'):
            self.assertIsNone(external[name])
        self.assertEqual(f.report()['rows'][0]['collection']['status'],'需复核')
        self.assertIsNone(f.report()['rows'][0]['collection']['balance'])
