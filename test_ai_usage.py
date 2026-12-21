"""End-to-end metering through an isolated ERP, with synthetic model responses only."""
import json
import os
import unittest
from contextlib import closing
from unittest.mock import patch
from datetime import datetime
import ai_usage
import server
import llm_provider
import llm_relay
from qa.accept_http import HTTP
import test_assistant_view as view
from test_llm_provider import Response

URL = '/api/assistant'
USAGE = URL+'?view=usage'
COUNTS=dict(prompt_tokens=730,completion_tokens=91,prompt_tokens_details=dict(cached_tokens=611))


def response(reason='stop',counts=COUNTS):
    return Response(json.dumps(dict(choices=[dict(message=dict(content=view.ANSWER),finish_reason=reason)],
                                    usage=counts)).encode())


class Usage(unittest.TestCase):
    def setUp(self):
        fixture=view.EmployeeView('test_approved_visible_page_only_and_no_logged_content')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.f=fixture
        self.owner=HTTP('pair')
        self.addCleanup(self.owner.close)
        self.owner.call('/api/login',dict(username='owner',password=os.environ['ERP_ADMIN_PASSWORD']))
        self.employee=fixture.employee
        self.me=self.employee.call(USAGE)['members'][0]
        self.change=dict(action='set_ai_budget',budget=800,user_id=self.me['user_id'],revision=0)
        fixture.conn.getresponse.side_effect=response

    def test_direct_scoped_with_cap_and_local_still_works(self):
        self.assertEqual(0,self.me['calls'])
        self.employee.call(URL,self.change,expected=403)
        self.employee.call(USAGE,use_csrf=False,expected=403)
        self.owner.call(URL,dict(self.change,budget=True),expected=400)
        self.owner.call(URL,self.change)
        self.owner.call(URL,self.change,expected=409)
        self.employee.call(URL,self.f.payload)
        self.employee.call(URL,self.f.payload,expected=400)
        self.f.conn.request.assert_called_once()
        self.employee.call(URL,dict(agent='distribution',model='builtin',messages=[dict(role='user',content='库存 '+view.SKU)]))
        summary=self.employee.call(USAGE)
        self.assertEqual(len(summary['members']),1)
        result=summary['members'][0]
        self.assertEqual([result[k] for k in ('inputs','outputs','total','cached','remaining','calls')],[730,91,821,611,0,1])
        self.assertEqual(result['details'][0]['purpose'],'analysis')
        self.assertGreaterEqual(len(self.owner.call(USAGE)['members']),3)
        other=self.f.login('employee-b').call(USAGE)
        self.assertEqual(other['members'][0]['total'],0)
        self.owner.call(URL,dict(self.change,budget=None,revision=1))
        self.employee.call(URL,self.f.payload)
        self.assertEqual(self.employee.call(USAGE)['members'][0]['total'],1642)
        with closing(server.connect()) as db:
            dumped=str([tuple(r) for r in db.execute('SELECT * FROM employee_ai_usage')])
            for v in (view.KEY,view.QUESTION,view.ANSWER,view.SKU):self.assertNotIn(v,dumped)

    def test_week_rolls_and_unconfirmed_is_distinct(self):
        self.employee.call(URL,self.f.payload)
        self.f.conn.getresponse.side_effect=lambda:response(counts=None)
        self.employee.call(URL,self.f.payload)
        result=self.employee.call(USAGE)['members'][0]
        self.assertEqual((result['total'],result['calls'],result['unknown']),(821,2,1))
        with closing(server.connect()) as db:
            db.execute("UPDATE employee_ai_usage SET week='2000-01-03'")
            db.commit()
        self.assertEqual(self.employee.call(USAGE)['members'][0]['total'],0)
        for t,w in [('2026-12-20 23:59','2026-12-14'),('2026-12-21 00:00','2026-12-21')]:
            self.assertEqual(ai_usage._week(datetime.fromisoformat(t).replace(tzinfo=ai_usage.CN).timestamp()),w)

    def test_invalid_model_output_still_counted_and_pause(self):
        self.f.conn.getresponse.side_effect=lambda:response(reason='length')
        self.employee.call(URL,self.f.payload,expected=400)
        self.assertEqual(self.employee.call(USAGE)['members'][0]['total'],821)
        self.owner.call(URL,dict(self.change,budget=0))
        self.employee.call(URL,self.f.payload,expected=400)
        self.f.conn.request.assert_called_once()

    def test_relay_compat(self):
        raw=dict(messages=self.f.payload['messages'],provider='deepseek',model_id='deepseek-flash',api_key=view.KEY)
        self.assertEqual(set(llm_relay._dispatch(json.dumps(raw).encode())),{'answer'})
        res=llm_relay._dispatch(json.dumps(dict(raw,want_usage=True)).encode())
        self.assertEqual(res['usage'],dict(prompt_tokens=730,completion_tokens=91,prompt_cache_hit_tokens=611))
        self.assertNotIn(view.KEY,repr(res))
        with patch.dict(os.environ,ERP_LLM_SOCKET='/unused'),patch('llm_provider.socket.socket') as unix:
            import io
            peer=unix.return_value.__enter__.return_value
            peer.makefile.return_value=io.BytesIO(json.dumps(res).encode())
            self.assertEqual(llm_provider.complete(**raw),view.ANSWER)
            self.assertEqual(llm_provider.last_usage.get(),(730,91,611))
