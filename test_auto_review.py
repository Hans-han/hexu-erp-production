"""End-to-end acceptance gateway tests with private, disposable synthetic orders."""
from contextlib import closing
import json
import os
import unittest
from unittest.mock import patch

import server
import test_real_finance_check as fixtures
from qa import auto_review, real_finance_check as trial
from qa.p0_wsgi import TestClient

URL=auto_review.PATH
CHAT='/api/agent/chat'


class AutoReview(unittest.TestCase):
    def setUp(self):
        f=fixtures.RealFinanceCheck()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.f=f
        context=trial._workspace(f.path)
        self.path,self.admin=context.__enter__()
        self.addCleanup(context.__exit__,None,None,None)
        self.env=patch.dict(os.environ,ERP_LOCAL_RULES='1')
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_whole_order_confirmation_and_finance_recheck(self):
        admin=self.admin
        row=self.f.row
        desk=trial.SALES
        no=row['order_no']
        before=admin(URL)
        self.assertEqual(before['stats']['sendable'],0)
        self.assertEqual(before['stats']['matched'],1)
        post=dict(action='submit',orders=[no],revision=before['revision'],confirm=True)
        admin(URL,post,409)
        def save(action,**kw):
            data=admin(desk+'?view=line&line_id='+row['line_id'])
            if action=='line':
                kw['signature']=data['live']['signature']
            admin(desk,dict(action=action,line_id=row['line_id'],version=data['version'],**kw))
        save('line',client=row['source_client'],sku=row['sku'],brand=row['source_brand'],
             platform=row['source_platform'],sale=1123,supply=510)
        save('invoice_need',invoice_need='special')
        save('title',title='合成客户',tax='TEST6789123')
        ready=admin(URL+'?filter=ready')
        self.assertEqual((ready['total'],ready['rows'][0]['billable_lines']),(1,1))
        admin(URL,post,409)
        post['revision']=ready['revision']
        for bad in (dict(confirm=False),dict(orders=[no,no]),dict(title_id=1),dict(orders=[])):
            admin(URL,dict(post,**bad),400)
        admin(URL,dict(post,orders=[no,'ABSENT']),409)
        finance=trial.tools._user(admin,'finance')
        def pending():
            return finance(desk+'?view=invoice_summary')['counts']['pending']['count']
        self.assertEqual(pending(),0)
        self.assertTrue(admin(URL,post)['ok'])
        self.assertEqual(pending(),1)
        admin(URL,post,409)
        self.assertEqual(admin(URL+'?filter=submitted')['total'],1)
        self.assertEqual(pending(),1)

    def test_scheduled_and_assigned_only(self):
        admin=self.admin
        sale=trial.tools._user(admin,'sales',self.f.row['source_salesperson'])
        other=trial._seller(admin,'销售乙',2)
        self.assertEqual(sale(URL)['total'],0)
        self.assertTrue(auto_review.run_due(self.path)['ok'])
        page=sale(URL)
        self.assertFalse(page['admin'])
        self.assertEqual(page['total'],1)
        self.assertNotIn('range_orders',page)
        for term in ('供货','成本','供应商','price','姓名','sale_cents','line_id','line_counts'):
            self.assertNotIn(term,json.dumps(page,ensure_ascii=False))
        row=page['rows'][0]
        self.assertEqual(other(URL)['total'],0)
        with patch('qa.agent_brand.report_selection',return_value=[self.f.row['line_id']]):
            batch=dict(batch='review',ref='test',proof='test')
            personal=sale(CHAT,batch)
            self.assertEqual(len(personal['card']['rows']),1)
            self.assertNotIn('供货',json.dumps(personal,ensure_ascii=False))
            self.assertEqual(other(CHAT,batch)['card']['rows'],[])
        other(URL+'?cluster=anything',expected=403)
        for user in (other,sale):
            user(URL,dict(action='run'),403)
            user(URL,dict(action='submit'),403)
        post=dict(action='progress',order_no=row['order_no'],version=row['version'],progress='doing')
        other(URL,post,403)
        self.assertTrue(sale(URL,post)['ok'])
        sale(URL,post,409)
        auto_review.run_due(self.path)
        active=sale(URL)['rows'][0]
        self.assertEqual(active['progress'],'doing')
        self.assertTrue(sale(URL,dict(post,version=active['version'],progress='review'))['ok'])
        self.assertEqual(admin(URL+'?filter=review')['total'],1)
        self.assertEqual(admin(URL)['stats']['sendable'],0)
        self.assertEqual(sale(CHAT,dict(message='我的异常订单'))['actions'][0]['route']['page'],'auto-review')
        sale(CHAT,dict(message='我的异常订单成本'),403)
        sale(CHAT,dict(message='异常分配'),403)

    def test_assistant_read_and_restore_never_dispatch(self):
        admin=self.admin
        with closing(server.connect()) as db:
            def events():
                return db.execute('select count(*) from local_dispatch_events').fetchone()[0]
            self.assertEqual(events(),0)
            data=admin(CHAT,dict(message='整单自动匹配率和异常分配情况'))
            self.assertTrue(data['can_dispatch'])
            self.assertEqual(data['actions'][0]['route']['filter'],'unassigned')
            ref=db.execute('select token from assistant_history order by seq desc limit 1').fetchone()[0]
            self.assertEqual(admin(CHAT,dict(brief='restore',ref=ref))['card'], data['card'])
            self.assertEqual(events(),0)
            self.assertTrue(admin(URL, dict(action='run'))['ok'])
            self.assertEqual(events(),1)
            self.assertTrue(admin(URL, dict(action='run'))['ok'])
            self.assertEqual(events(),1)
        admin(CHAT,dict(message='自动校对后直接开票'),400)
        admin(CHAT,dict(message='昨天的异常订单'),400)
        admin(URL+'?filter=xxx',expected=400)
        admin(URL+'?filter=all&filter=exception',expected=400)
        TestClient().call(URL,expected=403)
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='reports'):
            admin(URL,expected=403)
        with patch.object(server,'verify_origin',side_effect=server.ResponseError(403,'禁止')):
            admin(URL,dict(action='run'),403)

    def test_report_selection_has_proof_and_no_writes(self):
        admin=self.admin
        source=admin(CHAT,dict(brief='ask',message='已完成订单明细表格'))
        payload=dict(batch='review',ref=source['ref'],proof=source['card']['proof'])
        admin(CHAT,dict(payload,orders=['other']),400)
        admin(CHAT,dict(payload,proof='stale'),409)
        result=admin(CHAT,payload)
        self.assertEqual(result['card']['rows'][0][0],self.f.row['order_no'])
        route=result['actions'][0]['route']
        self.assertTrue(route['exact'])
        self.assertEqual(route['q'],self.f.row['order_no'])
        self.assertEqual(admin(URL+'?exact=1&q='+route['q'])['total'],1)
        self.assertEqual(admin(URL+'?exact=1&q='+route['q'][:-1])['total'],0)
        admin(URL+'?exact=1',expected=400)
        admin(URL+'?exact=0&q=abc',expected=400)
        with patch('qa.agent_brand.report_selection',return_value=['unrelated']):
            limited=admin(CHAT,payload)
            self.assertEqual((limited['card']['rows'],limited['actions']),([],[]))
        with closing(server.connect()) as db:
            ref=db.execute('select token from assistant_history order by seq desc limit 1').fetchone()[0]
            self.assertEqual(db.execute('select count(*) from local_dispatch_events').fetchone()[0],0)
        self.assertEqual(admin(CHAT,dict(brief='restore',ref=ref))['card'],result['card'])
        admin(CHAT,dict(brief='delete',ref=source['ref']))
        admin(CHAT,dict(brief='restore',ref=ref),409)

    def test_model_sees_only_fixed_operation(self):
        from qa import jky_assistant
        with patch.dict(os.environ,ERP_LOCAL_RULES='0',ERP_LOCAL_DEEPSEEK='1'), \
             patch.object(jky_assistant,'verify_view',return_value='auto_review') as call:
            data=self.admin(CHAT, dict(message='整单自动匹配率'))
        self.assertEqual(data['runtime'],'harness-real')
        self.assertEqual(call.call_args.args[0],'auto_review')
        self.assertNotIn(self.f.row['order_no'],repr(call.call_args))

