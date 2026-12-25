"""Synthetic sales and catalogue replies only. Never use an installed account."""
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import jackyun_api as api
import jky_channels
import jky_packages
import order_snapshot as snap
from qa import jky_intake as intake, connect_jackyun as connect
import sales_reader
from test_order_reader import sample,reply,START,END


def channel(code='K01',sid='shop1',pk='WEB',label='平台甲',**more):
    return dict(channelId=sid,channelCode=code,onlinePlatTypeCode=pk,onlinePlatTypeName=label,
                linkMan='PRIVATE',memo='PRIVATE',**more)


def chanpage(*rows):
    return dict(code=200,subCode='0030010042',msg='查询成功',
                result=dict(data=dict(salesChannelInfo=list(rows))))


def kit(**extra):
    p=dict(goodsNo='SKU-10',skuId='002',goodsName='夏季套装',stockPrice=386,isBlockup=0,
           goodsPackageDetail=[dict(packageSkuId='002',goodsNo='PART',skuId='P',goodsAmount=10)])
    return dict(p,**extra)


def kits(*rows):
    return dict(code=200,subCode='0253000001',msg='查询成功',result=dict(data=list(rows)))


def trade(n):
    t=sample(n,shopTypeCode='WEB',shopCode='K01',onlineTradeNo='WEB-000'+str(n))
    t['goodsDetail'][0].update(specId='002',sellTotal=20,sellPrice=10,isFit=1,isGift=0,isPlatGift=0)
    return t


