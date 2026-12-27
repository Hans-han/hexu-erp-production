"""Private offline after-sales tests; no API calls, writes, or fabricated real records."""
import json
import os
from datetime import timedelta
import unittest
from unittest.mock import patch

import invoice_need
from qa import local_operations, local_platform_after as after, local_wms
import test_local_wms as fixtures


class PlatformAfter(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.LogisticsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.orders=self.fixture.path
        self.root=self.orders.parent
        self.source=self.root/after.FILE
        self.same=dict(source_shop_key='JKY-'+'a'*64,web_order_no='01',order_no='S-1')
        self.one=self.fixture.row(1,web_sub_order_no='001',**self.same)
        self.two=self.fixture.row(2,web_sub_order_no='002',**self.same)
        self.fixture.old(self.one,self.two,self.fixture.row(3,'5010'))
        env=patch.dict(os.environ,ERP_DB=str(self.root/'nonexistent.sqlite3'))
        env.start()
        self.addCleanup(env.stop)

    def case(self, state='pending',**overrides):
        return dict(self.same,web_sub_order_no='002',case_id='000RF2',state=state,
                    observed_day=self.fixture.now.date().isoformat(),refund_cents=None,**{})|overrides

    def save(self,*rows,verified=True,observed=None):
        self.source.write_text(json.dumps(dict(format=after.FORMAT,method=after.METHOD,
           observed_at=str(observed or self.fixture.now), rows=rows,
           verified_orders=[self.same] if verified else [])))
        self.source.chmod(0o600)

    def page(self,**params):
        return local_operations.report(self.root,self.orders,dict(feature='售后订单',**params))

    def test_links_only_matching_shop_and_sub_order_including_null_amount(self):
        self.save(self.case(),self.case(source_shop_key='JKY-'+'b'*64))
        page=self.page()
        self.assertEqual(page['total'],2)
        self.assertEqual(page['summary']['platform_unmatched'],1)
        self.assertEqual(self.page(query='000RF2')['total'],2)
        linked,=[r for r in page['rows'] if r['match']=='已关联']
        self.assertEqual(linked['line_id'],self.two['line_id'])
        self.assertIsNone(linked['refund'])
        orders=local_operations.report(self.root,self.orders,dict(feature='平台订单',query='S-1'))
        self.assertEqual(orders['rows'][0]['platform_after']['case_count'],1)
        self.assertEqual(orders['rows'][0]['platform_after']['cases'][0]['line_id'],self.two['line_id'])
        self.assertNotIn('S-3',{r['order_no'] for r in page['rows']})
        with local_wms._open(self.orders) as idx:
            item,block=after.order_evidence(self.two,self.root,idx)
            sibling,sibling_block=after.order_evidence(self.one,self.root,idx)
        self.assertEqual(block,sibling_block)
        self.assertEqual(sibling['state'],'needs_review')
        self.assertEqual(sibling['cases'],[])
        self.assertEqual(item['cases'][0]['case_id'],'000RF2')
        self.assertEqual(item['state'],'needs_review')

    def test_invoice_gate_never_treats_absent_unknown_ambiguous_or_stale_as_zero(self):
        with self.assertRaisesRegex(ValueError,'未同步'):
            invoice_need.guard({'source':self.one},'invoice_request')
        self.save(verified=False)
        self.assertIn('未确认',after.invoice_hold(self.one))
        self.save(self.case())
        self.assertIn('待核',after.invoice_hold(self.one))
        self.assertIn('待核',after.invoice_hold(self.two))
        for action in ('invoice_request','invoice','invoice_handoff'):
            with self.assertRaisesRegex(ValueError,'待核'):
                invoice_need.guard({'source':self.one},action)
        invoice_need.guard({'source':self.one},'invoice_issued')
        self.save(self.case('closed_without_refund',refund_cents=0))
        self.assertEqual(after.invoice_hold(self.one),'')
        self.save(observed=self.fixture.now-timedelta(hours=7))
        self.assertIn('过期',after.invoice_hold(self.one))
        self.save(self.case('closed_without_refund',refund_cents=0))
        self.fixture.old(self.one,self.two,self.fixture.row(4,web_sub_order_no='002',**self.same))
        self.assertIn('待核',after.invoice_hold(self.one))
        self.assertEqual(self.page()['rows'][0]['match'],'关联待核对')

    def test_full_suite_uses_verified_scope_without_acceptance_flag(self):
        env=dict(ERP_FULL_SUITE='1', ERP_COMPACT_ONLY='1', ERP_DB=str(self.root/'ledger.db'),
                 ERP_JKY_ORDERS_FILE=str(self.orders))
        with patch.dict(os.environ,env,clear=True):
            self.assertIn('未同步',after.invoice_hold(self.one))
            self.assertEqual(after.invoice_hold(dict(order_no='offline')), '')
            self.save()
            self.assertEqual(after.invoice_hold(self.one),'')
            self.save(self.case())
            self.assertIn('待核',after.invoice_hold(self.one))
            self.save(observed=self.fixture.now-timedelta(hours=7))
            self.assertIn('过期',after.invoice_hold(self.one))
            self.save()
            os.environ['ERP_JKY_PLATFORM_AFTER_FILE']=str(self.root/'live.json')
            self.assertIn('未同步',after.invoice_hold(self.one))
            self.source.rename(self.root/'live.json')
            self.assertEqual(after.invoice_hold(self.one),'')
            del os.environ['ERP_JKY_ORDERS_FILE']
            self.assertIn('未同步',after.invoice_hold(self.one))

    def test_old_ledger_uses_newly_collected_platform_ids_only_for_unchanged_lines(self):
        old={k:v for k,v in self.one.items() if k not in ('source_shop_key','web_order_no','web_sub_order_no')}
        partial=dict(self.one,web_sub_order_no='')
        self.save(self.case('refund_reported',refund_cents=1))
        for row in (old,partial):
            self.assertIn('待核',after.invoice_hold(row))
        self.save(self.case('closed_without_refund',refund_cents=0))
        for row in (old,partial):
            self.assertEqual(after.invoice_hold(row),'')
        self.assertIn('待核',after.invoice_hold(dict(old,order_no='other')))
        offline=dict(old,line_id='JKY-'+'c'*64,order_no='offline')
        self.fixture.old(offline)
        self.source.unlink()
        self.assertEqual(after.invoice_hold(offline),'')

    def test_refunds_cannot_cross_shop_or_platform_order(self):
        self.save(self.case('refund_reported',refund_cents=1,source_shop_key='JKY-'+'b'*64),
                  self.case('refund_reported',refund_cents=1,web_order_no='02'))
        self.assertEqual(after.invoice_hold(self.one),'')
        self.save(self.case('refund_reported',refund_cents=1,order_no='S-split'))
        self.assertIn('待核',after.invoice_hold(self.one))

    def test_unmatched_split_order_is_not_clear(self):
        self.save(self.case('closed_without_refund',order_no='S-split'))
        with local_wms._open(self.orders) as idx:
            item,block=after.order_evidence(self.one,self.root,idx)
        self.assertIn('关联待核',block)
        self.assertEqual(item['state'],'needs_review')
        self.assertEqual(item['related_issue_lines'],1)

    def test_fail_closed_on_duplicate_or_unprivate_files(self):
        self.save(self.case(),self.case())
        with self.assertRaises(ValueError): self.page()
        self.save(self.case())
        self.source.chmod(0o644)
        with self.assertRaises(ValueError): self.page()
        self.assertIn('无法验证',after.invoice_hold(self.one))


if __name__=='__main__':
    unittest.main()
