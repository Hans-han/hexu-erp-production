"""Receivable aging at the same scope as the offline queue."""
from datetime import date, timedelta
import unittest

import collection_desk as desk
import test_collection_desk as fixture


class Aging(unittest.TestCase):
    def test_calendar_and_boundaries(self):
        today = date(2024, 3, 1)
        for days, band in [(-1,'future'),(0,'today'),(1,'d1'),(7,'d1'),(8,'d8'),(30,'d8'),
                           (31,'d31'),(60,'d31'),(61,'d61'),(90,'d61'),(91,'over90')]:
            row = dict(active=True,due=(today-timedelta(days=days)).isoformat())
            self.assertEqual(desk._age_band(row,today),band)
        self.assertEqual(desk._age_band(dict(active=True,due=None),today),'unset')

    def test_sources_and_precision(self):
        row = dict(active=True,origin='ERP',balance=1,due=None)
        rows = [row,dict(row,balance=2**53-1),dict(row,origin='销售对账'),dict(row,active=False)]
        self.assertEqual(desk._aging(rows,date(2026,12,18)),[
            dict(origin='ERP',band='unset',count=2,amount=None),
            dict(origin='销售对账',band='unset',count=1,amount=1)])

    def test_drilldown_all_pages_and_partial_collection(self):
        f = fixture.CollectionTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.source(count=27)
        fin = fixture.FIN
        for i in range(26):
            f.post(fin,f.read(fin,q=f'Y{i:03}')['rows'][0],**fixture.VERIFY)
        f.post(fin,f.pick(),action='tags',tags=['重点','催收'])
        f.post(fin,f.pick(),**fixture.PAY)
        scope = dict(origin='吉客云')
        page = f.read(fin,offset=25,**scope)
        self.assertEqual(page['pending'],1)
        group,=f.read(fin,view='balances',**scope)['groups']
        self.assertEqual((group['late_count'],group['open'],group['pending']),(26,26,1))
        self.assertEqual(group['late_amount'],26*5678-888)
        pending,=f.read(fin,view='balances',filter='pending',**scope)['groups']
        self.assertIsNone(pending['late_amount'])
        self.assertIsNone(pending['balance'])
        self.assertEqual(page['aging'],[dict(origin='吉客云',band='d1',count=26,amount=26*5678-888)])
        self.assertEqual(f.read(fin,age='d1',**scope)['total'],26)
        self.assertEqual(f.read(fin,age='d8',**scope)['total'],0)
        self.assertEqual(f.read(fin,age='d1',tag='重点',**scope)['aging'][0]['amount'],4790)
        with self.assertRaises(ValueError):
            f.read(fin,age='invalid')
