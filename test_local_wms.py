"""Synthetic private snapshots. No credentials, sockets or production services."""
from contextlib import ExitStack, closing
import datetime as dt
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import order_snapshot as snap
from qa import jky_month as month
from qa import local_wms as wms


class LogisticsTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'orders.sqlite3'
        self.now=dt.datetime(2026,12,24,12)
        clock=patch.object(snap,'_now',return_value=self.now)
        self.clock=clock.start()
        self.addCleanup(clock.stop)
        env=patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_JKY_ORDERS_FILE=str(self.path))
        env.start()
        self.addCleanup(env.stop)
        blocker=patch('socket.socket.connect',side_effect=AssertionError('不得联网'))
        blocker.start()
        self.addCleanup(blocker.stop)
        self.start=str(self.now-dt.timedelta(days=1))
        self.end=str(self.now-dt.timedelta(minutes=1))

    def row(self,i,status='9090',**kwargs):
        row=dict(line_id='JKY-'+format(i,'064x'),order_no='S-'+str(i),web_order_no='000'+str(i),
                 ordered_at=str(self.now-dt.timedelta(minutes=10)),status=status,sku='F'+str(i),goods_name='测试商品',
                 spec='10ml',unit='件',source_client='客户甲',warehouse_name='一仓',qty=2,gift=0,
                 sale_cents=200,amount_cents=200,allocated_cents=200)
        row.update(kwargs)
        return row

    def old(self,*rows):
        snap.publish(self.path,dict(start=self.start,end=self.end,observed_at=str(self.now),rows=list(rows)))

    def monthly(self):
        rows=[self.row(1,'1010'),self.row(2,'1020'),self.row(3),self.row(4),self.row(5,warehouse_name='二仓'),
              self.row(6,order_no='S-5',web_order_no='0005',warehouse_name='二仓'),self.row(7,'6000')]
        deliveries=[month.shipping(dict(tradeNo='S-'+str(i),**values)) for i,values in (
            (1,{}),(2,{}),(3,dict(mainPostid='000ABC',logisticName='顺风',stockoutNo='CK-1',companyName='不得泄露')),
            (4,dict(consignTime=self.end,auditTime=self.start,signingTime='0001-01-01 00:00:00')),
            (5,dict(logisticName='顺风',mainPostid='00077',extraLogisticNo='00078,00079',
                    auditTime=self.start,consignTime=self.end,pickUpTime=self.end,signingTime=self.end)),
            (7,{}))]
        start=str(self.now-dt.timedelta(days=29))
        month.publish(self.path,start,self.end,[dict(rows=rows,deliveries=deliveries,count=len(deliveries),excluded=0)])

    def read(self,**params):
        return wms.read(self.path,params)

    def test_tracking_facet_and_outbound_export(self):
        self.monthly()
        result=self.read(evidence='tracking')
        self.assertEqual(result['tracking_known'],2)
        self.assertEqual(result['total'],2)
        self.assertEqual({r['order_no'] for r in result['rows']},{'S-3','S-5'})
        rows,stamp=wms.export_outbound(self.path,'','','')
        self.assertEqual({r[0] for r in rows},{'S-3','S-4','S-5'})
        self.assertEqual(stamp,str(self.now))
        row=next(r for r in rows if r[0]=='S-5')
        self.assertEqual(row[-1],'F5 × 2；F6 × 2')
        filtered,_=wms.export_outbound(self.path,'2026-12-24','2026-12-24','')
        self.assertEqual({r[0] for r in filtered},{'S-4','S-5'})

    def test_sales_audit_facets_use_exact_status_and_count_distinct_orders_before_paging(self):
        self.old(self.row(1,'1010'), self.row(2,'1020'), self.row(3,'1010',order_no='S-1',web_order_no='0001'),
                 self.row(4,'9090'))
        all_rows = snap.page(self.path, audit='all', until='2026-12-24', limit=1)
        self.assertEqual(all_rows['audit_counts'], {'1010':1, '1020':1})
        for code, number in [('1010','S-1'),('1020','S-2')]:
            subset=snap.page(self.path,audit=code,until='2026-12-24',limit=1)
            self.assertEqual(subset['audit_counts'], all_rows['audit_counts'])
            self.assertEqual(subset['order_count'],1)
            self.assertEqual(subset['rows'][0]['order_no'],number)
        zero=snap.page(self.path,audit='1020',q='S-1')
        self.assertEqual(zero['audit_counts'],{'1010':1,'1020':0})
        self.assertEqual(zero['total'],0)
        self.assertIsNone(snap.page(None,audit='all')['audit_counts'])
        with self.assertRaises(ValueError):
            snap.page(self.path,audit='已审核')

    def test_monthly_counts_search_status_details_and_missing_evidence(self):
        self.monthly()
        data=self.read()
        self.assertEqual(data['state'],'ready')
        self.assertEqual(data['total'],6)
        self.assertEqual(data['warehouses'],['一仓','二仓'])
        self.assertEqual(data['audit_counts'],{'待审核':1,'审核中':1,'已审核':2,'未提供':2})
        self.assertEqual(sum(data['logistics_counts'].values()),6)
        self.assertNotIn('不得泄露',str(data))
        self.assertNotIn('cents',str(data))
        rows={r['order_no']:r for r in data['rows']}
        self.assertEqual(rows['S-3']['logistics_status'],'已有运单')
        self.assertEqual(rows['S-4']['logistics_status'],'已发货')
        self.assertFalse(rows['S-4']['signed_at'])
        self.assertEqual(rows['S-5']['logistics_status'],'已签收')
        self.assertEqual(rows['S-5']['picked_at'],self.end)
        self.assertEqual(rows['S-7']['logistics_status'],'发货在途')
        self.assertEqual([r['sku'] for r in rows['S-5']['items']],['F5','F6'])
        for q in ('0005','00079','顺风','S-5'):
            result=self.read(warehouse='二仓',query=q,logistics='已签收',audit='已审核')
            self.assertEqual(result['total'],1)
            self.assertEqual(result['rows'],[rows['S-5']])
            self.assertEqual(result['audit_counts'],data['audit_counts'])
        self.assertEqual(self.read(query='000abc')['rows'],[rows['S-3']])
        self.assertEqual(self.read(query='ck-1')['rows'],[rows['S-3']])
        self.assertEqual(self.read(warehouse='一仓',logistics='已签收')['rows'],[])
        for query in ('%','_','\' OR 1=1 --'):
            self.assertEqual(self.read(query=query)['total'],0)

    def test_export_source_fields_are_descriptive_only_and_counts_cover_all_pages(self):
        self.monthly()
        with closing(sqlite3.connect(self.path)) as db,db:
            cols={r[1] for r in db.execute('PRAGMA table_info(delivery)')}
            for key in ('source_audit','source_dispatch','source_logistics'):
                if key not in cols:
                    db.execute('ALTER TABLE delivery ADD COLUMN '+key+' TEXT')
            db.execute("UPDATE delivery SET source_audit='处理完成', source_dispatch='', source_logistics='未开通物流轨迹'")
            db.execute("UPDATE delivery SET audited_at=? WHERE order_no IN ('S-1','S-2')",(self.end,))
            db.execute("UPDATE delivery SET source_audit='完成建单后置任务',source_dispatch='已发货',"
                       "signed_at='2026-02-31 12:00:00' WHERE order_no='S-3'")
        data=self.read()
        self.assertEqual(data['tracking_unavailable'],6)
        self.assertEqual(self.read(query='S-1')['tracking_unavailable'],6)
        rows={r['order_no']:r for r in data['rows']}
        self.assertEqual(rows['S-1']['source_audit'],'处理完成')
        self.assertEqual(rows['S-1']['audit_status'],'待审核')
        self.assertEqual(rows['S-2']['audit_status'],'审核中')
        self.assertEqual(rows['S-3']['source_audit'],'完成建单后置任务')
        self.assertEqual(rows['S-3']['audit_status'],'未提供')
        self.assertEqual(rows['S-3']['source_dispatch'],'已发货')
        self.assertEqual(rows['S-3']['logistics_status'],'已有运单')
        self.assertEqual(rows['S-3']['signed_at'],'')
        self.assertEqual(rows['S-5']['source_logistics'],'未开通物流轨迹')
        self.assertEqual(rows['S-5']['source_dispatch'],'')
        self.assertEqual(rows['S-5']['logistics_status'],'已签收')
        self.assertEqual(self.read(logistics='已签收')['total'],1)

    def test_legacy_delivery_and_partial_source_columns(self):
        self.monthly()
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('ALTER TABLE delivery RENAME TO original_delivery')
            db.execute('CREATE TABLE delivery AS SELECT order_no,carrier,tracking_no,stockout_no,'
                       'shipped_at,picked_at,signed_at,audited_at FROM original_delivery')
        data=self.read()
        self.assertEqual(data['tracking_unavailable'],0)
        self.assertEqual(data['logistics_counts']['已签收'],1)
        self.assertTrue(all(not r['source_audit'] and not r['source_dispatch'] and not r['source_logistics']
                            for r in data['rows']))
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('ALTER TABLE delivery ADD COLUMN source_logistics TEXT')
            db.execute("UPDATE delivery SET source_logistics='未开通物流轨迹' WHERE order_no='S-2'")
        self.assertEqual(self.read(audit='待审核')['tracking_unavailable'],1)
        self.assertEqual(self.read(audit='审核中')['rows'][0]['source_logistics'],'未开通物流轨迹')

    def test_sales_only_completion_is_not_delivery_or_audit_proof(self):
        self.old(self.row(1),self.row(2,'1010'),self.row(3,'1020'),self.row(4,'4130'),self.row(5,'4110'))
        data=self.read()
        self.assertEqual(data['rows'][0]['audit_status'],'未提供')
        self.assertEqual(data['rows'][0]['logistics_status'],'未提供')
        self.assertEqual(self.read(audit='待审核')['rows'][0]['order_no'],'S-2')
        self.assertEqual(self.read(audit='审核中')['rows'][0]['order_no'],'S-3')
        self.assertEqual(self.read(logistics='已签收')['total'],0)
        self.assertEqual(self.read(logistics='部分发货')['total'],1)
        self.assertEqual(self.read(logistics='待发货')['total'],1)
        self.clock.return_value=self.now+dt.timedelta(days=2)
        self.assertEqual(self.read()['state'],'stale')

    def test_decorate_only_matching_presentation_rows_and_same_snapshot(self):
        self.monthly()
        with month.month_scope():
            original=snap.page(self.path)
            rendered=[row.copy() for row in original['rows']]
            wms.decorate(self.path,rendered,'2020-01-01 00:00:00')
            self.assertEqual(rendered,original['rows'])
            mismatched=[dict(rendered[0],status='other'),dict(rendered[0],ordered_at=self.end)]
            wms.decorate(self.path,mismatched)
            self.assertFalse(any('audit_status' in r for r in mismatched))
            wms.decorate(self.path,rendered,original['observed_at'])
            for before,after in zip(original['rows'],rendered):
                self.assertEqual(set(after)-set(before),{'logistics_status','audit_status','carrier','tracking_no','shipped_at','signed_at'})
                self.assertEqual(snap.source_signature(after),snap.source_signature(before))
                self.assertEqual(snap.prefill_signature(after),snap.prefill_signature(before))
            self.assertEqual(original,snap.page(self.path))

    def test_limited_server_paging_and_cache_refresh_after_atomic_publish(self):
        self.old(*(self.row(i) for i in range(123)))
        before=self.path.read_bytes()
        with patch.object(wms,'_projection',wraps=wms._projection) as project:
            pages=[self.read(offset=str(i),limit='50') for i in (0,50,100,150)]
            self.assertEqual([len(p['rows']) for p in pages],[50,50,23,0])
            self.assertEqual(len({r['order_no'] for p in pages for r in p['rows']}),123)
            self.assertEqual(project.call_count,1)
            self.assertEqual(before,self.path.read_bytes())
            self.old(self.row(6,'1020'))
            self.assertEqual(self.read()['total'],1)
            self.assertEqual(project.call_count,2)
            self.assertEqual(self.read()['audit_counts']['审核中'],1)
        self.assertEqual(list(self.path.parent.iterdir()),[self.path])

    def test_history_is_joined_on_stable_business_identity_only_and_native_wins(self):
        from qa import sales_period
        original=[self.row(i) for i in range(1,8)]
        current=[dict(row) for row in original]
        current[1]['web_order_no']='reassigned-web-id'
        current[6]['status']='1010'
        # Trade export and order API generate different technical IDs.
        old_lines=[dict(row,line_id='JKY-'+format(i+100,'064x')) for i,row in enumerate(original) if i!=3]
        path=self.path.with_name('orders-partial.sqlite3')
        legacy=path.with_name('orders-export.sqlite3')
        delivery=[month.shipping(dict(tradeNo=row['order_no'],mainPostid='same-number' if row['order_no'] in ('S-1','S-6') else 'old-'+row['order_no'],
                  logisticName='历史物流',consignTime=str(self.now-dt.timedelta(hours=1)) if row['order_no']=='S-5' else self.end))
                  for row in old_lines]
        month.publish(legacy,str(self.now-dt.timedelta(days=29)),self.end,
            [dict(rows=old_lines,deliveries=delivery,count=len(delivery),excluded=0)])
        with sales_period.scope():
            snap.publish(path,dict(start=self.start,end=self.end,observed_at=str(self.now),rows=current))
        with closing(sqlite3.connect(path)) as db,db:
            db.execute('CREATE TABLE coverage(days,expected,since,missing,archive)')
            db.execute("INSERT INTO coverage VALUES(2,2,'2026-12-23','[]',0)")
            db.execute('CREATE TABLE delivery(order_no TEXT PRIMARY KEY,tracking_no TEXT)')
            db.execute("INSERT INTO delivery VALUES('S-3','fresh-number')")
        before=(path.read_bytes(),legacy.read_bytes())
        with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(path)), sales_period.scope():
            data=wms.read(path,{})
            rows={r['order_no']:r for r in data['rows']}
            self.assertEqual(rows['S-1']['tracking_no'],'same-number')
            self.assertEqual(rows['S-1']['logistics_evidence'],'historical')
            self.assertEqual(rows['S-2']['logistics_evidence'],'identity_mismatch')
            self.assertEqual(rows['S-2']['tracking_no'],'')
            self.assertEqual(rows['S-3']['tracking_no'],'fresh-number')
            self.assertEqual(rows['S-3']['carrier'],'')
            self.assertEqual(rows['S-3']['logistics_evidence'],'current')
            self.assertEqual(rows['S-4']['logistics_evidence'],'not_collected')
            self.assertEqual(rows['S-5']['shipped_at'],'')
            self.assertEqual(rows['S-7']['logistics_evidence'],'identity_mismatch')
            self.assertEqual(data['restored_tracking'],3)
            # Reused carrier identifiers are not parcel or order keys.
            exported,_=wms.export_outbound(path,'','','same-number')
            self.assertEqual({r[0] for r in exported},{'S-1','S-6'})
            self.assertTrue(all(r[-3]=='历史物流快照（身份核对）' for r in exported))
            rendered=[current[0].copy(),current[1].copy(),dict(current[5],ordered_at=self.end)]
            wms.decorate(path,rendered,data['observed_at'])
            self.assertEqual(rendered[0]['tracking_no'],'same-number')
            self.assertEqual(rendered[1]['logistics_evidence'],'identity_mismatch')
            self.assertNotIn('tracking_no',rendered[2])
            self.assertEqual((path.read_bytes(),legacy.read_bytes()),before)
            # Supplemental snapshot rights are rechecked on every cached read.
            legacy.chmod(0o644)
            plain=wms.read(path,{})
            self.assertEqual(plain['tracking_known'],1)
            self.assertEqual(plain['restored_tracking'],0)

    def test_bad_queries_do_not_expand_scope(self):
        self.old(self.row(1))
        for invalid in ({'role':'admin'},{'offset':'-1'},{'offset':'200001'},{'limit':'0'},{'limit':'101'},
                        {'limit':True},{'warehouse':['一仓']},{'audit':'a\nb'},{'query':'a'*121}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.read(**invalid)

    def test_unsafe_files_context_and_secondary_sources_refused_even_when_cached(self):
        self.old(self.row(1))
        self.assertEqual(self.read()['total'],1)
        for context in ('reports','sample','','production'):
            with patch.dict(os.environ,ERP_LOCAL_CONTEXT=context), self.assertRaises(PermissionError):
                self.read()
        with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(self.path.parent/'other')), self.assertRaises(PermissionError):
            self.read()
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.read()
        self.path.chmod(0o600)
        other=self.path.parent/'other'
        os.link(self.path,other)
        with self.assertRaises(ValueError):
            self.read()
        self.path.unlink()
        self.path.symlink_to(other)
        with self.assertRaises(ValueError):
            self.read()

    def test_conflicting_headers_fail_closed(self):
        self.old(self.row(1,'1010'),self.row(2,'1020',order_no='S-1'))
        with self.assertRaises(ValueError):
            self.read()
        self.old(self.row(10))
        self.assertEqual(self.read()['total'],1)
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE snapshot SET size=1+size')
        db.close()
        with self.assertRaises(ValueError):
            self.read()


