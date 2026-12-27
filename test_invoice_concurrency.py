"""Two independent sales and finance sessions race on a disposable WSGI ledger."""
from concurrent.futures import ThreadPoolExecutor
import secrets
from threading import Barrier
import unittest

from business_desks import SALES
import test_business_desks as desks
import test_invoice_requests as invoices


class InvoiceConcurrency(unittest.TestCase):
    login = desks.Desks.login

    def setUp(self):
        self.flow = invoices.Requests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.password = secrets.token_urlsafe(24)
        self.sales = ('sales_a', 'sales_b')
        self.finance = ('finance_a', 'finance_b')
        for name in self.sales + self.finance:
            role = 'sales' if name in self.sales else 'finance'
            self.flow.f.admin.call('/api/staff/credentials', dict(
                operation='create', username=name, role=role, password=self.password))
        with self.flow.f.db as db:
            db.execute('INSERT INTO staff_order_pool SELECT id FROM erp_users WHERE name IN (?,?)',
                       self.sales)

    def race(self, names, action, entries, version):
        clients = {name: self.login(name) for name in names}
        gate = Barrier(2, timeout=10)
        payload = dict(action=action, entries=entries, version=version)

        def submit(name):
            client = clients[name]
            gate.wait()
            try:
                result = client.call(SALES, payload)
            except ValueError:
                # The fixture raises for any response other than HTTP 200.
                if client.log[-1]['actual_status'] != 409:
                    raise
                result = None
            return name, client.log[-1]['actual_status'], result

        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = list(workers.map(submit, names))
        self.assertCountEqual([status for _, status, _ in attempts], [200, 409])
        winner, _, result = next(item for item in attempts if item[1] == 200)
        self.assertEqual(result['count'], 1)
        for client in clients.values():
            client.call('/api/logout', {})
        return winner, result

    def test_same_invoice_submitted_and_acknowledged_once_across_logins(self):
        entries = self.flow.entries[:1]
        seller, submitted = self.race(self.sales, 'invoice_request', entries,
                                      self.flow.pool()['version'])
        before = self.flow.pool(status='pending')
        self.assertEqual((before['total'], before['awaiting_receipt']), (1, 1))
        self.assertEqual(before['rows'][0]['invoice_request']['actor'], seller)
        ack = [dict(line_id=entries[0]['line_id'])]
        receiver, _ = self.race(self.finance, 'invoice_ack', ack, before['version'])

        # Fresh sessions must read the same batch and actors from the committed ledger.
        sales = self.login(seller)
        finance = self.login(receiver)
        after = self.flow.pool(actor=finance, status='pending')
        self.assertEqual((after['total'], after['awaiting_receipt']), (1, 0))
        self.assertEqual(after['counts']['pending'], dict(count=1, total=7800))
        request = after['rows'][0]['invoice_request']
        self.assertEqual(request['batch'], submitted['batch'])
        self.assertEqual(request['actor'], seller)
        self.assertEqual(request['received']['actor'], receiver)
        # A retry with a fresh version must also fail after the original request won.
        self.flow.write('invoice_request', entries, sales, expected=400, version=after['version'])
        self.flow.write('invoice_ack', ack, finance, expected=400, version=after['version'])
        journal = self.flow.f.db.execute(
            "SELECT action, actor FROM sd_changes WHERE action IN ('invoice_request','invoice_ack') ORDER BY id")
        self.assertEqual([tuple(row) for row in journal],
                         [('invoice_request', seller), ('invoice_ack', receiver)])
