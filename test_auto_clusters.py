"""Offline tests for optional administrator-only distribution grouping."""
import copy
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from qa import auto_clusters as clusters


class Clusters(unittest.TestCase):
    def setUp(self):
        self.path = Path('/tmp/offline/orders.sqlite3')
        env = patch.dict(os.environ,dict(ERP_LOCAL_CONTEXT='acceptance',ERP_JKY_ORDERS_FILE=str(self.path)),clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.rows, self.orders, self.routes = {}, [], {}
        self.add('A','甲',2)
        self.add('B','甲')
        self.add('C','乙')

    def add(self,no,account,n=1):
        order = dict(order_no=no,web_order_no='WEB-'+no,ordered_at='2026-12-23 01:00:00')
        lines = []
        for i in range(n):
            key = no+'-'+str(i)
            line = dict(order,line_id=key,sku='S1',gift=0,status='9090',qty=2)
            self.rows[key] = dict(raw_line=line.copy(),channel='渠道',account=account,order_type='分销')
            lines.append(line)
        self.orders.append(dict(order,lines=lines,whole=True,state='exception'))
        self.routes[no] = dict(user_id=None,owner='',reason_code='no_owner')

    def read(self):
        with patch.object(clusters.sources,'_index',return_value=(self.rows,{})):
            return clusters.groups(self.path,self.orders,self.routes)

    def test_one_order_one_group_deterministic_top_five(self):
        for i in range(6):
            self.add('extra'+str(i),'店铺'+str(i))
        frozen = copy.deepcopy((self.orders,self.routes,self.rows))
        result, mapping = self.read()
        self.assertEqual((self.orders,self.routes,self.rows),frozen)
        self.assertEqual((result['groups'],result['orders'],result['top_orders']),(8,9,6))
        self.assertEqual(len(result['top']),5)
        self.assertEqual(mapping['A'],mapping['B'])
        self.assertNotEqual(mapping['A'],mapping['C'])
        self.assertEqual(result['top'][0],dict(id=mapping['A'],label='渠道 · 甲',orders=2))
        self.assertRegex(mapping['A'],r'^[0-9a-f]{64}$')
        self.orders.reverse()
        self.assertEqual(self.read(),(result,mapping))

    def test_unowned_only(self):
        for change in (dict(user_id=2),dict(proposed_user_id=2),dict(owner='甲'),dict(reason_code='no_account')):
            with self.subTest(change=change), patch.dict(self.routes['A'],change):
                self.assertNotIn('A',self.read()[1])
        for change in (dict(whole=False),dict(state='ready'),dict(state='submitted')):
            with self.subTest(change=change), patch.dict(self.orders[0],change):
                self.assertNotIn('A',self.read()[1])
        self.routes.clear()
        self.assertIsNone(self.read())

    def test_changed_or_partial_orders_never_inherit_a_group(self):
        with patch.dict(self.orders[0]['lines'][0],dict(sku='new')):
            self.assertNotIn('A',self.read()[1])
        with patch.dict(self.rows['A-0'],dict(account='乙')):
            self.assertNotIn('A',self.read()[1])
        with patch.dict(self.rows['C-0'],dict(account='someone@example.test')):
            self.assertNotIn('C',self.read()[1])
        self.orders[0]['lines'].pop()
        self.assertNotIn('A',self.read()[1])

    def test_customer_conflict_suppresses_group_not_other_orders(self):
        self.rows['A-0']['client_code']='a1'
        self.rows['B-0']['client_code']='b2'
        self.assertEqual(list(self.read()[1]),['C'])

    def test_optional_evidence_and_local_only(self):
        with patch.object(clusters.sources,'_index',side_effect=ValueError('changed')):
            self.assertIsNone(clusters.groups(self.path,self.orders,self.routes))
        with patch.dict(os.environ,dict(ERP_FULL_SUITE='1')), patch.object(clusters.sources,'_index') as read:
            self.assertIsNone(clusters.groups(self.path,self.orders,self.routes))
            read.assert_not_called()
        self.rows.clear()
        self.assertIsNone(self.read())


if __name__ == '__main__':
    unittest.main()
