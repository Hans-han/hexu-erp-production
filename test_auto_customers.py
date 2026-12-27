"""Offline regression tests for bound distribution evidence and non-authoritative clues."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from qa import auto_customers as customers


class BoundCustomers(unittest.TestCase):
    def setUp(self):
        self.path = Path('/tmp/offline/orders.sqlite3')
        scope = patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_FULL_SUITE='0',
                           ERP_JKY_ORDERS_FILE=str(self.path))
        scope.start()
        self.addCleanup(scope.stop)
        self.records = {}
        self.details = dict(rows={},groups={},terms={})
        self.ids = {}
        self.checks = {}
        self.conflicts = set()
        self.add('ORD-A',2)

    def add(self, number, n=1, code='', account='渠道名甲', kind='代发货'):
        self.details['groups'][number] = []
        for i in range(n):
            key = f'{number}-{i}'
            row = dict(order_no=number,web_order_no='W-'+number,ordered_at='2026-12-27 00:30:00',
                       line_id=key,sku='p'+str(i),qty=1,status='9090',gift=0)
            self.details['rows'][key] = row
            self.details['groups'][number].append(key)
            self.records[key] = dict(raw_line=row.copy(),channel='平台',account=account,
                                     order_type=kind,client_code=code,export_client=account,export_entity='')
            self.checks[key] = dict(identity=True,customer=False,amount=True,quote=False)

    def run_report(self):
        with patch.object(customers.sources,'_index',return_value=(self.records,{})):
            return customers.enrich(self.path,self.details,self.checks,self.ids,self.conflicts)

    def test_explicit_code_must_cover_every_sibling_and_never_invents_a_quote(self):
        for r in self.records.values():
            r.update(client_code='C001', export_entity='货品贸易有限公司')
        result = self.run_report()
        self.assertEqual((result['added'],result['confirmed_entities']), (1,1))
        self.assertEqual(self.ids,{k:('code','C001') for k in self.checks})
        self.assertTrue(all(v['customer'] and not v['quote'] for v in self.checks.values()))
        self.assertEqual(self.run_report()['added'],0)

    def test_same_channel_has_clues_not_automatic_customer_or_settlement(self):
        self.add('ORD-B',code='C001')
        self.add('ORD-C',kind='代销售')
        r = self.run_report()
        self.assertEqual((r['candidates'],r['groups'],r['code_hints']),(2,2,1))
        self.assertEqual((r['alias_only'],r['confirmed_entities']), (2,0))
        self.assertIn('ORD-B-0',self.ids)
        self.assertNotIn('ORD-A-0',self.ids)
        self.assertNotIn('ORD-C-0',self.ids)
        for name in ('C001','ORD-A','渠道名甲','平台'):
            self.assertNotIn(name,json.dumps(r,ensure_ascii=False))

    def test_alias_is_not_a_legal_entity(self):
        for r in self.records.values():
            r.update(client_code='C001', export_entity=r['account'])
        self.assertEqual(self.run_report()['confirmed_entities'],0)

    def test_no_partial_siblings_or_stale_identifiers(self):
        for r in self.records.values():
            r['client_code'] = 'C001'
        for changed in (dict(web_order_no='other'),dict(qty=4),dict(status='6000'),dict(gift=1)):
            with self.subTest(field=changed), patch.dict(self.details['rows']['ORD-A-0'],changed):
                self.assertEqual(self.run_report()['added'],0)
        self.details['groups']['ORD-A'].pop()
        self.assertEqual(self.run_report()['added'],0)
        self.assertFalse(self.ids)

    def test_no_link_on_sibling_code_ambiguity_or_mismatched_amount(self):
        self.records['ORD-A-0']['client_code']='C001'
        self.assertEqual(self.run_report()['conflicts'],1)
        self.conflicts.clear()
        self.records['ORD-A-1']['client_code']='C001'
        self.checks['ORD-A-0']['amount']=False
        self.assertEqual(self.run_report()['added'],0)
        self.assertFalse(self.ids)

    def test_no_cross_client_or_settlement_overwrite(self):
        for r in self.records.values():
            r.update(client_code='C001', export_entity='测试公司')
        self.ids['ORD-A-1']=('code','C002')
        self.assertEqual(self.run_report()['conflicts'],1)
        self.assertEqual(self.ids['ORD-A-1'],('code','C002'))
        self.ids.clear()
        self.conflicts.clear()
        self.details['terms']['ORD-A-1']=dict(linked=True,entity='其他公司')
        self.assertEqual(self.run_report()['conflicts'],1)
        self.assertFalse(self.ids)

    def test_multiple_source_codes_remove_history_hint_but_preserve_direct_codes(self):
        self.add('ORD-B',code='C001')
        self.add('ORD-C',code='C002')
        r=self.run_report()
        self.assertEqual((r['groups'],r['code_hints'],r['added']), (0,0,2))
        self.assertNotIn('ORD-A-1',self.ids)

    def test_local_only_and_no_evidence_fallback(self):
        with patch.dict(os.environ, ERP_FULL_SUITE='1'), patch.object(customers.sources,'_index') as load:
            self.assertEqual(customers.enrich(self.path,self.details,self.checks,self.ids,self.conflicts)['added'],0)
            load.assert_not_called()
        self.records.clear()
        self.assertEqual(self.run_report()['candidates'],0)

    def test_official_business_names_must_agree_and_placeholders_never_upgrade(self):
        for r in self.records.values():
            r.update(client_code='000000', export_entity='测试公司')
        self.assertEqual(self.run_report()['added'],0)
        for k,r in self.records.items():
            r.update(client_code='C001', export_client='甲贸易公司')
            r['raw_line']['source_client']='乙贸易公司'
            self.details['rows'][k]['source_client']='乙贸易公司'
        self.assertEqual(self.run_report()['conflicts'],1)
        self.assertFalse(self.ids)

    def test_grouped_order_count_capped_top_five(self):
        for i in range(8):
            self.add('ORD-X'+str(i),account='测试渠道'+str(i))
        r=self.run_report()
        self.assertEqual((r['groups'],r['candidates'],r['top_orders']),(9,9,5))
        self.assertEqual(len(r['top']),5)


if __name__ == '__main__':
    unittest.main()
