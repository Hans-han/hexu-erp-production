"""Local-only tests for settlement combinations, Beijing reminders and account boundaries."""
import datetime as dt
import json
import unittest
from unittest.mock import patch

from business_desks import COLLECTION
import collection_desk as desk
import test_collection_desk as fixture
from test_collection_desk import ADMIN, DAY, FIN, OPS, PAY, PREVIEW, SECOND, VERIFY
import test_sales_scope as scoped

AT = DAY + 'T10:31'

class CollectionReminders(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.CollectionTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        fake = patch.object(desk, '_now')
        self.clock = fake.start()
        self.addCleanup(fake.stop)
        self.time('10:30:15')
        f.source(writeoff='未核销')
        f.post(FIN,f.pick(),**VERIFY)
        f.post(OPS,f.pick(OPS),action='claim')

    def time(self, clock):
        self.clock.return_value = dt.datetime.fromisoformat(DAY+'T'+clock).replace(tzinfo=desk.trade.TZ)

    def schedule(self):
        self.f.post(OPS,self.f.pick(OPS),action='reminder',next_at=AT)

    def test_beijing_clock_is_exact_and_visible_only_to_authorized_accounts(self):
        f = self.f
        self.schedule()
        self.assertEqual(f.read(OPS,view='reminders'),dict(due=0,seconds_to_next=45))
        self.assertEqual(f.read(OPS,filter='follow')['total'],0)
        self.assertEqual(f.pick(OPS)['next_at'],AT)
        self.assertNotIn(AT,str(f.pick(SECOND)))
        self.assertNotIn(AT,str(f.pick(PREVIEW)))
        for requester in (SECOND,FIN):
            with self.assertRaises(PermissionError):
                f.post(requester,f.pick(requester),action='cancel_reminder')
        with self.assertRaises(PermissionError):
            f.read(PREVIEW,view='reminders')
        self.time('10:31:00')
        for actor in (OPS,FIN,ADMIN):
            self.assertEqual(f.read(actor,view='reminders')['due'],1)
            self.assertEqual(f.read(actor,filter='follow')['total'],1)
        self.assertEqual(f.read(SECOND,view='reminders')['due'],0)
        f.post(ADMIN,f.pick(ADMIN),action='cancel_reminder')
        self.assertFalse(f.read(OPS,view='reminders')['due'])
        self.assertIsNone(f.pick(OPS)['next_at'])
        self.assertEqual(f.pick(OPS)['events'][1]['at_time'],'10:31')

    def test_filter_combines_customer_brand_and_settlement_and_stops_paid_reminders(self):
        f = self.f
        self.schedule()
        self.time('11:00:00')
        target = dict(client='往来单位',brand='单一品牌')
        def count(state):
            return f.read(OPS,settlement=state,**target)['total']
        self.assertEqual(count('unpaid'),1)
        self.assertEqual(f.read(OPS,client='往来单位')['brands'],['单一品牌'])
        self.assertEqual(f.read(OPS,settlement='unpaid',client='错客户',brand='单一品牌')['total'],0)
        self.assertEqual(f.read(OPS,settlement='unpaid',client='往来单位',brand='错品牌')['total'],0)
        with self.assertRaises(ValueError):
            count('unexpected')
        f.post(FIN,f.pick(),**PAY)
        self.assertEqual((count('partial'),count('unpaid'),count('paid')),(1,0,0))
        self.assertEqual(f.read(OPS,settlement='partial',filter='follow',**target)['total'],1)
        f.post(FIN,f.pick(),**dict(PAY,ref='E-2',amount=VERIFY['amount']-PAY['amount']))
        self.assertEqual((count('partial'),count('paid')),(0,1))
        self.assertFalse(f.read(OPS,view='reminders')['due'])
        self.assertFalse(f.pick(OPS)['next_at'])
        with self.assertRaises(ValueError):
            f.post(OPS,f.pick(OPS),action='reminder',next_at=DAY+'T11:45')

    def test_validation_reschedule_and_release(self):
        f = self.f
        current = f.pick(OPS)
        for invalid in (None,1,DAY,DAY+'T10:30',DAY+'T24:00',AT+':00',AT+'+08:00'):
            with self.assertRaises(ValueError):
                f.post(OPS,current,action='reminder',next_at=invalid)
        with self.assertRaises(ValueError):
            f.post(OPS,current,action='reminder',next_at=AT,received=200)
        f.post(OPS,current,action='follow',note='新增跟进',next_at=AT)
        with self.assertRaisesRegex(ValueError,'版本已变化'):
            f.post(OPS,current,action='cancel_reminder')
        f.post(OPS,f.pick(OPS),action='reminder',next_at=DAY+'T18:00')
        self.time('17:59:59')
        self.assertFalse(f.read(OPS,view='reminders')['due'])
        self.assertEqual(f.pick(OPS)['note'],'新增跟进')
        f.post(OPS,f.pick(OPS),action='release')
        f.post(SECOND,f.pick(SECOND),action='claim')
        self.time('18:02:05')
        self.assertFalse(f.read(SECOND,view='reminders')['due'])
        self.assertFalse(f.pick(SECOND)['next_at'])

    def test_current_external_partial_and_multi_page_counts(self):
        f=self.f
        f.source(count=35)
        out=f.read(FIN,origin='吉客云',settlement='partial')
        self.assertEqual(out['total'],34)
        self.assertEqual(len(out['rows']),25)
        self.assertEqual(out['settlement_counts']['review'],1)
        self.assertEqual(out['settlement_counts']['partial'],34)
        self.assertEqual(out['groups'],[])
        self.assertEqual(len(f.read(FIN,settlement='partial',origin='吉客云',offset=25)['rows']),9)

class SalesPrivateCollection(unittest.TestCase):
    def test_http_assigned_only_including_aggregate_reminder_and_mutation(self):
        fixture = scoped.SalesScope()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for i,name in enumerate(('second','sellerB')):
            fixture.price(i,'平台'+str(i),name)
            live=fixture.client.call(scoped.query('line',line_id=scoped.ID[i]))
            fixture.client.call(scoped.API,dict(action='receivable',line_id=scoped.ID[i],
                                bill='AR-0'+str(i), company='收款方',issued=scoped.DAY,days=5,
                                amount=6700,received=0,confirmed=True,evidence='仅限财务留档',
                                version=live['version']))
        a,b = fixture.a,fixture.b
        def read(actor):
            return actor.call(COLLECTION)
        def act(actor,row,verb,expected=200,**values):
            return actor.call(COLLECTION,dict(action=verb,item=row['item'],version=row['version'],**values),
                              expected=expected)
        for actor,index in ((a,0),(b,1)):
            out=read(actor)
            self.assertEqual((out['total'],out['brands'],out['clients']),(1,['品牌'+str(index)],['公司'+str(index)]))
            self.assertEqual(out['counts']['free'],1)
            self.assertEqual(out['settlement_counts']['unpaid'],1)
            self.assertIsNone(out['basis'])
            raw=json.dumps(out,ensure_ascii=False)
            self.assertNotIn('AR-0'+str(1-index),raw)
            self.assertNotIn('仅限财务留档',raw)
            self.assertNotIn('supply',raw)
            self.assertNotIn('平台'+str(1-index),raw)
        row=read(a)['rows'][0]
        self.assertEqual(a.call(COLLECTION+'?q=WEB-0000')['total'],1)
        self.assertEqual(b.call(COLLECTION+'?q=WEB-0000')['total'],0)
        act(b,row,'claim',expected=409)
        act(a,row,'claim')
        row=read(a)['rows'][0]
        with patch.object(desk,'_now',return_value=dt.datetime(2026,11,8,9,0)):
            act(a,row,'reminder',next_at='2026-11-08T09:30')
        with patch.object(desk,'_now',return_value=dt.datetime(2026,11,8,9,30)):
            self.assertEqual(a.call(COLLECTION+'?view=reminders')['due'],1)
            self.assertEqual(b.call(COLLECTION+'?view=reminders')['due'],0)
            self.assertEqual(b.call(COLLECTION+'?filter=follow')['total'],0)
        for view in ('split','balances','assistant_pool','assistant_split','candidates'):
            a.call(COLLECTION+'?view='+view,expected=403)
        for verb in ('collect','term','verify','split','tags','assign'):
            act(a,row,verb,expected=403)
        self.assertEqual(fixture.client.call(COLLECTION)['total'],2)
