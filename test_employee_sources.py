"""Local-only individual read tests. No real data, external calls, or credentials."""
from contextlib import redirect_stderr,redirect_stdout
from io import StringIO
import json
import os
import unittest
from unittest.mock import Mock,patch
from urllib.parse import urlencode

import employee_sources as src
import test_ad_monitor as ads
import test_collection_desk as pool
import test_business_desks as desks
import trade

USER='internal-test'
TOKEN='private-csrf'
ACCOUNT=ads.AID
ARGS=dict(account=ACCOUNT,day=ads.DAY)
CLIENT='测试客户'
CONFIG=(set(src.TOOLS),{ACCOUNT},{CLIENT},USER)
ACTOR=dict(authenticated=True,username=USER,csrf=TOKEN,ad_scoped=False,demo=False,ai_reader=False,
           today=ads.DAY,role='admin',agent_feed=True,desk_access=[src.MONITOR,src.COLLECTION])


def rpc(client,method,params=None):
    return src.rpc(dict(jsonrpc='2.0',id=1,method=method,params=params or {}),client,CONFIG,TOKEN)


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.client=Mock()
        self.client.request.return_value=ACTOR

    def test_offline_catalog_and_disabled_by_default(self):
        with patch.dict(os.environ,{},clear=True),patch.object(src,'Client') as make,redirect_stdout(StringIO()) as log,redirect_stderr(StringIO()):
            self.assertEqual(src.main(['catalog']),0)
            tools=json.loads(log.getvalue())
            self.assertEqual({t['name'] for t in tools},src.TOOLS.keys())
            self.assertTrue(all(t['annotations']['readOnlyHint'] and not t['inputSchema']['additionalProperties'] for t in tools))
            self.assertNotEqual(src.main(['stdio']),0)
            make.assert_not_called()
        with patch.dict(os.environ,dict(ERP_EMPLOYEE_TOOLS='my_receivables',ERP_EMPLOYEE_CLIENTS='["*"]',
                                       ERP_EMPLOYEE_USER=USER),clear=True):
            with self.assertRaises(ValueError):
                src.configuration()

    def test_machine_shared_demo_switched_disabled_scoped_and_non_admin_denied(self):
        for diff in [dict(demo=True),dict(authenticated=False),dict(username='preview'),dict(ad_scoped=True),
                     dict(ai_reader=True),dict(username='other'),dict(role='customer'),dict(csrf='changed'),
                     dict(desk_access=[]),dict(role='operations'),dict(role='finance'),dict(role='viewer'),
                     dict(agent_feed=False)]:
            client=Mock()
            client.request.return_value=dict(ACTOR,**diff)
            result=rpc(client,'tools/call',dict(name='account_splits',arguments=ARGS))
            self.assertIn('error',result)
            client.request.assert_called_once_with('/api/session')
        with patch.dict(os.environ,dict(ERP_EMPLOYEE_TOOLS='account_alert',ERP_EMPLOYEE_ACCOUNTS=json.dumps([ACCOUNT]),
                                       ERP_EMPLOYEE_USER='preview'),clear=True):
            with self.assertRaises(ValueError):
                src.configuration()

    def test_validate_before_session_and_unknown_params_no_writes(self):
        for name,args in [('account_alert',dict(ARGS,account=ads.BID)),('account_alert',dict(ARGS,day='2026-02-30')),
                          ('account_alert',dict(ARGS,offset=0)),('account_splits',dict(ARGS,offset=True)),
                          ('my_receivables',dict(client=CLIENT,filter='all')),('my_receivables',dict(client='other')),
                          ('account_alert',dict(ARGS,api_key='private')),('claim',dict(client=CLIENT)),
                          ('my_receivables',dict(client=CLIENT,offset=33)),('account_alert',dict(ARGS,path='/api/anything'))]:
            result=rpc(self.client,'tools/call',dict(name=name,arguments=args))
            self.assertIn('error',result)
            self.assertNotIn('private',str(result))
        self.client.request.assert_not_called()

    def test_stdio_limits_notifications_role_change_and_sanitized_failures(self):
        self.client.request.side_effect=[ACTOR,dict(ACTOR,role='operations',agent_feed=False),OSError('private')]
        call=dict(jsonrpc='2.0',method='tools/call',params=dict(name='account_alert',arguments=ARGS))
        lines=[json.dumps(call),json.dumps(dict(call,method='tools/list',id=1)),json.dumps(dict(call,id=2)),
               json.dumps(dict(call,id=3)),'{"id":1,"id":2}','x'*8500]
        with patch('sys.stdin',StringIO('\n'.join(lines))),redirect_stdout(StringIO()) as out:
            src.stdio(self.client,CONFIG,TOKEN)
        self.assertNotIn('private',out.getvalue())
        result=[json.loads(s) for s in out.getvalue().splitlines()]
        self.assertEqual(len(result),5)
        self.assertEqual(len(result[0]['result']['tools']),3)
        self.assertTrue(all('error' in r for r in result[1:]))
        self.assertEqual(self.client.request.call_count,3)

    def test_actual_monitor_contract_no_evidence_relay(self):
        fixture=ads.AdMonitorTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.write(ads.balance())
        report=fixture.report(ads.ADMIN)
        self.client.request.side_effect=[ACTOR,report]
        result=src.query(self.client,CONFIG,TOKEN,'account_alert',ARGS)
        self.assertTrue(result['alert'])
        self.assertEqual(result['balance_cents'],19999999)
        self.assertEqual(result['threshold_cents'],20000000)
        self.client.request.assert_called_with(src.MONITOR,query={'kind':'monitor','day':ads.DAY},
                                              headers={'X-CSRF-Token':TOKEN})
        for key in ('reference','独立账户后台日结单','customer','name','advertiser_id',TOKEN):
            self.assertNotIn(key,str(result))
        self.assertIsNone(src._alert(report,ads.BID,ads.DAY)['alert'])
        report['rows'][0]['balance_cents']=20000000
        with self.assertRaises(ValueError):
            src._alert(report,ACCOUNT,ads.DAY)

    def test_actual_split_contract_only_selected_account_amount(self):
        fixture=pool.CollectionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.post(pool.ADMIN,**pool.SPLIT)
        aid='9007199254740993'
        page=fixture.read(view='split',date=pool.DAY,history_day=pool.DAY,account=aid)
        self.client.request.side_effect=[dict(ACTOR,today=pool.DAY),page]
        result=src.query(self.client,(set(src.TOOLS),{aid},set(),USER),TOKEN,'account_splits',
                         dict(account=aid,day=pool.DAY))
        self.assertEqual(result['rows'],[dict(allocated_cents=765)])
        for key in ('E-1','微信','凭证','代付企业','收款方','乙公司','甲公司',aid,'888','123'):
            self.assertNotIn(key,str(result))
        page['history'][0]['amount']-=1
        with self.assertRaises(ValueError):
            src._splits(page,aid,pool.DAY,0)

    def test_real_employee_http_assignment_uses_session_and_filter_mine(self):
        fixture=desks.Desks()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with fixture.db:
            trade.seed(fixture.db)
            fixture.db.execute("INSERT INTO erp_users SELECT 4,'claimant',password_hash,'editor' FROM erp_users WHERE id=2")
        http=fixture.login('claimant')
        row=http.call(src.COLLECTION+'?filter=free')['rows'][0]
        http.call(src.COLLECTION,dict(action='claim',item=row['item'],version=row['version']))
        def request(path,query=None,headers=None):
            if path!='/api/session':
                self.assertEqual(headers,{'X-CSRF-Token':http.csrf})
                self.assertEqual(query,dict(client=row['client'],filter='mine',offset=0))
                path+='?'+urlencode(query)
            return http.call(path)
        self.client.request.side_effect=request
        scope=({'my_receivables'},set(),{row['client']},'claimant')
        result=src.query(self.client,scope,http.csrf,'my_receivables',dict(client=row['client']))
        self.assertEqual(result['total'],1)
        self.assertEqual(result['rows'][0]['balance_cents'],row['balance'])
        self.assertEqual(set(result['rows'][0]),{'balance_cents','source','due','state'})
        self.assertNotIn('claimant',str(result))
        self.assertTrue(all(entry['method']=='GET' for entry in http.log[-2:]))
        with fixture.db:
            fixture.db.execute("DELETE FROM erp_sessions WHERE user_id=4")
        with self.assertRaises(ValueError):
            src.query(self.client,scope,http.csrf,'my_receivables',dict(client=row['client']))

    def test_cli_exact_customer_and_no_secrets(self):
        env=dict(ERP_EMPLOYEE_TOOLS='my_receivables',ERP_EMPLOYEE_CLIENTS=json.dumps([CLIENT]),
                 ERP_EMPLOYEE_PASSWORD='private-password',ERP_EMPLOYEE_USER=USER,ERP_URL='https://erp.invalid')
        page=dict(access=dict(sales=True),rows=[],total=0,offset=0,today=ads.DAY)
        with patch.dict(os.environ,env,clear=True),patch.object(src,'Client') as make,redirect_stdout(StringIO()) as log:
            fake=make.return_value
            fake.session.return_value.__enter__.return_value=ACTOR
            fake.request.side_effect=[ACTOR,page]
            self.assertEqual(src.main(['my_receivables','--client',CLIENT]),0)
            self.assertEqual(json.loads(log.getvalue())['total'],0)
            self.assertNotIn('private',log.getvalue())
            fake.session.return_value.__exit__.assert_called_once()
