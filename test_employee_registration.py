"""Feishu application QR setup, via real ERP WSGI and the private relay. No outbound I/O."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gzip
import json
import os
from threading import Barrier
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import employee_feishu as links
import employee_managed as worker
import employee_registration as registration
import feishu_sso as sso
import server
import test_employee_feishu as fx
import test_employee_managed as managed


class Enrollment(unittest.TestCase):
    call = managed.Managed.call
    new_session = fx.Pairing.new_session
    start = fx.Pairing.start
    phone = fx.Pairing.phone
    manage = fx.Pairing.manage
    scan_ok = fx.Pairing.scan_ok
    bind = fx.Pairing.bind

    def setUp(self):
        managed.Managed.setUp(self)
        self.clock = 100
        self.flow = registration.Registration()
        for guard in (patch.object(worker, 'REGISTRATION', self.flow),
                      patch.object(registration, 'monotonic', lambda: self.clock)):
            guard.start()
            self.addCleanup(guard.stop)
        self.addCleanup(self.flow._clear)
        self.begin = dict(action='setup_start', confirm=True)
        self.challenge = dict(device_code='private-device-credential',
            verification_uri_complete='https://open.feishu.cn/page/cli?user_code=TEST-CODE',
            interval=5, expires_in=120)
        self.created = dict(client_id=fx.APP, client_secret=self.params['app_secret'],
                            user_info=dict(tenant_brand='feishu', open_id='ou_synthetic_scanner'))
        self.grants = dict(data=dict(app=dict(app_id=fx.APP, redirect_urls=[],
            scopes=[dict(scope='im:message:send_as_bot', token_types=['tenant'])])))
        self.init = dict(supported_auth_methods=['client_secret'])

    def open(self, who='owner'):
        with patch.object(registration, '_post', side_effect=[self.init, self.challenge]):
            info = self.call(who, self.begin)['registration']
        self.assertEqual(info['stage'], 'waiting')
        self.job = dict(action='setup_poll', id=info['id'])
        return info

    def poll(self, delay=5, who='owner'):
        self.clock += delay
        info = self.call(who, self.job)['registration']
        self.assertNotIn('url', info)
        return info

    def authorize(self):
        self.open()
        with patch.object(registration, '_post', return_value=self.created):
            self.assertTrue(self.poll()['scanned'])
        self.assertFalse(self.state.exists())

    def test_full_flow_wire_format_privacy_recheck_and_employee_binding(self):
        responses = [self.init, self.challenge, dict(error='authorization_pending'),
                     self.created] + [dict(r, code=0) for r in self.responses + [self.grants]]
        def connection(host, timeout):
            self.assertLessEqual(timeout, 6)
            client = Mock()
            item = responses.pop(0)
            client.getresponse.return_value.status = 400 if 'error' in item else 200
            client.getresponse.return_value.read.return_value = json.dumps(item).encode()
            calls.append((host, client))
            return client
        calls = []
        self.tls.side_effect = connection
        first = self.call(data=self.begin)['registration']
        self.job = dict(action='setup_poll', id=first['id'])
        self.assertEqual(first['interval'], 5)
        url = urlsplit(first['url'])
        self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'open.feishu.cn', '/page/cli'))
        query = parse_qs(url.query)
        self.assertEqual(query['user_code'], ['TEST-CODE'])
        self.assertEqual(query['createOnly'], ['true'])
        addons = json.loads(gzip.decompress(base64.urlsafe_b64decode(query['addons'][0] + '===')))
        self.assertEqual(addons, {'preset': False, 'scopes': {'tenant': ['tenant:tenant:readonly',
                          'im:message:send_as_bot', 'application:application:self_manage']}})
        self.assertNotIn(self.challenge['device_code'], str(first))
        self.assertFalse(self.poll()['scanned'])
        self.assertTrue(self.poll()['scanned'])
        self.assertFalse(self.state.exists())
        final = self.poll(1)
        self.assertEqual(final['stage'], 'complete')
        self.assertEqual(final['checks'], dict(send=True, redirect=False, upload=False))
        self.assertIsNone(self.flow.job)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.call()['setup']['configured'])
        self.call(data=self.job, status=409)
        self.call(data=self.begin, status=409)
        self.assertEqual(len(calls), 8)
        for (host, client), expected in zip(calls, ('init','begin','poll','poll')):
            self.assertEqual(host, 'accounts.feishu.cn')
            args, kwargs = client.request.call_args
            self.assertEqual(args, ('POST', '/oauth/v1/app/registration'))
            self.assertEqual(kwargs['headers']['Content-Type'], 'application/x-www-form-urlencoded')
            fields = parse_qs(kwargs['body'].decode())
            self.assertEqual(fields['action'], [expected])
            if expected == 'poll':
                self.assertEqual(fields['device_code'], [self.challenge['device_code']])
            if expected == 'begin':
                self.assertEqual(fields['archetype'], ['PersonalAgent'])
                self.assertEqual(fields['auth_method'], ['client_secret'])
        for host, client in calls[4:]:
            self.assertEqual(host, 'open.feishu.cn')
            self.assertNotIn('/im/v1/messages', client.request.call_args.args[1])
        self.assertEqual(calls[-1][1].request.call_args.args[1],
                         '/open-apis/application/v6/applications/me?lang=zh_cn')
        dump = '\n'.join(self.db.iterdump())
        for value in ('TEST-CODE', first['id'], self.challenge['device_code'],
                      self.created['client_secret'], 'ou_synthetic_scanner', 'mock-bearer'):
            self.assertNotIn(value, dump)
        self.grants['data']['app']['scopes'].append(dict(scope='im:resource', token_types=['tenant']))
        self.grants['data']['app']['redirect_urls'] = [fx.ORIGIN + links.CALLBACK]
        with patch.object(sso, '_request', side_effect=[self.responses[0], self.grants]):
            self.assertEqual(self.call(data=dict(action='setup_check'))['checks'],
                             dict(send=True, redirect=True, upload=True))
        self.tls.side_effect = None
        self.assertEqual(self.bind()['open_id'], fx.IDENTITY['open_id'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM period_subscriptions').fetchone()[0], 0)

    def test_privileges_site_and_request_shape(self):
        for who in ('alice','preview','scoped','machine','buyer'):
            self.call(who, self.begin, 403)
        self.call(data=self.begin, status=403, origin='')
        for extra in (dict(confirm=False), dict(tenant_key=fx.TENANT), dict(id='fake'),
                      dict(app_secret='unauthorized'), dict(action='setup_commit')):
            self.call(data=dict(self.begin, **extra), status=400)
        self.call(data=dict(action='setup_poll', id=[]), status=400)
        self.tls.assert_not_called()
        with patch.dict(os.environ, ERP_UNIFIED_ADMIN='1'):
            self.call('preview', self.begin, 403)
            self.open('alice')
            self.call('preview', self.job, 403)
            self.call('machine', self.begin, 403)

    def test_cannot_take_over_another_session_and_cancel_stops_polling(self):
        first = self.open()
        with self.db:
            self.new_session('second', 1)
        self.assertEqual(self.call(data=self.begin)['registration']['id'], first['id'])
        self.call('second', self.begin, 409)
        self.assertEqual(self.poll(who='second')['stage'], 'expired')
        cancel = dict(self.job, action='setup_cancel')
        self.assertEqual(self.call('second', cancel)['registration']['stage'], 'expired')
        self.assertEqual(self.call(data=cancel)['registration']['stage'], 'cancelled')
        self.assertEqual(self.poll()['stage'], 'expired')
        self.tls.assert_not_called()
        self.assertIsNone(self.flow.job)

    def test_throttle_slow_down_timeout_and_denial(self):
        self.open()
        with patch.object(registration, '_post', return_value=dict(error='slow_down')) as poll:
            self.assertEqual(self.poll(1)['interval'], 4)
            self.assertEqual(self.poll(4)['interval'], 10)
            self.assertEqual(self.poll(6)['interval'], 4)
            self.assertEqual(self.poll(109)['stage'], 'expired')
            self.assertEqual(poll.call_count, 1)
        for code, expected in [('access_denied','failed'), ('invalid_grant','expired'),
                               ('expired_token','expired'), ('unknown','failed')]:
            self.open()
            with patch.object(registration, '_post', return_value=dict(error=code, error_description='private')):
                result = self.poll()
                self.assertEqual(result['stage'], expected)
                self.assertNotIn('private', str(result))
            self.assertIsNone(self.flow.job)

    def test_rejected_origin_or_malformed_device_flow(self):
        for change in (dict(verification_uri_complete='https://outside.example/page/cli?user_code=TEST'),
                       dict(device_code='TEST-CODE'), dict(interval=0), dict(device_code=''),
                       dict(user_code='not-same'), dict(expires_in=False)):
            with patch.object(registration, '_post', side_effect=[self.init, dict(self.challenge, **change)]):
                self.call(data=self.begin, status=503)
            self.assertIsNone(self.flow.job)
        self.assertFalse(self.state.exists())

    def test_pending_approval_retries_the_same_app(self):
        self.authorize()
        bad = dict(data=dict(app=dict(app_id=fx.APP, scopes=[
            dict(scope=registration.SEND, token_types=['user'])])))
        for replies, hint in [(self.responses[:1]+[{}], 'tenant:tenant:readonly'),
                              (self.responses[:2]+[{}], '机器人'),
                              (self.responses+[bad], registration.SEND),
                              (self.responses+[{}], 'self_manage')]:
            with patch.object(sso, '_request', side_effect=replies):
                blocked = self.poll()
                self.assertEqual(blocked['stage'], 'blocked')
                self.assertIn(hint, blocked['message'])
                self.assertTrue(blocked['scanned'])
                self.assertFalse(self.state.exists())
        with patch.object(sso, '_request', side_effect=self.responses+[self.grants]):
            self.assertEqual(self.poll()['stage'], 'complete')
        self.tls.assert_not_called()

    def test_unapproved_tenant_key_no_persistence(self):
        self.authorize()
        self.responses[1]['data']['tenant']['tenant_key'] = 'other_tenant'
        with patch.object(sso, '_request', side_effect=self.responses[:2]):
            self.assertEqual(self.poll()['stage'], 'failed')
        self.assertIsNone(self.flow.job)
        self.assertFalse(self.state.exists())

    def test_session_revoked_while_provider_verifies(self):
        self.authorize()
        self.clock += 4
        replies = iter(self.responses + [self.grants])
        def check(*args, **kwargs):
            result = next(replies)
            if result is self.grants:
                with closing(server.connect()) as db, db:
                    db.execute('DELETE FROM erp_sessions WHERE user_id=1')
            return result
        with patch.object(sso, '_request', side_effect=check):
            self.call(data=self.job, status=403)
        self.assertFalse(self.state.exists())
        self.assertIsNone(self.flow.job)

    def test_personal_qr_uses_provider_identity_and_ignores_legacy_names(self):
        with patch.dict(os.environ, ERP_EMPLOYEE_FEISHU_COMPANY='旧站点名称',
                        ERP_EMPLOYEE_FEISHU_TENANT_KEY=''):
            self.assertEqual(self.call()['setup']['company'], '')
            self.begin.update(company='旧客户端名称')
            first = self.open()
            resumed = self.call(data=dict(self.begin, company=''))['registration']
            self.assertEqual(resumed['id'], first['id'])
            self.assertNotIn('company', self.flow.job)
            with patch.object(registration, '_post', return_value=self.created):
                self.assertTrue(self.poll()['scanned'])
            self.assertNotIn('company', self.flow.job['app'])
            self.responses[1]['data']['tenant'].update(name='用户123的组织', tenant_tag=2)
            with patch.object(sso, '_request', side_effect=self.responses+[self.grants]):
                self.assertEqual(self.poll()['stage'], 'complete')
            self.assertEqual(self.call()['setup']['company'], '用户123的组织')
            self.assertNotIn('company', self.call('alice')['setup'])
            self.assertEqual(self.bind()['open_id'], fx.IDENTITY['open_id'])

    def test_two_simultaneous_admin_requests_create_only_one_challenge(self):
        barrier = Barrier(2)
        def submit(owner):
            barrier.wait(3)
            result = worker.dispatch(dict(action='setup_start', owner=owner))
            return result.get('stage') or result['error']
        with patch.object(registration, '_post', side_effect=[self.init, self.challenge]) as api:
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(submit, ['a'*64, 'b'*64]))
                self.assertCountEqual(results, ['waiting', 'busy'])
            self.assertEqual(api.call_count, 2)
        self.assertFalse(self.state.exists())

    def test_downgrade_during_checks_cannot_publish(self):
        self.authorize()
        self.clock += 5
        replies = iter(self.responses + [self.grants])
        def check(*args, **kwargs):
            result = next(replies)
            if result is self.grants:
                with closing(server.connect()) as db, db:
                    db.execute("UPDATE erp_users SET role='viewer' WHERE id=1")
            return result
        with patch.object(sso, '_request', side_effect=check):
            self.call(data=self.job, status=403)
        self.assertIsNone(self.flow.job)
        self.assertFalse(self.state.exists())

    def test_cancel_during_network_call_discards_late_response(self):
        self.open()
        def cancel(*args, **kwargs):
            self.call(data=dict(self.job, action='setup_cancel'))
            return self.created
        with patch.object(registration, '_post', side_effect=cancel):
            self.assertEqual(self.poll()['stage'], 'expired')
        self.assertIsNone(self.flow.job)
        self.assertFalse(self.state.exists())
