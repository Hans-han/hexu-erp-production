"""Exercise the loopback draft API through WSGI against disposable ledgers only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from datetime import timedelta
import json
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

import order_snapshot as snap
import server
from qa import local_jky_erp as local
from qa.p0_wsgi import TestClient as LocalClient

API = '/api/local-book'
OPERATIONS = API + '?book=operations'
EMPTY = dict(rows=[], version=0)
ACTION = dict(id='test', code='sku123', feature='产品管理', action='补录创建时间',
              created='2026-01-01T00:00')
INCOME = dict(id='draft-1', kind='income', party='测试付款方', day='2026-01-01',
              ref='TEST-001', order='', category='银行转账', note='', brand='',
              sourceId='', amount=1234)


def change(row=ACTION, version=0, book='operations'):
    return dict(book=book, rows=[row], version=version)


def post(client, payload, token):
    return client.request(API, method='POST', body=json.dumps(payload),
                          headers={'Content-Type':'application/json', 'X-CSRF-Token':token})


class LocalBooks(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch('socket.socket.connect', side_effect=AssertionError('禁止外联')))
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(local, 'ROOT', root))
        stack.enter_context(patch.object(local, 'ORDER_FILE', 'orders.sqlite3'))
        folder = root/'data'/'jky-private'
        folder.mkdir(parents=True, mode=0o700)
        self.snapshot = folder/local.ORDER_FILE
        now = snap._now()
        row = dict(line_id='JKY-'+'2'*64, order_no='TEST-ONLY', sku='sku123',
                   goods_name='隔离测试品', ordered_at=str(now), status='9090', qty=1,
                   gift=0, sale_cents=100, amount_cents=100, allocated_cents=100)
        snap.publish(self.snapshot, dict(rows=[row], start=str(now-timedelta(hours=1)),
                                         end=str(now), observed_at=str(now)))
        self.before = self.snapshot.read_bytes()

    def tearDown(self):
        self.assertEqual(self.snapshot.read_bytes(), self.before)

    @contextmanager
    def app(self, *, full=True, keep=False):
        with local.workspace(full=full, keep=keep) as password, \
                patch.object(server, 'application', local.local_app(10180, full=full)):
            client = LocalClient()
            client.call('/api/login', dict(username=local.FULL_USER if full else local.USER,
                                           password=password))
            yield client

    def test_save_read_update_and_reopen_same_local_ledger(self):
        with self.app(keep=True) as client:
            self.assertEqual(client.call(OPERATIONS), EMPTY)
            first = client.call(API, change())
            self.assertEqual(first, dict(rows=[ACTION], version=1))
            self.assertEqual(client.call(OPERATIONS), first)
            revised = dict(ACTION, created='2026-01-02T09:30')
            saved = client.call(API, change(revised, first['version']))
            self.assertEqual(saved, dict(rows=[revised], version=2))
            client.call('/api/logout', {})
        with self.app(keep=True) as reopened:
            self.assertEqual(reopened.call(OPERATIONS), saved)
        with self.app() as fresh:
            self.assertEqual(fresh.call(OPERATIONS), EMPTY)

    def test_concurrent_tabs_cannot_overwrite_the_winner(self):
        with self.app() as first:
            second = LocalClient()
            second.cookie, second.token = first.cookie, first.token
            tabs = [first, second]
            versions = [tab.call(OPERATIONS)['version'] for tab in tabs]
            self.assertEqual(versions, [0, 0])
            entries = [ACTION, dict(ACTION, created='2026-01-03T12:00')]
            barrier = Barrier(2, timeout=5)

            def submit(i):
                barrier.wait()
                return post(tabs[i], change(entries[i], versions[i]), tabs[i].token)

            with ThreadPoolExecutor(max_workers=2) as pool:
                replies = list(pool.map(submit, range(2)))
            statuses = [r['status'] for r in replies]
            self.assertCountEqual(statuses, [200, 409])
            winner = statuses.index(200)
            saved = dict(rows=[entries[winner]], version=1)
            self.assertEqual(json.loads(replies[winner]['body']), saved)
            self.assertEqual(second.call(OPERATIONS), saved)

    def test_anonymous_and_invalid_csrf_cannot_read_or_change_drafts(self):
        with self.app() as client:
            anonymous = LocalClient()
            self.assertEqual(anonymous.request(OPERATIONS)['status'], 403)
            self.assertEqual(post(anonymous, change(), client.token)['status'], 403)
            self.assertTrue(client.token)
            for token in ('', 'wrong-token'):
                self.assertEqual(post(client, change(), token)['status'], 403)
            self.assertEqual(client.call(OPERATIONS), EMPTY)
            client.call(API, change())
            client.call('/api/logout', {})
            self.assertEqual(client.request(OPERATIONS)['status'], 403)

    def test_invalid_book_rejected_without_advancing_revision(self):
        with self.app() as client:
            self.assertEqual(client.request(API+'?book=unknown')['status'], 400)
            self.assertEqual(post(client, change(book='unknown'), client.token)['status'], 400)
            self.assertEqual(client.call(OPERATIONS), EMPTY)

    def test_finance_operations_and_modules_have_independent_revisions(self):
        with self.app() as client:
            finance = API+'?book=accounts'
            modules = API+'?book=modules'
            client.call(API, change())
            self.assertEqual(client.call(finance), EMPTY)
            self.assertEqual(client.call(modules), EMPTY)
            self.assertEqual(client.call(API, change(INCOME, book='accounts')),
                             dict(rows=[INCOME], version=1))
            self.assertEqual(client.call(finance), dict(rows=[INCOME], version=1))
            self.assertEqual(client.call(OPERATIONS), dict(rows=[ACTION], version=1))
            self.assertEqual(client.call(modules), EMPTY)
            self.assertEqual(client.call('/api/local-stats?view=cash')['rows'], [])

    def test_account_source_totals_and_reference_integrity(self):
        receipt = dict(INCOME, id='r1', kind='receipt', category='销售回款', ref='R1',
                       sourceId=INCOME['id'], order='AR1', amount=1000)
        part = dict(receipt, id='r2', ref='R2', amount=234)
        with self.app() as client:
            url = API+'?book=accounts'
            invalid = [
                [receipt], [INCOME, dict(receipt, order='')],
                [INCOME, dict(receipt, party='付款人乙')],
                [INCOME, dict(receipt, day='2025-12-31')],
                [INCOME, receipt, dict(part, amount=235)],
                [INCOME, receipt, dict(part, ref='r1')],
                [INCOME, dict(INCOME, id='duplicate', ref='test-001')],
                [dict(INCOME, note='X'*161)], [dict(INCOME, sourceId='r1')],
                [dict(INCOME, day='2026-02-29')], [dict(INCOME, amount=True)],
                [dict(INCOME, amount=10000000000000)], [dict(INCOME, fee=4)],
            ]
            for i,rows in enumerate(invalid):
                with self.subTest(case=i):
                    payload = dict(book='accounts', rows=rows, version=0)
                    self.assertEqual(post(client, payload, client.token)['status'], 400)
            self.assertEqual(client.call(url), EMPTY)
            valid = [receipt, part, INCOME]
            client.call(API, dict(book='accounts', rows=valid, version=0))
            self.assertEqual(client.call(url), dict(version=1, rows=valid))
            self.assertEqual(client.call('/api/local-stats?view=cash')['rows'], [])

    def test_modules_and_report_settings_are_bounded_and_independent(self):
        saved = dict(name='客单价', by='sku', metric='sale', query={'from':'2026-01-01','q':'SKU'},
                     formula=dict(a='sale',b='orders',percent=False))
        with self.app() as client:
            for book,rows in [('modules',['catalog','ops-plan']),('templates',[saved]),('metrics',[saved])]:
                url = API+'?book='+book
                self.assertEqual(client.call(url), EMPTY)
                self.assertEqual(client.call(API,dict(book=book,rows=rows,version=0)),
                                 dict(rows=rows,version=1))
                invalid = ([['unknown'],['catalog','catalog'],[{}]] if book=='modules' else [
                    [dict(saved, formula=dict(a='other', b='orders', percent=True))],
                    [dict(saved, query={'to':'2026-01-01','from':'2026-01-02'})],
                    [dict(saved, name='x'*33)], [dict(saved, extra='private')],
                    [dict(saved, name=str(i)) for i in range(31)]])
                for rejected in invalid:
                    payload = dict(book=book,rows=rejected,version=1)
                    self.assertEqual(post(client,payload,client.token)['status'],400)
                self.assertEqual(client.call(url),dict(rows=rows,version=1))

    def test_operations_types_quantity_and_size_rules(self):
        material = dict(ACTION, feature='绑定产品辅料管理', action='辅料', material='M1',
                        material_name='测试辅料', qty=0.001)
        plan = dict(id='plan', feature='运营计划', code='plan-01', action='核对订单',
                    title='测试计划', day='2026-01-02', priority='常规', done=False)
        with self.app() as client:
            for payload in [change(dict(ACTION, flag=True)), change(dict(ACTION, done=1)),
                            change(dict(ACTION, created='错误时间')), change(version=False),
                            change(dict(material, qty=0.0001)), change(dict(material, qty=True)),
                            change(dict(plan, day='2026-99-99')),
                            dict(book='operations', rows=[ACTION,ACTION], version=0)]:
                self.assertEqual(post(client, payload, client.token)['status'], 400)
            self.assertEqual(client.call(OPERATIONS), EMPTY)
            client.call(API, dict(book='operations', rows=[plan,material],version=0))
            self.assertEqual(client.call(OPERATIONS), dict(rows=[plan,material],version=1))

    def test_book_is_per_user_and_finance_login_has_no_access(self):
        with self.app() as admin:
            client = LocalClient()
            other_pass, finance_pass = token_urlsafe(18), token_urlsafe(18)
            with closing(server.connect()) as db, db:
                server.maintain_user(db,'otheradmin',other_pass,'admin')
                server.maintain_user(db,'financeuser',finance_pass,'finance')
            admin.call(API,change())
            client.call('/api/login',dict(username='otheradmin',password=other_pass))
            self.assertEqual(client.call(OPERATIONS), EMPTY)
            client.call('/api/logout',{})
            client.call('/api/login',dict(username='financeuser',password=finance_pass))
            self.assertEqual(client.request(OPERATIONS)['status'],403)
            self.assertEqual(post(client,change(),client.token)['status'],403)
            self.assertEqual(admin.call(OPERATIONS), dict(rows=[ACTION],version=1))

    def test_orders_only_mode_disallows_both_read_and_write(self):
        with self.app(full=False) as client:
            for book in ('operations', 'accounts', 'modules'):
                with self.subTest(book=book):
                    self.assertEqual(client.request(API+'?book='+book)['status'], 403)
                    self.assertEqual(post(client, change(book=book), client.token)['status'], 403)


if __name__ == '__main__':
    unittest.main()
