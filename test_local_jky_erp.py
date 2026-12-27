"""Only synthetic snapshots, offline WSGI calls and temporary ledgers."""
import contextlib
import datetime as dt
import io
import json
import secrets
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

import order_snapshot
import server
from qa import local_jky_erp as local
from qa.p0_wsgi import TestClient as FixtureClient


class LocalOrders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / 'data' / 'jky-private'
        self.folder.mkdir(parents=True, mode=0o700)
        self.file = self.folder / 'orders.sqlite3'
        now = order_snapshot._now()
        self.row = dict(line_id='JKY-' + '7' * 64, order_no='TEST-ONLY-7', web_order_no='00007',
                        ordered_at=str(now), status='9090', sku='GO-07', goods_name='隔离测试品',
                        qty=2, gift=0, sale_cents=200, amount_cents=200, allocated_cents=200)
        order_snapshot.publish(self.file, dict(start=str(now - dt.timedelta(hours=1)), end=str(now),
                                              observed_at=str(now), rows=[self.row]))
        self.before = self.file.read_bytes()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(local, 'ROOT', self.root))
        self.stack.enter_context(patch('socket.socket.connect', side_effect=AssertionError('禁止外联')))
        self.browser = self.stack.enter_context(patch('webbrowser.open'))

    def test_live_assistant_local_gate(self):
        from qa import jky_assistant
        with local.workspace(full=True,keep=True) as password, patch.object(server,'application',local.local_app(10180,full=True)), patch.object(jky_assistant,'classify',return_value='orders') as model:
            c=FixtureClient()
            c.call('/api/login',dict(username=local.FULL_USER,password=password))
            path='/api/agent/chat'
            c.call(path,dict(message='查订单'),403)
            with patch.dict(os.environ,ERP_LOCAL_DEEPSEEK='1'):
                self.assertTrue(c.call('/api/session')['real_agent'])
                p=secrets.token_urlsafe(18)
                c.call('/api/staff/credentials',dict(operation='create',username='qa-sales',role='sales',password=p))
                sales=FixtureClient()
                sales.call('/api/login',dict(username='qa-sales',password=p))
                for route in jky_assistant.ROUTES:
                    sales.call(route,dict(message='查看成本'),403)
                c.call(path,dict(message='修改订单'),400)
                c.call(path,dict(message='昨日订单'),400)
                model.assert_not_called()
                result=c.call(path,dict(message='查订单 TEST-ONLY-7'))
                self.assertEqual(result['card']['rows'][0][0],'TEST-ONLY-7')
                self.assertEqual(model.call_args.args[0],['订单'])
                self.assertEqual(c.call(path,dict(message='查订单「不存在的产品」'))['card']['rows'],[])
                self.assertEqual(self.file.read_bytes(),self.before)

    def test_real_agent_chart_contract_uses_only_fixed_harness_tokens(self):
        import agent_pilot_runtime as runtime
        from qa import jky_assistant
        # Endpoint uses real local data handler. The model call is bounded to
        # fixture tokens; it cannot see the user's query words or rows.
        feed={'source':'qianchuan_agent','days':{
            '2026-12-21':[['1','账户甲','2','主体甲',None,False]],
            '2026-12-23':[['1','账户甲','2','主体甲',1800,False]]}}
        target=self.folder/'ads.json'
        target.write_text(json.dumps(feed),encoding='utf8')
        target.chmod(0o600)
        rows={'audit_counts':{'待审核':3,'审核中':2},'total':5,'observed_at':'2026-12-24 00:00:00'}
        def complete(permitted,query,build,authorize,*,live,proxy):
            self.assertTrue(live)
            self.assertEqual(set(permitted),{'authorize_read_view'})
            self.assertEqual(query[0],'authorize_read_view')
            self.assertIn(query[1],runtime.ERP_VIEWS)
            return build()
        with local.workspace(full=True,keep=True) as password, patch.object(server,'application',local.local_app(10180,full=True)), patch.dict(os.environ,ERP_LOCAL_DEEPSEEK='1'), patch.object(runtime,'run',side_effect=complete) as model, patch('qa.local_wms.read',return_value=rows):
            client=FixtureClient()
            client.call('/api/login',dict(username=local.FULL_USER,password=password))
            path='/api/agent/chat'
            answer=client.call(path,dict(message='画订单审核状态分布图'))
            self.assertEqual((answer['runtime'],answer['model']),('harness-real','deepseek-flash'))
            card=answer['card']
            self.assertEqual(card['rows'],[['待审核',3],['审核中',2]])
            self.assertEqual(card['chart']['points'],[dict(label='待审核',value=3),dict(label='审核中',value=2)])
            self.assertTrue(card['chart']['default'])
            ad=client.call(path,dict(message='画千川广告日耗趋势'))['card']
            self.assertEqual(ad['chart']['kind'],'line')
            self.assertEqual(ad['chart']['points'][-3:],[
                dict(label='2026-12-21',value=None),dict(label='2026-12-22',value=None),
                dict(label='2026-12-23',value=18)])
            self.assertEqual([r[2] for r in ad['rows'][-3:]],['日报缺金额','未同步','已报'])
            self.assertEqual(model.call_count,2)
            self.assertEqual(self.file.read_bytes(),self.before)

    def test_brand_batch_to_invoice_request(self):
        now=order_snapshot._now()
        rows=[dict(self.row,source_brand='验收品牌',line_id='JKY-'+str(i)*64, order_no='TEST-'+str(i),
                   web_order_no='WEB-'+str(i),source_shop_key='JKY-'+'a'*64,web_sub_order_no=str(i)) for i in (1,2)]
        order_snapshot.publish(self.file,dict(start=str(now-dt.timedelta(hours=1)),end=str(now),observed_at=str(now),rows=rows))
        with local.workspace(full=True,keep=True) as pwd, patch.object(server,'application',local.local_app(10180,full=True)), patch.dict(os.environ,ERP_LOCAL_DEEPSEEK='1'):
            c=FixtureClient()
            c.call('/api/login',dict(username=local.FULL_USER,password=pwd))
            def batch():
                return c.call('/api/agent/chat',dict(batch='brand',brand='验收品牌'))
            def save(action,key,**values):
                line=c.call(local.SALES+'?view=line&line_id='+key)
                c.call(local.SALES,dict(action=action,line_id=key,version=line['version'],**values))
            for row in rows:
                key=row['line_id']
                line=c.call(local.SALES+'?view=line&line_id='+key)
                save('line',key,signature=line['live']['signature'],prefill_signature=line['suggestion']['signature'],
                     client='测试客户',brand='验收品牌',platform='测试平台',sku=row['sku'],
                     supply=50,sale=100,note='测试价目',confirm_variance=False)
                save('invoice_kind',key,kind='普票')
            save('title',key,title='测试抬头',tax='ZZ1234567890')
            result=batch()
            self.assertEqual(len(result['lines']),2)
            for line in result['lines']:
                item=line['item']
                self.assertEqual(item['invoice_need'],'normal')
                self.assertIn('平台售后未同步',item['hold'])
                self.assertFalse(item['need_lock'])
                self.assertEqual(item['titles'],[{'has_tax':True}])
            entries=[dict(line_id=r['source']['line_id'],title_id=1,kind='普票',note='') for r in result['lines']]
            req=dict(action='invoice_request',version=result['version'],entries=entries)
            self.assertIn('平台售后未同步',c.call(local.SALES,req,400)['error'])
            from qa import local_platform_after as after
            evidence=self.folder/after.FILE
            evidence.write_text(json.dumps(dict(format=after.FORMAT,method=after.METHOD,observed_at=str(now),
                rows=[],verified_orders=[{k:r[k] for k in after.IDENTITY[:3]} for r in rows])))
            evidence.chmod(0o600)
            self.assertTrue(all(not r['item']['hold'] for r in batch()['lines']))
            self.assertEqual(c.call(local.SALES,req)['count'],2)
            c.call(local.SALES,req,409)
            self.assertEqual([r['item']['status'] for r in batch()['lines']],['pending','pending'])

    def test_real_agent_uses_sales_scope_before_count_and_read(self):
        from qa import jky_assistant
        now=order_snapshot._now()
        rows=[dict(self.row,source_salesperson='qa-sales',source_platform='甲',source_brand='甲品牌'),
              dict(self.row,line_id='JKY-'+'8'*64,order_no='OTHER-001',web_order_no='88888',source_salesperson='qa-other',source_brand='乙品牌'),
              dict(self.row,line_id='JKY-'+'9'*64,order_no='UNASSIGNED-001',web_order_no='99999')]
        order_snapshot.publish(self.file,dict(start=str(now-dt.timedelta(hours=1)),end=str(now),observed_at=str(now),rows=rows))
        with local.workspace(full=True,keep=True) as pwd, patch.object(server,'application',local.local_app(10180,full=True)), patch.dict(os.environ,ERP_LOCAL_DEEPSEEK='1'), patch.object(jky_assistant,'classify',return_value='orders') as model:
            c=FixtureClient()
            c.call('/api/login',dict(username=local.FULL_USER,password=pwd))
            p=secrets.token_urlsafe(18)
            c.call('/api/staff/credentials',dict(operation='create',username='qa-sales',role='sales',password=p))
            sales=FixtureClient()
            login=dict(username='qa-sales',password=p)
            sales.call('/api/login',login)
            self.assertTrue(sales.call('/api/session')['real_agent'])
            path='/api/agent/chat'
            batch=sales.call(path,dict(batch='brand',brand='甲品牌'))
            self.assertEqual(batch['brands'],[['甲品牌',1]])
            self.assertEqual(batch['missing'],0)
            self.assertEqual([x['source']['order_no'] for x in batch['lines']],['TEST-ONLY-7'])
            self.assertEqual(batch['lines'][0]['item']['invoice_need'],'pending')
            self.assertNotIn('cost',str(batch))
            self.assertEqual(sales.call(path,dict(batch='brand',brand='乙品牌'))['lines'],[])
            sales.call(path,dict(batch='brand',brand='甲品牌',owner='qa-other'),400)
            sales.call(path,dict(batch='brand',brand='@quotes'),403)
            self.assertNotIn('referenceCount',batch)
            follow='/api/sales-desk?view=sales_follow'
            for module in ('my_clients','my_quotes','repurchase'):
                result=sales.call('/api/sales-desk?view='+module)
                self.assertNotIn('OTHER-001',str(result))
                self.assertNotIn('cost',str(result))
            entries=sales.call(follow)['rows']
            self.assertEqual([e['order_no'] for e in entries],['TEST-ONLY-7'])
            self.assertFalse(any(k in str(entries) for k in ('supply','cost','OTHER-001')))
            task=dict(action='sales_follow',line_id=entries[0]['line_id'],signature=entries[0]['signature'],
                      revision=0,note='核实收货',done=False,due='2026-12-25')
            sales.call('/api/sales-desk',dict(task,line_id=rows[1]['line_id']),403)
            sales.call('/api/sales-desk',task)
            self.assertEqual(sales.call(follow)['rows'][0]['task']['note'],'核实收货')
            sales.call('/api/sales-desk',task,400)
            sales.call('/api/sales-desk',dict(task,revision=1,done=True))
            self.assertTrue(sales.call(follow)['rows'][0]['task']['done'])
            for feature in ['my_products','crosscheck']:
                uri='/api/sales-desk?view='+feature
                visible=sales.call(uri)
                self.assertEqual(visible['total'],1)
                item=visible['rows'][0]
                self.assertNotIn('cost',str(item))
                self.assertIsNone(visible['stats'])
                note=dict(action=feature,line_id=item['line_id'],signature=item['signature'],value='测试校对',request_id='ab'*12)
                sales.call('/api/sales-desk',dict(note,line_id=rows[1]['line_id']),403)
                sales.call('/api/sales-desk',note)
                self.assertEqual(sales.call(uri)['rows'][0]['memo'],'测试校对')
            self.assertEqual(sales.call('/api/local-archive',dict(action='list'))['items'],[])
            transfer=dict(batch='handoff',ids=[self.row['line_id']],observed=batch['observed'],version=batch['version'])
            sales.call(path,dict(transfer,ids=[rows[1]['line_id']]),403)
            sales.call(path,dict(transfer,version=-1),409)
            self.assertEqual(sales.call(path,transfer)['count'],1)
            self.assertEqual(sales.call(path,transfer)['count'],0)
            pending=c.call(path,dict(batch='brand',brand='@tasks'))
            self.assertEqual(pending['todo'],1)
            self.assertTrue(pending['lines'][0]['source']['transferred'])
            sales.call(path,dict(transfer,batch='resolve'),403)
            self.assertEqual(c.call(path,dict(transfer,batch='resolve'))['count'],1)
            self.assertEqual(sales.call(path,dict(batch='brand'))['todo'],0)
            for msg in ('SKU GO-07 成本价','供货价','毛 利','查库存','订单状态汇总','查物流','COST'):
                sales.call(path,dict(message=msg),403)
            model.assert_not_called()
            for view in ('cost','stock','shipping','summary'):
                model.return_value=view
                sales.call(path,dict(message='我的订单'),403)
            model.return_value='orders'
            result=sales.call(path,dict(message='我的订单'))
            self.assertIn('共 1 行',result['answer'])
            self.assertEqual([x[0] for x in result['card']['rows']],['TEST-ONLY-7'])
            self.assertNotIn('成本',str(result))
            for q in ('OTHER-001','88888','UNASSIGNED-001','NOT-EXIST'):
                result=sales.call(path,dict(message='查订单 '+q))
                self.assertEqual(result['card']['rows'],[])
                self.assertIn('未找到匹配记录',result['answer'])
            row=next(r for r in c.call('/api/staff')['rows'] if r['name']=='qa-sales')
            c.call('/api/staff/modules',dict(username='qa-sales',version=row['version'],sales_scope=dict(owner='qa-sales',platforms=['乙'])))
            sales.call(path,dict(message='我的订单'),403)
            sales.call('/api/login',login)
            self.assertEqual(sales.call(path,dict(message='我的订单'))['card']['rows'],[])
            row=next(x for x in c.call('/api/staff')['rows'] if x['name']=='qa-sales')
            config=dict(username='qa-sales',version=row['version'])
            c.call('/api/staff/modules',dict(config,modules=['sales','finance']),403)
            c.call('/api/staff/modules',dict(config,modules=['sales']))
            self.assertFalse(sales.call('/api/session')['authenticated'])
            sales.call('/api/login',login)
            self.assertFalse(sales.call('/api/session')['real_agent'])
            sales.call(follow,expected=403)
            for module in ('my_clients','my_quotes','repurchase'):
                sales.call('/api/sales-desk?view='+module,expected=403)
            sales.call('/api/sales-desk',task,403)
            sales.call('/api/local-archive',dict(action='list'),403)
            for feature in ['my_products','crosscheck']:
                sales.call('/api/sales-desk?view='+feature,expected=403)
            sales.call(path,dict(message='我的订单'),403)
            sales.call('/api/sales-desk?view=orders_excel',expected=403)
            sales.call('/api/sales-desk?view=performance',expected=403)
            sales.call('/api/sales-desk',dict(action='after'),403)
            sales.call('/api/collection-desk',expected=403)

    def test_separated_policies_through_local_http_and_ad_feed(self):
        self.row.update(source_salesperson='qa-sales',source_client='QA客户',source_platform='平台甲')
        other=dict(self.row,line_id='JKY-'+'8'*64,order_no='OTHER-PRIVATE',source_salesperson='qa-other')
        now=order_snapshot._now()
        order_snapshot.publish(self.file,dict(start=str(now-dt.timedelta(hours=1)),end=str(now),
            observed_at=str(now),rows=[self.row,other]))
        self.before=self.file.read_bytes()
        day='2026-12-23'
        feed=self.folder/'ads.json'
        feed.write_text(json.dumps({'source':'qianchuan_agent','days':{day:[
            ['101','授权账户','201','投放甲',12300,False],
            ['102','同客户未授权','201','投放甲',99900,False],
            ['103','其他客户','202','投放乙',3600,False],
            ['104','归属待核','201','投放甲',800,True],
            ['105','同名主体一','204','同名公司',705,False],
            ['106','同名主体二','205','同名公司',706,False],
        ]}}),encoding='utf8')
        feed.chmod(0o600)
        with local.workspace(full=True) as password, patch.object(server,'application',local.local_app(10180,full=True)), \
                patch.dict(os.environ,ERP_UNIFIED_ADMIN='1'), patch('ads.today',return_value=dt.date(2026,12,24)):
            admin=FixtureClient()
            auth=admin.call('/api/login',dict(username=local.FULL_USER,password=password))
            self.assertEqual(auth['role'],'admin')
            self.assertIsNone(auth['modules'])
            for url in ('/api/staff','/api/local-wms','/api/local-stats','/api/local-operations?feature=订单管理'):
                self.assertEqual(admin.request(url)['status'],200,url)
            roster=admin.call('/api/staff/ad-scope')['accounts']
            self.assertEqual({r['account_id'] for r in roster},{'101','102','103'})
            sales_password,ad_password=(secrets.token_urlsafe(16) for _ in range(2))
            admin.call('/api/staff/credentials',dict(operation='create',username='qa-sales',role='sales',password=sales_password))
            admin.call('/api/staff/credentials',dict(operation='create',username='qa-ad',role='viewer',kind='ad_scoped',password=ad_password))
            ad=FixtureClient()
            account=ad.call('/api/login',dict(username='qa-ad',password=ad_password))
            self.assertEqual(account['role'],'viewer')
            self.assertTrue(account['ad_scoped'])
            self.assertNotIn('unified_admin',account)
            self.assertEqual(ad.request('/')['status'],200)
            self.assertIn('/static/compact-ads.js',ad.request('/')['body'])
            self.assertEqual(ad.request('/static/compact-ads.js')['status'],200)
            self.assertEqual(ad.call('/api/my-ads?day='+day)['rows'],[])
            for path in ('/api/ui-preview/','/api/ui-preview/data/ads','/api/staff','/api/local-stats','/api/sales-desk?view=source'):
                self.assertEqual(ad.request(path)['status'],403,path)
            admin.call('/api/staff/ad-scope',dict(username='qa-ad',expected_version=1,restricted=True,
                reason='隔离权限测试',grants=[dict(client='投放甲',accounts=['101'])]))
            self.assertEqual(ad.request('/api/my-ads?day='+day)['status'],401)
            ad.call('/api/login',dict(username='qa-ad',password=ad_password))
            report=ad.call('/api/my-ads?day='+day)
            self.assertEqual(report['report_state'],'reported')
            self.assertEqual([(r['account_id'],r['daily_cents']) for r in report['rows']],[('101',12300)])
            with patch('qa.local_scoped_ads._source',return_value=({'101':('变更后客户',day)},{day:{'101':('变更后客户',900)}})):
                changed=ad.call('/api/my-ads?day='+day)
                self.assertEqual((changed['report_state'],changed['rows']),('scope_changed',[]))
            current=ad.call('/api/my-ads?day=2026-12-24')
            self.assertEqual((current['report_state'],current['rows']),('open_day',[]))
            with patch('ads.today',return_value=dt.date(2026,12,25)):
                gap=ad.call('/api/my-ads?day=2026-12-24')
            self.assertEqual(gap['report_state'],'unreported')
            self.assertEqual([(r['account_id'],r['daily_cents'],r['month_cents']) for r in gap['rows']],
                             [('101',None,12300)])
            with patch('qa.local_scoped_ads.live_compact_ads.project',side_effect=ValueError):
                failed=ad.call('/api/my-ads?day='+day)
            self.assertEqual((failed['report_state'],failed['rows']),('source_error',[]))
            sales=FixtureClient()
            self.assertEqual(sales.call('/api/login',dict(username='qa-sales',password=sales_password))['modules'],
                             ['sales','collection','performance','after','orders_excel','order_assistant','my_products','crosscheck','materials','sales_follow','my_clients','my_quotes','repurchase'])
            self.assertEqual(sales.request('/')['status'],302)
            rows=sales.call('/api/trade/orders?source=jackyun')['rows']
            self.assertEqual([r['order_no'] for r in rows],[self.row['order_no']])
            self.assertEqual(sales.call('/api/trade/orders?source=jackyun&audit=1020')['rows'],[])
            self.assertNotIn('admin_cost',rows[0])
            for path in ('/api/staff','/api/local-wms','/api/local-stats','/api/ui-preview/data/ads',
                         '/api/trade/orders?source=jackyun&view=finance','/api/my-ads?day='+day):
                self.assertEqual(sales.request(path)['status'],403,path)
            detail=sales.call('/api/sales-desk?view=line&line_id='+self.row['line_id'])
            self.assertNotIn('source_calibration',detail)
            sales.call('/api/staff/status',dict(username='qa-ad',enabled=False),expected=403)
            admin.call('/api/staff/status',dict(username='qa-ad',enabled=False))
            ad.call('/api/login',dict(username='qa-ad',password=ad_password),expected=401)
        self.assertEqual(self.file.read_bytes(),self.before)

    def test_report_generation_archives_downloads_and_respects_local_scope(self):
        import base64
        import zipfile
        path='/api/local-archive'
        with local.workspace(full=True) as password, patch.object(server,'application',local.local_app(10180,full=True)):
            admin=FixtureClient()
            admin.call('/api/login',dict(username=local.FULL_USER,password=password))
            for kind in ('invoice_pool','finance','parcel_outbound'):
                result=admin.call(path,dict(action='generate',report=kind))
                item=result['item']
                self.assertEqual(item['kind'],'系统生成报表')
                downloaded=admin.call(path,dict(action='read',id=item['id'],version=1,purpose='download'))
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(downloaded['content']))) as book:
                    self.assertIn('xl/worksheets/sheet1.xml',book.namelist())
            admin.call(path,dict(action='generate',report='finance',start='2026-12-24',end='2026-12-23'),expected=400)
            admin.call(path,dict(action='generate',report='finance',filename='not allowed'),expected=400)
            self.assertEqual(len(admin.call(path,dict(action='list'))['items']),3)
            p=secrets.token_urlsafe(20)
            admin.call('/api/staff/credentials',dict(operation='create',username='qa-export-sales',role='sales',password=p))
            sales=FixtureClient()
            sales.call('/api/login',dict(username='qa-export-sales',password=p))
            sales.call(path,dict(action='generate',report='finance'),expected=403)
            self.assertEqual(sales.call(path,dict(action='list'))['items'],[])
            sales.call(path,dict(action='save',title='个人资料',kind='合同'))
            self.assertEqual(len(admin.call(path,dict(action='list'))['items']),3)
        self.assertEqual(self.file.read_bytes(),self.before)

    def test_check_only_counts_without_network_service_or_credentials(self):
        with patch.object(server, 'make_server') as serve, contextlib.redirect_stdout(io.StringIO()) as out:
            local.main(['--check'])
        self.assertEqual(out.getvalue().strip(), '订单核验通过，共 1 单、1 行，待复核 1 行。')
        self.browser.assert_not_called()
        serve.assert_not_called()
        self.assertEqual(self.file.read_bytes(), self.before)
        self.assertEqual(list(self.folder.iterdir()), [self.file])

    def test_temporary_calibration_and_scoped_session(self):
        original = self.root / 'other.sqlite3'
        original.write_bytes(b'do not open')
        with patch.dict(os.environ, ERP_DB=str(original), ERP_JKY_ORDERS_FILE=str(original),
                        ERP_JKY_INVENTORY_FILE=str(original), ERP_AGENT_FILE=str(original),
                        ERP_UNIFIED_ADMIN='1', ERP_ASSISTANT_BYOK='1', ERP_FEISHU_APP_ID='sample'):
            with local.workspace() as password, patch.object(server, 'application', local.local_app(10180)):
                ledger = server.dbpath()
                self.assertNotEqual(ledger, original.resolve())
                self.assertEqual(os.environ['ERP_JKY_ORDERS_FILE'], str(self.file))
                self.assertEqual([key for key in os.environ if key.endswith('_FILE')], ['ERP_JKY_ORDERS_FILE'])
                for key in ('ERP_ADMIN_PASSWORD', 'ERP_UNIFIED_ADMIN', 'ERP_ASSISTANT_BYOK', 'ERP_FEISHU_APP_ID'):
                    self.assertNotIn(key, os.environ)
                client = FixtureClient()
                self.assertIn('id="login"', client.request('/')['body'])
                path = local.SALES + '?view=source'
                self.assertEqual(client.request(path)['status'], 401)
                auth = client.call('/api/login', dict(username=local.USER, password=password))
                self.assertEqual(auth['desk_access'], [local.SALES])
                self.assertEqual(auth['role'], 'finance')
                self.assertEqual(auth['local_context'], 'reports')
                self.assertTrue(client.cookie.startswith('hexu_orders_10180='))
                self.assertEqual(client.request('/')['status'], 302)
                self.assertEqual(client.request('/api/assistant')['status'], 403)
                self.assertEqual(client.request('/api/ui-preview/data/ads')['status'], 403)
                self.assertEqual(client.request(local.SALES + '?view=wechat')['status'], 403)
                client.call(local.SALES, {'action': 'names_ai'}, expected=403)
                client.call(local.SALES, {'action': 'wechat_parse'}, expected=403)
                review = path + '&pricing=review&until=' + auth['today']
                snapshot = client.call(review)['snapshot']
                self.assertEqual(snapshot['total'], 1)
                row = snapshot['rows'][0]
                self.assertEqual(row['web_order_no'], '00007')
                self.assertTrue(row['review_issues'])
                line = client.call(local.SALES + '?view=line&line_id=' + row['line_id'])
                client.call(local.SALES, dict(action='line', line_id=row['line_id'], version=line['version'],
                            signature=line['live']['signature'], prefill_signature=line['suggestion']['signature'],
                            client='测试客户', brand='测试品牌', platform='测试平台', sku=row['sku'],
                            supply=50, sale=100, note='测试价目', confirm_variance=False))
                self.assertEqual(client.call(review)['snapshot']['total'], 0)
                self.file.chmod(0o644)
                self.assertEqual(client.request(path)['status'], 403)
                self.file.chmod(0o600)
            self.assertFalse(ledger.parent.exists())
            self.assertEqual(os.environ['ERP_DB'], str(original))
        self.assertEqual(original.read_bytes(), b'do not open')
        self.assertEqual(self.file.read_bytes(), self.before)
        with local.workspace() as password:
            self.assertEqual(local.check(password)[:3], (1, 1, 1))

    def test_local_corrections_survive_but_login_expires(self):
        from qa.p0_wsgi import TestClient
        with local.workspace(keep=True) as password, patch.object(server,'application',local.local_app(10180)):
            c=TestClient()
            c.call('/api/login',dict(username=local.USER,password=password))
            line=c.call(local.SALES+'?view=line&line_id='+self.row['line_id'])
            c.call(local.SALES,dict(action='line', line_id=self.row['line_id'], version=line['version'],
                   signature=line['live']['signature'],prefill_signature=line['suggestion']['signature'],
                   client='测试客户',brand='测试品牌',platform='测试平台',sku=self.row['sku'],
                   supply=50,sale=100,note='测试价目',confirm_variance=False))
            with self.assertRaises(BlockingIOError), local.workspace(keep=True):
                pass
        with local.workspace(keep=True) as second:
            self.assertNotEqual(password,second)
            self.assertEqual(local.check(second)[:3],(1,1,0))
            with patch.object(server,'application',local.local_app(10180)):
                self.assertEqual(c.request(local.SALES+'?view=source')['status'],401)
        self.assertEqual(self.file.read_bytes(),self.before)

    def test_reject_insecure_modes_links_and_missing_snapshot(self):
        for node, bad, correct in [(self.file, 0o644, 0o600), (self.folder, 0o750, 0o700)]:
            node.chmod(bad)
            with self.assertRaises(ValueError):
                local.private_orders()
            node.chmod(correct)
        link = self.root / 'other'
        self.file.rename(link)
        with self.assertRaises(FileNotFoundError):
            local.private_orders()
        self.file.symlink_to(link)
        with self.assertRaises(ValueError):
            local.private_orders()
        self.file.unlink()
        os.link(link, self.file)
        with self.assertRaises(ValueError):
            local.private_orders()
        self.file.unlink()
        link.rename(self.file)
        real = self.folder.rename(self.root / 'real')
        self.folder.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            local.private_orders()

    def test_dated_private_acceptance_directory(self):
        self.stack.enter_context(patch.object(local, 'ROOT', self.root.resolve()))
        folder=self.folder.resolve()/'validation-20261227-live'
        folder.mkdir(mode=0o700)
        self.assertEqual(local.validation_root('20261227'),folder)
        for invalid in ('20260230','../20261227','2026011','20261226',''):
            with self.assertRaises(ValueError):
                local.validation_root(invalid)
        alias=self.folder/'validation-20261228-live'
        alias.symlink_to(folder,target_is_directory=True)
        with self.assertRaises(ValueError):
            local.validation_root('20261228')
        folder.chmod(0o755)
        with self.assertRaises(ValueError):
            local.validation_root('20261227')

    def test_loopback_only_and_launcher(self):
        command = Path(__file__).parent / 'qa' / '吉客云实单操作.command'
        # Git stores the executable bit, not group/other read and execute permissions.
        self.assertEqual(stat.S_IMODE(command.stat().st_mode) & 0o722, 0o700)
        with patch.object(server, 'make_server') as make, contextlib.redirect_stdout(io.StringIO()):
            service = make.return_value.__enter__.return_value
            service.server_port = 10222
            local.serve('fixture-only', True)
            self.assertEqual(make.call_args.args[:2], ('127.0.0.1', 0))
            self.assertIs(make.call_args.kwargs['server_class'],local.LocalServer)
            self.browser.assert_called_once_with('http://127.0.0.1:10222/#orders')
            app = service.set_app.call_args.args[0]
        for bad in (dict(REMOTE_ADDR='10.0.0.1'), dict(HTTP_HOST='example.invalid'),
                    dict(HTTP_ORIGIN='http://example.invalid')):
            env = dict(REMOTE_ADDR='127.0.0.1', HTTP_HOST='127.0.0.1:10222', PATH_INFO='/', REQUEST_METHOD='GET')
            result = []
            app({**env, **bad}, lambda status, headers: result.append(status))
            self.assertEqual(result, ['403 Forbidden'])

    def test_full_workspace_authenticated_offline_and_no_fake_entries(self):
        with patch.dict(os.environ, ERP_AGENT_FILE='/external', ERP_UNIFIED_ADMIN='1',
                        ERP_FEISHU_APP_ID='example', ERP_EMPLOYEE_BYOK='1', ERP_PRICE_POLICY='example',
                        ERP_JKY_REFRESH_SIGNAL='example', ERP_JKY_FINANCE_FILE='example'):
            with local.workspace(full=True) as password:
                self.assertEqual(local.check(password, full=True)[:3], (1,1,1))
                self.assertNotEqual(os.environ['ERP_AGENT_FILE'], '/external')
                for key in ('ERP_FEISHU_APP_ID', 'ERP_PRICE_POLICY', 'ERP_UNIFIED_ADMIN',
                            'ERP_EMPLOYEE_BYOK', 'ERP_JKY_REFRESH_SIGNAL', 'ERP_JKY_FINANCE_FILE'):
                    self.assertNotIn(key, os.environ)
                with patch.object(server, 'application', local.local_app(10180, full=True)):
                    c = FixtureClient()
                    for path in ('/api/finance-control','/api/staff','/api/trade/stock','/api/collection-desk'):
                        self.assertEqual(c.request(path)['status'], 401)
                    c.call('/api/login', dict(username=local.FULL_USER,password=password))
                    self.assertTrue(c.cookie.startswith('hexu_acceptance_10180='))
                    auth = c.call('/api/session')
                    self.assertEqual(auth['role'], 'admin')
                    self.assertFalse(auth['can_refresh_stock'])
                    self.assertEqual(auth['local_context'], 'acceptance')
                    self.assertEqual(auth['local_archive'], 'private')
                    self.assertFalse(c.call('/api/employee/feishu')['enabled'])
                    self.assertFalse(c.call('/api/report-delivery')['enabled'])
                    self.assertEqual(c.call('/api/ui-preview/data/ads')['days'], {})
                    self.assertEqual(c.call('/api/ad-monitor')['rows'], [])
                    self.assertEqual(c.call('/api/rebate-contracts?directory=1')['accounts'], [])
                    self.assertIn('renewal_plan', c.call('/api/integrations'))
                    self.assertEqual(c.call('/api/agency-statements')['clients'], [])
                    self.assertEqual(c.call('/api/finance-control?view=funds')['clients'], [])
                    self.assertEqual(c.call('/api/trade/settlements?side=ap')['rows'], [])
                    self.assertEqual(c.call('/api/collection-desk?view=balances')['groups'], [])
                    self.assertEqual(c.call('/api/trade/orders?source=jackyun')['total'],1)
                    self.assertEqual(c.call('/api/trade/orders?source=jackyun&view=finance&kind=sales')
                                     ['state'], 'unconfigured')
                    for path in ('/api/employee/feishu', '/api/employee/feishu/send',
                                 '/api/report-delivery', '/api/stock-refresh', '/api/products/web-preview',
                                 '/api/jobs/generate', '/api/v1/import', '/api/jobs/import'):
                        c.call(path, {}, expected=403)
                    for action in ('names_ai','wechat_parse','price_send','price_request','price_arm'):
                        c.call(local.SALES, {'action':action}, expected=403)
                    c.call('/api/assistant',dict(model='deepseek',agent='distribution',
                                                messages=[],api_key='not-a-key'),expected=403)
                    c.call('/api/assistant',dict(agent='ads',query=dict(tool='get_ad_report',
                                                                        args=dict(date=auth['today']))))
                    old, c.token = c.token, 'not-a-token'
                    c.call('/api/local-archive', {'action':'list'}, expected=403)
                    c.call('/api/finance-control', {'action':'enable'}, expected=403)
                    c.token=old
                    c.call('/api/logout',{})
                    self.assertEqual(c.request('/api/collection-desk')['status'],401)
            self.assertEqual(os.environ['ERP_AGENT_FILE'],'/external')
        self.assertEqual(list(self.folder.iterdir()), [self.file])
        self.assertEqual(self.file.read_bytes(), self.before)

    def test_full_and_review_keep_separate_accounts_data_and_locks(self):
        with local.workspace(keep=True) as old:
            review = server.dbpath()
            with local.workspace(keep=True,full=True) as password:
                ledger = server.dbpath()
                self.assertNotEqual(ledger, review)
                with self.assertRaises(BlockingIOError), local.workspace(keep=True,full=True):
                    pass
                with patch.object(server,'application',local.local_app(10180, full=True)):
                    c = FixtureClient()
                    c.call('/api/login',dict(username=local.FULL_USER,password=password))
                    c.call('/api/local-archive',dict(action='save',title='验收合同',kind='合同'))
                self.assertTrue((ledger.parent/'archive'/'archive.sqlite3').is_file())
            self.assertEqual(server.dbpath(), review)
            self.assertEqual(local.check(old)[:3],(1,1,1))
            self.assertFalse((review.parent/'archive').exists())
        with local.workspace(keep=True,full=True) as second:
            self.assertNotEqual(password, second)
            with patch.object(server,'application',local.local_app(10180,full=True)):
                self.assertEqual(c.request('/api/staff')['status'],401)
                c.call('/api/login',dict(username=local.FULL_USER,password=second))
                docs=c.call('/api/local-archive',dict(action='list'))
                self.assertEqual([r['title'] for r in docs['items']],['验收合同'])
        self.assertEqual(self.before, self.file.read_bytes())

    def test_full_commands_and_home(self):
        for name in ('吉客云实单操作.command','本地完整验收.command'):
            script=Path(__file__).parent/'qa'/name
            self.assertIn('--full --open',script.read_text())
            self.assertEqual(stat.S_IMODE(script.stat().st_mode) & 0o722,0o700)
        with local.workspace(full=True) as password, patch.object(server,'make_server') as make, \
                contextlib.redirect_stdout(io.StringIO()):
            service = make.return_value.__enter__.return_value
            service.server_port=10230
            local.serve(password, True, full=True)
            self.browser.assert_called_once_with('http://127.0.0.1:10230/#home')


if __name__ == '__main__':
    unittest.main()
