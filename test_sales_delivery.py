"""Isolated, synthetic API responses covering collection, resume and both SQL consumers."""
from contextlib import closing
from datetime import datetime, timedelta
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import jackyun_api
import order_snapshot as snap
import sales_delivery
import sales_reader
from qa import local_match, local_wms
from test_order_reader import sample, reply


class DeliverySnapshot(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / 'orders.sqlite3'
        self.end = datetime(2026, 12, 14, 15)
        self.env = patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_JKY_ORDERS_FILE=str(self.file))
        self.env.start()
        self.addCleanup(self.env.stop)
        for module in (snap, local_match.fin):
            clock = patch.object(module, '_now', return_value=self.end + timedelta(minutes=1))
            clock.start()
            self.addCleanup(clock.stop)

    def query(self, sql):
        with closing(sqlite3.connect(self.file)) as db:
            return db.execute(sql).fetchall()

    def test_header_once_for_two_items_and_both_consumers(self):
        row = sample(1, payment='19.50', companyName='测试主体', logisticName='测试物流',
                     mainPostid='0001', extraLogisticNo='0001,0002,0', stockoutNo='CK-A',
                     auditTime=str(self.end), consignTime=str(self.end), signingTime='2099-12-14 15:00:00')
        row['goodsDetail'].append(dict(row['goodsDetail'][0], subTradeId=2))

        def fetch(params):
            jackyun_api._check_scope(jackyun_api.SALES, params)
            self.assertEqual(set(params['fields'].split(',')), set(snap.requested_fields()) | set(sales_delivery.FIELDS))
            with self.assertRaises(ValueError):
                jackyun_api._check_scope(jackyun_api.SALES, dict(params, fields=params['fields'] + ',mobile'))
            return reply([row, sample(2, isDelete=1), sample(3, goodsDetail=[])])

        result = sales_reader.refresh(self.file, fetch, self.end, group_read=False)
        self.assertEqual((result['total'], result['excluded_orders']), (2, 2))
        self.assertNotIn(b'PRIVATE', self.file.read_bytes())
        with closing(sqlite3.connect(self.file)) as db:
            db.row_factory = sqlite3.Row
            order, = local_match._orders(db, {})
            self.assertEqual((order['company'], order['due_cents']), ('测试主体', 1950))
        view = local_wms.read(self.file, {'evidence':'tracking'})
        self.assertNotIn('测试主体', str(view))
        self.assertNotIn('due_cents', str(view))
        task, = view['rows']
        self.assertEqual((task['tracking_no'], task['stockout_no'], task['signed_at']), ('0001 · 0002', 'CK-A', ''))
        self.assertEqual(len(task['items']), 2)

    def test_unknown_currency_and_missing_amount_stay_unknown(self):
        rows = [sample(1, payment=1, chargeCurrencyCode='USD'), sample(2, payment=1, chargeCurrencyCode=None),
                sample(3), sample(4, payment='0'), sample(5, payment=True)]
        sales_reader.refresh(self.file, lambda _: reply(rows), self.end)
        self.assertEqual(self.query('SELECT due_cents FROM delivery ORDER BY order_no'),
                         [(None,), (None,), (None,), (0,), (None,)])

    def test_pending_newest_version_survives_restart_without_resurrecting_deletions(self):
        def fetch(p):
            newest = p['endModified'] == str(self.end)
            return reply([sample(1, payment='42' if newest else '1', gmtModified=p['endModified']),
                          sample(2, isDelete=int(newest), gmtModified=p['endModified'])])

        with patch.object(sales_reader, 'MAX_CALLS', 1):
            pending = sales_reader.refresh(self.file, fetch, self.end, hours=2, segment_hours=1)
            self.assertEqual(pending['state'], 'pending')
            self.assertFalse(self.file.exists())
            self.assertNotIn(b'PRIVATE', self.file.with_name('orders.sqlite3.resume').read_bytes())
            sales_reader.refresh(self.file, fetch, self.end, hours=2, segment_hours=1)
        self.assertEqual(self.query('SELECT order_no,due_cents FROM delivery'), [('JK-00001', 4200)])

    def test_invalid_segments_do_not_leak_or_replace(self):
        sales_reader.refresh(self.file, lambda _: reply([sample(1)]), self.end)
        prior = self.file.read_bytes()
        denied = reply([sample(2)])
        denied['result']['noPrivilegeItem'] = ['payment']
        duplicate = reply([sample(2), sample(3, tradeNo='JK-00002')])
        for response in (denied, duplicate):
            with self.assertRaises(ValueError):
                sales_reader.refresh(self.file, lambda _: response, self.end)
            self.assertEqual(self.file.read_bytes(), prior)
        headers = []
        with self.assertRaises(ValueError):
            snap.collect(str(self.end), str(self.end), lambda _: reply([sample(2)], totalResults=2),
                         page_size=1, deliveries=headers)
        self.assertEqual(headers, [])
