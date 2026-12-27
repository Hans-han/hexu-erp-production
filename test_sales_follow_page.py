"""Disposable ledger checks for paginated sales follow-ups and scoped client details."""
import os
import unittest
from unittest.mock import patch

import test_sales_scope as scope
from test_sales_scope import API, ID, SCOPE, query


class FollowPage(unittest.TestCase):
    login=scope.SalesScope.login
    publish=scope.SalesScope.publish
    price=scope.SalesScope.price
    scope=scope.SalesScope.scope

    def setUp(self):
        scope.SalesScope.setUp(self)
        self.env=patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def queue(self,user=None,**args):
        return (user or self.a).call(query('sales_follow',**{'page':1,**args}))

    def pool(self):
        with self.db:
            self.db.execute("INSERT INTO staff_order_pool SELECT id FROM erp_users WHERE name='second'")

    def test_scope_counts_tasks_and_search(self):
        self.pool()
        self.rows[0]['status']='1010'
        self.rows[1]['status']='1020'
        self.rows[2].update(status='5010',source_client='')
        self.rows[3]['order_no']=self.rows[0]['order_no']
        self.publish()
        first=self.queue(size=2)
        second=self.queue(size=2,page=2)
        self.assertEqual((first['orders'],first['total'],first['counts']['订单异常'],second['page']),(3,4,2,2))
        self.assertEqual(first['rows']+second['rows'],self.a.call(query('sales_follow'))['rows'])
        self.assertEqual(self.queue(client='?',tab='已取消')['total'],1)
        self.assertEqual(self.queue(tab='审批待处理')['rows'],first['rows'])
        self.assertEqual(self.queue(q='web-0001')['rows'],first['rows'][1:])
        self.assertEqual(self.queue(client='公司1',tab='待审核')['total'],0)
        self.assertEqual(self.queue(q='sku-1',page=2)['page'],1)
        self.assertEqual(self.queue(q='%')['total'],0)
        picked=first['rows'][1]
        task=dict(action='sales_follow',line_id=picked['line_id'],signature=picked['signature'],
                  revision=0,due='2026-11-07',note='回访 售后',done=False)
        self.a.call(API,task)
        self.a.call(API,task,expected=400)
        self.assertEqual(self.queue(size=1)['rows'][0]['line_id'],ID[1])
        self.assertEqual(self.queue(tab='到期跟进',q='售后')['total'],1)
        self.assertEqual(self.queue(self.b,q='售后')['total'],0)
        self.assertEqual(self.queue(self.b)['clients'],['公司1'])
        self.assertIsNone(self.queue(self.b)['rows'][0]['task'])
        self.a.call(API,dict(task,revision=1,done=True))
        self.assertEqual(self.queue(tab='已跟进')['total'],1)
        self.assertEqual(self.queue(tab='跟进中')['total'],0)
        self.rows[1]['web_order_no']='REPLACED'
        self.publish()
        self.assertEqual(self.queue(tab='已跟进')['total'],0)
        self.a.call(API,dict(task,revision=2),expected=400)

    def test_permissions_and_invoice_metadata(self):
        self.price(0,'天猫')
        self.price(1,'天猫','second')
        self.price(2,'微信','second')
        self.client.call(SCOPE,self.scope('second',['天猫']))
        self.a=self.login('second')
        got=self.queue()
        self.assertEqual(got['rows'],self.a.call(query('sales_follow'))['rows'])
        self.assertEqual({x['line_id'] for x in got['rows']},set(ID[:2]))
        self.assertEqual(set(got['clients']),{'公司0','公司1'})
        self.assertNotIn('source_sale_unit_cents',str(got))
        self.assertNotIn('supply',str(got))
        self.assertIn('invoice_hold',got['rows'][0])
        self.assertEqual(self.queue(self.b)['total'],0)
        self.assertEqual(self.queue(q='JKY-0002')['total'],0)
        self.rows[1]['web_order_no']='REPLACED'
        self.publish()
        self.assertEqual(self.queue()['total'],1)

    def test_invoice_change_and_invalid_filters(self):
        for args in ({'page':0},{'page':-1},{'page':2,'size':51},{'page':1,'tab':'unknown'}):
            self.a.call(query('sales_follow',**args),expected=400)
        self.client.call(query('sales_follow',page=1),expected=403)
        page=self.queue()
        self.assertEqual(page['counts']['待确认票种'],2)
        item=page['rows'][0]
        self.a.call(API,dict(action='invoice_need',line_id=item['line_id'],invoice_need='none',
                             invoice_token=item['invoice_token'],version=page['version']))
        self.assertEqual(self.queue(tab='待确认票种')['total'],1)
        self.assertEqual(self.queue()['rows'],self.a.call(query('sales_follow'))['rows'])

    def test_quote_filters_count_visible_rows_once(self):
        # One row is both awaiting approval and missing a quote.
        self.rows[0].update(status='1010')
        self.publish()
        quotes={'lines':{ID[0]:dict(quoteState='无对应商品报价'),ID[1]:dict(quoteState='多份报价'),
                         ID[3]:dict(quoteState='客户无报价')}}
        with patch('qa.catalog_prices.read',return_value=quotes):
            page=self.queue(tab='订单异常')
            self.assertEqual(page['total'],1)
            self.assertEqual([page['counts'][k] for k in ('审批待处理','缺报价','报价待核','客户无报价')],[1,1,0,1])
            self.assertEqual(self.queue(tab='客户无报价')['rows'][0]['line_id'],ID[3])
            self.assertEqual(self.queue(self.b,tab='报价待核')['total'],1)
            self.assertEqual(self.queue()['rows'],self.a.call(query('sales_follow'))['rows'])

    def test_customers_quotes_and_reminders_use_same_scoped_key(self):
        self.pool()
        page=self.a.call(query('my_clients',compact=1))
        self.assertEqual(len(page['directory']),4)
        self.assertEqual(len(page['customers']),1)
        key=page['directory'][2][0]
        client=self.a.call(query('my_clients',compact=1,customer=key))['customers'][0]
        quote=self.a.call(query('my_quotes',compact=1,customer=key))['customers'][0]
        repurchase=self.a.call(query('repurchase',compact=1,customer=key,phase='全部'))
        product=repurchase['reminders'][0]
        self.assertEqual(client['id'],key)
        self.assertEqual(product['customer']['id'],key)
        self.assertEqual(product['id'],quote['products'][0]['id'])
        self.assertEqual(product['line_id'],client['lines'][0]['line_id'])
        foreign=self.b.call(query('my_quotes',compact=1,customer=key))
        self.assertTrue(foreign['unavailable'])
        self.assertEqual(foreign['customers'],[])
        self.assertNotIn(client['name'],str(foreign))
        for v in ('my_clients','my_quotes','repurchase'):
            self.b.call(query(v,compact=1,history=1),expected=403)
        task=dict(action='sales_follow',line_id=product['line_id'],signature=product['signature'],
                  revision=0,due='2026-11-07',note='回访复购需求 · 核对',done=False)
        self.a.call(API,task)
        active=self.a.call(query('repurchase',compact=1,phase='已安排',q=product['sku'].lower()))
        self.assertEqual((active['total'],active['counts']['全部']),(1,4))
        self.assertEqual(active['reminders'][0]['task']['note'],task['note'])
        self.a.call(API,dict(task,revision=1,done=True))
        completed=self.a.call(query('repurchase',compact=1,phase='已跟进',customer=key))
        self.assertEqual(completed['total'],1)
        self.assertFalse(self.queue(self.b)['counts']['已跟进'])
