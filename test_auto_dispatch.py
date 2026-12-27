"""Proofs for local automatic assignment, with no customer data or network."""
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

import order_snapshot
import sales_adjustments
import sales_batch
import sales_scope
import server
import staff_modules
import staff_scope
from qa import auto_dispatch as dispatch


def order(number, *owners, **options):
    datestr = '2026-12-01 11:00:00'
    items = [dict(line_id=f'{number}-{i}',order_no=number,web_order_no='W'+number,ordered_at=datestr,
                  sku='S1',goods_name='品一',status='9090',qty=1,gift=0,amount_cents=200,
                  sale_cents=200,allocated_cents=200,source_salesperson=owner,source_platform='平台一')
             for i,owner in enumerate(owners)]
    return dict(dict(order_no=number,web_order_no='W'+number,ordered_at=datestr,
                     lines=items,state='exception',reasons=['核对报价','核对售后']),**options)


class Dispatch(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ,dict(ERP_DEMO='0',ERP_COMPACT_ONLY='1',ERP_LOCAL_CONTEXT='acceptance'),clear=True)
        env.start()
        self.addCleanup(env.stop)
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(server.AUTH_SCHEMA + """
            CREATE TABLE portal_users(user_id INTEGER PRIMARY KEY);
            CREATE TABLE sd_lines(line_id TEXT PRIMARY KEY, day TEXT, payload TEXT);
        """)
        for module in (sales_scope,staff_modules,staff_scope,sales_batch,sales_adjustments,dispatch):
            module.init(db)
        db.execute('BEGIN IMMEDIATE')
        self.admin = dict(id=1,name='localadmin',role='admin',ad_scoped=0)
        db.execute("INSERT INTO erp_users VALUES(1,'localadmin','','admin')")
        self.a = self.seller(2,'a','甲')
        self.b = self.seller(3,'b','乙')
        self.orders = [order('A','甲','甲'),order('B','乙')]

    def seller(self,uid,login,owner):
        self.db.execute("INSERT INTO erp_users VALUES(?,?,'','editor')",(uid,login))
        self.db.execute("INSERT INTO erp_job_roles VALUES(?,'sales')",(uid,))
        self.db.execute("INSERT INTO staff_sales_scopes VALUES(?,?,'[]',1)",(uid,owner))
        return dict(id=uid,name=login,role='sales',ad_scoped=0)

    def run_plan(self):
        return dispatch.reconcile(self.db,self.orders,1)

    def mark(self,who,version,progress='doing',number='A'):
        return dispatch.update(self.db,self.orders,who,number,version,progress)

    def read(self):
        return dispatch.snapshot(self.db,self.orders)

    def test_preview_is_not_assignment_and_progress_cannot_pass_finance(self):
        preview = self.read()['A']
        self.assertEqual((preview['proposed_account'],preview['user_id'],preview['version']),('a',None,''))
        self.assertRaises(PermissionError,self.mark,self.a,'')
        a = self.run_plan()['A']
        self.assertEqual(a['user_id'],2)
        self.assertRaises(PermissionError,self.mark,self.b,a['version'])
        self.assertRaises(PermissionError,self.mark,dict(self.a,role='admin'),a['version'])
        self.assertRaises(PermissionError,self.mark,dict(self.a,ad_scoped=1),a['version'])
        self.assertRaises(ValueError,self.mark,self.a,a['version'],'approved')
        doing = self.mark(self.a,a['version'])
        self.assertRaises(ValueError,self.mark,self.admin,a['version'],'review')
        review = self.mark(self.admin,doing['version'],'review')
        self.assertEqual(review['progress'],'review')
        self.assertEqual(self.orders[0]['state'],'exception')
        self.assertEqual(self.db.execute('SELECT count(*) FROM sd_lines').fetchone()[0],0)

    def test_idempotent_replay_reorders_lines_and_withdrawal_is_audited(self):
        a = self.run_plan()['A']
        doing = self.mark(self.a,a['version'])
        self.orders[0]['lines'].reverse()
        self.orders[0]['reasons'].reverse()
        self.assertEqual(self.run_plan()['A'],doing)
        self.orders[0]['reasons'].append('新增退货')
        self.assertIsNone(self.read()['A']['user_id'])
        self.assertEqual(self.run_plan()['A']['progress'],'pending')
        self.orders[0]['state']='submitted'
        self.assertNotIn('A',self.run_plan())
        self.run_plan()
        self.orders[0]['state']='exception'
        self.assertNotEqual(self.run_plan()['A']['version'],a['version'])
        self.assertEqual([tuple(r) for r in self.db.execute(
            "SELECT actor,progress FROM local_dispatch_events WHERE number='A' ORDER BY id")],
            [(1,'pending'),(2,'doing'),(1,'pending'),(1,'withdrawn'),(1,'pending')])

    def test_missing_owner_unknown_account_ambiguous_and_incomplete(self):
        self.seller(4,'another','甲')
        self.orders.extend([order('C','甲','乙'),order('D','甲',''),order('E','丙'),
                            order('F','甲',whole=False),order('G','甲',state='exempt')])
        result = self.run_plan()
        self.assertEqual({k:v['reason_code'] for k,v in result.items()},
                         dict(A='ambiguous',B='assigned',C='mixed',D='no_owner',E='no_account',F='incomplete'))
        self.assertTrue(all(not v['user_id'] for k,v in result.items() if k!='B'))
        self.assertRaises(PermissionError,self.mark,self.admin,result['A']['version'])

    def test_role_module_pool_and_scope_revocation_before_next_run(self):
        for statement in (
            "INSERT INTO erp_disabled_users VALUES(2)",
            "UPDATE erp_users SET name='preview' WHERE id=2",
            "INSERT INTO staff_order_pool VALUES(2)",
            "INSERT INTO portal_users VALUES(2)",
            "INSERT INTO staff_ad_scopes VALUES(2,1,1)",
            "UPDATE erp_job_roles SET job='finance' WHERE user_id=2",
            """INSERT INTO staff_sales_modules VALUES(2,'["sales"]',1)""",
            """UPDATE staff_sales_scopes SET owner='丙' WHERE user_id=2""",
        ):
            with self.subTest(statement=statement):
                self.db.execute('SAVEPOINT example')
                a = self.run_plan()['A']
                self.assertEqual(a['user_id'],2)
                self.db.execute(statement)
                self.assertIsNone(self.read()['A']['user_id'])
                self.assertRaises(PermissionError,self.mark,self.a,a['version'])
                self.assertIsNone(self.run_plan()['A']['user_id'])
                self.db.execute('ROLLBACK TO example')
                self.db.execute('RELEASE example')

    def test_verified_platform_required_on_every_line(self):
        self.db.execute("""UPDATE staff_sales_scopes SET platforms='["平台一"]' WHERE user_id=2""")
        for row in self.orders[0]['lines']:
            self.assertEqual(self.run_plan()['A']['reason_code'],'platform')
            self.db.execute("""INSERT INTO sd_reviewed_assignments VALUES(?,?,'A',?,'S1','品一',
                '客户','品牌','平台一','reviewer','2026-12-01','核对')""",
                (row['line_id'],order_snapshot.assignment_hash(row),row['ordered_at']))
        self.assertEqual(self.run_plan()['A']['user_id'],2)
        row['web_order_no']='W-A-NEW'
        self.assertEqual(self.run_plan()['A']['reason_code'],'incomplete')

    def test_effective_erp_owner_takes_precedence_unless_source_changes(self):
        version = self.run_plan()['A']['version']
        for row in self.orders[0]['lines']:
            payload = json.dumps(dict(source=row,attribution=dict(owner='乙')))
            self.db.execute("INSERT INTO sd_lines VALUES(?,'2026-12-01',?)",(row['line_id'],payload))
        self.assertIsNone(self.read()['A']['user_id'])
        self.assertRaises(PermissionError,self.mark,self.a,version)
        self.assertEqual(self.run_plan()['A']['user_id'],3)
        row['sku']='replacement'
        self.assertEqual(self.run_plan()['A']['reason_code'],'stale')

    def test_conflicting_batches_and_caller_rollback(self):
        self.assertRaises(PermissionError,dispatch.reconcile,self.db,self.orders,self.a['id'])
        self.assertRaises(ValueError,dispatch.reconcile,self.db,self.orders+self.orders,1)
        self.db.commit()
        self.assertRaises(PermissionError,self.run_plan)
        self.db.execute('BEGIN IMMEDIATE')
        self.run_plan()
        dispatch.init(self.db)
        self.db.rollback()
        self.assertEqual(self.read()['A']['version'],'')


if __name__ == '__main__':
    unittest.main()
