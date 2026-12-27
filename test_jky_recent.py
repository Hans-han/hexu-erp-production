"""Offline order feed rollover, privacy and paged source checks."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from qa import jky_recent as feed
from test_jky_order_audit import ORDER


class Recent(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_FULL_SUITE='0'),
                  patch('socket.socket.connect',side_effect=AssertionError('不得联网'))):
            p.start()
            self.addCleanup(p.stop)
        self.root=Path(tmp.name).resolve()
        self.source=self.root/'source'
        self.out=self.root/'stage'
        self.src=self.source/feed.NAME
        self.through=datetime(2025,2,1,13)
        cache=self.source/'sales-history'
        self.source.mkdir(mode=0o700)
        cache.mkdir(mode=0o700)
        start=datetime(2025,1,31)
        row=dict(line_id='JKY-'+'a'*64,order_no='original',web_order_no='WEB-1',sku='SKU-1',goods_name='原单商品',
                 ordered_at=str(start),status='9090',qty=1,amount_cents=500,sale_cents=500,
                 allocated_cents=500,gift=0,customer_code='C-1',channel_id='P-1')
        one=cache/'2025-01-31-1.json'
        one.write_text(json.dumps(dict(rows=[row],mode=1,start=str(start),end='2025-01-31 23:59:59')))
        one.chmod(0o600)
        sales=feed.sales_period
        with patch.object(sales,'ROOT',self.source),patch.object(sales,'CACHE',cache),patch('builtins.print'):
            sales.publish(True,(start.date(),start.date()))
        self.order=dict(ORDER,customerCode='C-2',shopId='555',tradeTime='2025-02-01 01:00:00',mainPostid='001')
        self.data=dict(trades=[self.order],totalResults=1)

    def fetch(self,params):
        self.assertEqual(params['startTradeTime'],'2025-02-01 00:00:00')
        self.assertNotIn('receiverPhone',params['fields'])
        return dict(code=200,result=dict(data=self.data))

    def test_intraday_replaces_day_crm_and_delivery_together(self):
        original=self.src.read_bytes()
        result=feed.stage(self.source,self.out,self.through,self.fetch)
        self.assertEqual(result['orders'],2)
        self.assertEqual(result['read'][0]['dual_ids'],1)
        self.assertEqual(self.src.read_bytes(),original)
        self.order['mainPostid']='002'
        self.order['customerCode']='C-3'
        again=self.root/'again'
        result=feed.stage(self.out,again,self.through.replace(hour=15),self.fetch)
        self.assertEqual((result['orders'],result['lines']),(2,2))
        self.assertEqual((again/feed.NAME).stat().st_mode&0o077,0)
        with closing(sqlite3.connect(again/feed.NAME)) as db:
            self.assertEqual(db.execute('SELECT code,channel,tracking_no FROM crm JOIN lines USING(line_id) '
                                        'JOIN delivery USING(order_no)').fetchall(),[('C-3','555','002')])
            self.assertEqual(db.execute('SELECT count(*) FROM imported_days').fetchone()[0],0)
            self.assertFalse(any('private' in row for row in db.iterdump()))

    def test_missing_previous_order_fails_closed(self):
        feed.stage(self.source,self.out,self.through,self.fetch)
        self.order.update(tradeId=121,tradeNo='NEW')
        target=self.root/'invalid'
        with self.assertRaisesRegex(ValueError,'遗漏已有订单'):
            feed.stage(self.out,target,self.through.replace(hour=14),self.fetch)
        self.assertFalse(target.exists())

    def test_partial_duplicate_or_empty_returns_no_copy(self):
        for self.data in (dict(totalResults=2,trades=[self.order]),
                          dict(hasNext=True,totalResults=1,trades=[self.order]),
                          dict(desensitizationItem=['customerCode'],totalResults=1,trades=[self.order]),
                          dict(totalResults=2,trades=[self.order,self.order]),
                          dict(totalResults=0,trades=[])):
            with self.assertRaises(ValueError):
                feed.stage(self.source,self.out,self.through,self.fetch)
            self.assertFalse(self.out.exists())

    def test_refuses_writes_before_read(self):
        def fail(params):
            self.fail('不应调用接口')
        for destination in (self.source,self.source/'nested'):
            with self.assertRaises(ValueError):
                feed.stage(self.source,destination,self.through,fail)
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='production'):
            with self.assertRaises(ValueError):
                feed.stage(self.source,self.out,self.through,fail)
