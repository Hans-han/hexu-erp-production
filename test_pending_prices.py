"""Pending prices are filtered before pagination, using disposable order/ledger data."""
import datetime as dt
import json
import unittest
from unittest.mock import patch
import order_snapshot
import staff_modules
from test_invoice_export import rows
import test_sales_scope as scope


class PendingPrices(unittest.TestCase):
    login=scope.SalesScope.login
    publish=scope.SalesScope.publish
    price=scope.SalesScope.price
    setUp=scope.SalesScope.setUp

    def pending(self,view='source',**options):
        return self.client.call(scope.query(view,pricing='pending',**options))['snapshot']

    def test_pending_pages_counts_scope_and_template(self):
        self.price(0,'渠道')
        self.rows[0]['qty']=9
        self.rows[1]['status']='4121'
        self.rows[2]['gift']=1
        self.rows[3]['sku']=''
        base=dict(self.rows[3],sku='SKU-NEW')
        self.rows.extend(dict(base,line_id='JKY-'+format(i,'064x'),order_no='NEW-'+str(i),
            source_client='候选客户',web_order_no='W-'+str(i)) for i in range(301))
        self.publish()
        normal=self.client.call(scope.query('source'))['snapshot']
        self.assertEqual(normal['total'],305)
        first=self.pending(until=scope.DAY)
        self.assertEqual((first['order_count'],first['total'],first['next_offset']),(301,301,50))
        self.assertEqual(first['clients'],['候选客户'])
        self.assertEqual(self.pending()['total'],301)
        self.assertEqual(self.pending(q='NEW-55 W-55')['total'],1)
        self.assertEqual(self.pending(client='公司0')['total'],0)
        last=self.pending(offset=300,client='候选客户')
        self.assertEqual(len(last['rows']),1)
        key=last['rows'][0]['line_id']
        args=dict(offset=300,ids=json.dumps([key]),client='候选客户')
        self.assertEqual(self.pending('batch',**args)['rows'][0]['line_id'],key)
        book=self.client.call(scope.API,dict(action='price_sheet_template',pricing='pending',**args))
        header,one=rows(book)
        self.assertEqual(one[header.index('商品行 ID')],key)
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?',(scope.DAY,))
        self.assertEqual(self.pending()['total'],0)

    def test_pricing_requires_finance_and_fresh_source(self):
        for user in (self.a,self.b):
            user.call(scope.query('source',pricing='pending'),expected=403)
        self.client.call(scope.query('source',pricing='unknown'),expected=400)
        self.assertFalse(staff_modules.permits(['sales'],scope.API,dict(view='source',pricing='pending'),{}))
        self.assertFalse(staff_modules.permits(['sales'],scope.API,{},dict(action='price_sheet_template',pricing='pending')))
        self.assertEqual(self.pending()['total'],4)
        with patch.object(order_snapshot,'_now',return_value=dt.datetime(2026,11,10,8)):
            page=self.pending()
            self.assertEqual((page['state'],page['total']),('stale',0))
