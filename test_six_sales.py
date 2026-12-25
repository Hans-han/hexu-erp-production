from argparse import Namespace
from unittest import TestCase
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import datetime as dt
from qa import half_sales as hs,sales_autosync as sync
from qa.sales_clients import project

class History(TestCase):
    def test_period(self):
        self.assertEqual(tuple(map(str,hs.window(dt.date(2026,12,25)))),('2026-06-25','2026-12-24'))
        self.assertEqual(str(hs.window(dt.date(2024,8,31))[0]),'2024-02-29')
    def test_scheduled_retry_pins_the_original_range(self):
        start, end = dt.date(2026,6,25), dt.date(2026,12,24)
        for day in (dt.date(2026,12,26), dt.date(2027,1,1)):
            self.assertEqual(sync.selected_period(Namespace(start=start,end=end), day), (start,end))
        with self.assertRaises(ValueError):
            sync.selected_period(Namespace(start=start,end=None), dt.date(2026,12,26))
        with self.assertRaises(ValueError):
            sync.selected_period(Namespace(start=start,end=end), end)
    def test_quota(self):
        with self.assertRaises(sync.Limit):sync.Reader(lambda *a:{'code':0,'msg':'测试期间每天最多调用300次'})(hs.api.SALES,{})
        with self.assertRaises(PermissionError):sync.Reader(None)('write',{})
    def test_resume(self):
        with TemporaryDirectory() as tmp,patch.object(hs,'CACHE',Path(tmp)):
            def read(*args):return {'code':200,'result':{'data':{'trades':[],'totalResults':0}}}
            day=dt.date(2026,12,24)
            self.assertEqual(hs.daypart(read,day,1),hs.daypart(None,day,1))
            with self.assertRaises(ValueError):hs.daypart(lambda *a:{'code':200,'result':{'data':{'trades':[],'totalResults':1}}},day,2)
            self.assertEqual(len(list(Path(tmp).glob('*.json'))),1)
    def test_no_gap(self):
        rows=[dict(line_id=str(i),order_no=str(i),web_order_no='w',goods_name='A',sku='a',spec='a',qty=1,ordered_at=d,status_name='',source_sale_unit_cents=100,void=False,gift=False,client='c',api_code='01',api_channel='1',source_client='c',unit='个',barcode='a',status='6000') for i,d in enumerate(['2026-12-22','2026-12-20','2026-06-26'])]
        def check():
            return project(None,None,'repurchase',None,rows,[],'',dict(since='2026-11-28'))['customers'][0]['products'][0]
        self.assertNotIn('due',check())
        rows[-1]['ordered_at']='2026-12-18'
        self.assertEqual(check()['due'],'2026-12-24')
