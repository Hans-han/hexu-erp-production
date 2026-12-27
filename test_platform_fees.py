"""Offline contract tests using isolated ERP sessions and JKY snapshots."""
import unittest
from urllib.parse import urlencode

from business_desks import SALES
import test_sales_finance as fixtures


class PlatformFees(unittest.TestCase):
    def setUp(self):
        f = self.f = fixtures.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.db = f.db
        self.rate(100)
        self.price(0)
        self.entries = [dict(order_no=r['order_no'], sku=r['sku'], platform='平台',
                             actual=90 - i*20, ref='PF-'+str(i), fee_day=fixtures.TODAY,
                             evidence='账单凭证'+str(i)) for i, r in enumerate(f.source)]

    def rate(self, bps):
        self.f.fin.call(SALES, dict(action='rate', platform='平台', bps=bps,
                                    version=self.f.fin.call(SALES)['version']))

    def price(self, i, sale=2600):
        self.f.sale('line', i, client='客户甲', brand='品牌', sku='SKU'+str(i+1),
                    platform='平台', sale=sale, supply=1600, freight=310, packing=50, other=0,
                    note=f"复核销售单价 {sale} 分")

    def read(self, who=None, expected=200, **fields):
        query = urlencode(dict(view='platform_fees', start=fixtures.FIRST, end=fixtures.TODAY, **fields))
        return (who or self.f.fin).call(SALES+'?'+query, expected=expected)

    def preview(self, entries, who=None, expected=200):
        body = dict(action='platform_fees', mode='preview', version=self.read()['version'],
                    entries=entries, start=fixtures.FIRST, end=fixtures.TODAY)
        result = (who or self.f.fin).call(SALES, body, expected=expected)
        if expected == 200:
            return dict(body, mode='save', confirmed=True, fingerprint=result['fingerprint'])

    def test_batch_rate_snapshot_summary_and_no_ar_change(self):
        self.f.admit()
        before = self.f.entry()
        self.price(1)
        self.rate(170)
        request = self.preview(self.entries)
        self.assertEqual(self.read()['summary']['pending'], 2)
        result = self.f.fin.call(SALES, request)
        self.assertEqual(result['saved'], 2)
        s = self.read()['summary']
        self.assertEqual((s['actual'], s['expected'], s['difference'], s['different']), (160, 156, 4, 2))
        item = self.read(self.f.admin, q='pf-0', status='diff')['rows'][0]
        self.assertEqual((item['difference'], item['fee']['evidence']), (12, '账单凭证0'))
        self.assertEqual(before, self.f.entry())
        self.f.fin.call(SALES, request, expected=400)
        self.preview(self.entries, expected=400)
        self.assertEqual(self.read(status='pending')['rows'], [])

    def test_invalid_statement_or_duplicates_never_partially_save(self):
        self.assertEqual(self.read()['summary']['unknown'], 1)
        self.preview(self.entries, expected=400)
        self.price(1)
        first, second = self.entries
        for change in (dict(ref='ＰＦ-0'), dict(ref='pf-0'), dict(ref='   '),
                       dict(evidence=''), dict(platform='other'), dict(order_no='None'),
                       dict(sku='missing'), dict(actual=7.89), dict(actual=-1), dict(actual=True),
                       dict(actual=7801), dict(fee_day='2026-11-30'), dict(fee_day='2026-12-03')):
            with self.subTest(change=change):
                self.preview([first, dict(second, **change)], expected=400)
        self.preview([first, dict(first, ref='PF-3')], expected=400)
        self.preview([dict(first, line_id=self.f.source[1]['line_id'])], expected=400)
        request = self.preview(self.entries)
        self.f.fin.call(SALES, dict(request, confirmed=False), expected=400)
        self.f.fin.call(SALES, dict(request, entries=[first]), expected=400)
        self.assertEqual(self.read()['summary']['pending'], 2)
        self.f.fin.call(SALES, self.preview([first]))
        self.preview([dict(second, ref='pf-0')], expected=400)
        self.assertEqual(self.read()['summary']['pending'], 1)

    def test_corrected_reference_frees_old_number_only(self):
        self.price(1)
        first,second=self.entries
        self.f.fin.call(SALES,self.preview([first]))
        row=self.read(q='PF-0')['rows'][0]
        correction=dict(first,line_id=row['line_id'],prior_id=row['fee']['id'],ref='PF-NEW',reason='原流水号有误')
        self.f.fin.call(SALES,self.preview([correction]))
        self.preview([dict(second,ref='pf-new')],expected=400)
        self.f.fin.call(SALES,self.preview([dict(second,ref='pf-0')]))

    def test_append_only_revision_and_drift(self):
        first = self.entries[0]
        self.f.fin.call(SALES, self.preview([first]))
        self.price(0, sale=3000)
        state = self.read(status='drift')['rows'][0]
        self.assertIsNone(state['difference'])
        self.assertEqual(state['fee']['basis']['expected'], 78)
        correction = dict(first, actual=90, prior_id=state['fee']['id'], line_id=state['line_id'])
        self.preview([correction], expected=400)
        correction.update(reason='核实原单定价')
        self.f.fin.call(SALES, self.preview([correction]))
        self.assertEqual(self.read(status='match')['rows'][0]['fee']['revision'], 2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_platform_fees').fetchone()[0], 2)
        self.preview([correction], expected=400)

    def test_internal_roles_and_module_restrictions(self):
        for who in (self.f.preview, self.f.ops, self.f.editor):
            self.read(who, expected=403)
            self.preview(self.entries[:1], who=who, expected=403)
        with self.db:
            self.db.execute('INSERT INTO staff_module_settings VALUES(4,?,1)', ('["sales"]',))
        self.read(self.f.fin, expected=403)
        self.read(self.f.admin)

    def test_stale_version_closed_period_or_cancelled_order(self):
        request = self.preview(self.entries[:1])
        self.rate(180)
        self.f.fin.call(SALES, request, expected=400)
        request = self.preview(self.entries[:1])
        self.f.publish([dict(self.f.source[0], status='5010'), self.f.source[1]])
        self.f.fin.call(SALES, request, expected=400)
        self.f.publish(self.f.source)
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?', (fixtures.FIRST,))
        self.f.fin.call(SALES, request, expected=400)
        self.assertEqual(self.read()['summary']['pending'], 2)


if __name__ == '__main__':
    unittest.main()
