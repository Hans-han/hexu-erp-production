"""Disposable loopback ledgers. No browser, customer snapshots or external calls."""
from datetime import timedelta
from urllib.parse import urlencode
from unittest.mock import patch
import unittest

import order_snapshot as snap
import test_local_books as books
from qa import jky_month


class OrderActions(unittest.TestCase):
    def setUp(self):
        self.fixture=books.LocalBooks()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        now=snap._now()
        self.now=now
        self.day=str(now.date())
        rows=[dict(line_id='JKY-'+format(i,'064x'),order_no='TEST'+str(i),sku='SKU'+str(i),
                   goods_name='临时商品',ordered_at=str(now),status=status,qty=1,warehouse_name='仓库甲',
                   gift=0,sale_cents=100,amount_cents=100,allocated_cents=100)
              for i,status in enumerate(['4110','1010','1020','9090'])]
        delivery=[jky_month.shipping(dict(tradeNo=r['order_no'],logisticName='临时承运商',mainPostid='TEST-WAYBILL',
                                          auditTime=str(now))) for r in rows]
        jky_month.publish(self.fixture.snapshot,str(now-timedelta(hours=1)),str(now),
                          [dict(count=4,deliveries=delivery,rows=rows,excluded=0)])
        self.fixture.before=self.fixture.snapshot.read_bytes()
        self.addCleanup(self.fixture.tearDown)

    def read(self,client,feature,**filters):
        return client.call('/api/local-operations?'+urlencode(dict(feature=feature,**filters)))

    def check_rejected(self,client,rows,version=0):
        result=books.post(client,dict(book='operations',rows=rows,version=version),client.token)
        self.assertEqual(result['status'],400)
        self.assertEqual(client.call(books.OPERATIONS)['version'],version)

    def record(self,source,feature,action,**fields):
        return dict(id=feature+'-01',code=source['key'],feature=feature,order_no=source['order_no'],
                    source_ref=source['source_ref'],action=action,**fields)

    def test_eligibility_staleness_and_evidence(self):
        with self.fixture.app() as c:
            eligible=self.read(c,'订单标发',candidate='1')
            self.assertEqual(eligible['total'],1)
            row=eligible['rows'][0]
            self.assertTrue(row['candidate'])
            self.assertEqual(row['shipping_hold'],'')
            entry=self.record(row,'订单标发','标发预检完成',evidence='本机-123')
            self.check_rejected(c,[dict(entry,evidence=' ')])
            self.check_rejected(c,[dict(entry,source_ref='0'*64)])
            self.check_rejected(c,[dict(entry,order_no='TEST1')])
            held=self.read(c,'订单标发',status='待审核')['rows'][0]
            self.check_rejected(c,[self.record(held,'订单标发','标发预检完成',evidence='本机-123')])
            self.check_rejected(c,[self.record(held,'自发货管理','备货完成')])
            with patch.object(snap,'_now',return_value=self.now+timedelta(days=2)):
                self.assertEqual(self.read(c,'订单标发',candidate='1')['total'],0)
                self.check_rejected(c,[entry])
            pack=self.record(row,'自发货管理','备货完成')
            c.call(books.API,dict(book='operations',rows=[entry,pack],version=0))
            self.assertEqual(c.call(books.OPERATIONS)['rows'],[entry,pack])
            self.assertNotIn('TEST-WAYBILL',str(c.call(books.OPERATIONS)))

    def test_scope_filters_rules_and_completion(self):
        with self.fixture.app() as c:
            source=self.read(c,'订单规则',status='审核中',warehouse='仓库甲',order_from=self.day,order_to=self.day)
            self.assertEqual((source['total'],source['statuses']['待审核']),(1,1))
            self.assertEqual(self.read(c,'订单管理',order_to=str(self.now.date()-timedelta(days=1)))['total'],0)
            rule=dict(id='r',code='r',feature='订单规则',action='核对物流',warehouse='仓库甲',status='审核中',
                      order_from=self.day,order_to=self.day)
            row=source['rows'][0]
            task=self.record(row,'运营待办',rule['action'],title='复核运单',day=self.day,priority='紧急',rule_id='r')
            self.check_rejected(c,[task])
            self.check_rejected(c,[rule,task,dict(task,id='other')])
            self.check_rejected(c,[dict(rule,status='待审核'),task])
            self.check_rejected(c,[rule,dict(task,priority='无效')])
            self.check_rejected(c,[rule,dict(task,day='2026-02-31')])
            c.call(books.API,dict(book='operations',rows=[rule,task],version=0))
            self.check_rejected(c,[rule,task,dict(task,id='other')],version=1)
            self.check_rejected(c,[rule,dict(task,id='other')],version=1)
            c.call(books.API,dict(book='operations',rows=[dict(task,done=True)],version=1))
            self.assertTrue(c.call(books.OPERATIONS)['rows'][0]['done'])

    def test_discrepancy_requires_note_and_same_order_identity(self):
        with self.fixture.app() as c:
            row=self.read(c,'订单管理',status='已完成')['rows'][0]
            item=self.record(row,'订单管理','核对订单',review='发现差异')
            self.check_rejected(c,[item])
            item['note']='件数待复核'
            self.check_rejected(c,[item,dict(item,id='duplicate')])
            c.call(books.API,books.change(item))
            self.assertEqual(c.call(books.OPERATIONS)['rows'],[item])
