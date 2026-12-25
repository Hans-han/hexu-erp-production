"""Ownership changes must not strand a sales receivable behind a stale claim."""
import datetime as dt
import unittest
from unittest.mock import patch

import collection_desk
from business_desks import COLLECTION
import test_sales_scope as fixture


class SalesHandoff(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.SalesScope()
        f.setUp()
        self.addCleanup(f.doCleanups)
        clock = patch.object(collection_desk, '_now', return_value=dt.datetime(2026,11,8,10))
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        f.rows[3]['order_no'] = f.rows[0]['order_no']
        f.rows[3]['web_order_no'] = f.rows[0]['web_order_no']
        f.publish()
        self.admit(0)

    def save(self, action, i=0, expected=200, **values):
        current = self.f.client.call(fixture.query('line',line_id=fixture.ID[i]))
        self.f.client.call(fixture.API,dict(action=action,line_id=fixture.ID[i],
                                           version=current['version'],**values),expected=expected)

    def admit(self, i):
        self.f.price(i,'平台甲')
        self.save('receivable',i,bill='AR-00'+str(i),company='主体',issued=fixture.DAY,days=7,
                  amount=6700,received=0,confirmed=True,evidence='合成凭据')
        self.act(self.f.a,'claim',i)
        self.act(self.f.a,'follow',i,note='原销售私有跟进',next_at='2026-11-08T10:30')

    def row(self, user, i=0):
        return next(r for r in user.call(COLLECTION)['rows'] if r['item']=='S'+fixture.ID[i])

    def act(self, user, action, i=0, **values):
        row=self.row(user,i)
        user.call(COLLECTION,dict(action=action,item=row['item'],version=row['version'],**values))

    def collect(self, amount):
        self.act(self.f.client,'collect',ref='PAY-001',payer='客户',payee='主体',paid_on=fixture.DAY,
                 amount=amount,evidence='流水存档',confirmed=True)

    def test_handoff_one_line_preserves_other_claim_and_payment_history(self):
        f=self.f
        self.admit(3)
        self.collect(1700)
        self.clock.return_value=dt.datetime(2026,11,8,10,30)
        old=self.row(f.client)
        sibling=self.row(f.client,3)
        self.assertEqual(f.a.call(COLLECTION+'?view=reminders')['due'],2)
        self.save('attribution',owner='sellerB',spend=None,evidence='')
        self.assertEqual(self.row(f.client,3),sibling)
        self.assertEqual(f.a.call(COLLECTION)['total'],1)
        self.assertEqual(f.a.call(COLLECTION+'?view=reminders')['due'],1)
        self.assertEqual(f.b.call(COLLECTION+'?view=reminders')['due'],0)
        new=self.row(f.client)
        self.assertEqual(new['proofs'],old['proofs'])
        self.assertEqual((new['received'],new['balance'],new['days']),(1700,5000,7))
        self.assertEqual(new['events'][1:],old['events'])
        self.assertEqual(new['events'][0]['kind'],'release')
        self.assertIn('自动释放',new['events'][0]['note'])
        self.assertIsNone(new['next_at'])
        row=self.row(f.b)
        self.assertIsNone(row['owner'])
        self.assertEqual(row['events'],[])
        self.assertNotIn('原销售私有跟进',str(row))
        f.a.call(COLLECTION,dict(action='claim',item=row['item'],version=row['version']),expected=409)
        self.act(f.b,'claim')
        self.assertTrue(self.row(f.b)['mine'])
        # Removing the manual override falls back to the original salesperson.
        self.save('attribution',owner='',spend=None,evidence='')
        self.assertIsNone(self.row(f.a)['owner'])
        self.assertEqual(f.b.call(COLLECTION)['total'],0)

    def test_same_owner_and_new_finance_claim_are_preserved(self):
        f=self.f
        before=self.row(f.client)
        self.save('attribution',owner='second',spend=12,evidence='分摊依据')
        self.assertEqual(self.row(f.client),before)
        self.act(f.a,'release')
        self.act(f.client,'claim')
        before=self.row(f.client)
        self.save('attribution',owner='sellerB',spend=None,evidence='')
        self.assertEqual(self.row(f.client),before)

    def test_settled_bill_keeps_historical_claimant(self):
        self.collect(6700)
        before=self.row(self.f.client)
        self.save('attribution',owner='sellerB',spend=None,evidence='')
        self.assertEqual(self.row(self.f.client),before)

    def test_change_and_release_rollback_together(self):
        f=self.f
        before=self.row(f.client)
        with f.db:
            f.db.execute("""CREATE TRIGGER fail_handoff BEFORE INSERT ON sd_changes
                WHEN NEW.action='attribution' BEGIN SELECT RAISE(ABORT,'synthetic audit error'); END""")
        self.save('attribution',owner='sellerB',spend=None,evidence='',expected=409)
        self.assertEqual(self.row(f.client),before)
        self.assertTrue(self.row(f.a)['mine'])
        self.assertEqual(f.b.call(COLLECTION)['total'],0)
