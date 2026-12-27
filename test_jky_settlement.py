"""Offline tests. Fixtures are fabricated and contain no credential or business data."""
import datetime as dt
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import jackyun_api as api
import jky_financial as fin
import jky_settlement as settle
import erp_sources

CONFIG = dict(companyId='11', payable='20', sales='18')
NOW = dt.datetime(2026, 2, 15, 10, 30, 0)


def response(rows, **kw):
    return dict(code='200',result=dict(data=dict(tradeSettleOrderDtoList=rows,**kw)))


def document(no='S1', order='JY01', **header):
    data = dict(settleNo=no, companyId='11', settleStatus='2010', settleFee='12.34',
                chargeCurrencyCode='CNY', gmtCreate='2026-02-14 16:30:19', auditTime='2026-02-14 20:01:30',
                settleTime='2026-02-14 19:00:00', auditor='must-discard', remark='must-discard')
    data.update(header)
    return dict(tradeNo=order, settleNo=no, tradeSettleOrder=data,
                tradeSettleOrderFin={'docCreateDate':'2026-02-15 00:01:02'},
                tradeSettleOrderDetailArr=[{'sourceTradeNo':'WEB-ORDER'}],
                tradeSettleOrderCustomer={'email':'must-discard'})


def listen(*last):
    """Only the final unarchived slice has data, and each extra payload needs a cursor."""
    def fetch(method,params):
        if method != api.SETTLEMENT:
            raise AssertionError()
        api._check_scope(method,params)
        if params['gmtCreatedEnd'] >= '2026-02-14' and params['hasQueryHistory'] == 0:
            return last[int(params.get('scrollId','0'))]
        return response([])
    return Mock(side_effect=fetch)


class Local(unittest.TestCase):
    def setUp(self):
        dir = tempfile.TemporaryDirectory()
        self.addCleanup(dir.cleanup)
        self.file = Path(dir.name)/'snapshot'
        p=patch.object(fin,'_now',return_value=NOW)
        self.now=p.start()
        self.addCleanup(p.stop)