class Enrichment(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        for p in (patch('http.client.HTTPSConnection',side_effect=AssertionError('offline')),
                  patch.object(snap,'_now',return_value=dt.datetime(2026,12,14,16))):
            p.start()
            self.addCleanup(p.stop)
        self.rows=[trade(i) for i in (1,2)]
        self.sample=dict(time=END,rows=snap.collect(START,END,lambda _:reply(self.rows))['rows'])

    def test_bounded_reader_normalizes_actual_layout_and_deduplicates(self):
        calls=[]
        def channels(p):
            calls.append('channel')
            self.assertEqual(p['channelCodes'],'K01')
            api._check_scope(jky_channels.METHOD,p)
            return chanpage(channel())
        def packages(p):
            calls.append('kit')
            self.assertEqual(p['goodsNo'],'SKU-10')
            api._check_scope(jky_packages.METHOD,p)
            return kits(kit())
        db=self.root/'orders'
        result=sales_reader.refresh(db,lambda p:reply(self.rows),dt.datetime(2026,12,14,15),hours=1,
                                    package_fetch=packages,channel_fetch=channels)
        self.assertEqual(calls,['channel','kit'])
        self.assertEqual(result['total'],2)
        for r in result['rows']:
            self.assertEqual((r['combo_role'],r['combo_name'],r['source_platform']),('parent','夏季套装','平台甲'))
            self.assertEqual((r['qty'],r['sale_cents'],r['source_sale_unit_cents']),(2,2000,1000))
        self.assertNotIn(b'PRIVATE',db.read_bytes())

    def test_bad_lookup_does_not_publish_guesses(self):
        for data in (chanpage(channel(sid='wrong')),chanpage(channel(pk='else')),
                     chanpage(channel(),channel()),chanpage(channel(isDelete=1)),
                     chanpage(channel(label='')),dict(chanpage(channel()),code=400)):
            r=snap.collect(START,END,lambda _:reply(self.rows),channels=jky_channels.Lookup(lambda _:data))
            self.assertTrue(all(not x['source_platform'] for x in r['rows']))
        for data in (kits(kit(skuId='2')),kits(kit(isBlockup=1)),kits(kit(),kit()),
                     kits(kit(goodsPackageDetail=[])),dict(kits(kit()),subCode='untrusted')):
            r=snap.collect(START,END,lambda _:reply(self.rows),packages=jky_packages.Lookup(lambda _:data))
            self.assertTrue(all(not x['combo_name'] and x['goods_type']=='组合装' for x in r['rows']))
        def offline(_):
            raise OSError
        r=snap.collect(START,END,lambda _:reply(self.rows),channels=jky_channels.Lookup(offline),
                       packages=jky_packages.Lookup(offline))
        self.assertEqual(r['rows'],self.sample['rows'])

    def test_only_explicit_child_reference_may_link(self):
        calls=[]
        def reader(p):
            calls.append(p)
            return kits(kit())
        lookup=jky_packages.Lookup(reader)
        row=dict(goods_type='组合装子件',sku='PART',combo_role='child',combo_sku='')
        lookup.apply(row,dict(specId='P'))
        self.assertFalse(calls)
        row.update(combo_sku='SKU-10')
        lookup.apply(row,dict(specId='WRONG'))
        self.assertNotIn('combo_name',row)
        lookup.apply(row,dict(specId='P'))
        self.assertEqual(row['combo_name'],'夏季套装')
        self.assertEqual(len(calls),1)

    def test_no_unbounded_queries_or_writes(self):
        page=dict(pageSize=30,pageIndex=0)
        for method,params in ((jky_channels.METHOD,dict(page,channelCodes='S1,,S2')),
            (jky_channels.METHOD,dict(page,channelCodes='S1',name='other')),
            (jky_packages.METHOD,dict(page,goodsNo='')), (jky_packages.METHOD,dict(page,goodsNo='X,Y')),
            ('oms.trade.order.delete',page),('erp.packagegoods.import',page),('erp.salechannel.update',page)):
            with self.assertRaises(ValueError):
                api.call(method,params,{})

    def test_intake_identity_redaction_and_atomic_publication(self):
        sample=self.sample
        intake.publish_orders(self.root,sample,reply(self.rows),channels=jky_channels.Lookup(lambda _:chanpage(channel())))
        target=self.root/intake.DB_NAME
        original=target.read_bytes()
        self.assertNotIn(b'PRIVATE',original)
        self.assertEqual(target.stat().st_mode&0o077,0)
        for page in (reply(self.rows[:1]), reply([trade(1),trade(3)]),
                     reply(self.rows,totalResults=12),reply(self.rows,noPrivilegeItem=['goodsNo'])):
            with self.assertRaises(ValueError):
                intake.publish_orders(self.root,sample,page)
            self.assertEqual(target.read_bytes(),original)

    def test_native_reuses_sales_response_and_preserves_prices(self):
        calls=[]
        def read(m,p):
            if m==api.SALES:
                calls.append(p)
                return reply(self.rows)
            return dict(code=0,subCode='0130020310')
        with patch.object(connect,'ROOT',self.root),patch.object(connect,'read_sample',return_value=(self.sample,[])):
            report=connect._refresh_orders(self.sample,read,'local-api',channels=jky_channels.Lookup(lambda _:chanpage(channel())))
        self.assertEqual(len(calls),1)
        self.assertIn('goodsDetail.isFit',calls[0]['fields'])
        self.assertTrue(all(not r['supply'] and not r['cost'] for r in report['rows']))
        self.assertEqual(snap.page(self.root/intake.DB_NAME)['rows'][0]['source_platform'],'平台甲')

    def test_full_window_routes_only_authorized_queries_and_isolates_five_order_sample(self):
        calls=[]
        creds=dict(app_key='fixture',app_secret='local-synthetic')
        def ask(method,params,app,timeout):
            api._check_scope(method,params)
            calls.append(method)
            if method==jky_channels.METHOD:
                return chanpage(channel())
            if method==jky_packages.METHOD:
                return kits(kit())
            self.assertEqual(method,api.SALES)
            self.assertNotIn('receiver',params['fields'])
            return reply(self.rows if params['startModified']<=END<=params['endModified'] else [])
        five=self.root/'orders.sqlite3'
        five.write_bytes(b'unchanged')
        with patch.object(connect,'ROOT',self.root),patch.object(api,'call',side_effect=ask):
            result=connect.window_refresh(creds)
            self.assertEqual(result['total'],2)
            self.assertEqual(result['rows'][0]['source_platform'],'平台甲')
            self.assertEqual(result['rows'][0]['combo_name'],'夏季套装')
            self.assertEqual(calls.count(api.SALES),4)
            self.assertEqual(len(calls),6)
        target=self.root/'orders-window.sqlite3'
        self.assertEqual(target.stat().st_mode&0o777,0o600)
        self.assertEqual(five.read_bytes(),b'unchanged')
        original=target.read_bytes()
        self.assertNotIn(b'PRIVATE',original)
        for fail in [reply([]),dict(code=200,result=dict(noPrivilegeItem=['goodsName'],data=dict(trades=[])))]:
            with patch.object(connect,'ROOT',self.root),patch.object(api,'call',return_value=fail),self.assertRaises(ValueError):
                connect.window_refresh(creds)
            self.assertEqual(target.read_bytes(),original)

    def test_catalogue_lookups_respect_collection_ceiling_and_resume(self):
        def extra(p):
            return chanpage(channel())
        def orders(p):
            return reply(self.rows if p['startModified']<=END<=p['endModified'] else [])
        target=self.root/'orders-window.sqlite3'
        with patch.object(sales_reader,'MAX_CALLS',3):
            for i in range(4):
                cnt=[]
                def count(fn):
                    def counted(p):
                        cnt.append(1)
                        return fn(p)
                    return counted
                result=sales_reader.refresh(target,count(orders),dt.datetime(2026,12,14,15),24,
                             application='demo',segment_hours=6,group_read=False,
                             package_fetch=count(lambda p:kits(kit())),channel_fetch=count(extra))
                self.assertLessEqual(len(cnt),3)
                if result['state']!='pending':
                    break
                self.assertFalse(target.exists())
        self.assertEqual(result['state'],'ready')
        self.assertEqual(result['total'],2)

    def test_catalog_is_escaped_and_non_executable(self):
        intake.import_catalog(self.root,[['erp.test','<test>']])
        self.assertIn('&lt;test&gt;',intake.catalog_html(self.root))
        with self.assertRaises(ValueError):
            intake.import_catalog(self.root,[['a','one'],['a','two']])
        self.assertNotIn('fetch(',intake.catalog_html(self.root))

