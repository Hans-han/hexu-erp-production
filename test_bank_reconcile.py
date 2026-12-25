import base64
import unittest
import bank_reconcile
import jobs
from business_desks import SALES
import test_sales_finance as fx


class Bank(unittest.TestCase):
    def setUp(self):
        self.f=f=fx.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def entry(self,ref='PAY-001',amount='78.00',order='SIM-1',invoice='',client='客户甲'):
        return '\t'.join((ref,order,fx.TODAY,client,self.f.source[0]['sku'],'收款方',invoice,amount))

    def check(self,text,who=None,expected=200,**overrides):
        report=self.f.report()
        body=dict(action='bank_check',version=report['version'],start=fx.FIRST,end=fx.FIRST,
                  page_check=report['page_check'],format='paste',content=text)
        return (who or self.f.fin).call(SALES,dict(body,**overrides),expected=expected)

    def test_exempt_still_checks_payments(self):
        f=self.f
        self.assertIn('未回录销项票',self.check(self.entry())['lines'][0]['status'])
        f.sale('invoice_need',invoice_need='none')
        f.admit(amount=7800)
        f.collect(7800)
        self.assertEqual(self.check(self.entry())['balanced'],1)
        self.assertEqual(self.check(self.entry(amount='77.00'))['balanced'],0)

    def test_fully_paid_and_effective_invoice(self):
        f=self.f
        f.invoice()
        for g in f.groups().values():
            f.confirm(g)
        f.admit(amount=7800)
        f.collect(7800)
        original=f.report()
        result=self.check(self.entry(invoice='OUT-001'))
        self.assertEqual(result['balanced'],1,result)
        self.assertEqual(result['lines'][0]['delta'],0)
        self.assertEqual(result['lines'][0]['invoice_delta'],0)
        self.assertEqual(result['bank'][0]['status'],'已登记收款')
        self.assertEqual(self.check(self.entry(amount='77'))['excluded'],1)
        self.assertEqual(self.check(self.entry(ref='OTHER'))['balanced'],0)
        self.assertEqual(self.check(self.entry(invoice='OTHER'))['excluded'],1)
        self.assertEqual(self.f.report(),original)

    def test_multiple_refunds_and_duplicates(self):
        r=self.check('\n'.join((self.entry('A','42.01'),self.entry('B','-2'),
            self.entry('C','30'),self.entry('ｃ','30'),self.entry('D',order='OTHER'),
            self.entry('E',client='客户乙'))))
        self.assertEqual(r['excluded'],4)
        self.assertEqual(r['total'],4001)
        self.assertEqual(r['lines'][0]['refund'],200)
        self.assertEqual(r['lines'][0]['delta'],-3799)
        self.assertIn('部分到账',r['lines'][0]['status'])
        self.assertIn('超收',self.check(self.entry(amount='79.00'))['lines'][0]['status'])
        self.assertIsNone(self.check(self.entry(order='other'))['lines'][0]['bank'])
        self.assertEqual(len(self.f.pool()['rows']),0)

    def test_permissions_and_bad_inputs(self):
        for who in (self.f.ops,self.f.editor,self.f.preview):
            self.check(self.entry(),who=who,expected=403)
        for bad in ('0','+2.30','0.015','1e2','NaN',''):
            self.check(self.entry(amount=bad),expected=400)
        self.check(self.entry(),page_check='stale',expected=400)
        self.check(self.entry(),expected=400,force=True)
        self.check(self.entry(),expected=400,format='xlsx',content='bad!')

    def test_file_uploads_and_original_holds(self):
        header=bank_reconcile.HEADER
        row=self.entry(amount='30.09').split('\t')
        for ext,raw in [('csv',(','.join(header)+'\n'+','.join(row)).encode('utf8')),
                       ('xlsx',jobs.xlsx(header,[row]))]:
            check=self.check(base64.b64encode(raw).decode(),format=ext)
            self.assertEqual(check['total'],3009)
        f=self.f
        f.publish([dict(f.source[0],status='4121'),f.source[1]])
        result=self.check(self.entry())
        self.assertEqual(result['excluded'],1)
        self.assertIsNone(result['lines'][0]['sale'])

    def test_recorded_refund_matches_signed_proof_and_payment(self):
        f=self.f
        f.admit()
        f.collect(5200)
        f.refund(3000)
        f.sale('receipt_return',ref='BACK-001',original='PAY-001',amount=400,received=5200,
               confirmed=True,paid_on=fx.TODAY,evidence='退回凭证')
        result=self.check(self.entry(amount='52')+'\n'+self.entry('BACK-001','-4'))
        self.assertEqual(result['bank'][1]['status'],'已登记退款')
        self.assertEqual(result['lines'][0]['bank'],4800)
        self.assertEqual(result['lines'][0]['delta'],0)
        self.assertNotEqual(result['lines'][0]['status'],'核对一致')
        self.assertEqual(self.check(self.entry('BACK-001','4'))['excluded'],1)

    def test_module_restriction_and_numeric_invoice_identifier(self):
        header=bank_reconcile.HEADER
        row=self.entry().split('\t')
        row[6]=123
        content=base64.b64encode(jobs.xlsx(header,[row])).decode()
        self.check(content,format='xlsx',expected=400)
        with self.f.db:
            self.f.db.execute("""INSERT INTO staff_module_settings VALUES(4,'["sales","finance"]',1)""")
        self.check(self.entry(),expected=403)
