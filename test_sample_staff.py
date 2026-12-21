"""Exercise the isolated workshop using disposable WSGI sessions and SQLite."""
import os
import unittest
from unittest.mock import patch

import access
import business_desks
import test_business_desks as fixture


class SampleStaff(unittest.TestCase):
    setUp = fixture.Desks.setUp
    login = fixture.Desks.login

    def add(self):
        self.client.call('/api/staff/credentials', dict(operation='create', username='worker',
                         role='editor', password=self.password, display_name='业务员工'))
        return self.login('worker')

    @patch.dict(os.environ, ERP_LOCAL_CONTEXT='sample', ERP_SAMPLE_FULL_STAFF='1')
    def test_full_business_but_not_account_administration(self):
        worker = self.add()
        session = worker.call('/api/session')
        self.assertEqual(session['role'], 'editor')
        self.assertEqual(set(session['desk_writes']), business_desks.PATHS)
        for key in ('agent_feed', 'can_manage_contracts', 'can_plan_stock', 'can_write_products'):
            self.assertTrue(session[key],key)
        worker.call('/api/finance-control')
        worker.call('/api/credit')
        self.assertTrue(worker.call('/api/sales-desk')['rights']['finance'])
        worker.call('/api/collection-desk')
        worker.call('/api/staff', expected=403)
        worker.call('/api/staff/credentials', dict(operation='create',username='other',
                                                  role='editor',password=self.password), expected=403)
        worker.call('/api/staff/status', dict(username='second', enabled=False), expected=403)
        worker.call('/api/staff/modules', dict(username='second', modules=['trade']), expected=403)
        member = next(m for m in self.client.call('/api/staff')['rows'] if m['name']=='worker')
        self.client.call('/api/staff/modules',dict(username='worker',version=member['version'],modules=['trade']))
        self.assertFalse(worker.call('/api/session')['authenticated'])
        worker = self.login('worker')
        worker.call('/api/trade/stock')
        worker.call('/api/finance-control', expected=403)
        self.assertFalse(worker.call('/api/session')['agent_feed'])
        member = next(m for m in self.client.call('/api/staff')['rows'] if m['name']=='worker')
        self.client.call('/api/staff/status',dict(username='worker',enabled=False,expected_version=member['version']))
        self.assertFalse(worker.call('/api/session')['authenticated'])

        worker.call('/api/login',dict(username='worker', password=self.password),expected=401)
        member = next(m for m in self.client.call('/api/staff')['rows'] if m['name']=='worker')
        self.assertFalse(member['enabled'])
        self.client.call('/api/staff/status',dict(username='worker',enabled=True,expected_version=member['version']))
        restored = self.login('worker')
        self.assertEqual(restored.call('/api/session')['modules'], ['trade'])
        restored.call('/api/trade/stock')
        restored.call('/api/finance-control', expected=403)
        member = next(m for m in self.client.call('/api/staff')['rows'] if m['name']=='worker')
        self.client.call('/api/staff/modules',dict(username='worker',version=member['version'],modules=None))
        restored = self.login('worker')
        restored.call('/api/finance-control')
        restored.call('/api/staff',expected=403)

    def test_no_business_expansion_outside_isolated_workshop(self):
        worker = self.add()
        for context, flag in [('reports','1'),('sample','0'),('','1')]:
            with patch.dict(os.environ, ERP_LOCAL_CONTEXT=context, ERP_SAMPLE_FULL_STAFF=flag):
                self.assertFalse(access.can_finance('editor'))
                self.assertFalse(worker.call('/api/session')['agent_feed'])
                worker.call('/api/finance-control',expected=403)
