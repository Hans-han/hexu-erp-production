"""Only temporary fixtures and offline application calls."""
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import order_snapshot as snap
import server
from qa import local_jky_erp as local, local_structure as view
from qa.p0_wsgi import TestClient
from test_invoice_source_review import line, DAY


class Structure(unittest.TestCase):
    def setUp(self):
        ctx=ExitStack()
        self.addCleanup(ctx.close)
        self.root=Path(ctx.enter_context(tempfile.TemporaryDirectory()))
        self.folder=self.root/'data'/'jky-private'
        self.folder.mkdir(mode=0o700,parents=True)
        self.path=self.folder/'orders.sqlite3'
        ctx.enter_context(patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_FULL_SUITE='0',
                                     ERP_JKY_ORDERS_FILE=str(self.path)))
        ctx.enter_context(patch('socket.socket.connect',side_effect=AssertionError('no network')))
        self.write([line(1,status='1010'),line(2,status='1020'),line(3,status='1010',order_no='S1')])
    def write(self,rows):
        snap.publish(self.path,dict(start=DAY+' 00:00:00',end=DAY+' 23:59:59',observed_at=DAY+' 23:59:59',rows=rows))
    def read(self):
        return view.report(self.folder,self.path,{})
    def test_readonly_minimal_and_invalid(self):
        before=self.path.read_bytes()
        doc=self.read()
        o=doc['orders']
        self.assertEqual(13,len(doc['sales_modules']))
        self.assertNotIn('finance',doc['sales_modules'])
        self.assertEqual((2,3,1,1),(o['orders'],o['lines'],o['pending_orders'],o['reviewing_orders']))
        self.assertNotIn('S1',json.dumps(doc))
        self.assertNotIn(str(self.root),json.dumps(doc))
        self.assertEqual(before,self.path.read_bytes())
        self.assertEqual('missing',doc['sources']['ads']['state'])
        source=self.folder/'ads.json'
        source.write_text(json.dumps(dict(days={DAY:{'private_name':'never-show'}})))
        source.chmod(0o600)
        self.assertNotIn('never-show',json.dumps(self.read()))
        self.assertEqual(1,self.read()['sources']['ads']['days'])
        source.write_text('{')
        self.assertEqual({'state':'invalid'},self.read()['sources']['ads'])
        with self.assertRaises(ValueError):view.report(self.folder,self.path,{'from':DAY})
        with patch.dict(os.environ,ERP_FULL_SUITE='1'), self.assertRaises(ValueError):self.read()
    def test_cache_expiry_and_replacement(self):
        with patch.object(snap,'_now',return_value=datetime.fromisoformat(DAY+' 23:59:59')):
            self.assertFalse(self.read()['orders']['stale'])
        with patch.object(snap,'_now',return_value=datetime(2027,1,10)):
            self.assertTrue(self.read()['orders']['stale'])
        self.write([line()])
        self.assertEqual(1,self.read()['orders']['lines'])
    def test_one_scan_for_six_concurrent_readers(self):
        view._orders.cache_clear()
        barrier=Barrier(6)
        def load(_):
            barrier.wait(timeout=10)
            return self.read()['orders']['lines']
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual([3]*6,list(pool.map(load,range(6))))
        self.assertEqual(1,view._orders.cache_info().misses)
    def test_replaced_quote_cannot_reuse_cached_screen(self):
        quote=self.folder/'quote-web.json'
        quote.write_text('{}')
        quote.chmod(0o600)
        web=self.folder/'invoice-web-screen.json'
        web.write_text(json.dumps(dict(version=1,bound=view.invoice_web_screen._bound(self.path),
                                      cases=1,active=2,active_rows=3,pending_quotes=0)))
        web.chmod(0o600)
        self.assertEqual(2,self.read()['sources']['invoice-web-screen']['active'])
        quote.write_text('{"changed":true}')
        self.assertEqual({'state':'invalid'},self.read()['sources']['invoice-web-screen'])
    def test_local_http(self):
        api='/api/local-structure'
        with patch.object(local,'ROOT',self.root),patch.object(local,'ORDER_FILE',self.path.name), \
             local.workspace(full=True) as password,patch.object(server,'application',local.local_app(10180,full=True)):
            client=TestClient()
            client.call(api,expected=403)
            client.call('/api/login',dict(username=local.FULL_USER,password=password))
            self.assertEqual(3,client.call(api)['orders']['lines'])
            client.call(api,{'change':1},expected=403)
            client.call(api+'?view=raw',expected=400)
            other=TestClient()
            secret=secrets.token_urlsafe(18)
            client.call('/api/staff/credentials',dict(operation='create',username='structure-sales',role='sales',password=secret))
            other.call('/api/login',dict(username='structure-sales',password=secret))
            other.call(api,expected=403)
