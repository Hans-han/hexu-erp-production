"""Compact staff and sales pool acceptance via real WSGI and temporary SQLite."""
import os
import secrets
import unittest
from unittest.mock import patch

import test_business_desks
import test_sales_finance
from business_desks import COLLECTION
from qa.accept_http import HTTP

STAFF = '/api/staff'
CREDENTIALS = STAFF + '/credentials'
STATUS = STAFF + '/status'


class Staff(unittest.TestCase):
    def setUp(self):
        f = test_business_desks.Desks()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.admin, self.preview = f.client, f.login('preview')

    def member(self, name):
        return next(m for m in self.admin.call(STAFF)['rows'] if m['name'] == name)

    def test_shared_and_machine_access(self):
        self.assertTrue(self.member('preview')['reserved'])
        self.preview.call(STAFF, expected=403)
        self.admin.call(STAFF, dict(username='preview', role='editor'), expected=403)
        self.admin.call(STATUS, dict(username='preview', enabled=False), expected=403)
        self.admin.call(CREDENTIALS, dict(username='preview', operation='reset',
                                         password=secrets.token_urlsafe(24)), expected=403)
        with patch.dict(os.environ, ERP_AI_READER='second'):
            self.assertTrue(self.member('second')['reserved'])
            self.admin.call(STAFF, dict(username='second', role='finance'), expected=403)
        self.assertEqual(self.preview.call('/api/session')['desk_writes'], [])
        self.admin.csrf='stale'
        self.admin.call(STAFF, expected=403)

    def test_versioned_updates_and_invalidation(self):
        name, pw = 's1', secrets.token_urlsafe(24)
        self.admin.call(CREDENTIALS,dict(operation='create', username=name, password=pw,
                                         display_name='销售一', role='operations'))
        old = self.member(name)
        self.assertEqual(old['display_name'], '销售一')
        user=HTTP('pair')
        self.addCleanup(user.close)
        user.call('/api/login', dict(username=name, password=pw))
        self.assertIn(COLLECTION,user.call('/api/session')['desk_writes'])
        self.admin.call(STAFF,dict(username=name,role='finance',expected_version=old['version']))
        user.call(COLLECTION,expected=401)
        self.admin.call(STATUS,dict(username=name,enabled=False,expected_version=old['version']),expected=409)
        current=self.member(name)
        self.assertEqual(current['role'], 'finance')
        payload=dict(username=name, password=secrets.token_urlsafe(24), operation='reset',
                     expected_version=current['version'])
        self.admin.call(CREDENTIALS,payload)
        self.admin.call(CREDENTIALS,payload,expected=409)
        user.call('/api/login',dict(username=name, password=payload['password']))
        self.admin.call(STATUS,dict(username=name,enabled=False,expected_version=self.member(name)['version']))
        user.call(COLLECTION,expected=401)
        self.assertFalse(self.member(name)['enabled'])
        self.admin.call(STATUS,dict(username=name,enabled=True,expected_version=self.member(name)['version']))
        self.assertTrue(self.member(name)['enabled'])


    def test_compact_ad_scope_login_and_staff_version(self):
        from test_server import Browser
        import ads
        import server
        from contextlib import closing
        name, password = 'adsuser', secrets.token_urlsafe(24)
        self.admin.call(CREDENTIALS, dict(operation='create', username=name, password=password,
                                          role='viewer', kind='ad_scoped'))
        with closing(server.connect()) as db, db:
            for account, client in [('101','甲'), ('102','甲'), ('103','乙')]:
                ads.account(db, dict(client=client, account_id=account, wallet_id='shared',
                                     start_date='2026-01-01'))
        scoped=Browser()
        scoped.call('/api/login', dict(username=name, password=password))
        self.assertIn(b'compact-ads.js',scoped.call('/')[1])
        self.assertIn(b'/api/my-ads',scoped.call('/static/compact-ads.js')[1])
        self.assertEqual(scoped.call('/static/compact-ads.css')[0],200)
        self.assertEqual(scoped.call('/api/my-ads')[1]['rows'],[])
        self.assertEqual(scoped.call('/api/my-ads',csrf=False)[0],403)
        for path in ('/api/dashboard','/api/staff','/api/staff/ad-scope','/api/collection-desk',
                     '/api/assistant','/api/ad-monitor','/api/reconcile'):
            self.assertEqual(scoped.call(path)[0],403,path)
        scope=STAFF+'/ad-scope'
        details=next(u for u in self.admin.call(scope)['users'] if u['username']==name)
        req=dict(username=name, staff_version=self.member(name)['version'],expected_version=details['version'],
                 reason='分配广告跟进', restricted=True, grants=[dict(client='甲',accounts=['101'])])
        self.admin.call(scope,dict(req,staff_version='stale'),expected=409)
        self.admin.call(scope,req)
        self.assertEqual(scoped.call('/api/my-ads')[0],401)
        scoped.call('/api/login', dict(username=name,password=password))
        self.assertEqual([r['account_id'] for r in scoped.call('/api/my-ads?day=2026-01-02')[1]['rows']],['101'])
        scoped.csrf='stale'
        self.assertEqual(scoped.call('/api/my-ads')[0],403)
        self.preview.call(scope,expected=403)


