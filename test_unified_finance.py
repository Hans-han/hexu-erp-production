"""Isolated approval checks with deployed internal roles and independent sessions."""
import os
import unittest

import ads
import finance_control as fc
import test_business_desks as fixture
import test_funds_desk as funds
from test_funds_desk import DAY, ROUTE


class UnifiedFinance(unittest.TestCase):
    login = fixture.Desks.login
    submit = funds.Funds.submit
    review = funds.Funds.review

    def setUp(self):
        fixture.Desks.setUp(self)
        self.admin = self.client
        self.preview = self.login('preview')
        self.viewer = self.login('second')
        with self.db:
            ads.account(self.db,dict(account_id='A',wallet_id='W',client='甲',start_date=DAY))
        os.environ.update(ERP_UNIFIED_ADMIN='1',ERP_DESK_WRITES='admin')

    def enable(self, who, expected=200):
        return who.call(ROUTE,dict(action='enable',reason='双人复核演练'),expected=expected)

    def test_only_original_admin_and_preview(self):
        with self.db:
            self.db.execute('INSERT INTO erp_disabled_users VALUES(2)')
        self.enable(self.admin)
        self.assertEqual(fc.reviewer_ids(self.db),{1,3})
        self.maker = self.preview
        req = self.submit('deposit', 1700, ref='RETAIL-1')
        self.review(req, 400, self.preview)
        self.assertFalse(self.db.execute('SELECT 1 FROM customer_deposits').fetchone())
        self.review(req)
        self.assertEqual(tuple(self.db.execute('SELECT maker,checker FROM fin_requests').fetchone()),(3,1))
        self.assertEqual(self.db.execute('SELECT amount FROM customer_deposits').fetchone()[0],1700)
        with self.assertRaisesRegex(ValueError, '两位'):
            fc.ensure_can_remove_reviewer(self.db, 3)
        fc.ensure_can_remove_reviewer(self.db, 2)

    def test_all_original_roles_can_submit_and_review(self):
        with self.db:
            for uid,job in ((4,'finance'),(5,'operations'),(6,None)):
                self.db.execute("INSERT INTO erp_users SELECT ?,?,password_hash,'editor' FROM erp_users WHERE id=2",
                                (uid, 'staff'+str(uid)))
                if job:
                    self.db.execute('INSERT INTO erp_job_roles VALUES(?,?)', (uid,job))
        users = [self.admin, self.viewer, self.preview] + [self.login('staff'+str(i)) for i in (4,5,6)]
        self.enable(self.viewer)
        self.assertEqual(fc.reviewer_ids(self.db),set(range(1,7)))
        fc.ensure_can_remove_reviewer(self.db, 3)
        for i, self.maker in enumerate(users):
            with self.subTest(uid=i+1):
                req = self.submit('deposit',100+i,ref='IN-'+str(i))
                self.review(req,400,self.maker)
                checker = users[(i+1)%len(users)]
                self.review(req,who=checker)
                self.review(req,400,checker)
        self.assertEqual(self.db.execute('SELECT count(*) FROM customer_deposits').fetchone()[0],len(users))
        self.assertEqual([tuple(row) for row in self.db.execute(
            "SELECT maker,checker FROM fin_requests WHERE state='approved' ORDER BY id")],
            [(1,2),(2,3),(3,4),(4,5),(5,6),(6,1)])

    def test_maker_loses_access_before_review(self):
        self.enable(self.admin)
        self.maker = self.viewer
        req = self.submit('deposit',700,ref='ACCESS-1')
        with self.db:
            self.db.execute('INSERT INTO erp_disabled_users VALUES(2)')
        self.review(req,400,self.preview)
        with self.db:
            self.db.execute('DELETE FROM erp_disabled_users WHERE user_id=2')
            self.db.execute('INSERT INTO staff_ad_scopes VALUES(2,1,1)')
        self.review(req,400,self.preview)
        with self.db:
            self.db.execute('DELETE FROM staff_ad_scopes WHERE user_id=2')
        os.environ['ERP_MCP_USER']='second'
        self.review(req,400,self.preview)
        os.environ.pop('ERP_MCP_USER')
        with self.db:
            self.db.execute('INSERT INTO portal_users SELECT 2,MIN(id) FROM portal_clients')
        self.review(req,400,self.preview)
        self.assertEqual(fc.reviewer_ids(self.db),{1,3})
        self.assertEqual(self.db.execute('SELECT state FROM fin_requests').fetchone()[0],'pending')
        self.assertFalse(self.db.execute('SELECT 1 FROM customer_deposits').fetchone())

    def test_off_switch_restores_job_checks(self):
        os.environ.pop('ERP_UNIFIED_ADMIN')
        self.enable(self.admin,400)
        self.preview.call(ROUTE,expected=403)
        self.viewer.call(ROUTE,expected=403)
        self.assertEqual(fc.reviewer_ids(self.db),{1})
        os.environ['ERP_UNIFIED_ADMIN']='1'
        self.enable(self.admin)
        self.maker = self.preview
        req = self.submit('deposit',500,ref='ROLLBACK-1')
        os.environ.pop('ERP_UNIFIED_ADMIN')
        self.review(req,400)
        self.assertFalse(self.db.execute('SELECT 1 FROM customer_deposits').fetchone())

    def test_preconfigured_modules_only_apply_in_separate_role_mode(self):
        os.environ.pop('ERP_DESK_WRITES')
        with self.db:
            self.db.execute("UPDATE erp_users SET role='editor' WHERE id=2")
            self.db.execute("INSERT INTO erp_job_roles VALUES(2,'finance')")
            self.db.execute("""INSERT INTO staff_module_settings VALUES(2,'["trade"]',1)""")
        self.enable(self.admin)
        self.maker = self.viewer
        req = self.submit('deposit',400,ref='MODULE-1')
        os.environ.pop('ERP_UNIFIED_ADMIN')
        self.assertEqual(fc.reviewer_ids(self.db),{1})
        self.viewer.call(ROUTE,expected=403)
        self.review(req,400)
        with self.db:
            self.db.execute("""UPDATE staff_module_settings SET selection='["finance"]' WHERE user_id=2""")
        self.assertEqual(fc.reviewer_ids(self.db),{1,2})
        self.review(req)
        self.assertEqual(self.db.execute('SELECT amount FROM customer_deposits').fetchone()[0],400)
