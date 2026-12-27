"""Temporary WSGI clients only. Never read real credentials or customer data."""
from contextlib import closing, nullcontext
import json
import os
import secrets
import unittest
from unittest.mock import patch

import full_runtime
import server
import test_local_structure as fixtures
from qa import acceptance_reports, focus_worker, local_jky_erp as local, real_finance_evidence as evidence
from qa.p0_wsgi import TestClient
from test_invoice_source_review import export


API = '/api/local-finance-evidence'
EXCEPTIONS = '/api/local-transit-exceptions'
TRANSIT = '/api/local-transit-quotes'
REVIEW = '/api/local-receipt-review'


class FinanceGateway(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.Structure()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        # macOS aliases /var to /private/var. The evidence scanner binds canonical paths.
        for name in ('root','folder','path'):
            setattr(self.fixture,name,getattr(self.fixture,name).resolve())
        self.fixture.write([fixtures.line()])
        quotes=self.fixture.folder/'quote-web.json'
        quotes.write_text(json.dumps(dict(orders=[export()],quotes=[])))
        quotes.chmod(0o600)
        self.before=self.fixture.path.read_bytes()

    def test_private_http_and_aggregate_only(self):
        with patch.object(local,'ROOT',self.fixture.root),patch.object(local,'ORDER_FILE',self.fixture.path.name), \
             patch.object(evidence.calibration,'ROOT',self.fixture.folder), \
             patch.object(focus_worker,'background',return_value=nullcontext()), \
             local.workspace(full=True,keep=True) as password, \
             patch.object(server,'application',local.local_app(10180,full=True)):
            c=TestClient()
            with patch.object(evidence,'summary',side_effect=AssertionError('未授权之前不得扫描')):
                c.call(API,expected=403)
                c.call(REVIEW,expected=403)
                c.call(TRANSIT,expected=403)
                c.call(EXCEPTIONS,expected=403)
                c.call('/api/login',dict(username=local.FULL_USER,password=password))
                c.call(REVIEW,{'raw':True},expected=403)
                c.call(TRANSIT,{'raw':True},expected=403)
                c.call(EXCEPTIONS,{'raw':True},expected=403)
                c.call(REVIEW+'?q=1&q=2',expected=400)
                c.call(TRANSIT+'?q=1&q=2',expected=400)
                c.call(EXCEPTIONS+'?q=1&q=2',expected=400)
                c.call(API,{'raw':True},expected=403)
                c.call(API+'?view=raw',expected=400)
                c.call(API+'?history=1',expected=400)
                with patch.dict(os.environ,ERP_FULL_SUITE='1'):
                    c.call(API,expected=403)
                    c.call(REVIEW,expected=403)
                    c.call(TRANSIT,expected=403)
                    c.call(EXCEPTIONS,expected=403)
                with patch.object(server,'session',return_value=dict(role='admin',name='otheradmin',ad_scoped=False)):
                    c.call(API,expected=403)
                    c.call(REVIEW,expected=403)
                    c.call(TRANSIT,expected=403)
                    c.call(EXCEPTIONS,expected=403)
                with patch.object(server,'session',return_value=dict(role='admin',name='localadmin',ad_scoped=True)):
                    c.call(API,expected=403)
                    c.call(REVIEW+'?kind=observed',expected=403)
                for role in ('sales','finance','viewer'):
                    identifier='evidence-'+role
                    password=secrets.token_urlsafe(18)
                    c.call('/api/staff/credentials',dict(operation='create',username=identifier,role=role,password=password))
                    other=TestClient()
                    other.call('/api/login',dict(username=identifier,password=password))
                    other.call(API,expected=403)
                    other.call(REVIEW,expected=403)
                    other.call(REVIEW+'?kind=observed',expected=403)
                    other.call(TRANSIT,expected=403)
                    other.call(EXCEPTIONS,expected=403)
            self.assertIn(c.call(TRANSIT)['state'],('unavailable','ready'))
            value=c.call(API)
            self.assertEqual(value['state'],'ready')
            self.assertEqual((value['orders'],value['lines'],value['sendable']),(1,1,0))
            self.assertIsNone(value['supplier_quotes'])
            self.assertEqual(value['missing']['incoming'],1)
            for private in ('line_id','JKY-',str(self.fixture.root),'S1','W1','supplier_name'):
                self.assertNotIn(private,json.dumps(value))
            self.assertEqual(self.before,self.fixture.path.read_bytes())

    def test_production_profile_blocks_admin_sales_and_ads_before_any_scan(self):
        # Include a production administrator with the SAME name as the private
        # preview account. A matching username alone must never enable a probe.
        password=secrets.token_urlsafe(24)
        env=dict(ERP_DB=str(self.fixture.root/'prod.sqlite3'),ERP_COMPACT_ONLY='1',
                 ERP_FULL_SUITE='1',ERP_DEMO='0',ERP_AGENT_READER='adsqa',
                 ERP_ADMIN_USER=local.FULL_USER,ERP_ADMIN_PASSWORD=password,
                 ERP_JKY_ORDERS_FILE=str(self.fixture.path),ERP_SECURE_COOKIE='0')
        with patch.dict(os.environ,env,clear=True),patch.object(full_runtime,'_checked',0), \
             patch.object(full_runtime,'_versions',{}):
            self.assertTrue(full_runtime.enabled())
            server.initialize()
            with closing(server.connect()) as db,db:
                server.maintain_user(db,'adsqa',password,'viewer')
                server.maintain_user(db,'salesqa',password,'sales')
                db.execute("INSERT INTO staff_module_settings SELECT id,?,1 FROM erp_users WHERE name='adsqa'",('["ads"]',))
            with patch.object(server,'application',full_runtime.install(server.application)), \
                 patch.object(evidence,'report',side_effect=AssertionError('no finance scan')), \
                 patch.object(evidence,'worklist',side_effect=AssertionError('no movement scan')):
                for name in (local.FULL_USER,'adsqa','salesqa'):
                    client=TestClient()
                    client.call('/api/login',dict(username=name,password=password))
                    self.assertTrue(client.call('/api/session')['full_suite'])
                    for path in (API,REVIEW,REVIEW+'?kind=observed',TRANSIT,EXCEPTIONS+'?offset=0'):
                        client.call(path,expected=403)
                        client.call(path,{},expected=403)
                    if name==local.FULL_USER:
                        self.assertIn('rows',client.call('/api/local-book?book=modules'))
            self.assertFalse((full_runtime.folder()/'receipt-observations.json').exists())

    def test_report_only_for_matching_local_ledger(self):
        self.assertIn(API,acceptance_reports.ROUTES)
        with patch.dict(os.environ,ERP_DB=str(self.fixture.folder/'other.sqlite3')):
            self.assertEqual(evidence.report(self.fixture.folder,self.fixture.path,{}),{'state':'unavailable'})
        for root,args in ((self.fixture.root,{}),(self.fixture.folder,{'rows':'1'})):
            with self.assertRaises(ValueError):
                evidence.report(root,self.fixture.path,args)
