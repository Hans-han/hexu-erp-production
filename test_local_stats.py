"""Offline statistics regression tests. No real exports, sessions or account data."""
from contextlib import ExitStack, closing
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import secrets
import tempfile
import unittest
from unittest.mock import patch

import order_snapshot as snap
import server
from qa import jky_month, local_jky_erp as local, local_match, local_stats
from qa.p0_wsgi import TestClient as LocalClient

START = '2026-11-25 00:00:00'
END = '2026-12-24 10:00:00'
DAY = '2026-12-02'
NEXT = '2026-12-03'


def line(i, order, sale, *, day=DAY, qty=1, gift=0, status='9090', client='客户甲'):
    return dict(line_id='JKY-'+format(i,'064x'),order_no=order,web_order_no='WEB-'+order,
                ordered_at=day+' 12:00:00' if day else '',status=status,qty=qty,gift=gift,
                sku='SKU-'+str(i),goods_name='测试品'+str(i),spec='10ml',
                source_client=client,source_brand='样品牌',source_platform='渠道甲',
                sale_cents=sale,amount_cents=9999,allocated_cents=7777)


class LocalStats(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('socket.socket.connect',side_effect=AssertionError('禁止外联')))
        self.stack.enter_context(patch.object(snap,'_now',return_value=datetime(2026,12,24,12)))
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.folder=self.root/'data'/'jky-private'
        self.folder.mkdir(parents=True,mode=0o700)
        self.path=self.folder/'orders-export.sqlite3'
        # Two lines of A share an order. B has no amount. C lacks a timestamp.
        self.rows=[line(1,'A',1200,qty=2),line(2,'A',0,gift=1),
                   line(3,'B',None,day=NEXT,client='客户乙'),line(4,'C',800,day=''),
                   line(5,'D',600,status='5010'),line(6,'D',400,status='5010'),
                   line(7,'E',300,status='4121'),line(8,'F',100,day='',status='4122')]
        with jky_month.month_scope(),patch.object(snap,'LOCAL_EXPORT_END',END):
            snap.publish(self.path,dict(start=START,end=END,observed_at=END,
                                        excluded_orders=2,rows=self.rows))
        self.before=self.path.read_bytes()
        self.stack.enter_context(patch.object(local,'ROOT',self.root))
        self.stack.enter_context(patch.object(local,'ORDER_FILE',self.path.name))
        self.password=self.stack.enter_context(local.workspace(full=True))

    def tearDown(self):
        self.assertEqual(self.before,self.path.read_bytes())

    def report(self,**query):
        return local_stats.report(self.folder,self.path,query)

    def test_whole_export_includes_undated_without_inventing_a_day(self):
        result=self.report(by='day')
        self.assertTrue(result['whole_export'])
        self.assertEqual((result['first'],result['last']),(START[:10],END[:10]))
        self.assertEqual((result['cancelled'],result['excluded']),(3,2))
        self.assertEqual(result['total'],dict(orders=3,lines=4,qty=5,gift=1,sale=2000,
                                             missing=1,net=None,priced=0))
        self.assertEqual(result['undated']['sale'],800)
        self.assertEqual(result['undated']['orders'],1)
        self.assertEqual([(d['day'],d['sale']) for d in result['days']],[(DAY,1200),(NEXT,None)])
        groups={row['label']:row for row in result['rows']}
        self.assertEqual(groups['日期未提供']['sale'],800)
        self.assertEqual(groups[DAY]['orders'],1)
        self.assertEqual(groups[NEXT]['missing'],1)
        self.assertEqual(sum(r['lines'] for r in result['rows']),result['total']['lines'])

    def test_scoped_half_year_export_reports_coverage_and_rejects_bad_calendar(self):
        history=self.folder/'orders-partial.sqlite3'
        history.write_bytes(self.before)
        history.chmod(0o600)
        first,last=date(2026,9,1),date.fromisoformat(END[:10])
        calendar=[str(first+timedelta(days=i)) for i in range((last-first).days+1)]
        missing=[day for day in calendar if day not in (DAY,NEXT)]
        with closing(sqlite3.connect(history)) as db,db:
            db.execute('UPDATE snapshot SET start=?',(str(first)+' 00:00:00',))
            db.execute('CREATE TABLE coverage(days,expected,since,missing,archive)')
            db.execute('INSERT INTO coverage VALUES(?,?,?,?,?)',
                       (2,len(calendar),'2026-12-25',json.dumps(missing),0))
        with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(history)):
            result=local_stats.report(self.folder,history,{'by':'brand'})
            self.assertEqual(result['coverage'],dict(days=2,expected=len(calendar),since='2026-12-25',archive=False))
            self.assertEqual(result['total']['sale'],2000)
            self.assertEqual([d['day'] for d in result['days']],[DAY,NEXT])
            match=local_match.read(history,{})
            self.assertEqual(match['coverage'],result['coverage'])
            self.assertGreater(match['total'],0)
            self.assertEqual(match['counts']['matched'],0)
            absent=local_stats.report(self.folder,history,{'view':'attribution','from':'2026-09-01','to':'2026-09-30'})
            self.assertEqual(absent['coverage_window']['state'],'uncollected')
            self.assertEqual(absent['coverage_window']['expected'],30)
            self.assertEqual(absent['days'],[])
            self.assertIsNone(absent['total']['sale_cents'])
            gap=local_stats.report(self.folder,history,{'view':'invoice_review','from':'2026-09-01','to':'2026-09-30'})
            self.assertIsNone(gap['delivery'])
            self.assertIsNone(gap['checked'])
            partial=local_stats.report(self.folder,history,{'view':'attribution','from':'2026-12-01','to':NEXT})
            self.assertEqual(partial['coverage_window']['state'],'partial')
            self.assertEqual(partial['coverage_window']['collected_dates'],[DAY,NEXT])
            outside=local_stats.report(self.folder,history,{'view':'attribution','from':'2026-08-01','to':'2026-08-31'})
            self.assertEqual(outside['coverage_window']['state'],'outside')
            known_filter={'view':'attribution','from':DAY,'to':DAY,'brand':'不存在品牌'}
            covered=local_stats.report(self.folder,history,known_filter)
            self.assertEqual(covered['coverage_window']['state'],'covered')
            self.assertEqual(covered['days'],[])
            self.assertIsNone(covered['total']['sale_cents'])
            with closing(sqlite3.connect(history)) as db,db:
                db.execute('UPDATE coverage SET archive=1')
            truly_empty=local_stats.report(self.folder,history,known_filter)
            self.assertTrue(truly_empty['coverage_window']['archive'])
            self.assertEqual(truly_empty['days'][0]['sale_cents'],0)
            self.assertEqual(truly_empty['days'][0]['coverage_state'],'covered_zero')
            with closing(sqlite3.connect(history)) as db,db:
                db.execute('UPDATE coverage SET days=expected')
            with self.assertRaises(ValueError):
                local_stats.report(self.folder,history,{'by':'brand'})

    def test_every_explicit_date_filter_excludes_unknown_date_even_for_full_range(self):
        for query in ({'from':START[:10]},{'to':END[:10]},
                      {'from':START[:10],'to':END[:10]}):
            with self.subTest(query=query):
                data=self.report(by='day',**query)
                self.assertFalse(data['whole_export'])
                self.assertEqual(data['undated']['lines'],1)
                self.assertEqual(data['total']['sale'],1200)
                self.assertEqual(data['total']['orders'],2)
                self.assertEqual({r['label'] for r in data['rows']},{DAY,NEXT})
        day=self.report(**{'from':DAY,'to':DAY})
        self.assertEqual((day['total']['orders'],day['total']['lines']),(1,2))
        self.assertEqual([d['day'] for d in day['days']],[DAY])
        missing=self.report(**{'from':NEXT,'to':NEXT})
        self.assertIsNone(missing['total']['sale'])
        self.assertEqual(missing['total']['missing'],1)

    def test_non_export_and_dimensional_filters(self):
        with patch.dict(os.environ,ERP_LOCAL_EXPORT='0'):
            d=self.report()
            self.assertFalse(d['whole_export'])
            self.assertEqual((d['first'],d['last']),(DAY,NEXT))
            self.assertEqual(d['total']['sale'],1200)
            self.assertEqual(d['undated']['sale'],800)
        only=self.report(by='sku',client='客户甲',brand='样品牌',platform='渠道甲',q='sku-4')
        self.assertTrue(only['whole_export'])
        self.assertEqual(only['days'],[])
        self.assertEqual(only['total']['sale'],800)
        self.assertEqual([r['sku'] for r in only['rows']],['SKU-4'])
        self.assertEqual(self.report(client='客户乙')['undated']['lines'],0)
        self.assertEqual(self.report(q='SKU-2')['total']['sale'],0)

    def test_price_after_confirmed_refund_requires_unchanged_source(self):
        self.assertIsNone(self.report()['total']['net'])  # Warm immutable input before the ledger changes.
        with closing(server.connect()) as db,db:
            for i in (0,1):
                src=self.rows[i]
                stored=dict(source=dict(src,sku='已改动' if i else src['sku']),
                            tickets=[dict(state='已确认',refund=200,kind='仅退款',qty=0),
                                     dict(state='处理中',refund=55,kind='仅退款',qty=0)],
                            client='已核客户',attribution={'owner':'已核销售'},
                            sale=800,supply=100,bps=None,freight=None,packing=None,other=None)
                db.execute('INSERT INTO sd_lines VALUES(?,?,?)',(src['line_id'],DAY,json.dumps(stored)))
        data=self.report(by='owner')
        self.assertEqual((data['total']['priced'],data['total']['net']),(1,1400))
        self.assertEqual(data['total']['sale'],2000)
        self.assertEqual(self.report(client='已核客户',owner='已核销售')['total']['lines'],1)
        self.assertIsNone(self.report(q='SKU-2')['total']['net'])

    def test_cache_invalidates_after_atomic_replacement(self):
        self.assertEqual(self.report()['total']['sale'],2000)
        fresh=self.folder/'orders-new.sqlite3'
        newer=[dict(r) for r in self.rows]
        newer[0]['sale_cents']=2200
        with jky_month.month_scope(),patch.object(snap,'LOCAL_EXPORT_END',END):
            snap.publish(fresh,dict(start=START,end=END,observed_at=END,excluded_orders=2,rows=newer))
        os.replace(fresh,self.path)
        self.before=self.path.read_bytes()
        self.assertEqual(self.report()['total']['sale'],3000)

    def test_audit_states_use_distinct_canonical_values(self):
        fresh=self.folder/'orders-new.sqlite3'
        first=line(8,'WAIT',100,status='1010')
        second=line(9,'REVIEW',200,status='1020')
        with jky_month.month_scope(),patch.object(snap,'LOCAL_EXPORT_END',END):
            snap.publish(fresh,dict(start=START,end=END,observed_at=END,rows=[first,second]))
        os.replace(fresh,self.path)
        self.before=self.path.read_bytes()
        self.assertEqual({r['label']:r['orders'] for r in self.report(by='status')['rows']},
                         {'待审核':1,'审核中':1})

    def attribution_fixture(self):
        rows=[
            dict(line(31,'A',2000,qty=2), source_salesperson='原始销售', source_brand='原始品牌',
                 barcode='001', warehouse_code='W', unit='件'),
            dict(line(32,'A',500), source_salesperson='甲', source_brand='品牌二'),
            dict(line(33,'B',1500), source_salesperson='甲', source_brand='品牌二'),
            dict(line(34,'C',1000), source_salesperson=snap.UNASSIGNED, source_brand='品牌二'),
            dict(line(35,'D',None,day=NEXT), source_salesperson='乙', source_brand='品牌三'),
            dict(line(36,'E',100000,status='1020'),source_salesperson='不应计入'),
            dict(line(37,'F',100000,status='5010'),source_salesperson='不应计入'),
        ]
        fresh=self.folder/'orders-new.sqlite3'
        with jky_month.month_scope(),patch.object(snap,'LOCAL_EXPORT_END',END):
            snap.publish(fresh,dict(start=START,end=END,observed_at=END,rows=rows))
        os.replace(fresh,self.path)
        self.before=self.path.read_bytes()
        with closing(server.connect()) as db,db:
            for i in (0,2):
                src=rows[i]
                stored=dict(source=dict(src,sku='原单已变' if i else src['sku']),
                            tickets=[],brand='核准品牌',client='核准客户',attribution={'owner':'甲'},
                            sale=1500,supply=400,bps=None,freight=None,packing=None,other=None)
                db.execute('INSERT INTO sd_lines VALUES(?,?,?)',(src['line_id'],DAY,json.dumps(stored)))
        return rows

    def test_attribution_completed_only_company_denominator_and_nested_exact_cents(self):
        rows=self.attribution_fixture()
        verified=dict(rows[0],cost='3.1234',qty='2.00',cost_basis='CNY_tax_exclusive',sale_basis='CNY_tax_exclusive')
        # Stale shipment and stock quote are not usable as actual cost.
        stale=dict(rows[2],cost='7.00',warehouse_code='错误仓')
        with patch('source_calibration.report_rows',return_value={
            rows[0]['line_id']:verified,rows[1]['line_id']:dict(rows[1],stock_cost='4.00'),
            rows[2]['line_id']:stale}):
            data=self.report(view='attribution')
            self.assertEqual((data['total']['orders'],data['total']['lines'],data['total']['sale_cents'],
                              data['total']['sale_missing']),(4,5,6000,1))
            self.assertEqual(data['sale_share_scope'],'known_sales')
            self.assertEqual(data['profit_share_scope'],'unavailable')
            self.assertEqual((data['total']['profit_cents'],data['total']['profit_lines'],
                              data['total']['profit_missing'],data['total']['profit_share']),(2375,1,4,None))
            self.assertEqual(data['options']['owner'],['乙','未分配','甲'])
            only=self.report(view='attribution',owner='甲')
            self.assertEqual(only['total'],data['total'])
            self.assertEqual([r['owner'] for r in only['rows']],['甲'])
            row=only['rows'][0]
            self.assertEqual((row['orders'],row['lines'],row['sale_cents']),(2,3,5000))
            self.assertAlmostEqual(row['sale_share'],5/6)
            self.assertEqual({b['brand']:b['sale_cents'] for b in row['brands']},{'核准品牌':3000,'品牌二':2000})
            self.assertEqual({b['brand']:b['sale_share'] for b in row['brands']},{'核准品牌':0.5,'品牌二':1/3})
            self.assertEqual([(r['day'],r['sale_cents']) for r in data['days']],[(DAY,6000),(NEXT,None)])
            self.assertEqual([(r['day'],r['sale_cents'],r['profit_cents']) for r in only['days']],[(DAY,5000,2375)])
            self.assertNotIn('不应计入',data['options']['owner'])
            self.assertEqual(self.report(view='attribution',q='SKU-33')['total']['sale_cents'],1500)
            self.assertEqual(self.report(view='attribution',brand='品牌二',owner='甲')['total']['sale_cents'],3000)
            day=self.report(view='attribution',**{'from':DAY,'to':DAY})
            self.assertEqual((day['total']['sale_cents'],day['total']['sale_missing']),(6000,0))
            brief=self.report(view='attribution',summary='profit',**{'from':DAY,'to':DAY})
            self.assertEqual(brief,{k:day[k] for k in ('total','undated','coverage_window')})
            self.assertEqual(brief['total']['profit_cents'],2375)
            with self.assertRaises(ValueError):
                self.report(view='attribution',summary='profit',brand='品牌二',**{'from':DAY,'to':DAY})

    def test_attribution_counts_undated_at_both_scopes_without_creating_day(self):
        rows=[line(71,'GOOD',1000),line(72,'GAP',None),line(73,'UNDATED',700,day='')]
        fresh=self.folder/'orders-undated-attribution.sqlite3'
        with jky_month.month_scope(),patch.object(snap,'LOCAL_EXPORT_END',END):
            snap.publish(fresh,dict(start=START,end=END,observed_at=END,rows=rows))
        os.replace(fresh,self.path)
        self.before=self.path.read_bytes()
        with patch('source_calibration.report_rows',return_value={}):
            selected=self.report(view='attribution',**{'from':DAY,'to':DAY})
            self.assertEqual(selected['total']['sale_cents'],1000)
            self.assertEqual(selected['days'][0]['sale_missing'],1)
            self.assertEqual(selected['undated']['sale_cents'],700)
            self.assertEqual(selected['undated']['lines'],1)
            with patch.dict(os.environ,{'ERP_LOCAL_EXPORT':'1'}):
                whole=self.report(view='attribution')
            self.assertEqual(whole['total']['sale_cents'],1700)
            self.assertEqual(whole['undated']['sale_cents'],700)
            self.assertEqual([(r['day'],r['sale_cents']) for r in whole['days']],[(DAY,1000)])

    def test_profit_share_only_for_complete_actual_cost_excludes_refund_pending(self):
        rows=self.attribution_fixture()
        verified=dict(rows[0],cost='3.1234',qty='2.00',cost_basis='CNY_tax_exclusive',sale_basis='CNY_tax_exclusive')
        with patch('source_calibration.report_rows',return_value={rows[0]['line_id']:verified}):
            exact=self.report(view='attribution',client='核准客户')
            self.assertEqual(exact['profit_share_scope'],'company')
            self.assertEqual(exact['rows'][0]['profit_share'],1.0)
            verified['cost_basis']='CNY_tax_inclusive'
            self.assertIsNone(self.report(view='attribution',client='核准客户')['total']['profit_cents'])
            verified['cost_basis']='CNY_tax_exclusive'
            with closing(server.connect()) as db,db:
                src=rows[0]['line_id']
                prior=json.loads(db.execute('SELECT payload FROM sd_lines WHERE line_id=?',(src,)).fetchone()[0])
                prior['tickets']=[dict(state='处理中',refund=0,kind='仅退款',qty=0)]
                db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?',(json.dumps(prior),src))
            pending=self.report(view='attribution',client='核准客户')
            self.assertEqual((pending['total']['sale_cents'],pending['total']['profit_cents']),(3000,None))

    def test_attribution_http_admin_only(self):
        with patch.object(server,'application',local.local_app(10180,full=True)):
            client=LocalClient()
            api='/api/local-stats?view=attribution'
            summary=api+'&summary=profit&from='+DAY+'&to='+DAY
            self.assertEqual(client.request(api)['status'],403)
            self.assertEqual(client.request(summary)['status'],403)
            client.call('/api/login',dict(username=local.FULL_USER,password=self.password))
            answer=client.call(api)
            self.assertEqual(answer['total']['sale_cents'],2000)
            self.assertEqual(answer['rows'][0]['owner'],'未分配')
            self.assertEqual(set(client.call(summary)),{'total','undated','coverage_window'})
            for label,role,extra in [('sales','sales',{}),('ads','viewer',{'kind':'ad_scoped'})]:
                password=secrets.token_urlsafe(16)
                name='qa-attribution-'+label
                client.call('/api/staff/credentials',dict(operation='create',username=name,
                                                         role=role,password=password,**extra))
                member=LocalClient()
                member.call('/api/login',dict(username=name,password=password))
                self.assertEqual(member.request(api)['status'],403)
                self.assertEqual(member.request(summary)['status'],403)

    def test_owner_review_local_admin_transaction_and_changed_source(self):
        path='/api/local-owner-review'
        api='/api/local-stats?view=attribution'
        with patch.object(server,'application',local.local_app(10180,full=True)):
            admin=LocalClient()
            admin.call('/api/login',dict(username=local.FULL_USER,password=self.password))
            password=secrets.token_urlsafe(18)
            admin.call('/api/staff/credentials',dict(operation='create',username='audit-sales',role='sales',password=password))
            sales=LocalClient()
            sales.call('/api/login',dict(username='audit-sales',password=password))
            before=admin.call(api)
            queue=before['owner_review']
            self.assertIn('audit-sales',queue['owners'])
            item=next(r for r in queue['rows'] if r['line_id']==self.rows[0]['line_id'])
            body={k:item[k] for k in ('line_id','token','revision')}
            body.update(owner='audit-sales',evidence='已核验合成交接凭证 QA-1',confirmed=True)
            sales.call(path,body,expected=403)
            admin.call(path,dict(body,owner='凭客户名猜的销售'),expected=400)
            admin.call(path,dict(body,token='0'*64),expected=400)
            result=admin.call(path,body)
            self.assertTrue(result['ok'])
            admin.call(path,body,expected=400) # the earlier revision cannot post twice
            after=admin.call(api)
            self.assertEqual(before['total'],after['total'])
            self.assertEqual(queue['count']-1,after['owner_review']['count'])
            self.assertEqual(next(r for r in after['rows'] if r['owner']=='audit-sales')['sale_cents'],1200)
            self.assertEqual(next(r for r in admin.call('/api/local-stats?by=owner')['rows'] if r['label']=='audit-sales')['sale'],1200)
            with closing(server.connect()) as db:
                self.assertEqual(db.execute('SELECT owner,evidence FROM local_owner_review').fetchall()[0][:],('audit-sales',body['evidence']))
                self.assertEqual(db.execute('SELECT count(*) FROM sd_lines').fetchone()[0],0)
            fresh=self.folder/'orders-owner-changed.sqlite3'
            rows=[dict(r,sku='变更后SKU') if r['line_id']==item['line_id'] else r for r in self.rows]
            with jky_month.month_scope(),patch.object(snap,'LOCAL_EXPORT_END',END):
                snap.publish(fresh,dict(start=START,end=END,observed_at=END,rows=rows))
            os.replace(fresh,self.path)
            self.before=self.path.read_bytes()
            changed=admin.call(api)
            item=next(r for r in changed['owner_review']['rows'] if r['line_id']==body['line_id'])
            self.assertTrue(item['stale'])
            self.assertEqual(item['prior'],'audit-sales')
            self.assertNotIn('audit-sales',[r['owner'] for r in changed['rows']])

    def test_actual_cash_not_duplicated_by_collection_or_internal_postings(self):
        with closing(server.connect()) as db,db:
            db.executemany("INSERT INTO tr_vouchers VALUES(?,?,'甲',?,?,'test')",[
                ('A','ar',DAY,2500),('B','ap',DAY,700),('apply','ar',DAY,500),
                ('undo','ar',NEXT,-500)])
            db.executemany("INSERT INTO cd_proofs VALUES(?,?,'甲','乙',?,?,'凭证','员工',?,null,null)",[
                ('A','E1',DAY,2500,DAY),('return','refund:E1',NEXT,200,NEXT),
                ('allocation','split',DAY,2500,DAY)])
            db.execute("INSERT INTO cd_returns VALUES('return','A')")
            db.execute("INSERT INTO customer_deposits VALUES('D','甲',?,1000,null)",(DAY,))
            db.execute("INSERT INTO deposit_uses VALUES('U','D',?,'order','1',500,'apply')",(DAY,))
            db.executemany("INSERT INTO deposit_adjustments VALUES(?,'D',?, ?,?,'原因','经办',?)",[
                ('R1','U',NEXT,500,'undo'),('R2',None,NEXT,-400,'cash-refund')])
        entries=self.report(view='cash')['rows']
        self.assertEqual(sum(t['income'] for t in entries),3500)
        self.assertEqual(sum(t['expense'] for t in entries),1300)
        self.assertEqual(sum(t['count'] for t in entries),5)
        refunds=self.report(view='cash',**{'from':NEXT,'to':NEXT})['rows']
        self.assertEqual({(r['label'],r['expense']) for r in refunds},{('回款退回',200),('退回预收',400)})

    def test_advertising_is_separate_and_missing_amount_is_not_zero(self):
        feed={'source':'qianchuan_agent','days':{
            DAY:[['1','广告甲','2','主体甲',300,False]],
            NEXT:[['1','广告甲','2','主体甲',100,False],['2','广告乙','3','主体乙',None,True]]}}
        path=self.folder/'ads.json'
        path.write_text(json.dumps(feed),encoding='utf8')
        path.chmod(0o600)
        data=self.report(view='cash')
        self.assertEqual(data['rows'],[])
        self.assertEqual([(r['day'],r['spend']) for r in data['spend']],[(DAY,300),(NEXT,None)])
        self.assertEqual((data['spend'][1]['missing'],data['spend'][1]['review']),(1,1))
        self.assertEqual(len(self.report(view='cash',to=DAY)['spend']),1)

    def test_cash_reads_later_daily_source_not_static_december_cutoff(self):
        later='2026-12-26'
        feed={'source':'qianchuan_agent','days':{
            '2026-10-12':[['1','账户','2','主体',125,False]],
            later:[['1','账户','2','主体',987,False]],
            '2026-12-29':[['1','账户','2','主体',500,False]]}}
        path=self.folder/'ads.json'
        path.write_text(json.dumps(feed),encoding='utf8')
        path.chmod(0o600)
        with patch('ads.today',return_value=date(2026,12,28)):
            data=self.report(view='cash')
            self.assertEqual([(r['day'],r['spend']) for r in data['spend']],[('2026-10-12',125),(later,987)])
            self.assertEqual(self.report(view='cash',to='2026-10-01')['spend_state'],'ready')
            self.assertEqual(self.report(view='cash',**{'from':later,'to':later})['spend'][0]['spend'],987)

    def test_cash_keeps_order_coverage_visible_but_separate_from_movements(self):
        hist=self.folder/'orders-partial.sqlite3'
        hist.touch(mode=0o600)
        with closing(sqlite3.connect(self.path)) as src, closing(sqlite3.connect(hist)) as out:
            src.backup(out)
            with out:
                first,latest,tail=map(date.fromisoformat,(START[:10],END[:10],NEXT))
                missing=[str(first+timedelta(days=i)) for i in range((tail-first).days)]
                out.execute('CREATE TABLE coverage(days,expected,since,missing,archive)')
                out.execute('INSERT INTO coverage VALUES(?,?,?,?,?)',
                            ((latest-tail).days+1,(latest-first).days+1,NEXT,json.dumps(missing),0))
        with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(hist)):
            cash=local_stats.report(self.folder,hist,{'view':'cash'})
        self.assertEqual(cash['rows'],[])
        self.assertEqual(cash['order_coverage'],dict(days=22,expected=30,since=NEXT,archive=False,
                                                    start=START,end=END,observed_at=END))
        self.assertIsNone(self.report(view='cash')['order_coverage'])

    def test_cockpit_uses_order_totals_and_blocks_non_admin(self):
        with patch.object(server,'application',local.local_app(10180,full=True)):
            admin=LocalClient()
            url='/api/local-stats?view=cockpit&from='+DAY+'&to='+NEXT
            admin.call(url,expected=403)
            admin.call('/api/login',dict(username=local.FULL_USER,password=self.password))
            doc=admin.call(url)
            self.assertEqual((doc['orders'],doc['lines'],doc['sale'],doc['missing']),(2,3,1200,1))
            self.assertEqual(doc['unpriced'],2)  # gifts do not require pricing
            review=url.replace('view=cockpit','view=invoice_review')
            LocalClient().call(review,expected=403)
            check=admin.call(review)
            self.assertEqual((check['orders'],check['lines'],check['eligible'],check['checked'],check['receipts']),(2,3,2,0,0))
            delivery=check['delivery']
            self.assertEqual(delivery['total'],check['eligible'])
            self.assertEqual((delivery['counts']['unpriced'],delivery['after_sales']['missing']),(2,2))
            self.assertEqual((delivery['sendable'],delivery['finance_ready']),(0,0))
            self.assertNotIn('SKU-',str(delivery))
            self.assertNotIn('JKY-',str(delivery))
            self.assertIsNone(check['platform_at'])
            admin.call(review+'&by=owner',expected=400)
            self.assertEqual(doc['finance']['counts'],dict(missing=2))
            self.assertIsNone(doc['trend'][1]['sale'])
            self.assertIsNone(doc['approved_net'])
            self.assertIsNone(doc['profit'])
            self.assertIsNone(doc['ads']['spend'])
            admin.call(url+'&by=owner',expected=400)
            admin.call('/api/local-stats?view=cockpit&from=2026-11-01&to='+NEXT,expected=400)
            for name,role in [('ops-sales','sales'),('ops-ads','viewer')]:
                account=dict(username=name,password=secrets.token_urlsafe(18))
                admin.call('/api/staff/credentials',dict(account,operation='create',role=role,
                           **({'kind':'ad_scoped'} if role=='viewer' else {})))
                other=LocalClient()
                other.call('/api/login',account)
                other.call(url,expected=403)
                other.call(review,expected=403)

    def test_invoice_review_missing_or_wrong_ledger_is_unknown_not_zero(self):
        query={'view':'invoice_review','from':DAY,'to':NEXT}
        missing=self.root/'absent.sqlite3'
        with patch.dict(os.environ,ERP_DB=str(missing)):
            no_ledger=self.report(**query)
        self.assertFalse(missing.exists())
        other=self.folder/'orders-partial-assistant-acceptance'
        other.mkdir(mode=0o700)
        wrong=other/'local.sqlite3'
        wrong.write_bytes(Path(os.environ['ERP_DB']).read_bytes())
        wrong.chmod(0o600)
        with patch.dict(os.environ,ERP_DB=str(wrong)):
            mismatch=self.report(**query)
        with patch('qa.sendable_review.read',side_effect=sqlite3.OperationalError('只读失败')):
            unreadable=self.report(**query)
        for report in (no_ledger,mismatch,unreadable):
            self.assertEqual(report['eligible'],2)
            self.assertIsNone(report['delivery'])
            self.assertIsNone(report['checked'])
            self.assertIsNone(report['receipts'])
        with patch('qa.sendable_review.read',return_value={'total':3}):
            with self.assertRaisesRegex(ValueError,'范围与原单不一致'):
                self.report(**query)

    def test_invoice_review_ledger_is_live_and_query_only(self):
        from qa import sendable_review
        query={'view':'invoice_review','from':DAY,'to':DAY}
        read=sendable_review.read
        def checked(path,ledger,start,end):
            self.assertEqual(ledger.execute('PRAGMA query_only').fetchone()[0],1)
            self.assertTrue(ledger.in_transaction)
            return read(path,ledger,start,end)
        with patch('qa.sendable_review.read',side_effect=checked):
            first=self.report(**query)
            self.assertEqual(first['delivery']['counts']['unpriced'],1)
            import invoice_need
            row=self.rows[0]
            with closing(server.connect()) as db,db:
                db.execute('INSERT INTO sd_invoice_needs VALUES(?,?,?,?,?)',
                           (row['line_id'],invoice_need._identity(row),'none','test',DAY))
            second=self.report(**query)
            self.assertEqual(second['delivery']['counts']['exempt'],1)
            self.assertEqual(second['delivery']['counts']['unpriced'],0)
            self.assertEqual(first['delivery']['counts']['exempt'],0)

    def test_cockpit_ad_proof_is_not_merged_with_sales_or_missing_days(self):
        from qa.owner_cockpit import _campaign
        payload=dict(days=[DAY,NEXT],rows=[dict(brand='品牌1',cents=[10000,25000]),
            dict(brand='品牌10',cents=[12345,None])],
            account_daily={DAY:dict(account_cents=50000,unassigned_cents=50000,outside_term=1)})
        stats=_campaign(payload,{DAY:{'品牌1'}},{DAY})
        self.assertEqual(stats['matched'],1)
        self.assertEqual(stats['skipped'],1)
        self.assertEqual(stats['no_sale_amount'],12345)
        self.assertEqual(stats['spend'],50000)
        self.assertEqual(stats['unmapped'],50000)
        self.assertEqual(stats['conflict'],1)

    def test_admin_get_only_and_filter_validation(self):
        with patch.object(server,'application',local.local_app(10180,full=True)):
            client=LocalClient()
            api='/api/local-stats'
            self.assertEqual(client.request(api)['status'],403)
            client.call('/api/login',dict(username=local.FULL_USER,password=self.password))
            self.assertEqual(client.call(api+'?by=sku')['total']['sale'],2000)
            self.assertFalse(client.call(api+'?from='+DAY)['whole_export'])
            self.assertEqual(client.call(api+'?view=cash')['rows'],[])
            self.assertEqual(client.request(api,method='POST')['status'],403)
            for query in ('by=secret','by=day&by=client','from=2026-02-30','from='+NEXT+'&to='+DAY,
                          'view=cash&brand=test','whole_export=1'):
                with self.subTest(query=query):
                    self.assertEqual(client.request(api+'?'+query)['status'],400)
            client.call('/api/logout',{})
            self.assertEqual(client.request(api)['status'],403)


if __name__=='__main__':
    unittest.main()
