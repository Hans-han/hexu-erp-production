"""Offline finance workbook checks against the same ledger and payment state as the UI."""
import json
from unittest.mock import patch
import unittest
from urllib.parse import urlencode

from business_desks import SALES
from test_invoice_export import rows
import test_sales_finance as fixture


class Statements(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def get(self, role=None, expected=200, **kwargs):
        params = dict(start=fixture.FIRST,end=fixture.SECOND,view='period_excel')
        return (role or self.f.fin).call(SALES+'?'+urlencode(dict(params, **kwargs)), expected=expected)

    def test_cash_movement_and_invoice_verification_are_separate_from_sales(self):
        f = self.f
        f.invoice()
        f.invoice(1)
        f.confirm(f.groups()['in'])
        f.admit()
        report = f.report()
        cash = self.get(end=fixture.FIRST)
        self.assertEqual(report['page_check'],cash['page_check'])
        f.collect(1200)
        newer = self.get(end=fixture.FIRST)
        self.assertEqual(newer['version'], report['version'])
        self.assertNotEqual(newer['page_check'],report['page_check'])
        headers,values = rows(newer)
        self.assertEqual(len(headers),len(values))
        d = dict(zip(headers,values))
        self.assertEqual((d['订单号'], d['进项整票状态'], d['销项整票状态']),
                         ('SIM-1','整票金额一致','待核对'))
        self.assertEqual([float(d[field]) for field in ('售后净额','净收金额','未收金额','销项实开金额')],
                         [78,12,40,78])
        self.assertEqual(d['手续费估算'],'')
        self.assertNotRegex(str(values),'ZZ1234567890|PAY-001|财务留档|银行凭据')

    def test_submitted_returned_and_refunded_approval_states(self):
        f = self.f
        request = dict(line_id=f.source[0]['line_id'],kind='专票',title_id=1,note='')
        f.ops.call(SALES,dict(action='invoice_request',entries=[request],version=f.report()['version']))
        self.assertEqual(f.report()['rows'][0]['invoice_status'],'待审核')
        f.refund(20)
        self.assertEqual(f.report()['rows'][0]['invoice_status'], '需复核')
        f.fin.call(SALES,dict(action='invoice_return',version=f.report()['version'],
                              entries=[dict(line_id=request['line_id'],reason='售后金额变动')]))
        self.assertEqual(f.report()['rows'][0]['invoice_status'], '已退回')

    def test_finance_only_fail_closed_and_unknown_amounts(self):
        f = self.f
        for role in (f.ops,f.preview,f.editor):
            self.get(role, expected=403)
        with patch('sales_desk.REPORT_MAX',1):
            self.get(expected=400)
            self.get(q='商品',expected=400)
        self.get(segment=1,expected=400)
        f.publish([dict(f.source[0],status='4121'),f.source[1]])
        doc = self.get(role=f.admin)
        self.assertEqual((doc['count'],doc['held'],doc['total_cents']),(1,1,7800))
        self.assertNotIn('SIM-1',str(rows(doc)))
        self.assertEqual(self.get(q='sim-2')['count'],1)
        for keyword in ['SIM-1','NOT-FOUND']:
            result = self.get(q=keyword)
            self.assertEqual((result['count'],result['content'],result['total_cents']),(0,'',None))

    def test_cross_batch_and_leading_zeroes_without_formulas(self):
        f = self.f
        line = json.loads(f.db.execute('SELECT payload FROM sd_lines WHERE day=?',(fixture.FIRST,)).fetchone()[0])
        lines, sources = [], list(f.source)
        line['note'] = '=1+2'
        for i in range(1000):
            key = 'JKY-'+format(i,'064x')
            line['source'] = dict(line['source'],line_id=key,order_no=str(i).zfill(20))
            lines.append((key,fixture.FIRST,json.dumps(line,ensure_ascii=False)))
            sources.append(line['source'])
        with f.db:
            f.db.executemany('INSERT INTO sd_lines VALUES(?,?,?)',lines)
        f.publish(sources)
        report = self.get(view='report',segment=1)
        result = self.get(segment=1)
        self.assertEqual(result['page_check'],report['page_check'])
        self.assertEqual((result['count'],result['held'],result['total_cents']), (1002,0,1002*7800))
        header,*values = rows(result)
        self.assertEqual(len({row[header.index('商品行 ID')] for row in values}),1002)
        self.assertEqual(values[1][header.index('订单号')],'0'*20)
        self.assertEqual(values[1][header.index('备注')],'=1+2')
        self.assertEqual(values[1][header.index('未收金额')],'')
        self.assertEqual(values[1][header.index('应收状态')],'未核定')
