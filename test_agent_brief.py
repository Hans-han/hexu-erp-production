import unittest
import tempfile,os
from pathlib import Path
from contextlib import closing
from qa.assistant_history import initialize
from sales_scope import Scope
from unittest.mock import patch
from qa import agent_brief as b
import server

class BriefTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env=patch.dict(os.environ,ERP_DB=str(Path(folder.name)/'ledger.sqlite3'))
        env.start()
        self.addCleanup(env.stop)
        with closing(server.connect()) as db,db:initialize(db)

    def test_pages(self):
        a=({'role':'admin','id':1,'name':'a'},None)
        keys=[b.history(a,'save',entry=dict(text='订单'+str(i))) for i in range(70)]
        b.history(a,'star',keys[0])
        page=b.history(a)
        self.assertEqual(len(page['history']),30)
        self.assertEqual(b.history(a,before=page['before'])['history'][0]['text'],'订单39')
        self.assertEqual(b.history(a,search='订单52')['history'][0]['id'],keys[52])
        self.assertEqual(b.history(a,stars=True)['history'][0]['id'],keys[0])
        self.assertEqual(len(b.history(a,'clear')['history']),1)
        b.history(a,'delete',keys[0])
        self.assertFalse(b.history(a)['history'])

    def test_filters(self):
        p=b.parse('给我待审核订单按品牌销售额饼图',{}, {})
        self.assertEqual((p['mode'],p['dim'],p['metric']),('饼图','品牌','销售金额'))
        follow=b.parse('生成这批开票资料',p,{})
        self.assertEqual(follow['status'],'待审核')
        self.assertTrue(follow['invoice'])
        self.assertEqual(b.parse('换成热力图',p,{})['dim'],'品牌')
        self.assertEqual(b.parse('给我这批订单明细表格',p,{})['dim'],'明细')
        with self.assertRaises(ValueError):b.parse('去掉已完成的订单',p,{})
    def test_followup_only_replaces_requested_drill(self):
        p=dict(cuts={'状态':'待审核','日期':'2026-12-24','品牌':'A'})
        self.assertEqual(b.parse('改为发货在途',p,{})['cuts'],{'品牌':'A','日期':'2026-12-24'})
        self.assertEqual(b.parse('全部状态',p,{})['cuts'],{'品牌':'A','日期':'2026-12-24'})
        self.assertEqual(b.parse('换成今天',p,{})['cuts'],{'品牌':'A','状态':'待审核'})
        self.assertEqual(b.parse('继续按商品汇总',p,{})['cuts'],p['cuts'])
        self.assertEqual(len(p['cuts']),3)
        with self.assertRaises(ValueError):b.parse('全部状态只看待审核',p,{})
    def test_isolation(self):
        a=({'name':'s','role':'sales','csrf':'one','id':1},Scope('A',frozenset()))
        key=b.history(a,'save',entry=dict(text='订单'))
        self.assertEqual(b.history((dict(a[0],csrf='new'),a[1]),'get',key)['text'],'订单')
        for other in [(dict(a[0],id=2),a[1]),(a[0],Scope('B',frozenset())),(dict(a[0],role='admin'),None)]:
            for op in ('star','delete'):
                with self.assertRaises(server.ResponseError):b.history(other,op,key)
            with self.assertRaises(server.ResponseError):b.history(other,'get',key)
        b.history(a,'clear')
        with patch.object(b,'plan') as model:
            for q in ('给我订单利润','查订单成本','开票资料','删除订单'):
                with self.assertRaises(server.ResponseError):b.respond(a,dict(brief='ask',message=q),None,'')
            model.assert_not_called()
    def test_detail_mode(self):
        import json,os
        with patch.dict(os.environ,ERP_LOCAL_DEEPSEEK='1'),patch.object(b.agent_pilot_key,'credential',return_value='dummy'),patch.object(b.http.client,'HTTPSConnection') as client:
            response=client.return_value.getresponse.return_value
            response.status=200
            fields=dict(mode='明细',dimension='明细',metric='销售金额')
            response.read.return_value=json.dumps(dict(content=[dict(name='design_report',input=fields)]))
            self.assertEqual(b.plan('整理这批开票资料',''),(dict(fields,mode='Excel'),True))
            self.assertEqual(b.plan('订单明细','')[0]['mode'],'表格')
    def test_anonymous(self):
        import os
        with patch.dict(os.environ,ERP_LOCAL_DEEPSEEK='1'),patch.object(b.agent_pilot_key,'credential',return_value='dummy'),patch.object(b.http.client,'HTTPSConnection') as client:
            b.plan('给我「敏感客户」订单 XPX12345678 的销售额饼图','')
            body=client.return_value.request.call_args.args[2]
            self.assertNotIn(b'XPX',body)
            self.assertNotIn('敏感客户'.encode(),body)