class Assign(unittest.TestCase):
    def setUp(self):
        self.f = test_sales_finance.SalesFinance()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_empty_counts_are_not_receivables(self):
        f = self.f
        data = f.preview.call(COLLECTION)
        self.assertEqual(data['total'],0)
        self.assertEqual(data['basis']['lines'],2)
        self.assertNotIn('registered',data['basis'])
        self.assertNotIn('SIM-1',str(data))
        self.assertEqual(f.fin.call(COLLECTION)['basis']['registered'],2)

    def test_transfer_preserves_labels_and_new_owner_can_follow(self):
        f = self.f
        f.admit()
        admin = f.admin.call(COLLECTION)
        self.assertEqual({m['name'] for m in admin['assignees']},{'employee5','employee6'})
        for who in (f.ops,f.editor,f.fin,f.preview):
            self.assertIsNone(who.call(COLLECTION)['assignees'])
        row=admin['rows'][0]
        assign=dict(item=row['item'], version=row['version'], action='assign', note='轮班',
                    confirmed=True, assignee='employee5')
        for who in (f.ops,f.editor,f.fin,f.preview):
            who.call(COLLECTION,assign,expected=403)
        for target in ('employee4','preview','staff','second','unknown'):
            f.admin.call(COLLECTION,dict(assign,assignee=target),expected=400)
        f.admin.call(COLLECTION,dict(assign,confirmed=False),expected=400)
        f.admin.call(COLLECTION,assign)
        f.admin.call(COLLECTION,assign,expected=409)
        from urllib.parse import urlencode
        for name, total in [('employee5',1),('employee',0)]:
            queue = f.admin.call(COLLECTION+'?'+urlencode({'q':'负责人='+name}))
            self.assertEqual(queue['total'],total)
        rows = f.admin.call(STAFF)['rows']
        self.assertEqual(next(m for m in rows if m['name']=='employee5')['account']['open_receivables'],1)
        def write(who,action,status=200,**values):
            r=who.call(COLLECTION)['rows'][0]
            return who.call(COLLECTION,dict(action=action,item=r['item'],version=r['version'],**values),
                            expected=status)
        write(f.ops,'tags',tags=['周五回访'])
        write(f.ops,'follow',note='在跟进',next_day='2026-12-03')
        write(f.admin,'assign',note='轮班',confirmed=True,assignee='employee6')
        write(f.ops,'follow',400,note='不应成功')
        self.assertEqual(f.ops.call(COLLECTION+'?filter=mine')['total'],0)
        r=f.editor.call(COLLECTION+'?filter=mine')['rows'][0]
        self.assertEqual((r['tags'],r['owner'],r['balance'],r['next_day']),(['周五回访'],'employee6',5200,None))
        self.assertEqual(r['events'][0]['actor'],'staff')
        self.assertIn('employee5 → employee6',r['events'][0]['note'])
        write(f.editor,'follow',note='已交接')
        self.assertEqual(f.admin.call(COLLECTION)['rows'][0]['note'],'已交接')

    def test_recheck_recipient_permissions_in_write_transaction(self):
        f=self.f
        f.admit()
        row=f.admin.call(COLLECTION)['rows'][0]
        action=dict(item=row['item'],version=row['version'],action='assign',note='转交',
                    confirmed=True,assignee='employee5')
        f.admin.call(STATUS,dict(username='employee5',enabled=False))
        f.admin.call(COLLECTION,action,expected=400)
        f.admin.call(STATUS,dict(username='employee5',enabled=True))
        with patch.dict(os.environ,ERP_DESK_WRITES='admin'):
            f.admin.call(COLLECTION,action,expected=400)
        f.admin.call(STAFF,dict(username='employee5',role='viewer'))
        f.admin.call(COLLECTION,action,expected=400)
        self.assertIsNone(f.admin.call(COLLECTION)['rows'][0]['owner'])
