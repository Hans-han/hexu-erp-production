"""Only temporary shipping snapshots. No live account, network or external operations."""
from contextlib import closing
import sqlite3
import unittest

import test_order_actions as actions
import test_local_books as books


class PackingEvidence(unittest.TestCase):
    def setUp(self):
        self.case = actions.OrderActions()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_historical_tracking_under_fresh_order_cannot_authorize_packing(self):
        case = self.case
        with closing(sqlite3.connect(case.fixture.snapshot)) as db, db:
            db.execute("ALTER TABLE delivery ADD COLUMN evidence_at TEXT DEFAULT ''")
            db.execute("UPDATE delivery SET evidence_at=? WHERE order_no='TEST0'", (str(case.now),))
        case.fixture.before = case.fixture.snapshot.read_bytes()
        with case.fixture.app() as client:
            result = case.read(client, '自发货管理', status='待发货')
            self.assertEqual(result['state'], 'ready')
            row, = result['rows']
            self.assertEqual(row['audit_status'], '已审核')
            self.assertEqual(row['logistics_observed_at'], str(case.now))
            self.assertEqual(row['logistics_evidence'], 'historical')
            self.assertIn('历史',row['packing_hold'])
            self.assertEqual(row['shipping_hold'],row['packing_hold'])
            self.assertFalse(row['candidate'])
            for state in ('自发货备货','备货完成'):
                case.check_rejected(client,[case.record(row,'自发货管理',state)])
            case.check_rejected(client,[case.record(row,'订单标发','标发预检完成',evidence='synthetic')])
            for version,state in enumerate(('待核对发货方式','转仓库核对')):
                entry = case.record(row,'自发货管理',state)
                client.call(books.API,books.change(entry,version))
                self.assertEqual(client.call(books.OPERATIONS)['rows'],[entry])

    def test_current_evidence_allows_packing_before_waybill_but_no_marking(self):
        case = self.case
        with closing(sqlite3.connect(case.fixture.snapshot)) as db, db:
            db.execute("UPDATE delivery SET tracking_no='' WHERE order_no='TEST0'")
        case.fixture.before = case.fixture.snapshot.read_bytes()
        with case.fixture.app() as client:
            row, = case.read(client,'自发货管理',status='待发货')['rows']
            self.assertEqual(row['packing_hold'],'')
            self.assertTrue(row['shipping_hold'])
            self.assertFalse(row['candidate'])
            case.check_rejected(client,[case.record(row,'订单标发','标发预检完成',evidence='synthetic')])
            entry = case.record(row,'自发货管理','自发货备货')
            client.call(books.API,books.change(entry))
            self.assertEqual(client.call(books.OPERATIONS)['rows'],[entry])
