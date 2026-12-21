"""Actual compact sessions and SQLite, with no external model or message delivery."""
from urllib.parse import urlencode
from unittest.mock import patch
import unittest

import test_business_desks as fixtures
from assistant_collection import pool_page
import trade

POOL = '/api/collection-desk?view=assistant_pool'
SPLIT = '/api/collection-desk?view=assistant_split'


class Totals(unittest.TestCase):
    def test_pending_excess_and_page_boundaries(self):
        active = dict(principal=200, balance=150, issue='', active=True, status='已逾期')
        excess = dict(active, balance=-3000, active=False, status='多收待核')
        pending = dict(active, balance=None, principal=None, active=False, status='待确认')
        review = dict(active, issue='原单有变化', active=False, status='需复核')
        source = dict(state='stale')
        rows = [active]*9 + [excess, pending, review]
        page = pool_page(rows, 8, '2026-12-21', source)
        self.assertEqual((page['total'], page['late'], page['pending'], page['amount']), (12,9,2,1350))
        self.assertEqual([r['outstanding'] for r in page['rows']], [150, None, None, None])
        self.assertIsNone(pool_page([pending, review], 0, '', source)['amount'])
        self.assertIsNone(pool_page([dict(active, balance=2**53)], 0, '', source)['amount'])


class EmployeeCollection(unittest.TestCase):
    setUp = fixtures.Desks.setUp
    login = fixtures.Desks.login

    def create(self, uid, role, modules=None):
        name = 'employee' + str(uid)
        with self.db:
            self.db.execute("INSERT INTO erp_users SELECT ?,?,password_hash,'editor' FROM erp_users WHERE id=2",
                            (uid, name))
            self.db.execute("INSERT INTO erp_job_roles VALUES(?,?)", (uid, role))
        if modules:
            account = next(r for r in self.client.call('/api/staff')['rows'] if r['name'] == name)
            self.client.call('/api/staff/modules', dict(username=name, modules=modules, version=account['version']))
        return self.login(name)

    def test_pool_matches_desk_with_no_private_fields_or_write(self):
        with self.db:
            trade.seed(self.db)
        ops = self.create(4, 'operations', ['assistant', 'collection'])
        finance = self.create(5, 'finance')
        row = ops.call('/api/collection-desk?filter=free')['rows'][0]
        ops.call('/api/collection-desk', dict(action='claim', item=row['item'], version=row['version']))
        with patch('llm_provider.complete', side_effect=AssertionError('unexpected model call')):
            result = ops.call(POOL+'&filter=mine')
            self.assertEqual(result['total'], 1)
            first = result['rows'][0]
            self.assertEqual(first['owner'], 'employee4')
            self.assertEqual(result['amount'], row['balance'])
            self.assertEqual(first['outstanding'], row['balance'])
            self.assertFalse({'events','proofs','note','evidence','version','item'} & first.keys())
            self.assertEqual(finance.call(POOL+'&filter=mine')['rows'], [])
            self.assertEqual(finance.call(POOL+'&'+urlencode({'q':row['bill']}))['total'], 1)
            empty = finance.call(POOL+'&q=CONFIDENTIAL_FILTER')
            self.assertIsNone(empty['amount'])
            self.assertEqual(empty['total'], 0)
            self.assertEqual(ops.call(POOL)['source'], 'restricted')
            self.assertEqual(ops.call(POOL+'&filter=mine')['rows'], result['rows'])
        self.cli.assert_not_called()
        self.assertNotIn('CONFIDENTIAL_FILTER', str([r[0] for r in self.db.execute('SELECT details FROM erp_trace')]))

    def test_personal_roles_and_modules(self):
        preview = self.login('preview')
        for person in [preview, self.create(4, 'finance', ['assistant']), self.create(5, 'operations', ['collection'])]:
            person.call(POOL, expected=403)
            person.call(SPLIT, expected=403)
        for person in [self.create(6,'finance'), self.create(7,'operations')]:
            person.call(POOL)
            person.call(SPLIT, expected=403)
        self.client.call(POOL+'&action=collect',expected=400)
        self.client.call(SPLIT+'&q=sk-1234567890123456',expected=400)
        self.client.call(SPLIT+'&day=2025-02-29',expected=400)
        self.client.call(SPLIT+'&offset=-1',expected=400)
        self.client.call(POOL+'&q=test&q=other',expected=400)

    def test_split_rows_filtered_at_allocation_level_and_paged(self):
        with self.db:
            for i in range(10):
                ref = 'PRIVATE-REF-'+str(i)
                self.db.execute("""INSERT INTO cd_proofs VALUES(?,'split','payer','payee',?,1000,
                    'private evidence','operator','2026-07-04','controller','private instructions')""",
                    (ref, '2026-07-03' if i==9 else '2026-07-04'))
                self.db.executemany("INSERT INTO cd_splits VALUES(?,?,?,?,?)",
                    [(ref,'9007199254740993','1','甲公司',900),(ref,'123','2','乙公司',100)])
        url = SPLIT+'&q=9007199254740993&day=2026-07-04'
        page = self.client.call(url)
        self.assertEqual((page['total'],len(page['rows']),page['amount']), (9,8,8100))
        last = self.client.call(url+'&offset=8')
        self.assertEqual((len(last['rows']),last['amount']), (1,8100))
        self.assertEqual(len({r['ref'] for r in page['rows']+last['rows']}), 9)
        self.assertEqual(page['rows'][0]['account'],'9007199254740993')
        for name in ('乙公司','private evidence','private instructions','payer','payee'):
            self.assertNotIn(name,str(page))
        self.assertEqual(self.client.call(SPLIT+'&'+urlencode({'q':'乙公司'}))['amount'],1000)
        self.assertEqual(self.client.call(SPLIT+'&q=PRIVATE-REF-1')['amount'],1000)
        self.assertEqual(self.client.call(SPLIT)['amount'],10000)
        self.assertNotIn('PRIVATE-REF',str([r[0] for r in self.db.execute('SELECT details FROM erp_trace')]))
