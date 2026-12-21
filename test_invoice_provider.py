import unittest
from urllib.parse import urlencode
from dataclasses import replace

import invoice_provider
import test_invoice_export as export
import test_sales_finance as fixture


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.book = export.Workbook()
        self.addCleanup(self.book.doCleanups)
        self.book.setUp()
        self.f = self.book.f
        self.book.apply()
        self.query = dict(start=fixture.FIRST, end=fixture.SECOND,view='invoice_preflight')
        self.url = fixture.SALES+'?'+urlencode(self.query)

    def test_checks_only_never_issues(self):
        f = self.f
        for user in (f.ops, f.editor, f.preview):
            user.call(self.url, expected=403)
        first = f.fin.call(self.url)
        self.assertEqual((first['provider_status'],first['count'],first['unchecked']),('unconfigured',0,1))
        f.confirm(f.groups()['in'])
        before = f.fin.call(fixture.SALES)['version']
        response = f.fin.call(self.url)
        self.assertEqual((response['count'],response['total_cents'],response['unchecked']),(1,7800,0))
        self.assertNotIn('ZZ1234567890',str(response))
        self.assertEqual(f.fin.call(fixture.SALES)['version'],before)
        f.sale('invoice_handoff', reference='REF-123', confirmed=True, evidence='交接存档')
        self.assertEqual(f.fin.call(self.url)['count'],0)

    def test_contract(self):
        f = self.f
        f.confirm(f.groups()['in'])
        def prepare():
            return list(invoice_provider.prepare(f.db,self.query,dict(finance=True)))[0]
        line = prepare()
        self.assertEqual((line.kind,line.order_no,line.buyer,line.product,line.amount_cents,line.quantity),
                         ('专票','SIM-1','模拟抬头','商品1',7800,3))
        self.assertEqual(prepare().request_key,line.request_key)
        self.assertNotEqual(replace(line,amount_cents=7500).request_key,line.request_key)
        self.assertFalse(hasattr(invoice_provider,'submit'))
