"""In-process WSGI, private socket and synthetic Feishu responses only."""
import io
import json
import os
from pathlib import Path
import socket
import threading
import unittest
from unittest.mock import Mock, patch
import uuid

import employee_feishu as link
import employee_delivery as delivery
import employee_managed as managed
import feishu_sso as sso
import server
import test_employee_feishu as fx


class Managed(unittest.TestCase):
    new_session = fx.Pairing.new_session
    phone = fx.Pairing.phone
    manage = fx.Pairing.manage
    scan_ok = fx.Pairing.scan_ok
    start = fx.Pairing.start
    bind = fx.Pairing.bind

    def setUp(self):
        fx.Pairing.setUp(self)
        with self.db:
            self.new_session('owner', 1)
        folder = Path(os.environ['ERP_DB']).parent
        self.state = folder / 'app.json'
        state = patch.object(managed, 'STATE', self.state)
        state.start()
        self.addCleanup(state.stop)
        sock = str(folder / 'managed.sock')
        def rpc(path, data):
            self.assertEqual(path, sock)
            left, right = socket.socketpair()
            def serve():
                with right:
                    managed.Request(right, 'local', None)
            thread = threading.Thread(target=serve,daemon=True)
            thread.start()
            with left:
                left.settimeout(3)
                left.sendall(delivery._bytes(data))
                left.shutdown(socket.SHUT_WR)
                with left.makefile('rb') as f:
                    result = json.loads(f.read())
            thread.join(3)
            return result
        mock = patch.object(delivery,'_rpc',side_effect=rpc)
        mock.start()
        self.addCleanup(mock.stop)
        os.environ.update(ERP_EMPLOYEE_MANAGED='1', ERP_EMPLOYEE_FEISHU_SOCKET=sock,
                          ERP_EMPLOYEE_FEISHU_SEND='1', ERP_EMPLOYEE_REPORTS='1')
        self.params = dict(action='configure', confirm=True,
                           app_id=fx.APP, app_secret='mock-application-secret')
        self.display_name = '小破熊测试企业'
        self.responses = [dict(tenant_access_token='mock-bearer'),
            dict(data=dict(tenant=dict(tenant_key=fx.TENANT, name=self.display_name))),
            dict(bot=dict(activate_status=2, open_id='ou_bot'))]

    def call(self, who='owner', data=None, status=200, origin=fx.ORIGIN):
        raw = json.dumps(data).encode() if data else b''
        env = dict(self.sessions[who], PATH_INFO=link.API, QUERY_STRING='', HTTP_ORIGIN=origin,
                   HTTP_X_CSRF_TOKEN=who+'-csrf', REQUEST_METHOD='POST' if data else 'GET',
                   CONTENT_TYPE='application/json', CONTENT_LENGTH=str(len(raw)))
        env['wsgi.input'] = io.BytesIO(raw)
        start = Mock()
        content = b''.join(server.application(env, start))
        self.assertEqual(int(start.call_args.args[0][:3]),status,content)
        self.assertNotIn(self.params['app_secret'].encode(),content)
        self.assertNotIn(b'mock-bearer',content)
        return json.loads(content)

    def test_writes_only_after_verified_admin_and_tenant(self):
        self.assertTrue(self.call()['setup']['managed'])
        self.assertNotIn('managed',self.call('alice')['setup'])
        self.assertFalse(self.call('alice')['enabled'])
        self.call('alice',self.params,403)
        self.call('preview',self.params,403)
        self.call(data=self.params,origin='',status=403)
        self.call(data=dict(self.params,confirm=False),status=400)
        for response in ([sso.Denied(502,'example')],self.responses[:1]+[{}],
                         self.responses[:2]+[dict(bot=dict(activate_status=1))]):
            with patch.object(sso,'_request',side_effect=response):
                self.call(data=self.params,status=400)
        for bad in (dict(app_id=''), dict(app_secret=' '), dict(tenant_key=fx.TENANT)):
            self.call(data=dict(self.params, **bad), status=400)
        with patch.dict(os.environ, ERP_EMPLOYEE_EXCLUDED_APP=fx.APP):
            self.call(data=self.params, status=400)
        self.tls.assert_not_called()
        self.assertFalse(self.state.exists())
        with patch.object(sso,'_request',side_effect=self.responses) as provider:
            reply = self.call(data=self.params)
            self.assertEqual(reply['setup']['company'], self.display_name)
            self.call(data=self.params,status=409)
            self.assertEqual(provider.call_count,3)
        self.assertEqual(self.state.stat().st_mode & 0o777,0o600)
        self.assertNotIn(self.params['app_secret'],str(link._config()))
        self.assertNotIn(self.params['app_secret'],'\n'.join(self.db.iterdump()))
        self.assertNotIn('company',self.call('alice')['setup'])
        self.assertEqual(self.bind()['open_id'],fx.IDENTITY['open_id'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM period_subscriptions').fetchone()[0],0)

    def test_legacy_name_cannot_choose_the_tenant_or_override_its_display_name(self):
        tenant = self.responses[1]['data']['tenant']
        tenant.update(name='用户123的组织', tenant_tag=2)
        with patch.dict(os.environ, ERP_EMPLOYEE_FEISHU_COMPANY='过去指定的名称',
                        ERP_EMPLOYEE_FEISHU_TENANT_KEY=''):
            self.assertEqual(self.call()['setup']['company'], '')
            with patch.object(sso, '_request', side_effect=self.responses):
                reply = self.call(data=dict(self.params, company='浏览器缓存的旧名称'))
        self.assertEqual(reply['setup']['company'], tenant['name'])
        self.assertEqual(link._config()['tenant_key'], fx.TENANT)
        self.assertNotIn('浏览器缓存的旧名称', self.state.read_text())
        self.assertEqual(self.bind()['open_id'], fx.IDENTITY['open_id'])

    def test_pairing_reasons_redact_provider_data(self):
        with patch.object(sso, '_request', side_effect=self.responses):
            self.call(data=self.params)
        for replies, expected in [
                ([sso.Denied(502, 'secret')], '授权码兑换失败'),
                ([{'access_token':'secret'}, sso.Denied(502,'secret')], '读取飞书身份失败'),
                ([{'access_token':'secret'}, {'data':{}}], '未返回完整身份'),
                ([{'access_token':'secret'}, {'data':dict(fx.IDENTITY,tenant_key='other')}], '切换')]:
            with patch.object(sso, '_request', side_effect=replies), self.assertRaises(sso.Denied) as err:
                delivery.exchange('fixture','a'*43)
            self.assertIn(expected, str(err.exception))
            self.assertNotIn('secret', str(err.exception))

    def test_missing_display_name_does_not_block_an_identified_account(self):
        del self.responses[1]['data']['tenant']['name']
        with patch.object(sso, '_request', side_effect=self.responses):
            setup = self.call(data=self.params)['setup']
        self.assertTrue(setup['configured'])
        self.assertEqual(setup['company'], '')
        self.assertEqual(self.bind()['open_id'], fx.IDENTITY['open_id'])

    def test_tenant_identity_is_required_even_when_the_name_matches(self):
        for bad in (None, '', 'invalid key', 'other_tenant'):
            self.responses[1]['data']['tenant']['tenant_key'] = bad
            with patch.object(sso, '_request', side_effect=self.responses) as api:
                self.call(data=dict(self.params, company=self.display_name), status=400)
                self.assertEqual(api.call_count, 2)
            self.assertFalse(self.state.exists())

    def test_existing_employee_link_prevents_setup_even_if_state_is_missing(self):
        with self.db:
            self.db.execute('INSERT INTO employee_feishu_links VALUES(?,?,?,?,?,?,?)',
                            (2, fx.APP, fx.TENANT, 'ou_existing', '员***', 'existing', 1))
        self.call(data=self.params, status=409)
        self.call(data=dict(action='setup_start', confirm=True), status=409)
        self.assertFalse(self.state.exists())
        self.tls.assert_not_called()

    def test_relay_uses_verified_app_and_personal_recipient(self):
        with patch.object(sso,'_request',side_effect=self.responses):
            self.call(data=self.params)
        event=str(uuid.uuid4())
        payload=dict(action='send',open_id='ou_example',event_id=event,
                     card=dict(schema='2.0',config=dict(enable_forward=False),body=dict(elements=[])))
        with patch.object(sso,'_request',side_effect=[self.responses[0],dict(data=dict(message_id='om_test'))]) as api:
            self.assertEqual(delivery._call(dict(payload,open_id='oc_chat'))['status'],'unknown')
            self.assertEqual(delivery._call(payload)['status'],'accepted')
            method,path,headers,raw = api.call_args.args
            self.assertEqual((method,path),('POST','/open-apis/im/v1/messages?receive_id_type=open_id'))
            self.assertEqual(json.loads(raw)['uuid'],event)
            self.assertEqual(json.loads(raw)['receive_id'],'ou_example')
            self.assertEqual(api.call_count,2)
