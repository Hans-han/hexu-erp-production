"""Access checks using disposable WSGI sessions and a synthetic Jackyun snapshot."""
import base64
import datetime as dt
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from zipfile import ZipFile

import order_snapshot
import test_business_desks as desks

API = '/api/sales-desk'
SCOPE = '/api/staff/modules'
STAFF = '/api/staff'
DAY = '2026-11-07'
ID = ['JKY-'+ch*64 for ch in '1234']


def query(view, **values):
    return API+'?'+urlencode(dict(view=view, **values))


class SalesScope(unittest.TestCase):
    login=desks.Desks.login

    def setUp(self):
        desks.Desks.setUp(self)
        for patcher in (patch.object(order_snapshot, '_now', return_value=dt.datetime(2026,11,8,10)),
                        patch('trade.today', return_value=dt.date(2026,11,8))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.path = Path(os.environ['ERP_DB']).with_name('scoped-orders.sqlite')
        os.environ.update(ERP_JKY_ORDERS_FILE=str(self.path), ERP_UNIFIED_ADMIN='1')
        self.rows=[]
        for i,owner in enumerate(('second','sellerB','','second')):
            self.rows.append(dict(line_id=ID[i], order_no='JKY-000'+str(i), web_order_no='WEB-000'+str(i),
                sku='SKU-'+str(i), goods_name='商品'+str(i), gift=0, ordered_at=DAY+' 14:00:00', status='9090',
                qty=3, sale_cents=8000, amount_cents=0, allocated_cents=7400,source_client='公司'+str(i),
                source_brand='品牌'+str(i),source_salesperson=owner))
        self.publish()
        self.client.call(STAFF, dict(username='second',role='sales'))
        self.client.call(STAFF+'/credentials',dict(operation='create',username='sellerB',
                                                    role='sales', password=self.password))
        self.a=self.login('second')
        self.b=self.login('sellerB')

    def test_shared_order_pool_is_explicit_and_reversible(self):
        import sqlite3
        self.price(1,'天猫')
        with sqlite3.connect(os.environ['ERP_DB']) as db:
            db.execute("INSERT INTO staff_order_pool SELECT id FROM erp_users WHERE name='second'")
        self.assertEqual(self.a.call(query('source',until=DAY))['snapshot']['total'],4)
        self.assertEqual(self.b.call(query('source',until=DAY))['snapshot']['total'],1)
        self.assertNotIn('"supply"',json.dumps(self.a.call(query('line',line_id=ID[1]))))
        self.assertEqual(self.a.call(query('performance'))['summary']['orders'],2)
        self.client.call(SCOPE,self.scope('second',[]))
        self.assertEqual(self.login('second').call(query('source',until=DAY))['snapshot']['total'],2)

    @patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance'})
    def test_sales_views_report_actual_pool_scope_without_history(self):
        import sqlite3
        with sqlite3.connect(os.environ['ERP_DB']) as db:
            db.execute("INSERT INTO staff_order_pool SELECT id FROM erp_users WHERE name='second'")
        views=('my_products','crosscheck','sales_follow','my_clients','my_quotes','repurchase')
        for view in views:
            with self.subTest(view=view):
                shared=self.a.call(query(view))
                personal=self.b.call(query(view))
                self.assertIs(shared['order_pool'],True)
                self.assertIs(personal['order_pool'],False)
                self.assertNotIn('JKY-0000',repr(personal))
                if view in ('crosscheck','sales_follow'):
                    self.assertEqual((len(shared['rows']),len(personal['rows'])),(4,1))
        self.client.call(SCOPE,self.scope('second',[]))
        restricted=self.login('second')
        for view in views:
            self.assertIs(restricted.call(query(view))['order_pool'],False)

    @patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance'})
    def test_sales_follow_carries_invoice_blocker_from_preflight(self):
        self.price(0,'天猫')
        meta=self.a.call(query('invoice_meta',ids=json.dumps([ID[0]])))['items'][0]
        self.assertIn('抬头',meta['hold'])
        rows={r['line_id']:r for r in self.a.call(query('sales_follow'))['rows']}
        self.assertEqual(rows[ID[0]]['invoice_hold'],meta['hold'])
        self.assertNotIn('invoice_hold',rows[ID[3]])

    def publish(self):
        order_snapshot.publish(self.path,dict(start=DAY+' 12:00:00', end=DAY+' 15:00:00',
                                              observed_at=DAY+' 15:02:00', rows=self.rows))

    def scope(self,owner,platforms):
        user=next(r for r in self.client.call(STAFF)['rows'] if r['name']=='second')
        return dict(username='second',version=user['version'],sales_scope=dict(owner=owner,platforms=platforms))

    def price(self,i,platform,owner=None):
        live=self.client.call(query('line',line_id=ID[i]))
        saved=self.client.call(API,dict(action='line', version=live['version'],line_id=ID[i],
            signature=live['live']['signature'],client='公司'+str(i),brand='品牌'+str(i),sku=self.rows[i]['sku'],
            platform=platform,sale=2600,supply=1300,freight=50,packing=100,other=0))
        if owner:
            self.client.call(API,dict(action='attribution',line_id=ID[i],owner=owner,spend=None,
                                      evidence='',version=saved['version']))

    def test_scoped_counts_filters_search_pagination_and_files(self):
        for n in range(50):
            self.rows.append(dict(self.rows[1],line_id='JKY-'+format(100+n,'064x'),order_no='SECRET-'+str(n)))
        self.publish()
        for path in (query('source',until=DAY),'/api/trade/orders?source=jackyun&until='+DAY):
            result=self.a.call(path)
            data=result.get('snapshot',result)
            self.assertEqual((data['total'],data['order_count'],data['day_order_count']),(2,2,2))
            self.assertIsNone(data['next_offset'])
            self.assertEqual(data['clients'],['公司0','公司3'])
            self.assertEqual(data['sales_coverage']['zero_sales'],0)
            self.assertNotIn('sellerB',json.dumps(data))
            self.assertIsNone(data['excluded_orders'])
        for args in (dict(client='公司1'),dict(q='SECRET'),dict(q='WEB-0001')):
            filtered=self.a.call(query('source',until=DAY,**args))['snapshot']
            self.assertEqual(filtered['total'],0)
            self.assertNotIn('公司1',filtered['clients'])
        self.assertEqual(self.b.call(query('source'))['snapshot']['total'],51)
        page=self.b.call(query('source',until=DAY,offset=50))['snapshot']
        self.assertEqual(len(page['rows']),1)
        self.assertNotIn(page['rows'][0]['line_id'],(ID[0],ID[2],ID[3]))
        result=self.a.call(query('source',until=DAY))
        snap=result['snapshot']
        file=self.a.call(query('orders_excel',revision=result['version'],observed_at=snap['observed_at'],
                               total=snap['total'],until=DAY))
        self.assertEqual(file['count'],2)
        with ZipFile(io.BytesIO(base64.b64decode(file['content']))) as book:
            xml=''.join(book.read(name).decode() for name in book.namelist() if name.endswith('.xml'))
        self.assertIn('WEB-0000',xml)
        self.assertNotRegex(xml,'WEB-0001|WEB-0002|SECRET|公司1|公司2|成本|供货')
        report=self.a.call(query('performance'))
        self.assertEqual(report['summary']['orders'],2)
        self.assertEqual(report['summary']['unpriced'],2)
        self.assertEqual([i['label'] for i in report['choices']['owner']],['second'])
        self.assertEqual([i['label'] for i in report['choices']['brand']],['品牌0','品牌3'])
        self.assertEqual(self.client.call(query('performance'))['summary']['orders'],54)

    def test_private_lines_guarded_before_processing_mixed_writes(self):
        self.price(0,'平台甲')
        self.price(1,'平台乙')
        version=self.a.call(query('source'))['version']
        for key in (ID[1],ID[2],'JKY-'+'a'*64):
            self.a.call(query('line',line_id=key),expected=403)
            self.a.call(query('order_notes',line_id=key),expected=403)
            self.a.call(query('invoice_meta',ids=json.dumps([ID[0],key])),expected=403)
            for request in (dict(action='order_note',line_id=key,order_no='JKY-0001',
                                 request_id='a'*20,note='wrong'),
                            dict(action='invoice_need',line_id=key,invoice_need='normal',version=version),
                            dict(action='after',line_id=key,state='处理中',version=version),
                            dict(action='invoice_request',entries=[dict(line_id=ID[0]),dict(line_id=key)],version=version)):
                self.a.call(API, request, expected=403)
        self.assertEqual(self.a.call(query('source'))['version'],version)
        self.a.call(API,dict(action='invoice_need',line_id=ID[0],invoice_need='normal',version=version))
        self.assertEqual(self.a.call(query('invoice_meta',ids=json.dumps([ID[0]])))['items'][0]['invoice_need'],'normal')
        # A changed snapshot must not expose another salesperson's stored line.
        self.rows[0]['source_salesperson']='sellerB'
        self.publish()
        for user in (self.a,self.b):
            user.call(query('line',line_id=ID[0]),expected=403)
            self.assertEqual(user.call(query('source',q='WEB-0000'))['snapshot']['total'],0)

    def test_mixed_orders_never_share_notes_with_other_sales(self):
        self.rows[1]['order_no']=self.rows[0]['order_no']
        self.publish()
        for i,user in enumerate((self.a,self.b)):
            user.call(API,dict(action='order_note',line_id=ID[i],order_no=self.rows[0]['order_no'],
                               request_id='e'*20,note='note'+str(i)))
        for i,user in enumerate((self.a,self.b)):
            notes=user.call(query('order_notes',line_id=ID[i]))
            self.assertEqual(notes['total'],1)
            self.assertEqual(notes['rows'][0]['note'],'note'+str(i))
        self.assertEqual(self.client.call(query('order_notes',line_id=ID[0]))['total'],2)

    def test_admin_scope_explicit_owner_intersects_platform_and_expires_logins(self):
        self.price(0,'抖音','小陈')
        self.price(1,'抖音','小陈')
        self.price(2,'微信','小陈')
        self.rows[3]['source_salesperson']='小陈'
        self.publish()
        self.b.call(query('line',line_id=ID[1]),expected=403)
        self.assertEqual(self.a.call(query('source'))['snapshot']['total'],0)
        for name,platforms in (('sellerB',[]),('小陈',['抖音','抖音']),(' ',[]),('小陈',[''])):
            self.client.call(SCOPE,self.scope(name,platforms),expected=400)
        settings=self.scope('小陈',['抖音'])
        self.a.call(SCOPE,settings,expected=403)
        self.client.call(SCOPE,settings)
        self.client.call(SCOPE,settings,expected=400)
        self.assertFalse(self.a.call('/api/session')['authenticated'])
        self.a=self.login('second')
        snap=self.a.call(query('source'))['snapshot']
        self.assertEqual(set(r['line_id'] for r in snap['rows']),set(ID[:2]))
        self.assertEqual({r['source_salesperson'] for r in snap['rows']},{'小陈'})
        report=self.a.call(query('performance'))
        self.assertEqual((report['summary']['net'],report['summary']['orders']),(15600,2))
        self.assertNotIn('微信',str(report))
        self.a.call(query('line',line_id=ID[2]),expected=403)
        self.a.call(query('line',line_id=ID[3]),expected=403)
        self.client.call(SCOPE,self.scope('小陈',[]))
        self.a=self.login('second')
        self.assertEqual(self.a.call(query('source'))['snapshot']['total'],4)
        self.client.call(STAFF,dict(username='second',role='viewer'))
        self.client.call(STAFF,dict(username='second',role='sales'))
        self.assertEqual(self.login('second').call(query('source'))['snapshot']['total'],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM staff_sales_changes').fetchone()[0],2)