class SettlementTests(Local):
    def read(self,**query):
        return settle.read(self.file,query)

    def update(self,*pages):
        return settle.refresh(self.file,CONFIG,listen(*pages))

    def test_no_configuration_empty_no_total_and_explicit_zero_are_distinct(self):
        self.assertEqual(self.read()['state'],'unconfigured')
        self.assertIsNone(self.read()['total'])
        fetch=Mock(return_value=response([]))
        self.assertEqual(settle.refresh(self.file,CONFIG,fetch),0)
        self.assertEqual(fetch.call_count,12)
        windows=[call.args[1] for call in fetch.call_args_list]
        self.assertEqual([w['hasQueryHistory'] for w in windows],[0,1]*6)
        self.assertEqual(windows[0]['gmtCreatedBegin'],'2026-01-05 00:00:00')
        self.assertEqual(windows[-1]['gmtCreatedEnd'],'2026-02-15 10:30:00')
        for first,last in zip(windows[::2],windows[2::2]):
            self.assertEqual(fin._time(first['gmtCreatedEnd'])+settle.SECOND,fin._time(last['gmtCreatedBegin']))
        for params in windows:
            self.assertIn('tradeSettleOrder.companyId',json.loads(params['cols']))
            self.assertNotIn('Customer',params['cols'])
            self.assertEqual(params['detailCols'],'["sourceTradeNo"]')
        self.assertFalse(self.read()['explicit_total'])
        self.assertEqual(self.read()['total'],0)
        self.assertEqual(self.read()['state'],'ready')
        settle.refresh(self.file,CONFIG,Mock(return_value=response([],total=0)))
        self.assertTrue(self.read()['explicit_total'])

    def test_gateway_empty_scroll_with_null_pagination_is_an_uncounted_observation(self):
        empty=dict(code=200,msg='',subCode='',result=dict(
            pageInfo=None,desensitizationItem=[],noPrivilegeItem=None,
            data=dict(tradeSettleOrderDtoList=[],scrollId=None)))
        fetch=Mock(return_value=empty)
        self.assertEqual(settle.refresh(self.file,CONFIG,fetch),0)
        self.assertEqual(fetch.call_count,12)
        view=self.read()
        self.assertEqual((view['state'],view['total'],view['explicit_total']),('ready',0,False))
        # A final empty scroll can close an uncounted stream, but it cannot
        # satisfy a promised second row after a single-record page.
        self.assertEqual(self.update(response([document()],scrollId='1'),empty),1)
        self.assertFalse(self.read()['explicit_total'])
        self.assertEqual(self.update(response([document()],scrollId='1',total=2),empty),'validation')
        self.assertEqual(self.update(response([document()],scrollId='1',hasMore=True),empty),'validation')
        self.assertEqual(self.update(empty),'coverage_lost')
        self.assertEqual(self.read()['total'],1)

    def test_gateway_null_page_cannot_hide_restrictions_or_an_incomplete_export(self):
        r=dict(pageInfo=None,desensitizationItem=[],noPrivilegeItem=None,
               data=dict(tradeSettleOrderDtoList=[],scrollId=None))
        empty=dict(code=200,msg='',subCode='',result=r)
        self.assertEqual(self.update(response([document()])),1)
        prior=self.read()['rows']
        cases=[dict(empty,code=403),dict(empty,msg='超出可查询范围'),
               dict(empty,subCode='0130020806'),dict(empty,success=False),dict(empty,pageInfo=None),
               dict(empty,pageInfo=dict(error='redacted')),response([],scrollId='1')]
        for bad in (dict(pageInfo=False),dict(pageInfo=[]),dict(noPrivilegeItem=['tradeNo']),
                    dict(desensitizationItem=['settleNo']),dict(success=False),dict(isSuccess=False),
                    dict(isMasked=True),dict(permissionDenied=True),dict(msg='查询失败'),
                    dict(code=403),dict(subCode='error'),dict(errorCode='denied'),dict(hasMore=True),
                    dict(hasNext='unknown'),dict(total=1),dict(truncated=True),dict(data=None)):
            cases.append(dict(empty,result=dict(r,**bad)))
        for bad in (dict(tradeSettleOrderDtoList=None),dict(tradeSettleOrderDtoList=[document()]),
                    dict(scrollId='2'),dict(pageInfo=None),dict(hasError=True),dict(hasNext='1'),
                    dict(totalResults=1),dict(desensitized=True),dict(partial=True)):
            cases.append(dict(empty,result=dict(r,data=dict(r['data'],**bad))))
        for index,page in enumerate(cases):
            with self.subTest(case=index):
                self.assertEqual(self.update(page),'validation')
                self.assertEqual(self.read()['rows'],prior)
                self.assertEqual(self.read()['state'],'stale')

    def test_exact_multitrade_status_projection_and_no_double_count(self):
        rows=[document(order='["JY01","JY02"]', mainTradeNo='JY01'),
              document('S2','JY010',settleStatus=5010,settleFee='-0.12'),
              document('S3',None,settleStatus=1010,settleFee=None,auditTime=None),
              document('S4','JY04',chargeCurrencyCode=None)]
        self.assertEqual(self.update(response(rows)),4)
        page=self.read(order_no='JY01')
        self.assertEqual((page['source_total'],page['total'],page['unlinked_total']),(4,1,1))
        self.assertEqual(page['rows'][0],dict(settle_no='S1',order_nos=['JY01','JY02'],status='已审核',
                         amount_cents=1234,created_at='2026-02-14 16:30:19',settled_at='2026-02-14 19:00:00',
                         audited_at='2026-02-14 20:01:30',document_at='2026-02-15 00:01:02'))
        self.assertEqual(self.read(order_no='JY02')['rows'],page['rows'])
        self.assertEqual(self.read(order_no='JY010')['rows'][0]['amount_cents'],-12)
        self.assertEqual(self.read(order_no='JY010')['rows'][0]['status'],'已取消')
        self.assertIsNone(self.read(order_no='JY04')['rows'][0]['amount_cents'])
        self.assertEqual(self.read(order_no='WEB-ORDER')['total'],0)
        for secret in ('must-discard','WEB-ORDER','tradeSettleOrderCustomer'):
            self.assertNotIn(secret,self.file.read_text())

    def test_cursor_followed_even_on_short_page_local_paging_and_freshness(self):
        batch=[document('S'+str(i),order='T') for i in range(1,26)]
        fetch=listen(response(batch,scrollId='1'),response([document('S26','T')]))
        self.assertEqual(settle.refresh(self.file,CONFIG,fetch),26)
        self.assertEqual(fetch.call_count,13)
        self.assertEqual(self.read(order_no='T')['next_offset'],25)
        self.assertEqual(len(self.read(order_no='T',offset='25')['rows']),1)
        self.now.return_value+=dt.timedelta(hours=25)
        self.assertEqual(self.read()['state'],'stale')

    def test_missing_pages_foreign_company_repeated_cursor_and_invalid_money_preserve_prior(self):
        self.update(response([document()]))
        before=self.read()
        for series in [
            (dict(code=200,result={'data':{}}),),
            (response([document(companyId='22')]),),
            (response([document(chargeCurrencyCode='USD')]),),
            (response([document(settleFee='0.001')]),),
            (response([document(settleStatus=6010)]),),
            (response([document(gmtCreate='2026-02-16 04:10:00')]),),
            (response([document(),document()]),),
            (response([document()],total=2),),
            (response([],total=1),),
            (response([document()],scrollId='1'),response([document('S2')],scrollId='1')),
            (response([document(str(i)) for i in range(200)]),),
        ]:
            self.assertEqual(self.update(*series),'validation')
            self.assertEqual(self.read()['rows'],before['rows'])
            self.assertEqual(self.read()['state'],'stale')
        self.assertEqual(self.update(response([])),'coverage_lost')
        self.assertEqual(self.read()['rows'],before['rows'])
        self.assertEqual(settle.refresh(self.file,CONFIG,Mock(side_effect=OSError('must-discard'))),'upstream')
        self.assertEqual(self.read()['end'],before['end'])
        self.assertNotIn('must-discard',self.file.read_text())
        with self.assertRaises(ValueError):
            settle.refresh(self.file,dict(CONFIG,companyId=2),listen(response([])))

    def test_incomplete_or_restricted_page_cannot_publish_zero_documents(self):
        for page in (response([], hasNext=True),
                     response([], pageInfo={'hasMore':'1'}),
                     response([], pageInfo={'total':1}),
                     response([], noPrivilegeItem=['tradeNo']),
                     response([document()], desensitizationItem=['tradeNo']),
                     response([document()], hasMore=True, total=1, scrollId='1'),
                     response([document()], hasNext=True)):
            with self.subTest(keys=list(page['result']['data'])):
                self.assertEqual(self.update(page),'validation')
                self.assertIsNone(self.read()['total'])
        self.assertEqual(self.update(response([document()],hasNext=True,scrollId='1'),
                                     response([document('S2')],hasNext=False)),2)

    def test_call_budget_expiry_and_unavailable(self):
        fetch=listen(response([]))
        self.assertEqual(settle.refresh(self.file,CONFIG,fetch,max_calls=4),'budget')
        fetch.assert_not_called()
        self.assertIsNone(self.read()['total'])
        cfg=self.file.with_suffix('.cfg')
        cfg.write_text(json.dumps(CONFIG))
        args=SimpleNamespace(config=cfg,output=self.file,until='2026-02-15 10:29:59',max_calls=12)
        with patch.object(api,'call') as call,patch('builtins.print'):
            self.assertEqual(settle.run(args),1)
            call.assert_not_called()
        self.assertEqual(self.read()['sync_error'],'expired')
        self.assertEqual(self.read()['state'],'error')

    def test_invalid_request_and_corrupted_file_fail_closed(self):
        self.update(response([document()]))
        for query in ({'order_no':''},{'order_no':'JY1,JY2'},{'order_no':True},{'offset':-1},
                      {'source':'external'},{'view':'other'},{'q':'free text'}):
            with self.assertRaises(ValueError):
                self.read(**query)
        data=json.loads(self.file.read_text())
        data['source']['rows'][0]['phone']='must-discard'
        self.file.write_text(json.dumps(data))
        self.assertEqual(self.read()['state'],'error')
        self.assertNotIn('must-discard',str(self.read()))
        params=dict(cols=settle.COLS, detailCols=settle.DETAIL, hasQueryHistory=1,pageSize=200,
                    gmtCreatedBegin='2026-02-11 00:00:00',gmtCreatedEnd='2026-02-15 10:30:00')
        api._check_scope(api.SETTLEMENT,params)
        for extras in [{'cols':'*'},{'pageIndex':0},{'pageSize':201},{'gmtCreatedBegin':'2025-02-01 00:00:00'},
                       {'detailCols':'["goodsNo"]'},{'scrollId':''},{'hasQueryHistory':True}]:
            with self.assertRaises(ValueError):
                api._check_scope(api.SETTLEMENT,dict(params,**extras))


