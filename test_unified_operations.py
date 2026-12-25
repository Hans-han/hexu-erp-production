"""Effective employee permissions on stock reservations and receivables, in temporary ledgers."""
import os
import unittest
from unittest.mock import patch

import inventory_plan
import test_staff_collection as assignment
import test_stock_plan_http as plans
from business_desks import COLLECTION


class UnifiedStock(unittest.TestCase):
    def setUp(self):
        self.f = plans.PlanHTTPTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        os.environ.update(ERP_UNIFIED_ADMIN='1', ERP_DESK_WRITES='admin')
        with self.f.db:
            self.f.db.executemany("""INSERT INTO erp_users(name,role,password_hash)
                SELECT ?,?,password_hash FROM erp_users WHERE name='owner'""",
                [('plain','viewer'), ('editor','editor')])
            self.f.db.execute("""INSERT INTO staff_module_settings
                SELECT id,'["ads"]',1 FROM erp_users WHERE name='plain'""")

    def test_read_hold_release_and_confirm_by_effective_admin(self):
        f = self.f
        status = plans.API + '?group_code=A'
        for name in ('owner','accounts','sales','plain','editor','preview'):
            with self.subTest(name=name):
                user = f.client = f.login(name)
                self.assertTrue(user.session['can_plan_stock'])
                self.assertEqual(user.call(status)['state'], 'idle')
                hold = user.call(plans.API, f.command())
                self.assertEqual(user.call(status)['state'], 'held')
                user.call(plans.API, dict(action='release', confirmed=True, group_code='A', hold_id=hold['hold_id']))
                self.assertTrue(f.db.execute("""SELECT 1 FROM erp_trace WHERE name=? AND action=?
                    AND result='ok' AND json_extract(details,'$.input.action')='hold'""",(name, plans.API)).fetchone())
        hold = f.client.call(plans.API, f.command())
        f.client.call(plans.API, f.command(hold_id=hold['hold_id']))
        self.assertEqual(f.client.call(status)['state'], 'confirmed')

    def test_recheck_before_writing(self):
        f = self.f
        f.client = f.login('preview')
        command = f.command()
        with patch.dict(os.environ, ERP_UNIFIED_ADMIN='0'):
            f.client.call(plans.API, command, expected=403)
        with patch.dict(os.environ, ERP_MCP_USER='preview'):
            f.client.call(plans.API, command, expected=403)
        with f.db:
            f.db.execute('INSERT INTO erp_disabled_users VALUES(?)', (f.ids['preview'],))
            f.db.execute('INSERT INTO staff_ad_scopes VALUES(?,1,1)', (f.ids['sales'],))
            f.db.execute('INSERT INTO portal_users SELECT ?,id FROM portal_clients LIMIT 1', (f.ids['accounts'],))
        f.client.call(plans.API, command, expected=401)
        for name in ('preview','accounts','sales'):
            with self.assertRaises(PermissionError):
                inventory_plan._actor(f.db, f.ids[name], write=True)
        self.assertEqual(f.login('owner').call(plans.API+'?group_code=A')['state'], 'idle')


class UnifiedCollection(unittest.TestCase):
    setUp = assignment.Assign.setUp

    def test_transfer_round_trip_and_job_restoration(self):
        f = self.f
        f.admit()
        with f.db:
            f.db.execute("""INSERT INTO staff_module_settings VALUES(5,'["trade"]',1)""")
        with patch.dict(os.environ, ERP_UNIFIED_ADMIN='1', ERP_DESK_WRITES='admin'):
            expected = {'staff','second','preview','employee4','employee5','employee6'}
            for actor in (f.admin, f.fin, f.ops, f.editor, f.preview):
                candidates = actor.call(COLLECTION)['assignees']
                self.assertEqual({m['name'] for m in candidates}, expected)
                self.assertEqual({m['role'] for m in candidates}, {'admin'})
            actor = f.preview
            for owner, person in [('employee4', f.fin), ('employee5', f.ops), ('staff', f.admin), ('preview', f.preview)]:
                row = f.entry(actor)
                assign = dict(action='assign', item=row['item'], version=row['version'],
                              assignee=owner, confirmed=True, note='交接催收')
                actor.call(COLLECTION, assign)
                actor.call(COLLECTION, assign, expected=409)
                mine = person.call(COLLECTION+'?filter=mine')['rows'][0]
                self.assertEqual(mine['owner'], owner)
                self.assertEqual(mine['events'][0]['actor'],actor.call('/api/session')['username'])
                person.call(COLLECTION, dict(action='follow', item=mine['item'],
                                             version=mine['version'], note='已跟进'))
                actor = person
        self.assertEqual([m['name'] for m in f.admin.call(COLLECTION)['assignees']], ['employee6'])
        self.assertIsNone(f.preview.call(COLLECTION)['assignees'])

    def test_recheck_restricted_recipients_after_opening_list(self):
        f = self.f
        f.admit()
        os.environ.update(ERP_UNIFIED_ADMIN='1')
        info = f.preview.call(COLLECTION)
        row = info['rows'][0]
        with f.db:
            f.db.execute('INSERT INTO erp_disabled_users VALUES(5)')
            f.db.execute('INSERT INTO staff_ad_scopes VALUES(6,1,1)')
            f.db.execute("INSERT INTO portal_clients(client) VALUES('模拟客户')")
            f.db.execute("INSERT INTO portal_users SELECT 4,id FROM portal_clients WHERE client='模拟客户'")
        os.environ.update(ERP_MCP_USERS='{"second":{}}')
        current = f.preview.call(COLLECTION)
        self.assertEqual({m['name'] for m in current['assignees']}, {'staff','preview'})
        for name in ('employee4','employee5','employee6','second'):
            f.preview.call(COLLECTION, dict(action='assign', item=row['item'], version=row['version'],
                            assignee=name, confirmed=True, note='权限已变更'), expected=400)
        self.assertIsNone(f.entry(f.preview)['owner'])
