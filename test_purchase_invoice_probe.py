"""Synthetic, offline first-page API samples. No external calls or real data."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import jackyun_api as api
from qa import jky_budget, purchase_invoice_probe as probe


def envelope(data,**metadata):
    return dict(code='200',msg='查询成功！',result=dict(data=data,**metadata))


class PurchaseInvoiceProbe(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.path=self.root/probe.FILE
        self.app=dict(app_key='mock-application',app_secret='mock-credential')
        self.stamp=datetime(2026,1,2,9,4,3)
        self.common=dict(invoiceNum='0000011111',invoiceCode='0007',invoiceDate='2026-01-01',vendName='示例供方')
        self.head=dict(self.common,totalTax='2100.57',statusName='待审核',contact='测试姓名')
        self.line=dict(self.common,goodsName='个护商品',skuName='30ml*2',unitName='瓶',sellPrice=Decimal('100.23'),
                       sellCount=3,sellTotal='300.69',taxRate=13,taxFee=Decimal('0E-8'))
        for cm in (patch.object(probe,'_now',return_value=self.stamp),
                   patch.object(api.http.client,'HTTPSConnection',side_effect=AssertionError('offline'))):
            cm.start()
            self.addCleanup(cm.stop)

    def sample(self,*replies):
        replies=iter(replies)
        def send(method,params,app,timeout,limit):
            self.assertEqual(api._meter.get(),(jky_budget,self.root))
            self.assertIs(app,self.app)
            self.assertEqual((timeout,limit),(20,2_000_000))
            self.assertIn(method,(probe.HEAD,probe.DETAIL))
            page='0' if method==probe.HEAD else 0
            self.assertIs(type(params['pageNum']),type(page))
            self.assertEqual(params,dict(startInvoiceDate='2025-12-03 00:00:00',endInvoiceDate='2026-01-01 23:59:59',
                                         pageNum=page,pageSize=50))
            reply=next(replies)
            if isinstance(reply,Exception):
                raise reply
            return reply
        out=StringIO()
        before=api._meter.get()
        with patch.object(api,'_send_read',side_effect=send) as call,redirect_stdout(out),redirect_stderr(out):
            result=probe.run(self.root,self.app)
        self.assertEqual(api._meter.get(),before)
        self.assertFalse(out.getvalue())
        self.assertEqual([c.args[0] for c in call.call_args_list],[probe.HEAD,probe.DETAIL][:call.call_count])
        return result,call.call_count

    def test_minimal_private_summary_no_attribution_or_line_double_count(self):
        heads=[self.head,dict(self.head,invoiceCode='0008'),dict(self.head,invoiceNum='0000022222')]
        lines=[self.line,dict(self.line,invoiceDate='2026-01-01 14:00:00'),dict(self.line,vendName='其他供方'),
               dict(self.line,invoiceCode='0009'),dict(self.line,invoiceNum='11111'),
               dict(self.line,invoiceNum='0000022222',invoiceDate='2025-12-31')]
        self.assertEqual(self.sample(envelope(heads,total=333),envelope(dict(records=lines))),(True,2))
        data=json.loads(self.path.read_text())
        self.assertEqual(data,dict(format=probe.FORMAT,observed_at=str(self.stamp),
            start='2025-12-03 00:00:00',end='2026-01-01 23:59:59',headers=3,details=6,overlap=1,
            provenance=dict(methods=['erp.invoice.get','erp.invoice.goodsGet'],page_size=50,
                            timezone='Asia/Shanghai',first_page_only=True,formal_evidence=False)))
        self.assertEqual(list(self.root.iterdir()),[self.path])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),0o600)
        for word in (*self.app.values(),self.common['invoiceNum'],'测试姓名','示例供方','个护商品','2100.57'):
            self.assertNotIn(word,json.dumps(data,ensure_ascii=False))

    def test_explicit_single_and_empty_pages(self):
        self.assertEqual(self.sample(envelope(self.head,total=1),envelope(self.line,pageInfo=dict(totalResults='1'))),
                         (True,2))
        self.assertEqual(json.loads(self.path.read_bytes())['overlap'],1)
        self.assertEqual(self.sample(envelope([],total=0),envelope([])),(True,2))
        doc=json.loads(self.path.read_bytes())
        self.assertTrue(doc['provenance']['first_page_only'])
        self.assertEqual((doc['headers'],doc['details'],doc['overlap']),(0,0,0))

    def test_console_invoice_empty_page_null_pagination_is_sample_only(self):
        empty=dict(code=200,subCode='0032400001',msg='查询成功',result=dict(
            data=[],desensitizationItem=[],noPrivilegeItem=None,handlerInfo=None,
            pageInfo=None,contextId='sample-trace-not-for-storage'))
        self.assertEqual(self.sample(empty,empty),(True,2))
        raw=self.path.read_bytes()
        doc=json.loads(raw)
        self.assertEqual((doc['headers'],doc['details'],doc['overlap']),(0,0,0))
        self.assertIs(doc['provenance']['first_page_only'],True)
        self.assertIs(doc['provenance']['formal_evidence'],False)
        self.assertNotIn(b'sample-trace',raw)
        # The recognised envelope cannot bypass failures, redaction, a bad
        # page or missing data. Neither request may overwrite an old sample.
        for error in (dict(empty,subCode='0130020806'),dict(empty,msg='接口额度不足'),
                      dict(empty,msg=None),dict(empty,code=500),envelope([],pageInfo=None),
                      *(dict(empty,result=dict(empty['result'],**bad)) for bad in (
                          dict(pageInfo=False),dict(pageInfo=[]),dict(data=None),dict(total=9),
                          dict(data=[self.head]),dict(noPrivilegeItem=['invoiceNum']),
                          dict(desensitizationItem=['invoiceCode']),dict(success=False)))):
            self.assertEqual(self.sample(error),(False,1))
            self.assertEqual(self.sample(empty,error),(False,2))
            self.assertEqual(self.path.read_bytes(),raw)
        self.assertEqual(self.sample(empty,jky_budget.Exhausted('quota')),(False,2))
        self.assertEqual(self.path.read_bytes(),raw)

    def test_first_page_error_never_requests_second_or_publishes(self):
        for error in [api.UnitsUnsubscribedError('secret'),jky_budget.Exhausted('quota'),None,
                      dict(envelope([]),code=403),dict(envelope([]),msg='权限不足'),
                      dict(envelope([]),subCode='0130020806'),envelope([self.head],success=False),
                      envelope([self.head],noPrivilegeItem=['field']),envelope([dict(self.head,invoiceNum='***')]),
                      envelope([dict(self.head,invoiceDate='2026-01-02')]),envelope([dict(self.head,totalTax=True)]),
                      envelope([dict(self.head,invoiceCode=12)]),envelope([self.head,self.head]),
                      envelope([self.head]*51),envelope([],total=10),envelope(self.head),
                      envelope(self.head,total=2),envelope(None),envelope(dict(rows=[],records=[])),
                      envelope([],pageNum=2),envelope([],pageSize=100)]:
            self.assertEqual(self.sample(error),(False,1))
            self.assertFalse(self.path.exists())

    def test_bad_detail_and_failed_replace_leave_previous_projection(self):
        good=envelope([self.head])
        self.assertEqual(self.sample(good,envelope([self.line])),(True,2))
        before=self.path.read_bytes()
        for error in (OSError('private upstream response'),envelope([dict(self.line,taxRate='NaN')]),
                      envelope([dict(self.line,skuName='**')]),envelope([dict(self.line,invoiceDate='2025-11-31')]),
                      envelope([dict(self.line,meta={'desensitizationItem':['field']})]),
                      envelope([self.head]),envelope([self.line],total=0),envelope(dict(unknown=[]))):
            self.assertEqual(self.sample(good,error),(False,2))
            self.assertEqual(self.path.read_bytes(),before)
        with patch.object(probe.os,'replace',side_effect=OSError('private file unavailable')):
            self.assertEqual(self.sample(envelope([]),envelope([])),(False,2))
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(list(self.root.iterdir()),[self.path])

    def test_private_paths_only(self):
        self.root.chmod(0o755)
        self.assertEqual(self.sample(),(False,0))
        self.root.chmod(0o700)
        self.path.symlink_to(self.root/'other')
        self.assertEqual(self.sample(),(False,0))
        self.assertTrue(self.path.is_symlink())

    def test_real_transport_rejects_expansion_before_budget_and_network(self):
        today=datetime.now(api.BEIJING).date()
        for method,page in ((probe.HEAD,'0'),(probe.DETAIL,0)):
            params=dict(startInvoiceDate=str(today-timedelta(days=30))+' 00:00:00',
                        endInvoiceDate=str(today-timedelta(days=1))+' 23:59:59',pageSize=50,pageNum=page)
            with self.assertRaises(ValueError):
                api._send_read(method,params,self.app,20,2_000_000)
            with api.local_budget(jky_budget,self.root):
                for edit in (dict(pageSize=51),dict(pageSize=True),dict(pageNum=1),dict(pageNum=False),
                             dict(pageNum='0' if page==0 else 0),dict(startInvoiceDate='2010-01-01 00:00:00'),
                             dict(endInvoiceDate=str(today)+' 00:00:00'),dict(vendName='extra')):
                    with self.assertRaises(ValueError):
                        api._send_read(method,dict(params,**edit),self.app,20,2_000_000)
                with self.assertRaises(ValueError):
                    api._send_read(method,params,self.app,20,2_000_001)
        self.assertFalse(list(self.root.iterdir()))

    def test_boundaries_are_beijing_dates_first_page_only_and_metered(self):
        # The fixed 30 days are Dec 3 through Jan 1, inclusive.
        wire=envelope([],total=0)
        with patch.object(api,'datetime') as clock,patch.object(api,'gateway') as gateway, \
                api.local_budget(jky_budget,self.root):
            clock.now.return_value=self.stamp.replace(tzinfo=api.BEIJING,microsecond=123456)
            conn=gateway.return_value
            reply=conn.getresponse.return_value
            reply.status=200
            reply.getheader.side_effect=lambda key,default=None:default
            reply.read.return_value=json.dumps(wire).encode()
            for method,page in ((probe.HEAD,'0'),(probe.DETAIL,0)):
                for today,start,end in ((False,'2025-12-02 00:00:00','2025-12-02 23:59:59'),
                                        (True,'2026-01-02 00:00:00','2026-01-02 09:04:03')):
                    self.assertEqual(api.invoice_edge(method,self.app,today_only=today),(start,end,wire))
                    self.assertIsNone(api._invoice_edge.get())
                    self.assertEqual(clock.now.call_args.args,(api.BEIJING,))
                    gateway.assert_called_with(20)
                    reply.read.assert_called_with(2_000_001)
                    params=parse_qs(conn.request.call_args.kwargs['body'].decode('ascii'))
                    self.assertEqual(params['method'],[method])
                    sent=json.loads(params['bizcontent'][0])
                    self.assertEqual(sent,dict(startInvoiceDate=start,endInvoiceDate=end,pageNum=page,pageSize=50))
                    # Once the helper returns, even this exact request cannot be replayed
                    # through the ordinary first-page method.
                    with self.assertRaises(ValueError):
                        api._send_read(method,sent,self.app,20,2_000_000)
            self.assertEqual(conn.request.call_count,4)
            self.assertEqual(jky_budget.budget(self.root)['known'],4)

    def test_invoice_edge_fails_closed_restores_context_and_obeys_budget(self):
        with self.assertRaises(ValueError):
            api.invoice_edge(probe.HEAD,self.app,today_only=True)
        with api.local_budget(jky_budget,self.root):
            for method,flag in ((api.SALES,True),(probe.HEAD,1),(probe.DETAIL,None),
                                (probe.HEAD,'today'),('unknown.method',False)):
                with self.assertRaises(ValueError):
                    api.invoice_edge(method,self.app,today_only=flag)
            self.assertFalse(list(self.root.iterdir()))
            with patch.object(api,'gateway',side_effect=TimeoutError('private')) as gateway:
                with self.assertRaises(OSError):
                    api.invoice_edge(probe.HEAD,self.app,today_only=False)
                self.assertIsNone(api._invoice_edge.get())
                self.assertEqual(jky_budget.budget(self.root)['known'],1)
                with redirect_stderr(StringIO()):
                    jky_budget.budget(self.root,action='stop')
                with self.assertRaises(jky_budget.Exhausted):
                    api.invoice_edge(probe.DETAIL,self.app,today_only=True)
                self.assertIsNone(api._invoice_edge.get())
                self.assertEqual(gateway.call_count,1)
        self.assertIsNone(api._meter.get())
        self.assertFalse(self.path.exists())


if __name__=='__main__':
    unittest.main()
