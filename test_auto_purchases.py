"""Offline validation of direct evidence batching; no seller data or API calls."""
from collections import Counter
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from qa import auto_purchases as purchases, real_finance_evidence as evidence
import test_real_finance_check as fixture


class PurchaseBatches(unittest.TestCase):
    def setUp(self):
        f = fixture.RealFinanceCheck()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.f, self.stamp = f, f.audit['sample_time']
        self.path = f.folder / purchases.FILE
        root = patch.object(purchases.calibration, 'ROOT', f.folder)
        root.start()
        self.addCleanup(root.stop)
        self.single = f.audit['rows'][0]

    def sale(self, n):
        if n == 0:
            return deepcopy(self.single)
        return dict(self.single, order_no=f'SALE-{n}', line_key='JKY-'+format(n,'064x'),
                    purchase_link=dict(self.single['purchase_link'], order_no=f'BUY-{n}'))

    def doc(self, *batches):
        return dict(format=1, via=self.f.audit['via'], source='direct',
                    batches=[dict(self.f.audit, rows=rows) for rows in batches])

    def read(self, doc=None):
        if doc is not None:
            self.f.put(purchases.FILE, doc)
        return purchases.report_rows(self.f.folder, sample_time=self.stamp)

    def confirmed(self, rows, row):
        counts = Counter(tuple(item['purchase_link'][k] for k in evidence.flow.PURCHASE)
                         for item in rows.values() if item.get('purchase_link'))
        return evidence._purchase(dict(self.f.row, order_no=row['order_no'], line_id=row['line_key']),
                                  rows, counts)

    def test_1715_orders_in_343_batches_still_checked_individually(self):
        sales = [self.sale(n) for n in range(1715)]
        doc = self.doc(*(sales[i:i+5] for i in range(0,len(sales),5)))
        rows = self.read(doc)
        self.assertEqual(len(rows), 1715)
        counts = Counter(tuple(item['purchase_link'][k] for k in evidence.flow.PURCHASE)
                         for item in rows.values())
        for r in sales:
            sale = dict(self.f.row,order_no=r['order_no'],line_id=r['line_key'])
            self.assertIsNotNone(evidence._purchase(sale,rows,counts))
        self.assertEqual(self.read(), rows)

    def test_legacy_only_and_same_snapshot_nonoverlap(self):
        self.assertIsNotNone(self.confirmed(self.read(), self.single))
        doc = self.doc([self.sale(6)])
        rows = self.read(doc)
        self.assertEqual(len(rows), 2)
        self.assertIsNotNone(self.confirmed(rows, self.single))
        self.f.put('order_audit.json',dict(self.f.audit,sample_time='2020-01-01 00:00:00'))
        self.assertNotIn(self.single['line_key'], self.read())
        self.assertEqual(purchases.report_rows(self.f.folder.parent), {})

    def test_repeated_sale_and_claimed_purchase_block_cross_batch(self):
        a, b, c = [self.sale(i) for i in (0,1,2)]
        b['purchase_link'] = dict(a['purchase_link'], order_no=a['purchase_link']['order_no'].lower(),
                                  supplier_code='OTHER')
        b['supplier_code'] = 'OTHER'
        rows = self.read(self.doc([a],[b],[c]))
        self.assertIsNone(self.confirmed(rows,a))
        self.assertIsNone(self.confirmed(rows,b))
        self.assertIsNotNone(self.confirmed(rows,c))
        rows = self.read(self.doc([a],[b],[b]))
        self.assertNotIn(b['line_key'],rows)
        self.assertIsNone(self.confirmed(rows,a))

    def test_new_lookup_replaces_old_link_without_guessing(self):
        a = self.sale(0)
        a.pop('purchase_link')
        self.assertTrue(a['supply_ref'])
        self.assertIsNone(self.confirmed(self.read(self.doc([a])),a))
        a = self.sale(0)
        a['purchase_link']['basis']='net'
        self.assertIsNone(self.confirmed(self.read(self.doc([a])),a))
        a = self.sale(0)
        a['sub_no']='different'
        self.assertIsNone(self.confirmed(self.read(self.doc([a])),a))

    def test_invalid_metadata_does_not_fall_back(self):
        doc = self.doc([self.sale(0)],[self.sale(1)])
        for change in (dict(source='export'),dict(via='local-api'),dict(sample_time='2020-02-29 07:03:00'),
                       dict(time='2099-12-30 00:00:00'), dict(rows=[]), dict(rows=[self.sale(i) for i in range(6)]),
                       dict(rows=[self.sale(0)]*16),dict(rows=[dict(self.sale(0),line_key='wrong')])):
            bad = deepcopy(doc)
            bad['batches'][1].update(change)
            self.assertEqual(self.read(bad),{})
        for change in (dict(format=True),dict(via='web'),dict(source='snapshot'),dict(batches=[])):
            self.assertEqual(self.read(dict(doc,**change)),{})
        self.read(doc)
        self.assertEqual(purchases.report_rows(self.f.folder,sample_time='2020-02-29 07:03:00'),{})

    def test_unsafe_or_torn_files(self):
        doc=self.doc([self.sale(0)])
        self.assertTrue(self.read(doc))
        self.path.chmod(0o644)
        self.assertEqual(self.read(),{})
        self.path.chmod(0o600)
        paired=self.f.folder/'second'
        os.link(self.path,paired)
        self.assertEqual(self.read(),{})
        paired.unlink()
        raw = json.dumps(doc)
        self.path.write_text('{"source":"direct",'+raw[1:])
        self.assertEqual(self.read(),{})
        self.path.write_text(raw[:-8])
        self.assertEqual(self.read(),{})
        self.path.rename(paired)
        self.path.symlink_to(paired)
        self.assertEqual(self.read(),{})
        paired.unlink()
        self.assertEqual(self.read(),{})
