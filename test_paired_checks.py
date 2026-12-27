from copy import deepcopy
from unittest import TestCase, mock

from qa import paired_checks as checks, exception_queue as queue
from test_exception_queue import line


class PairedChecks(TestCase):
    def setUp(self):
        self.rows={'1':dict(ordered_at='2026-12-25 09:00:00')}
        self.items=[line(1)]
        self.doc=dict(
            invoices=[dict(start='2026-12-24 00:00:00',end='2026-12-24 23:59:59',headers=0,details=0),
                      dict(start='2026-12-25 00:00:00',end='2026-12-26 11:12:13',headers=0,details=0)],
            settlement=dict(start='2026-11-25 00:00:00',end='2026-12-26 11:12:13',total=0,matched=0),
            reference_at='2026-12-26 11:12:13',vendor=dict(codes=1,same_rows=1,same=1,unique=1,candidates=1))

    def test_observation_incomplete_or_not_empty(self):
        self.assertEqual(checks._summary(self.doc,self.rows,self.items)['barcodes'],1)
        for key,field,value in [('invoices','start','2026-12-25 00:00:01'),
               ('invoices','details',1),('invoices','headers',False),('settlement','total',1),
               ('settlement','end','2026-12-24 00:00:00'),('vendor','unique',0),('vendor','same_rows',2)]:
            doc=deepcopy(self.doc)
            (doc[key][-1] if key=='invoices' else doc[key])[field]=value
            self.assertIsNone(checks._summary(doc,self.rows,self.items))

    def test_no_cross_batch_observation(self):
        doc=dict(self.doc,format='paired.recheck.v1',binding='other')
        with mock.patch.object(checks.ev,'_json',return_value=doc),mock.patch.object(checks,'binding',return_value='current'),mock.patch.object(checks.os.path,'lexists',return_value=True):
            self.assertIsNone(checks._observation(mock.Mock(),self.rows,self.items))

    def test_receipt_search_ledger_reread_no_cross_tab_mutation(self):
        groups=queue._cards('paired',self.items)
        info={'1':dict(receipt_no='RK00123',qty=2,sale_cents=303,paired_cents=200,
                       supplier_sheet=True,supplier_match=True,product_warning='')}
        db=mock.Mock()
        db.execute.return_value=[]
        args=(db,groups,(self.rows,info,None))
        projected,rollup=checks.decorate(*args)
        self.assertEqual((rollup['unpriced'],rollup['purchase'],rollup['customer_quotes']),(1,200,0))
        self.assertEqual(queue._page(projected,'rk00123',0,'')[1][0]['diagnosis']['price_state'],'未核价')
        self.assertEqual(queue._page(projected,'rk00123',0,groups[0][0])[0],1)
        self.assertNotIn('diagnosis',groups[0][1][0])
        self.assertNotIn('price_state',info['1'])
        db.execute.return_value=[('1','{"source":{}}')]
        with mock.patch.object(checks.snap,'source_matches',return_value=True):
            self.assertEqual(checks.decorate(*args)[1]['unpriced'],0)

    def test_multi_line_card_does_not_inherit_first_line_evidence(self):
        groups=queue._cards('paired',[line(1,diagnosis={'price_state':'未核价'}),
                            line(2,order_no='j1',web_order_no='w1')])
        self.assertNotIn('diagnosis',queue._page(groups,'',0,'')[1][0])
