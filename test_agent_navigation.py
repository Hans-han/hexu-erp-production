"""Isolated assistant navigation. No live network, secrets or real orders."""
from contextlib import closing, nullcontext
import json
import os
import secrets
import unittest
from unittest.mock import patch

import server
import test_local_stats as fixtures
from qa import agent_navigation as nav, local_jky_erp as local
from qa.p0_wsgi import TestClient as Client


CHAT='/api/agent/chat'


class Navigation(unittest.TestCase):
    def setUp(self):
        self.site=fixtures.LocalStats()
        self.addCleanup(self.site.doCleanups)
        self.site.setUp()
        self.addCleanup(self.site.tearDown)
        enter=self.site.stack.enter_context
        enter(patch.dict(os.environ,ERP_LOCAL_RULES='1',ERP_LOCAL_DEEPSEEK='0',
                         ERP_AGENT_FILE=str(self.site.folder/'synthetic.json')))
        with closing(server.connect()) as db,db:
            db.execute("INSERT OR REPLACE INTO erp_settings(key,value) VALUES('local_jky_ledger','acceptance-v1')")
        enter(patch.object(server,'application',local.local_app(10180,full=True)))
        self.admin=Client()
        self.admin.call('/api/login',dict(username=local.FULL_USER,password=self.site.password))

    def login(self,role='sales',**options):
        login=dict(username='role-'+role,password=secrets.token_urlsafe(18))
        self.admin.call('/api/staff/credentials',dict(operation='create',role=role,**login,**options))
        client=Client()
        client.call('/api/login',login)
        return client

    def ask(self,text,client=None):
        return (client or self.admin).call(CHAT,dict(nav='suggest',message=text))

    def test_catalog_and_cross_module_routes_have_no_write_parameters(self):
        result=self.admin.call(CHAT,dict(nav='list'))
        actions=result['actions']
        self.assertEqual(len({a['id'] for a in actions}),len(actions))
        self.assertEqual({a['route']['view'] for a in actions if a['route']['page']=='suite'},
                         {item[0] for group in nav.EXTENSIONS.values() for item in group})
        for a in actions:
            self.assertLessEqual(set(a['route']),{'page','view','work'})
            self.assertLessEqual(set(a['route'].get('work',{})),{'name','initial'})
            self.assertIn(a['mode'],('navigate','workflow'))
        with patch.object(server.business_desks,'run',side_effect=AssertionError('不得操作账本')):
            for text,key in (('请打开老板经营驾驶舱','home'),('经营概况','home'),('我想看优质素材','ad-materials'),
                             ('打开广告素材分析','ad-materials'),('首发素材','ad-materials'),
                             ('帮我打开客户核价与进项','pricing'),('物流工作台在哪里','wms'),
                             ('进入批量开票','bulk'),('打开商品品名映射','names'),('去哪里查看销售分析','analysis'),
                             ('进入进款池','inbox'),('打开分销客户关系','distribution'),('进入补货建议','restock')):
                with self.subTest(text=text):
                    response=self.ask(text)
                    self.assertEqual(response['runtime'],'erp-query')
                    self.assertEqual(response['actions'][0]['id'],key)
        self.assertEqual(self.ask('打开批量开票')['actions'][0]['route'],
                         dict(page='desk',work=dict(name='sales-desk',initial='bulk')))
        self.assertEqual(self.ask('打开优质素材')['actions'][0]['route'],
                         dict(page='ads',view='materials',metric='quality'))

    def test_permission_denied_before_lookup(self):
        ads=self.login('viewer',kind='ad_scoped')
        with patch.object(nav,'catalog',side_effect=AssertionError('不得枚举')):
            for unauthorized in (ads,Client()):
                unauthorized.call(CHAT,dict(nav='list'),expected=403)
            self.admin.token='invalid'
            self.admin.call(CHAT,dict(nav='list'),expected=403)

    def test_hidden_suite_modules_do_not_reappear_via_the_assistant(self):
        self.admin.call('/api/local-book',dict(book='modules',version=0,rows=['inbox','profit']))
        ids={item['id'] for item in self.admin.call(CHAT,dict(nav='list'))['actions']}
        self.assertNotIn('inbox',ids)
        self.assertNotIn('profit',ids)
        self.assertIn('ledger',ids)
        self.assertEqual(self.ask('打开进款池')['actions'],[])

    def test_sales_only_permitted_destinations(self):
        sales=self.login()
        ids={a['id'] for a in sales.call(CHAT,dict(nav='list'))['actions']}
        self.assertTrue({'orders','invoice-request','my_products','crosscheck','my_quotes'}<=ids)
        self.assertFalse({'bulk','pricing','batch','ad-materials','home','profit','pool','staff'}&ids)
        for text in ('打开批量开票','打开批量核价','打开经营概况','打开商品成本','打开开票池'):
            with self.subTest(text=text):
                self.assertEqual(self.ask(text,sales)['actions'],[])
        with patch.object(nav.staff_modules,'selection',return_value=['sales','order_assistant']):
            limited={a['id'] for a in sales.call(CHAT,dict(nav='list'))['actions']}
            self.assertFalse({'crosscheck','my_quotes','distribution','collection','my_products','performance','after'}&limited)
        with patch.object(nav.staff_modules,'selection',return_value=['sales']):
            sales.call(CHAT,dict(nav='list'),expected=403)

    def test_write_attempts_filters_and_custom_routes_are_not_commands(self):
        with patch.object(nav,'_model_choice',side_effect=AssertionError('不应发给模型')):
            for text in ('直接开具发票','不要打开批量核价','删除订单','打开并提交开票申请',
                         '把这些订单拿去核价','打开昨天的订单','有哪些销售单','给我订单表格','打开「批量核价」'):
                with self.subTest(text=text):
                    self.assertEqual(self.ask(text)['actions'],[])
        for payload in (dict(nav='execute'),dict(nav='list',user='other'),
                        dict(nav='suggest',route={'page':'staff'},message='订单'),dict(nav='suggest',message=123),
                        dict(nav='suggest',message='内容'*81),dict(nav='list',batch='handoff')):
            self.admin.call(CHAT,payload,expected=400)

    def test_uniform_model_candidates_no_user_text_or_untrusted_output(self):
        with patch.dict(os.environ,ERP_LOCAL_RULES='0',ERP_LOCAL_DEEPSEEK='1'),\
             patch('agent_pilot_key.credential',return_value='test'),\
             patch('ai_usage.agent_request',return_value=nullcontext(lambda usage:None)),\
             patch.object(nav.http.client,'HTTPSConnection') as connection:
            reply=connection.return_value.getresponse.return_value
            reply.status=200
            text='打开「私人客户甲」的库存和物流工作台'
            for value,chosen in ((dict(label='商品与库存'),True),(dict(label='账号管理'),False),
                                 (dict(label='商品与库存',action='delete'),False)):
                reply.read.return_value=json.dumps(dict(content=[dict(name='select_page',input=value)]))
                result=self.ask(text)
                body=json.loads(connection.return_value.request.call_args.args[2])
                self.assertNotIn('私人客户',json.dumps(body,ensure_ascii=False))
                self.assertEqual(result['runtime'],'deepseek-plan' if chosen else 'erp-query')
                self.assertEqual({a['id'] for a in result['actions']},{'stock','wms'})
                if chosen:
                    self.assertEqual(result['actions'][0]['id'],'stock')
            connection.return_value.request.side_effect=TimeoutError
            self.assertEqual(self.ask(text)['runtime'],'erp-query')

    def test_permissions_rechecked_after_planning(self):
        with patch.object(nav,'catalog',side_effect=[[(dict(id='one'),())],[]]):
            self.admin.call(CHAT,dict(nav='list'),expected=403)

    def test_full_suite_hides_local_only_pages(self):
        env={'hexu.real_agent':(self.site.path,None)}
        user=dict(role='admin',name='manager',id=1,ad_scoped=False)
        with patch.dict(os.environ,ERP_FULL_SUITE='1',ERP_LOCAL_CONTEXT='',ERP_UNIFIED_ADMIN='0'),\
             closing(server.connect()) as db:
            self.assertTrue(nav.full_runtime.enabled())
            ids={a['id'] for a,_ in nav.catalog(db,user,env)}
            self.assertIn('home',ids)
            self.assertNotIn('ad-materials',ids)
            self.assertFalse({'structure','exceptions','distribution'}&ids)
