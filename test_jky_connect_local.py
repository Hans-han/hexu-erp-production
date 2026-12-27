"""Exercise only the local reader and virtual credentials, with no network calls."""
import json
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch
from qa import connect_jackyun as agent
from test_jky_order_audit import SAMPLE,ORDER,payload


class LocalConnect(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.cli=self.base/'jky-cli'
        self.cli.touch(mode=0o700)
        (self.base/'order_sample.json').write_text(json.dumps(SAMPLE))
        (self.base/'order_sample.json').chmod(0o600)
        self.out=self.base/'order_audit.json'
        self.out.write_text('previous')
        patcher=patch.multiple(agent,ROOT=self.base,CLI=self.cli)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_auth_keeps_previous_data(self):
        response=CompletedProcess([],1,b'',b'Error: '+ '未找到 appkey/appsecret'.encode())
        with patch('subprocess.run',return_value=response),self.assertRaises(agent.MissingAuthorization):
            agent.refresh()
        self.assertEqual(self.out.read_text(),'previous')
        self.assertEqual(len(list(self.base.glob('*.json'))),2)

    def test_configured_cli_read_only(self):
        calls=[]
        def invoke(method,params):
            calls.append(method)
            self.assertIn(method,agent.ALLOWED)
            if method==agent.audit.api.SALES:
                return payload(dict(trades=[ORDER]))
            return dict(code=0,subCode='0130020310')
        with patch.object(agent,'call',side_effect=invoke):
            r=agent.refresh()
        self.assertEqual(calls.count(agent.audit.api.SALES),1)
        self.assertEqual(r['via'],'local-cli')
        self.assertEqual(len(r['rows']),1)
        self.assertTrue(r['rows'][0]['amount_checked'])
        self.assertNotIn('private',self.out.read_text())
        self.assertEqual(self.out.stat().st_mode & 0o077,0)

    def test_wrong_authorized_tenant_cannot_overwrite(self):
        with patch.object(agent,'call',return_value=payload(dict(trades=[dict(ORDER,tradeId=42)]))), self.assertRaises(ValueError):
            agent.refresh()
        self.assertEqual(self.out.read_text(),'previous')

    def test_query_files_private_and_no_write_methods(self):
        paths=[]
        def invoke(cmd,**kwargs):
            self.assertNotIn('PRIVATE-ORDER',str(cmd))
            path=Path(cmd[-1])
            paths.append(path)
            self.assertEqual(path.stat().st_mode & 0o077,0)
            return CompletedProcess(cmd,0,b'{"code":200}',b'')
        with patch('subprocess.run',side_effect=invoke) as proc:
            self.assertEqual(agent.call(agent.audit.api.SALES,{'tradeNo':'PRIVATE-ORDER'}),{'code':200})
            for method in ('oms.customerQuotation.add','erp.salesgoodsskuprice.create'):
                with self.assertRaises(ValueError):
                    agent.call(method,{})
            proc.assert_called_once()
        self.assertFalse(paths[0].exists())


    def five(self):
        orders=[]
        rows=[]
        for n in range(5):
            number='LOCAL-00'+str(n)
            order=dict(ORDER,tradeNo=number,tradeId=100+n)
            orders.append(order)
            identity=agent.audit.source_key(agent.audit.api.SALES,str(100+n),'456')
            rows.append(dict(SAMPLE['rows'][0],order_no=number,line_id=identity))
        (self.base/'order_sample.json').write_text(json.dumps(dict(SAMPLE,rows=rows)))
        return orders

    def test_native_fixed_scope_no_sensitive_result(self):
        orders=self.five()
        calls=[]
        def read(method,params,app,timeout,limit):
            self.assertIn(method,agent.ALLOWED)
            calls.append(method)
            if method==agent.audit.api.SALES:
                self.assertEqual(params,agent.audit.orders_request([r['tradeNo'] for r in orders]))
                return payload({'trades':orders})
            if method in (agent.audit.OUT,agent.audit.VENDOR):
                raise agent.audit.api.UnitsUnsubscribedError('ignored')
            return payload({'goodsStockQuantity':[]} if method==agent.audit.api.STOCK else [])
        with patch.object(agent.audit.api,'_send_read',side_effect=read),patch.object(agent,'call') as cli:
            report=agent.mac_refresh(dict(app_key='fake-test',app_secret='no-live-credentials'))
            cli.assert_not_called()
        self.assertEqual(len(report['rows']),5)
        self.assertEqual(report['via'],'local-api')
        self.assertEqual(len(calls),6)
        self.assertEqual(set(calls),agent.ALLOWED)
        self.assertTrue(all(r['amount_checked'] for r in report['rows']))
        self.assertTrue(all(r['cost'] is None and r['supply'] is None for r in report['rows']))
        for v in ('no-live-credentials','fake-test','private'):
            self.assertNotIn(v,self.out.read_text())

    def test_native_wrong_sample_and_no_auth_cannot_replace(self):
        orders=self.five()
        for page in [payload({'trades':orders[:-1]}),dict(code=401),
                     payload({'trades':[dict(r,tradeId=13) for r in orders]}),
                     payload({'trades':orders,'noPrivilegeItem':['sellPrice']})]:
            with patch.object(agent.audit.api,'_send_read',return_value=page) as send,self.assertRaises(ValueError):
                agent.mac_refresh(dict(app_key='fake-test',app_secret='no-live-credentials'))
            send.assert_called_once()
            self.assertEqual(self.out.read_text(),'previous')

    @patch.dict('os.environ',CODEX_NETWORK_PROXY_ACTIVE='0')
    def test_native_preflight_no_business_request(self):
        self.five()
        with patch('http.client.HTTPSConnection') as conn:
            agent.preflight()
            conn.assert_called_once_with('open.jackyun.com',timeout=8)
            conn.return_value.connect.assert_called_once()
            conn.return_value.request.assert_not_called()
            conn.return_value.close.assert_called_once()
        self.assertEqual(self.out.read_text(),'previous')

    def test_native_no_unscoped_query(self):
        with patch.object(agent.audit.api,'_send_read') as send:
            with self.assertRaises(ValueError):
                agent.mac_refresh(dict(app_key='fake-test',app_secret='no-live-credentials'))
            self.five()
            for value in ('*****','',None,'bad value'):
                with self.assertRaises(ValueError):
                    agent.mac_refresh(dict(app_key='fake-test',app_secret=value))
            send.assert_not_called()
