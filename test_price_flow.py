"""Isolated WSGI and worker regression for single-SKU one-shot adjustments."""
from contextlib import closing
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import inventory_catalog
import jackyun_price_api as remote
from jackyun_report import publish
import price_flow as flow
import price_worker as worker
import server
import test_business_desks
from business_desks import SALES
from test_inventory_catalog import item

APP = dict(app_key='test-key', app_secret='fake-secret-no-network')
SKU = item(1)
SCOPE = dict(owner_id=SKU['ownerId'], company_code='DEMO-CODE', depart_code='DEMO-DEPT',
             group_id='1234567890123456789', price1_only=True)
URL = SALES + '?view=retail'


class PriceFlow(unittest.TestCase):
    def setUp(self):
        fixture = test_business_desks.Desks()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture, self.db, self.admin = fixture, fixture.db, fixture.client
        with self.db:
            for uid, role in enumerate(('finance', 'finance', 'finance', 'operations', 'editor'), 4):
                self.db.execute("INSERT INTO erp_users SELECT ?,?,password_hash,'editor' FROM erp_users WHERE id=2",
                                (uid, 'employee'+str(uid)))
                if role != 'editor':
                    self.db.execute('INSERT INTO erp_job_roles VALUES(?,?)', (uid,role))
        self.author, self.maker, self.reviewer = [fixture.login('employee'+str(i)) for i in range(4,7)]
        self.stock()
        self.ts = int(time.time())
        self.clock = self.fake(flow, 'now', return_value=self.ts)
        self.permit = self.fake(flow, 'policy', return_value=dict(scope=SCOPE.copy(), expires=self.ts+360000,
                                                                  read=True, write=True))
        self.fake(remote,'_call',side_effect=AssertionError('No live transport in tests'))
        self.read = self.fake(remote, 'read_price', return_value=1850)
        self.sync = self.fake(remote, 'sync_price', side_effect=self.adjust)
        self.writes = 0
        self.observed = 2200
        self.key = self.row()['key']
        self.save_price(2200)

    def fake(self, module, name, **opts):
        override = patch.object(module, name, **opts)
        mock = override.start()
        self.addCleanup(override.stop)
        return mock

    def stock(self, **changes):
        stamp = inventory_catalog.now().strftime(inventory_catalog.TIME_FORMAT)
        publish(Path(os.environ['ERP_JKY_INVENTORY_FILE']),
                dict(kind='inventory', start=stamp, end=stamp, observed_at=stamp,
                     changed=1, rows=[dict(SKU, **changes)]))

    def row(self, who=None):
        return (who or self.admin).call(URL)['rows'][0]

    def job(self):
        return dict(self.db.execute('SELECT * FROM price_jobs ORDER BY id DESC LIMIT 1').fetchone())

    def state(self, expected):
        value = self.row()['sync']
        self.assertEqual(value['state'], expected, value['message'])
        self.assertEqual(value['locked'], expected in flow.LOCKED)
        return value

    def save_price(self, price, expected=200):
        self.author.call(SALES,dict(action='retail',key=self.key,price=price,note='内部测试',
                        version=self.admin.call(SALES)['version']),expected=expected)

    def act(self, verb, who=None, expected=200, csrf=True, **data):
        body = dict(action='price_'+verb, key=self.key, version=self.admin.call(SALES)['version'])
        if verb!='request':
            body['request_id']=self.job()['id']
        return (who or self.admin).call(SALES, dict(body, **data), expected=expected, use_csrf=csrf)

    def work(self, pending=True):
        with closing(server.connect()) as db:
            self.assertFalse(db.in_transaction)
            self.assertIs(worker.process_one(db,APP), pending)
            self.assertFalse(db.in_transaction)

    def adjust(self, app, scope, detail, expected_cents, target_cents, *, authorized, before_write):
        self.assertTrue(authorized is True and callable(before_write))
        self.assertEqual((app,scope,detail['skuId'],expected_cents,target_cents),(APP,SCOPE,SKU['skuId'],1850,2200))
        before_write()
        self.writes+=1
        status,code='verified',''
        if self.observed is None:
            status,code='pending','network'
        elif self.observed!=target_cents:
            status,code='mismatch','mismatch'
        return dict(status=status, before=expected_cents, after=self.observed,
                    adjustment_no='TJ00002' if self.observed is not None else '',code=code,message='')

    def request(self):
        self.act('request',self.maker)
        self.state('reading')
        self.work()
        job=self.state('pending')
        self.assertEqual(job['original'],1850)

    def approved(self):
        self.request()
        self.act('approve', self.reviewer)
        self.state('approved')

    def queue(self):
        self.approved()
        arm=self.act('arm')
        self.act('send', token=arm['token'], confirmed=True)
        self.state('queued')
        return arm['token']

    def test_separation_roles_version_and_scope_on_real_http(self):
        for user in ('preview','employee7','employee8'):
            actor = self.fixture.login(user)
            actor.call(URL, expected=403)
            self.act('request',actor,expected=403)
        self.act('request',self.maker,expected=400,company_code='wrong')
        self.act('request',self.maker,expected=400,price=9999)
        self.act('request',self.maker,expected=403,csrf=False)
        self.act('request',self.maker,expected=409,version=0)
        self.request()
        self.save_price(2000,expected=400)
        for actor in (self.author,self.maker):
            self.assertFalse(self.row(actor)['sync']['can_approve'])
            self.act('approve',actor,expected=403)
        self.act('reject',self.author,expected=403)
        self.assertTrue(self.row(self.reviewer)['sync']['can_approve'])
        self.act('approve',self.reviewer)
        self.act('arm',self.reviewer,expected=403)
        self.permit.return_value['scope']['depart_code']='another-dept'
        self.act('arm',expected=403)
        self.act('reject',self.maker)
        self.state('rejected')
        self.save_price(2300)
        self.assertEqual(self.row()['price'],2300)
        self.sync.assert_not_called()

    def test_off_by_default_then_read_only_and_expired_approval(self):
        p=self.permit.return_value
        self.permit.return_value={}
        self.assertFalse(self.row()['sync']['can_request'])
        self.act('request',self.maker,expected=400)
        self.permit.return_value=dict(p,write=False)
        self.approved()
        self.assertFalse(self.row()['sync']['can_arm'])
        self.act('arm',expected=403)
        self.permit.return_value=p
        self.assertTrue(self.row()['sync']['can_arm'])
        self.clock.return_value=self.ts+flow.APPROVAL_AGE
        self.act('arm',expected=403)
        self.act('reject')
        self.sync.assert_not_called()

    def test_arm_is_short_lived_cancelable_and_session_bound(self):
        self.approved()
        first=self.act('arm')
        self.assertEqual(first['ttl'],flow.TTL)
        self.act('disarm',token=first['token'])
        self.act('send',token=first['token'],confirmed=True,expected=400)
        second=self.act('arm')
        third=self.act('arm')
        self.act('send',token=second['token'],confirmed=True,expected=400)
        self.act('send',token=third['token'],confirmed=False,expected=400)
        self.act('send',self.fixture.login('staff'),token=third['token'],confirmed=True,expected=400)
        self.act('send',token=third['token'],confirmed=True,expected=403,csrf=False)
        self.clock.return_value+=flow.TTL
        self.act('send',token=third['token'],confirmed=True,expected=400)
        self.act('send',token=self.act('arm')['token'],confirmed=True)
        self.state('queued')
        self.sync.assert_not_called()

    def test_replay_and_private_data_boundaries(self):
        token=self.queue()
        self.act('send',token=token,confirmed=True,expected=403)
        self.act('request',self.maker,expected=403)
        self.save_price(2300,expected=400)
        self.work()
        value=self.state('verified')
        self.assertEqual((self.writes,self.sync.call_count,value['observed']),(1,1,2200))
        self.assertEqual(self.job()['adjustment_no'],'TJ00002')
        self.work(False)
        self.assertEqual(self.sync.call_count,1)
        self.act('request',self.maker,expected=403)
        view=json.dumps(self.maker.call(URL))
        history=''.join(str(tuple(r)) for table in ('erp_trace','price_trail','price_jobs','sd_changes')
                        for r in self.db.execute('SELECT * FROM '+table))
        for secret in (token,self.admin.csrf,APP['app_secret'],SCOPE['company_code'],SCOPE['depart_code']):
            self.assertNotIn(secret,view+history)
        for field in ('scope_hash','arm_hash','lease','token','arm_until'):
            self.assertNotIn('"'+field+'"',view)
        self.save_price(2300)
        self.state('idle')

    def test_queued_role_revocation_prevents_submission(self):
        self.queue()
        with self.db:
            self.db.execute('INSERT INTO erp_disabled_users VALUES(6)')
        self.work()
        self.assertNotIn(self.job()['state'],('verified','queued','sending'))
        self.assertEqual(self.writes,0)
        self.work(False)

    def test_mapping_change_between_approval_and_send(self):
        self.approved()
        arm=self.act('arm')
        self.stock(skuBarcode='REPLACED')
        self.act('send',token=arm['token'],confirmed=True,expected=400)
        self.assertFalse(self.row()['sync']['can_arm'])
        self.act('reject')
        self.sync.assert_not_called()

    def test_price_changed_at_vendor_never_auto_retries(self):
        self.queue()
        self.sync.side_effect=remote.PriceError('conflict')
        self.work()
        self.assertNotIn(self.job()['state'],('verified','queued','sending'))
        self.work(False)
        self.assertEqual(self.sync.call_count,1)
        self.assertEqual(self.writes,0)

    def test_ambiguous_timeout_requires_read_only_recheck(self):
        self.queue()
        self.observed=None
        self.work()
        self.state('review')
        self.save_price(2300,expected=400)
        self.act('request',self.maker,expected=403)
        self.work(False)
        self.act('check',self.reviewer)
        self.state('checking')
        self.read.return_value=2200
        self.work()
        self.assertEqual(self.state('verified')['observed'],2200)
        self.assertEqual((self.writes,self.sync.call_count),(1,1))

    def test_mismatched_price_does_not_unlock_on_unmatched_read(self):
        self.queue()
        self.observed=2150
        self.work()
        self.assertEqual(self.state('review')['observed'],2150)
        self.act('check')
        self.work()
        self.state('review')
        self.work(False)
        self.assertEqual((self.writes,self.sync.call_count),(1,1))

    def test_revoke_between_quote_and_attempt(self):
        self.queue()
        def intercept(*args,**kwargs):
            # Separate connection commits the operator revoke during the vendor read.
            with self.db:
                self.db.execute('INSERT INTO erp_disabled_users VALUES(6)')
            return self.adjust(*args,**kwargs)
        self.sync.side_effect=intercept
        self.work()
        self.sync.assert_called_once()
        self.assertEqual(self.writes,0)
        self.assertNotIn(self.job()['state'],('queued','sending','verified'))
        self.work(False)

    def test_cents_are_not_rounded_and_identical_price_creates_no_write(self):
        self.save_price(2299)
        self.assertFalse(self.row()['sync']['can_request'])
        self.act('request',self.maker,expected=403)
        self.read.assert_not_called()
        self.save_price(2500)
        self.read.return_value=2500
        self.act('request',self.maker)
        self.work()
        self.assertEqual(self.state('verified')['observed'],2500)
        self.sync.assert_not_called()

    def test_verified_price_can_be_checked_again_but_never_auto_rewritten(self):
        self.queue()
        self.work()
        self.assertTrue(self.state('verified')['can_check'])
        self.act('check',self.reviewer)
        self.read.return_value=2050
        self.work()
        self.assertEqual(self.state('stale')['observed'],2050)
        self.assertEqual(self.writes,1)
        self.act('arm',expected=403)
        self.act('request',self.maker)
        self.work()
        self.assertEqual(self.state('pending')['original'],2050)
        self.assertEqual(self.writes,1)

    def test_clock_expired_in_queue_and_closed_day_cannot_write(self):
        self.queue()
        self.clock.return_value+=121
        self.work()
        self.state('blocked')
        self.queue()
        with self.db:
            self.db.execute("UPDATE fin_control SET closed_through='2099-12-31'")
        self.work()
        self.state('blocked')
        self.sync.assert_not_called()

    def test_read_failure_never_changes_price_or_leaks_diagnostics(self):
        self.read.side_effect=OSError('sensitive-transport-data')
        self.act('request',self.maker)
        self.work()
        self.state('blocked')
        self.work(False)
        self.assertNotIn('sensitive-transport-data', json.dumps(self.job()))
        self.assertNotIn('sensitive-transport-data', json.dumps(self.row()))
        self.assertNotIn('sensitive-transport-data', str([r[0] for r in self.db.execute('SELECT detail FROM price_trail')]))
        self.assertEqual(self.row()['price'],2200)
        self.sync.assert_not_called()

    def test_concurrent_worker_cannot_claim_same_job(self):
        self.queue()
        def overlap(*args,**kwargs):
            self.state('sending')
            self.work(False)
            return self.adjust(*args,**kwargs)
        self.sync.side_effect=overlap
        self.work()
        self.state('verified')
        self.sync.assert_called_once()
        self.assertEqual(self.writes,1)

    def test_abandoned_submission_never_requeues(self):
        self.queue()
        with closing(server.connect()) as db:
            self.assertEqual(worker._claim(db)['state'],'sending')
        self.work(False)
        self.state('sending')
        self.clock.return_value+=181
        self.work(False)
        self.state('review')
        self.act('request', self.maker, expected=403)
        self.act('check',self.reviewer)
        self.work()
        self.state('review')
        self.sync.assert_not_called()

    def test_changed_other_price_cannot_be_cleared_by_reading_retail(self):
        self.queue()
        def changed(*args,**kwargs):
            result=self.adjust(*args,**kwargs)
            result.update(status='mismatch',code='other_prices')
            return result
        self.sync.side_effect=changed
        self.work()
        self.state('review')
        self.read.return_value=2200
        self.act('check')
        self.work()
        self.state('review')
        self.sync.assert_called_once()
        self.assertEqual(self.writes,1)

    def test_price_policy_revocation_during_network_call(self):
        self.queue()
        def revoked(*args,**kwargs):
            self.permit.return_value['write']=False
            return self.adjust(*args,**kwargs)
        self.sync.side_effect=revoked
        self.work()
        self.state('blocked')
        self.assertEqual(self.writes,0)
        self.work(False)

    def test_late_quote_does_not_reopen_retracted_request(self):
        self.act('request',self.maker)
        def reject(*args,**kwargs):
            self.act('reject',self.maker)
            return 1850
        self.read.side_effect=reject
        self.work()
        self.state('rejected')
        self.work(False)
        self.sync.assert_not_called()