class LocalEndpointTests(unittest.TestCase):
    endpoints=('/api/local-wms','/api/local-match','/api/local-brand-spend')

    def setUp(self):
        import server
        from qa import local_jky_erp
        from qa.p0_wsgi import TestClient
        self.server,self.local,self.client=server,local_jky_erp,TestClient()
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        root=Path(self.stack.enter_context(TemporaryDirectory()))
        folder=root/'data'/'jky-private'
        folder.mkdir(parents=True,mode=0o700)
        self.stack.enter_context(patch.object(local_jky_erp,'ROOT',root))
        self.stack.enter_context(patch('socket.socket.connect',side_effect=AssertionError('不得联网')))
        self.path=folder/'orders.sqlite3'
        now=snap._now()
        self.item=dict(line_id='JKY-'+'6'*64,order_no='S-8001',web_order_no='00021',
                       ordered_at=str(now),status='1020',sku='F-1',goods_name='测试商品',
                       spec='10ml',unit='件',source_client='客户甲',warehouse_name='一仓',
                       qty=1,gift=0,sale_cents=100,amount_cents=100,allocated_cents=100)
        snap.publish(self.path,dict(start=str(now-dt.timedelta(hours=1)),end=str(now),
                                    observed_at=str(now),rows=[self.item]))

    def open(self,full=True):
        password=self.stack.enter_context(self.local.workspace(full=full))
        app=self.local.local_app(10180,full=full)
        self.stack.enter_context(patch.object(self.server,'application',app))
        return password

    def denied(self):
        for url in self.endpoints:
            with self.subTest(url=url):
                result=self.client.request(url)
                self.assertEqual(result['status'],403)
                self.assertNotIn(self.item['order_no'],result['body'])

    def test_only_full_administrator_can_read_all_three_offline_endpoints(self):
        password=self.open()
        self.denied()
        self.client.call('/api/login',dict(username=self.local.FULL_USER,password=password))
        for url in self.endpoints:
            with self.subTest(url=url):
                self.assertEqual(self.client.request(url)['status'],200)
                self.assertEqual(self.client.request(url,'POST','{}')['status'],403)
                self.assertEqual(self.client.request(url+'?query=x&query=y')['status'],400)
        data=self.client.call('/api/local-wms?offset=0&limit=50&query=&audit=&logistics=&warehouse=')
        self.assertEqual(data['total'],1)
        self.assertEqual(data['rows'][0]['audit_status'],'审核中')
        for url in ('/api/trade/orders?source=jackyun','/api/sales-desk?view=source'):
            data=self.client.call(url)
            rows=data.get('snapshot',data)['rows']
            self.assertEqual(rows[0]['audit_status'],'审核中')
            self.assertEqual(rows[0]['logistics_status'],'未提供')
        live=self.client.call('/api/sales-desk?view=line&line_id='+self.item['line_id'])['live']
        self.assertEqual(live['row']['audit_status'],'审核中')
        self.assertEqual(live['signature'],snap.source_signature(live['row']))
        self.path.chmod(0o644)
        self.denied()
        self.path.chmod(0o600)
        self.client.call('/api/logout',{})
        self.denied()

    def test_partial_header_with_signed_parcel_keeps_pending_units_unknown(self):
        now=snap._now()
        when=str(now-dt.timedelta(minutes=4))
        dispatched=str(now-dt.timedelta(minutes=2))
        rows=[dict(self.item,status='4130',ordered_at=when,qty=6),
              dict(self.item,line_id='JKY-'+'7'*64,status='4130',ordered_at=when,qty=2,sku='F-2')]
        shipment=month.shipping(dict(tradeNo=self.item['order_no'],mainPostid='one-proof',
                            consignTime=dispatched,signingTime=str(now)))
        month.publish(self.path,str(now-dt.timedelta(hours=1)),str(now),
                      [dict(rows=rows,deliveries=[shipment],count=1,excluded=0)])
        password=self.open()
        self.client.call('/api/login',dict(username=self.local.FULL_USER,password=password))
        data=self.client.call('/api/local-wms')
        self.assertEqual(data['logistics_counts'],{'部分发货':1})
        row=data['rows'][0]
        self.assertEqual(row['tracking_no'],'one-proof')
        self.assertEqual(row['signed_at'],str(now))
        self.assertEqual([item['qty'] for item in row['items']],[6,2])
        self.assertEqual(row['fulfillment'],dict(source='order_header_only',state='partial',
            shipped_qty=None,pending_qty=None,restocked_qty=None))
        # Re-reading the snapshot is a pure read and never touches the allocation ledger.
        prior=self.path.read_bytes()
        again=self.client.call('/api/local-wms')
        self.assertEqual(again['rows'],data['rows'])
        with closing(self.server.connect()) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='inv_dispatch'").fetchone())
        self.assertEqual(self.path.read_bytes(),prior)

    def test_ordinary_sales_finance_and_scoped_roles_denied(self):
        password=self.open()
        with closing(self.server.connect()) as db:
            for role in ('finance','sales','viewer'):
                username='wms'+role
                self.server.maintain_user(db,username,password,role)
                info=self.client.call('/api/login',dict(username=username,password=password))
                self.assertEqual(info['role'],role)
                self.denied()
                if role=='finance':
                    page=self.client.call('/api/sales-desk?view=source')['snapshot']
                    self.assertNotIn('audit_status',page['rows'][0])
                    self.assertNotIn('logistics_status',page['rows'][0])
            self.client.call('/api/login',dict(username=self.local.FULL_USER,password=password))
            # Simulate future module scoping. The staff UI does not currently
            # offer an administrator module selector.
            with patch.object(self.server.staff_modules,'selection',return_value=['sales','trade']):
                self.denied()
            with db:
                db.execute('INSERT INTO staff_ad_scopes SELECT id,1,1 FROM erp_users WHERE name=?',
                           (self.local.FULL_USER,))
            self.denied()

    def test_legacy_finance_mode_has_no_local_aggregates(self):
        password=self.open(False)
        self.client.call('/api/login',dict(username=self.local.USER,password=password))
        self.denied()


if __name__=='__main__':
    unittest.main()
