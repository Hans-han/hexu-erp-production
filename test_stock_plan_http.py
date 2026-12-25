"""Local socket-pair checks of ERP-only temporary holds and committed quotas."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import os
import unittest
from unittest.mock import patch

import inventory_catalog as catalog
import postgres_export
from qa.accept_http import HTTP
import server
import test_inventory_plan as fixtures
import trade


API = '/api/trade/stock-plan'


class PlanHTTPTests(unittest.TestCase):
    day = fixtures.InventoryPlanTests.day
    group = fixtures.InventoryPlanTests.group
    publish = fixtures.InventoryPlanTests.publish
    verify_and_publish = fixtures.InventoryPlanTests.verify_and_publish

    def setUp(self):
        fixtures.InventoryPlanTests.setUp(self)
        agent = self.path.with_name('agent.json')
        agent.write_text('{}')
        os.environ.update(ERP_COMPACT_ONLY='1', ERP_GROUP_EDITOR='preview', ERP_DESK_WRITES='staff',
                          ERP_AGENT_FILE=str(agent), ERP_AGENT_READER='preview')
        self.sku = self.group('A')
        with self.db:
            self.db.execute("UPDATE erp_users SET password_hash=(SELECT password_hash FROM erp_users WHERE name='owner')")
        self.client = self.login('sales')
        self.draft = dict(action='review', group_code='A', items=[dict(sku=self.sku, capacity=7)])

    def login(self, username):
        client = HTTP('pair')
        self.addCleanup(client.close)
        with patch.object(server, 'HASH_ROUNDS', 100):
            client.session = client.call('/api/login', dict(username=username, password='isolated-example'))
        return client

    def command(self, draft=None, hold_id=None):
        data = draft or self.draft
        review = self.client.call(API, data)
        self.assertNotIn('proofs', review['items'][0])
        req = dict(data, revision=review['revision'], confirmed=True,
                   action='hold' if hold_id is None else 'confirm')
        if hold_id is not None:
            req['hold_id'] = hold_id
        return req

    def test_hold_then_confirm_requires_recheck_and_readback(self):
        original = self.path.read_bytes()
        status = API + '?group_code=A'
        self.assertEqual(self.client.call(status)['state'], 'idle')
        req = self.command()
        self.client.call(API, dict(req, action='confirm', hold_id='bad'), expected=400)
        hold = self.client.call(API, req)
        self.client.call(API, req, expected=400)
        held = self.client.call(status)
        self.assertEqual(held['state'], 'held')
        self.assertEqual(held['hold']['hold_id'], hold['hold_id'])
        self.assertEqual(held['items'], req['items'])
        with self.db, self.assertRaisesRegex(ValueError, '已有库存预占'):
            trade.group_item(self.db, {}, 'A', 'brand')
        self.client.call(API, dict(req, action='confirm', hold_id=hold['hold_id']), expected=400)
        confirm = self.command(hold_id=hold['hold_id'])
        self.assertEqual(self.client.call(API, confirm)['count'], 1)
        result = self.client.call(status)
        self.assertEqual(result['items'], req['items'])
        self.assertEqual(result['state'], 'confirmed')
        self.assertIsNone(result['hold'])
        self.client.call(API, confirm, expected=400)
        self.client.call(API, dict(action='release', group_code='A', confirmed=True, hold_id=hold['hold_id']), expected=400)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.db.execute('SELECT capacity FROM tr_limits').fetchone()[0], 7)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM erp_trace_context').fetchone()[0], 0)

    def test_authorization_session_and_shape(self):
        self.assertTrue(self.client.session['can_plan_stock'])
        status = API+'?group_code=A'
        for name in ('preview', 'accounts'):
            client = self.login(name)
            self.assertFalse(client.session['can_plan_stock'])
            client.call(status, expected=403)
            client.call(API, self.draft, expected=403)
        self.client.call(status, use_csrf=False, expected=403)
        self.client.call(API, self.draft, use_csrf=False, expected=403)
        self.client.call(status+'&group_code=A', expected=400)
        self.client.call(API, dict(self.draft, actor_id=self.uid), expected=400)
        self.client.call(API, dict(self.draft, items=[dict(self.draft['items'][0], parts=[])]), expected=400)
        req = self.command()
        self.client.call(API, dict(req, confirmed=1), expected=400)
        with patch.dict(os.environ, ERP_DESK_WRITES='admin'):
            self.client.call(status, expected=403)
            self.client.call(API, req, expected=403)
            owner = self.login('owner')
            owner.call(status)
            owner.call(API, req, expected=400)  # revision belongs to the reviewing employee

    def test_release_and_prior_hold_token(self):
        hold = self.client.call(API, self.command())
        release = dict(hold_id=hold['hold_id'], action='release', confirmed=True, group_code='A')
        self.assertEqual(self.client.call(API, release)['count'], 1)
        self.assertEqual(self.client.call(API+'?group_code=A')['state'], 'idle')
        second = self.client.call(API, self.command())
        self.client.call(API, release, expected=400)
        with patch.object(catalog, 'now', return_value=self.now+dt.timedelta(minutes=16)):
            self.assertEqual(self.client.call(API+'?group_code=A')['state'], 'idle')
            self.client.call(API, dict(release, hold_id=second['hold_id']), expected=400)

    def test_concurrent_competing_groups_and_stock_change(self):
        sku = self.group('B', alias=True)
        other = dict(self.draft, group_code='B', items=[dict(sku=sku, capacity=7)])
        commands = [self.command(), self.command(other)]
        def post(data):
            try:
                return self.client.call(API, data)
            except ValueError as err:
                self.assertIn('HTTP 400', str(err))
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(post, commands))
        self.assertEqual(sum(bool(r) for r in results), 1)
        loser = results.index(None)
        row = self.client.call(API, (self.draft, other)[loser])['items'][0]
        self.assertEqual((row['available'], row['shortage'], row['reserved_other']), (3, 4, 7))
        winner = 1-loser
        req = self.command((self.draft, other)[winner], results[winner]['hold_id'])
        self.publish(count=6)
        self.client.call(API, req, expected=400)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM tr_limits').fetchone()[0], 0)

    def test_no_legacy_quota_bypass_or_edit_during_hold(self):
        self.client.call('/api/trade/quotas', dict(group_code='A', sku=self.sku, capacity=1000), expected=400)
        hold = self.client.call(API, self.command())
        preview = self.login('preview')
        self.assertTrue(preview.session['can_edit_groups'])
        dates = dict(group_code='A', starts_on=self.day(2), ends_on=self.day(5))
        item = dict(group_code='A', sku='other', warehouse='仓', name='商品', supply_cents=1, cost_cents=1)
        for who in (preview, self.client):
            who.call('/api/trade/window', dates, expected=400)
            who.call('/api/trade/items', item, expected=400)
        self.client.call(API, dict(action='release', group_code='A', hold_id=hold['hold_id'], confirmed=True))
        preview.call('/api/trade/window', dates)
        preview.call('/api/trade/items', item)
        self.client.call(API, self.draft, expected=400)

    def test_expired_snapshot_and_unconfirmed_change_do_not_write(self):
        request = self.command()
        self.publish(count=9)
        self.client.call(API, request, expected=400)
        request = self.command()
        self.publish(count=9, age=5)
        self.client.call(API, request, expected=400)
        self.assertEqual(self.client.call(API+'?group_code=A')['state'], 'idle')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM tr_limits').fetchone()[0], 0)

    def test_partial_split_replay_does_not_deduct_twice(self):
        import inventory_plan as plan
        sku=self.group('B',start=0)
        self.group('C',start=0)
        parts=[dict(sku=sku,capacity=10,parts=[dict(quantity_id='2',capacity=10)])]
        plan.confirm(self.db,'B',parts,actor_id=self.uid,
                     revision=plan.preview(self.db,'B',parts,actor_id=self.uid)['revision'])
        def event(source,qty,status):
            return plan.dispatch(self.db,'B',sku,'2',source_id=source,qty=qty,status=status,actor_id=self.uid)
        event('DEMO-FULFIL-1',4,'待发货')
        event('DEMO-FULFIL-2',3,'待发货')
        event('DEMO-FULFIL-1',4,'已发货')
        initial=plan.preview(self.db,'B',parts,actor_id=self.uid)['items'][0]
        self.assertEqual((initial['shipped'],initial['pending'],initial['consumed'],initial['remaining']),(4,3,7,3))
        self.assertEqual(initial['available'],None)  # still requires exact stock evidence
        other=[dict(sku=sku,capacity=1)]
        command=dict(action='review',group_code='C',items=other)
        displayed=self.client.call(API,command)['items'][0]
        self.assertEqual((displayed['shipped'],displayed['pending'],displayed['available']),(4,3,None))
        for evidence in plan.preview(self.db,'C',other,actor_id=self.uid)['items'][0]['unresolved']:
            plan.reconcile(self.db,'C',other,actor_id=self.ids['owner'],token=evidence['token'],
                           included=False,reference='SYNTHETIC-OUTBOUND')
        before=self.client.call(API,command)['items'][0]
        self.assertEqual((before['unreflected'],before['reserved_other'],before['available']),(7,3,0))
        for source,qty,status in [('DEMO-FULFIL-1',4,'已发货'),('DEMO-FULFIL-2',3,'待发货')]:
            replay=event(source,qty,status)
            self.assertEqual((replay['duplicate'],replay['count']),(True,0))
        self.assertEqual(self.client.call(API,command)['items'][0],before)
        self.assertEqual(self.db.execute('SELECT count(*),sum(qty) FROM inv_dispatch').fetchone()[:],(2,7))

    def test_postgres_export_after_hold(self):
        self.client.call(API, self.command())
        dst = self.path.with_name('restore')
        tables = postgres_export.export(os.environ['ERP_DB'], dst)['tables']
        self.assertEqual(tables['inv_parts']['rows'], 1)
        self.assertTrue({'inv_dispatch', 'inv_evidence', 'inv_closed'}.issubset(tables))
        sql = (dst/'restore.sql').read_text()
        for table, checks in postgres_export.TABLE_CHECKS.items():
            if not table.startswith('inv_'):
                continue
            for check in checks:
                self.assertIn('CHECK (' + check + ')', sql)
