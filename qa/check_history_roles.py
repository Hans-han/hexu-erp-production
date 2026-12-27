"""Offline-only smoke checks against the private history workspace; no permanent users."""
from contextlib import closing
import secrets
import sqlite3
from urllib.parse import urlencode
from unittest.mock import patch

import server
from qa import local_jky_erp as local, local_scoped_ads
from qa.p0_wsgi import TestClient


def exercise(password):
    desk='/api/sales-desk'
    with closing(sqlite3.connect(local.private_orders().as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        owners=[r[0] for r in db.execute("""SELECT source_salesperson FROM lines WHERE source_salesperson<>''
                    GROUP BY 1 ORDER BY count(*) DESC LIMIT 2""")]
        foreign=db.execute('SELECT line_id,order_no FROM lines WHERE source_salesperson=? LIMIT 1',(owners[1],)).fetchone()
    roster,days=local_scoped_ads._source()
    day=max(days)
    key=next(k for k in days[day] if k in roster and days[day][k][1] is not None)
    admin,sales,ads=TestClient(),TestClient(),TestClient()
    seller=dict(username='qa-sales',password=secrets.token_urlsafe(18))
    advertiser=dict(username='qa-ads',password=secrets.token_urlsafe(18))
    def deny(client,*urls):
        for url in urls:
            status=client.request(url)['status']
            assert status==403,(url.split('?')[0],status)
    auth=admin.call('/api/login',dict(username=local.FULL_USER,password=password))
    assert auth['role']=='admin' and auth['modules'] is None
    for url in ('/api/local-wms','/api/local-match','/api/local-stats?by=client','/api/local-stats?view=attribution',
                '/api/ui-preview/data/ads',desk+'?view=invoice_summary',desk+'?view=crosscheck'):
        admin.call(url)
    admin.call('/api/staff/credentials',dict(seller,operation='create',role='sales'))
    admin.call('/api/staff/credentials',dict(advertiser,operation='create',role='viewer',kind='ad_scoped'))
    def assign(owner):
        user=next(r for r in admin.call('/api/staff')['rows'] if r['name']==seller['username'])
        admin.call('/api/staff/modules',dict(username=user['name'],version=user['version'],sales_scope=dict(owner=owner,platforms=[])))
    assign(owners[0])
    print('admin: reports, staff, invoice and scope assignment OK',flush=True)
    auth=ads.call('/api/login',advertiser)
    assert auth['ad_scoped'] and auth['role']=='viewer'
    adpath='/api/my-ads?day='+day
    assert not ads.call(adpath)['rows']
    admin.call('/api/staff/ad-scope',dict(username='qa-ads',expected_version=1,restricted=True,
                reason='本地三角色验收',grants=[dict(client=roster[key][0],accounts=[key])]))
    assert ads.request(adpath)['status']==401
    ads.call('/api/login',advertiser)
    rows=ads.call(adpath)['rows']
    assert [x['account_id'] for x in rows]==[key] and rows[0]['daily_cents']==days[day][key][1]
    restricted=('/api/staff','/api/local-match','/api/local-stats','/api/local-wms','/api/ui-preview/data/ads')
    deny(ads,*restricted,'/api/ui-preview/',desk+'?view=sales_follow',desk+'?view=source',desk+'?view=crosscheck')
    ads.call('/api/staff/status',dict(username='qa-sales',enabled=False),expected=403)
    print('ads: unassigned, re-login, daily spend, one-account boundary and forbidden routes OK',day,flush=True)
    auth=sales.call('/api/login',seller)
    assert auth['role']=='sales'
    deny(sales,*restricted,adpath,'/api/trade/orders?source=jackyun&view=finance',desk+'?view=invoice_summary')
    sales.call('/api/staff/status',dict(username='qa-ads',enabled=False),expected=403)
    rows=sales.call('/api/trade/orders?source=jackyun')['rows']
    assert rows and all(r['source_salesperson']==owners[0] and 'admin_cost' not in r for r in rows)
    assert not sales.call(desk+'?'+urlencode(dict(view='crosscheck',q=foreign[1])))['rows']
    sales.call(desk+'?view=line&line_id='+foreign[0],expected=403)
    queue=sales.call(desk+'?view=sales_follow')['rows']
    assert queue and all('cost' not in r and 'source_sale_unit_cents' not in r for r in queue)
    row=queue[0]
    query=desk+'?'+urlencode(dict(view='crosscheck',q=row['order_no'],line=row['line_id']))
    item=sales.call(query)['rows'][0]
    assert item['line_id']==row['line_id'] and 'cost' not in item
    note=dict(action='crosscheck',line_id=item['line_id'],signature=item['signature'],value='本机校验',request_id=secrets.token_hex(16))
    sales.call(desk,note)
    assert sales.call(query)['rows'][0]['memo']=='本机校验'
    for view in ('my_clients','my_quotes','repurchase','my_products'):
        sales.call(desk+'?view='+view)
    assign(owners[1])
    assert sales.request(query)['status']==401
    sales.call('/api/login',seller)
    assert not sales.call(query)['rows']
    assign(owners[0])
    print('sales: owner, cost, notes, clients, quotes, repurchase, products and reassignment OK',flush=True)
    return seller,advertiser,day


if __name__=='__main__':
    with patch.object(local,'ORDER_FILE','orders-partial.sqlite3'),local.workspace(full=True) as password,patch.object(
            server,'application',local.local_app(10180,full=True)):
        exercise(password)
