import unittest
import test_retail_reference as ref
from test_inventory_catalog import item
import sales_desk

class Review(unittest.TestCase):
    setUp=ref.RetailReferenceTests.setUp
    stock=ref.RetailReferenceTests.stock
    collect=ref.RetailReferenceTests.collect
    get=ref.RetailReferenceTests.get
    save=ref.RetailReferenceTests.save
    alice=dict(id=4,name='finance-a',role='finance')
    bob=dict(id=1,name='owner',role='admin')

    def act(self,who,action,**changes):
        d=self.get(who)
        data=dict(action='price_'+action,version=d['version'],key=d['rows'][0]['key'],**changes)
        with self.db:
            sales_desk.handle(self.db,who,'POST',data)
        return self.get(who)['rows'][0]['sync']

    def start(self):
        self.collect({item(1)['skuId']:1001})
        self.save(self.get()['rows'][0],self.alice)
        self.assertTrue(self.get(self.alice)['rows'][0]['sync']['internal']['can_review'])
        return self.act(self.alice,'review',original=1001)['id']

    def test_local_never_queues(self):
        jid=self.start()
        with self.assertRaises(PermissionError):
            self.act(self.alice,'accept',request_id=jid)
        s=self.act(self.bob,'accept',request_id=jid)
        self.assertEqual((s['state'],s['can_arm'],s['locked']),('internal_approved',False,False))
        with self.assertRaises(PermissionError):
            self.act(self.bob,'arm',request_id=jid)
        self.assertFalse(self.db.execute("SELECT 1 FROM price_jobs WHERE state in ('queued','reading','checking')").fetchone())

    def test_changed_source(self):
        jid=self.start()
        self.collect({item(1)['skuId']:1002})
        with self.assertRaises(PermissionError):
            self.act(self.bob,'accept',request_id=jid)
        self.assertEqual(self.act(self.alice,'cancel',request_id=jid)['state'],'rejected')
        with self.assertRaises(ValueError):
            self.act(self.alice,'review',original=1001)
