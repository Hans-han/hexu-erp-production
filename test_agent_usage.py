"""Agent sidebar usage tests. Local orders and provider replies are synthetic."""
import json
import os
import secrets
import unittest
from unittest.mock import patch

import ai_usage
import agent_pilot_runtime as rt
import server
import test_local_jky_erp
from qa import local_jky_erp as local
from qa.p0_wsgi import TestClient


class AgentUsage(unittest.TestCase):
    def test_messages_usage(self):
        raw=b'\n'.join([b'data: {"type":"message_start","message":{"usage":{"input_tokens":12,"cache_read_input_tokens":3,"cache_creation_input_tokens":4,"output_tokens":0}}}',
                        b'data: {"type":"message_delta","usage":{"output_tokens":9}}',
                        b'data: {"type":"message_delta","usage":{"output_tokens":11}}'])
        self.assertFalse(ai_usage.stream_usage(raw))
        self.assertEqual(ai_usage._counts(ai_usage.stream_usage(raw+b'\ndata: [DONE]')),(19,11,3))
        self.assertEqual(ai_usage._counts(ai_usage.stream_usage(raw+b'\ndata: {"type":"message_stop"}')),(19,11,3))
        self.assertIsNone(ai_usage._counts(dict(input_tokens=2,output_tokens=False)))

    def test_agent_prices_and_isolation(self):
        fixture=test_local_jky_erp.LocalOrders('test_live_assistant_local_gate')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        with local.workspace(full=True,keep=True) as password, patch.object(server,'application',local.local_app(10180,full=True)), patch.dict(os.environ,ERP_LOCAL_DEEPSEEK='1'),patch('agent_pilot_key.credential',return_value='fake'),patch('http.client.HTTPSConnection') as connection:
            admin,sales=TestClient(),TestClient()
            admin.call('/api/login',dict(username=local.FULL_USER,password=password))
            creds=dict(username='qa-sales',password=secrets.token_urlsafe(18))
            admin.call('/api/staff/credentials',dict(operation='create',role='sales',**creds))
            sales.call('/api/login',creds)
            path='/api/agent/chat'
            def usage(c):
                return c.call(path,dict(usage='report'))
            def me(c):
                u=usage(c)
                return next(m for m in u['members'] if m['user_id']==u['me'])
            self.assertIsNone(usage(admin)['prices']['output'])
            values=dict(usage='prices',revision=0,uncached='2',cached='0.5',output='6')
            sales.call(path,values,403)
            admin.call(path,dict(values,cached='-1'),400)
            reply=connection.return_value.getresponse.return_value
            reply.status=200
            reply.read.return_value=json.dumps(dict(content=[],usage=dict(input_tokens=1000,cache_read_input_tokens=1000,output_tokens=500))).encode()
            ask=dict(brief='ask',message='最近30天订单趋势')
            answer=admin.call(path,ask)
            admin.call(path,dict(brief='restore',ref=answer['ref']))
            self.assertEqual(me(admin)['unpriced'],1)
            self.assertIsNone(me(admin)['estimate'])
            admin.call(path,values)
            admin.call(path,values,409)
            sales.call(path,ask)
            self.assertEqual(len(usage(sales)['members']),1)
            result=me(sales)
            self.assertEqual((result['deepseek_tokens'],result['estimate'],result['priced']),(2500,'0.0055',1))
            self.assertEqual(me(admin)['deepseek_calls'],1)
            admin.call(path,dict(values,revision=1,output='90'))
            self.assertEqual(me(sales)['estimate'],'0.0055')
            admin.call('/api/assistant',dict(action='set_ai_budget',budget=0,user_id=result['user_id'],revision=0))
            sales.call(path,ask)
            self.assertEqual(connection.return_value.request.call_count,2)

            # Exercise the Harness streaming adapter without running the CLI or opening a socket.
            seen=dict(tool=0,model=1)
            handler=rt.handler({rt.ERP_VIEW_TOOL:['orders']},(rt.ERP_VIEW_TOOL,'orders'),
                               None,seen,None,'fake',uid=me(admin)['user_id'])
            proxy=object.__new__(handler)
            proxy.send=lambda status,*args:status
            reply.getheader.return_value='text/event-stream'
            reply.read.return_value=b'\n'.join([b'data: {"type":"message_start","message":{"usage":{"input_tokens":10,"cache_read_input_tokens":0}}}',
                                              b'data: {"type":"message_delta","usage":{"output_tokens":2}}',
                                              b'data: {"type":"message_stop"}'])
            self.assertEqual(proxy._forward({},[]),200)
            self.assertEqual(me(admin)['deepseek_tokens'],2512)
            reply.status=502
            self.assertEqual(proxy._forward({},[]),502)
            self.assertEqual(me(admin)['unknown'],1)
            self.assertEqual(me(sales)['unknown'],0)
