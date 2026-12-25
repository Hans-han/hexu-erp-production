import datetime as dt
import unittest
import tempfile
import sqlite3
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from qa import jky_month as m
from test_jky_order_audit import ORDER

class Month(unittest.TestCase):
 def setUp(self):
    self.first,self.last=m.window(m.snap._now())
    self.lo=str(self.first)
    self.hi=str(self.first+dt.timedelta(hours=18))
    self.order=dict(ORDER,tradeStatus=1010,tradeTime=self.lo,logisticName='测试物流',mainPostid='00230',extraLogisticNo='00230,00140')
 def test_order_time(self):
    self.assertEqual((self.last.date()-self.first.date()).days,29)
    def get(p):
        self.assertIn('startTradeTime',p)
        self.assertNotIn('receiverPhone',p['fields'])
        return dict(code=200,result=dict(data=dict(trades=[self.order],totalResults=1)))
    part=m.read_day(get,self.lo,self.hi)
    self.assertEqual(part['deliveries'][0]['tracking_no'],'00230 · 00140')
    self.assertNotIn('private',str(part))
    with tempfile.TemporaryDirectory() as root:
        file=Path(root)/m.NAME
        m.publish(file,self.lo,str(self.last),[part])
        with m.month_scope():
            self.assertEqual(m.snap.page(file)['rows'][0]['status_name'],'待审核')
        with self.assertRaises(ValueError):
            m.publish(file,self.lo,str(self.last),[part,part])
        self.assertEqual(file.stat().st_mode & 0o077,0)
 def test_bad(self):
    for d in (dict(totalResults=2,trades=[self.order]),dict(totalResults=1,trades=[dict(self.order,tradeTime=str(self.last))]),dict(trades=[self.order,self.order])):
        with self.assertRaises(ValueError):
            m.read_day(lambda p:dict(code=200,result=dict(data=d)),self.lo,self.hi)
 def test_full(self):
    def query(method,p,*args):
        self.assertEqual(method,m.api.SALES)
        trades=[self.order] if p['startTradeTime']==self.lo and p['isTableSwitch']==1 else []
        return dict(code=200,result=dict(data=dict(trades=trades,totalResults=len(trades))))
    with tempfile.TemporaryDirectory() as root,patch.object(m.api,'_send_read',side_effect=query) as rd,patch('time.sleep'),patch('builtins.print'):
        r=m.collect(dict(app_key='test-only'),Path(root))
        self.assertEqual((r['orders'],rd.call_count),(1,60))
