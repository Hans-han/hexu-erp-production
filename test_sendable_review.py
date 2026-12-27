"""Exercise preflight with the real sales logic and an isolated, query-only ledger."""
from datetime import timedelta
import json
import os
import unittest
from unittest.mock import patch

import invoice_meta
import test_invoice_requests as requests
import test_sales_finance as fixture
from qa import local_platform_after as after, sendable_review


class SendableReview(unittest.TestCase):
    def setUp(self):
        self.api = api = requests.Requests()
        self.addCleanup(api.doCleanups)
        api.setUp()
        self.f = api.f
        env = patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance')
        env.start()
        self.addCleanup(env.stop)

    def read(self, start=fixture.FIRST, end=fixture.SECOND):
        f = self.f
        f.db.execute('PRAGMA query_only=ON')
        factory = f.db.row_factory
        f.db.row_factory = None
        before = f.db.total_changes
        try:
            data = sendable_review.read(f.path, f.db, start, end)
            self.assertEqual(f.db.total_changes, before)
            self.assertIsNone(f.db.row_factory)
        finally:
            f.db.row_factory = factory
            f.db.execute('PRAGMA query_only=OFF')
        for key in ('counts', 'incoming', 'after_sales'):
            self.assertEqual(sum(data[key].values()),data['total'])
        raw = json.dumps(data,ensure_ascii=False)
        for secret in ('JKY-', 'SIM-', '客户甲','模拟抬头','ZZ1234567890','员工','employee','SKU'):
            self.assertNotIn(secret,raw)
        return data

    def priced(self, index=0):
        self.f.sale('line',index,client='客户甲',brand='品牌',sku=self.f.source[index]['sku'],
                    platform='平台',sale=2600,supply=1600,freight=310,packing=50,other=0,
                    confirm_variance=True,note='差额已复核')
        self.f.sale('invoice_need',index,invoice_need='special')

    def test_proposal_is_not_submission_and_no_financial_settlement_required(self):
        self.assertEqual(self.read()['counts']['need'],2)
        self.f.sale('invoice_need',1,invoice_need='special')
        self.priced()
        result = self.read()
        self.assertEqual((result['sendable'],result['counts']['variance'],result['finance_ready']),(1,1,0))
        self.assertEqual(result['incoming']['missing'],2)
        self.f.sale('incoming_invoice',supplier='模拟供方',in_no='001',incoming=self.f.source[0]['goods_name'],
                    in_qty=3,in_amount=4800,confirmed=True)
        self.assertEqual(self.read()['finance_ready'],0)
        self.priced(1)
        self.api.write()
        result = self.read()
        self.assertEqual((result['sendable'],result['in_progress'],result['finance_ready']),(0,2,1))
        self.assertEqual(result['incoming']['registered'],1)
        self.api.write('invoice_return',self.api.reject,self.f.fin)
        result = self.read()
        self.assertEqual((result['counts']['returned'],result['finance_ready']),(1,0))

    def test_unique_compatible_title_and_closed_period(self):
        self.priced()
        self.f.sale('invoice_need',1,invoice_need='none')
        self.f.sale('title',title='未登记税号')
        self.assertEqual(self.read()['sendable'],1)
        self.f.sale('title',title='第二家',tax='ZZ1234567891')
        self.assertEqual(self.read()['counts']['title_choose'],1)
        with self.f.db:
            self.f.db.execute("DELETE FROM sd_titles WHERE tax!=''")
        self.assertEqual(self.read()['counts']['title_missing'],1)
        with self.f.db:
            self.f.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        result = self.read()
        self.assertEqual((result['counts']['closed'],result['exempt']),(1,1))

    def test_no_board_queries_per_unpriced_line_and_no_old_client_exemption(self):
        f = self.f
        f.source = [dict(row,line_id='JKY-'+k*64) for row,k in zip(f.source,'cd')]
        f.publish(f.source)
        f.sale('invoice_need',0,invoice_need='none')
        with patch.object(invoice_meta,'read',side_effect=AssertionError('未核价不逐笔查送审')):
            result = self.read()
            self.assertEqual((result['unpriced'],result['exempt'],result['counts']['unpriced']),(2,1,1))
            f.publish([dict(f.source[0],source_client='已换客户'),dict(f.source[1],gift=1)])
            result = self.read()
            self.assertEqual((result['total'],result['exempt'],result['counts']['unpriced']),(1,0,1))

    def test_ambiguous_platform_missing_stale_and_verified_evidence(self):
        f = self.f
        main = dict(source_shop_key='JKY-'+'a'*64,web_order_no='00101',order_no=f.source[0]['order_no'])
        first = dict(f.source[0],**main,web_sub_order_no='02',line_id='JKY-'+'e'*64)
        f.publish([first,f.source[1]])
        self.assertEqual(self.read()['after_sales']['missing'],1)
        out = f.path.parent / after.FILE
        def save(cases=(),age=0):
            out.write_text(json.dumps(dict(format=after.FORMAT,method=after.METHOD,
                observed_at=str(fixture.NOW-timedelta(hours=age)),rows=cases,verified_orders=[main])))
            out.chmod(0o600)
        save(age=7)
        self.assertEqual(self.read()['after_sales']['expired'],1)
        save()
        self.assertEqual(self.read()['after_sales']['verified'],1)
        save([dict(main,web_sub_order_no='02',case_id='R01',state='pending',
                   observed_day=fixture.TODAY,refund_cents=None)])
        self.assertEqual(self.read()['after_sales']['conflict'],1)
        save()
        f.publish([first,dict(first,line_id='JKY-'+'b'*64),f.source[1]])
        self.assertEqual(self.read()['after_sales']['conflict'],2)

    def test_interval_and_context(self):
        self.assertEqual(self.read(fixture.FIRST,fixture.FIRST)['total'],1)
        with self.assertRaises(ValueError):
            self.read('2026-10-01')
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT=''):
            with self.assertRaises(ValueError):
                self.read()


if __name__ == '__main__':
    unittest.main()
