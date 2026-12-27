"""Monthly gross recording figures are independent of the order filter."""
import datetime
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from business_desks import SALES
import invoice_requests
import test_sales_finance as fx
import trade


class InvoiceMonth(unittest.TestCase):
    def setUp(self):
        self.f = f = fx.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def pool(self, **params):
        query = dict(view='invoice_pool', start=fx.SECOND, end=fx.TODAY)
        return self.f.fin.call(SALES+'?'+urlencode(dict(query, **params)))

    def test_month_groups_number_across_order_dates(self):
        f = self.f
        f.invoice()
        self.assertEqual(self.pool()['total'], 0)
        self.assertEqual(self.pool()['month_issued']['total'], 7800)
        f.invoice(1)
        month = self.pool(status='pending')['month_issued']
        self.assertEqual(month, dict(month='2026-12',count=1,lines=2,total=15600,offset=0,
                                     rows=[dict(out_no='OUT-001',client='客户甲',day=fx.TODAY,
                                                total=15600,lines=2)]))
        for q in ('out-00','销项票号=OUT-001'):
            self.assertEqual(self.pool(start=fx.FIRST,q=q)['total'],2)
        self.assertEqual(self.pool(start=fx.FIRST,q='销项票号=OUT-00')['total'],0)
        filtered = self.pool(q='sim-1')['month_issued']
        self.assertEqual(filtered['lines'], 1)
        self.assertEqual(filtered['total'], 7800)
        self.assertEqual(self.pool(q='无此订单')['month_issued']['count'], 0)
        with patch.object(trade, 'today', return_value=datetime.date(2027,1,1)):
            self.assertEqual(self.pool()['month_issued']['lines'], 0)

    def test_red_note_does_not_change_original_gross_or_hide_reissue(self):
        f = self.f
        f.invoice()
        f.refund(1500)
        f.sale('invoice_correct',mode='full',out_no='OUT-001',credit_no='RD-1',
               amount=7800,qty=3,confirmed=True,evidence='红字凭据')
        self.assertEqual(self.pool()['month_issued']['total'],7800)
        info = dict(title_id=1,kind='专票',name='商品1',amount=6300)
        f.sale('invoice',incoming='商品1',in_no='IN-001',in_qty=3,in_amount=4800,out_qty=3,**info)
        f.sale('invoice_handoff',reference='TEST-H-X',confirmed=True,evidence='交接凭据')
        f.sale('invoice_issued',out_no='OUT-002',qty=3,confirmed=True,**info)
        month = self.pool()['month_issued']
        self.assertEqual((month['count'],month['total'],month['lines']), (2,14100,2))
        for out_no in ('OUT-001','OUT-002'):
            self.assertEqual(self.pool(start=fx.FIRST,q='销项票号='+out_no)['total'],1)
        self.assertEqual([row['out_no'] for row in month['rows']], ['OUT-002','OUT-001'])

    def test_summary_only_counts(self):
        f = self.f
        f.invoice()
        summary = invoice_requests.read(f.db, dict(view='invoice_summary'), dict(finance=True))
        api = f.fin.call(SALES+'?view=invoice_summary')
        self.assertEqual(api['month_issued'], summary['month_issued'])
        self.assertNotIn('rows',api)
        f.ops.call(SALES+'?view=invoice_summary',expected=403)
        self.assertEqual(set(summary), {'counts','month_issued','awaiting_receipt'})
        self.assertEqual(summary['month_issued'],dict(month='2026-12',count=1,lines=1,total=7800))
        self.assertEqual(summary['counts']['issued'],dict(count=1,total=7800))
        endpoint = SALES+'?view=invoice_summary'
        via_http = f.fin.call(endpoint)
        self.assertEqual(set(via_http), {'rights','version','counts','month_issued','awaiting_receipt'})
        self.assertEqual(via_http['awaiting_receipt'],0)
        self.assertEqual(via_http['month_issued'], summary['month_issued'])
        f.ops.call(endpoint, expected=403)
        f.preview.call(endpoint, expected=403)
        with self.assertRaises(PermissionError):
            invoice_requests.read(f.db, dict(view='invoice_summary'), dict(finance=False))

    def test_month_pagination(self):
        f = self.f
        f.invoice()
        raw = f.db.execute('SELECT payload FROM sd_lines WHERE day=?',(fx.FIRST,)).fetchone()[0]
        with f.db:
            for index in range(50):
                line = json.loads(raw)
                key = 'JKY-'+format(index,'064x')
                line['source']['line_id'] = key
                line['invoice']['issued']['out_no'] = 'ABC-'+str(index)
                f.db.execute('INSERT INTO sd_lines VALUES(?,?,?)',(key,fx.FIRST,json.dumps(line)))
        first = self.pool()['month_issued']
        second = self.pool(month_offset=50)['month_issued']
        self.assertEqual((first['count'],len(first['rows']),len(second['rows']),second['offset']), (51,50,1,50))
        self.assertNotIn(second['rows'][0],first['rows'])