class MatchedBalanceTests(Local):
    def fetch(self,method,params):
        api._check_scope(method,params)
        if method==api.CONTACTS:
            return dict(code=200,result=dict(data=[
                dict(id='901',role=params['role'],companyInfoList=[{'companyld':'11'}],phone='must-discard'),
                dict(id='902',role=params['role'],companyInfoList=[{'companyId':'22'}]),
                dict(id='903',role=params['role'],companyInfoList=[{'companyId':'11'}])],total=3))
        if method==fin.METHODS['customer_balance']:
            self.assertEqual(params['companyIds'],'11')
            self.assertEqual(params['unitIdsStr'],'901,903')
            row=dict(companyId='11',companyName='公司',unitId='901',unitName='往来单位',
                     fc_code='CNY',endPeriodBalance='14.30',availableBalance=None)
            return dict(code=200,result=dict(data=[row],total=1))
        return dict(code=200,result=dict(data=[],total=0))

    def read(self,kind='customer_balance'):
        return fin.read(self.file,dict(kind=kind))

    def test_verified_company_roles_no_contact_ids_returned(self):
        fetch=Mock(side_effect=self.fetch)
        self.assertEqual(fin.refresh_current(self.file,CONFIG,fetch,balance_units=True),
                         dict(customer_balance=1,supplier_balance=1,payable=0,sales=0))
        self.assertEqual([c.args[1]['role'] for c in fetch.call_args_list if c.args[0]==api.CONTACTS],['1','2'])
        page=self.read()
        self.assertEqual(page['unit_scope'],dict(requested=2,returned=1))
        self.assertEqual(page['rows'][0]['amount_cents'],1430)
        self.assertNotIn('unit_scope',self.read('sales'))
        for private in ['must-discard','901','902','903','unitIdsStr']:
            self.assertNotIn(private,self.file.read_text())
        client=Mock()
        client.request.return_value=page
        self.assertEqual(erp_sources.documents(client,{'kind':'customer_balance'},'往来',0)['unit_scope'],
                         dict(requested=2,returned=1))

    def test_unsubscribed_short_circuit_and_retain_old(self):
        fin.refresh_current(self.file,CONFIG,self.fetch,balance_units=True)
        before=self.read()
        def no_subscription(method,p):
            if method==api.CONTACTS:
                raise api.UnitsUnsubscribedError('must-discard')
            return self.fetch(method,p)
        self.now.return_value+=dt.timedelta(hours=1)
        fetch=Mock(side_effect=no_subscription)
        result=fin.refresh_current(self.file,CONFIG,fetch,balance_units=True)
        self.assertEqual(result,dict(customer_balance='units_unsubscribed',supplier_balance='units_unsubscribed',
                                     payable=0,sales=0))
        self.assertEqual(fetch.call_count,3)
        self.assertEqual(self.read()['rows'],before['rows'])
        self.assertEqual(self.read()['observed_at'],before['observed_at'])
        self.assertEqual(self.read()['sync_error'],'units_unsubscribed')
        self.assertNotIn('must-discard',self.file.read_text())
        with patch('http.client.HTTPSConnection') as http:
            response=http.return_value.getresponse.return_value
            response.status=200
            response.getheader.side_effect=lambda name, default=None:default
            response.read.return_value=b'{"code":500,"subCode":"0130020310","msg":"private"}'
            with self.assertRaises(api.UnitsUnsubscribedError):
                api.call(api.CONTACTS,dict(role='1',pageSize=50,pageIndex=0),dict(app_key='test',app_secret='test'))

    def test_mismatched_unit_or_company_invalid(self):
        for field in ('role','company','unit'):
            def bad(method,p):
                result=self.fetch(method,p)
                if method==api.CONTACTS:
                    row=result['result']['data'][0]
                    if field=='role':
                        row['role']='4'
                    if field=='company':
                        row['companyInfoList'][0]['companyId']='22'
                if field=='unit' and method==fin.METHODS['customer_balance']:
                    result['result']['data'][0]['unitId']='902'
                return result
            result=fin.refresh_current(self.file,CONFIG,bad,balance_units=True)
            self.assertEqual(result['customer_balance'],'validation')
            self.assertEqual(result['supplier_balance'],'validation')
            self.assertIsNone(self.read()['total'])

    def test_budget_never_exceeded_and_original_bills_not_starved(self):
        fetch=Mock(side_effect=self.fetch)
        with patch.object(fin,'MAX_CALLS',3):
            result=fin.refresh_current(self.file,CONFIG,fetch,balance_units=True)
            self.assertEqual(result,dict(customer_balance='pending',supplier_balance='pending',payable=0,sales=0))
            self.assertEqual(fetch.call_count,3)
            self.assertIsNone(self.read()['total'])
            self.assertFalse(self.file.with_name('.snapshot.pending').exists())
            fetch.reset_mock()
            result=fin.refresh_current(self.file,CONFIG,fetch,balance_units=True)
            self.assertEqual(fetch.call_count,3)
            self.assertEqual(self.read()['unit_scope'],dict(requested=2,returned=1))
            self.assertEqual(result['supplier_balance'],'pending')
