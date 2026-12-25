"""Offline WSGI tests. Provider and stock are synthetic, the ERP review path is real."""
import base64
from contextlib import closing
import json
import os
import unittest
from unittest.mock import patch

import jobs
from business_desks import SALES
from test_invoice_match import product
from test_llm_provider import Response
import test_sales_finance as fixture


KEY = 'sk-synthetic-test-deepseek'
SCOPE = '甲厂内部表'


class InvoiceNameAI(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.SalesFinance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        os.environ.update(ERP_ASSISTANT_BYOK='1', ERP_EMPLOYEE_BYOK='1')
        self.products = [product(1, '润肤乳', spec='30ml', owner='甲厂', barcode='8000135'),
                         product(2, '润肤乳', spec='90ml', owner='甲厂', barcode='8000136')]
        catalog = patch('invoice_match.catalog', return_value=self.products)
        catalog.start()
        self.addCleanup(catalog.stop)
        https = patch('llm_provider.http.client.HTTPSConnection')
        self.https = https.start()
        self.addCleanup(https.stop)
        self.https.return_value.getresponse.side_effect = AssertionError('unexpected cloud call')
        self.headers = ['品名', '规格', '货主', 'SKU', '单价', '抬头']
        self.rows = [['润肤乳', '小样', '甲厂', 'PRIVATE123', '1234.56', '发票抬头'],
                     ['润肤乳', '手机 13800138000', '甲厂', '', '1.23', '发票抬头']]

    def upload(self, csv=False):
        if csv:
            raw = '\n'.join(','.join(row) for row in [self.headers, *self.rows]).encode()
        else:
            raw = jobs.xlsx(self.headers, self.rows)
        return self.f.fin.call(SALES, dict(action='names_match', scope=SCOPE,
                filename='内部资料.csv' if csv else '内部资料.xlsx', content=base64.b64encode(raw).decode()))

    def prepare(self, csv=False):
        batch = self.upload(csv)
        self.assertTrue(batch['deepseek'])
        entries = [dict(row=r['row'], name=r['name'], spec=r['spec'], owner=r['owner'], sku=r['sku'],
                        options=[o['sku'] for o in r['options']]) for r in batch['rows']]
        payload = dict(action='names_ai', scope=SCOPE, revision=batch['revision'], entries=entries)
        result = self.f.fin.call(SALES, dict(payload, mode='preview'))
        self.https.assert_not_called()
        return (dict(payload, mode='confirm', receipt=result['receipt'], api_key=KEY,
                     confirm_self_pay=True, confirm_analysis=True), result['preview'])

    def reply(self, content):
        self.https.return_value.getresponse.side_effect = None
        raw = json.dumps({'choices': [{'message': {'content': content}}],
                          'usage': {'prompt_tokens': 322, 'completion_tokens': 8}}).encode()
        self.https.return_value.getresponse.return_value = Response(raw)

    def paired_request(self, rows):
        self.headers = ['发票品名', '吉客云库存全称']
        self.rows = rows
        batch = self.upload()
        entries = [dict(row=r['row'], name=r['name'], sku=r.get('sku',''), owner=r.get('owner',''),
                        spec=r.get('spec',''), stock_name=r['stock_name'],
                        options=[p['sku'] for p in r['options']]) for r in batch['rows']]
        return dict(action='names_ai', scope=SCOPE, revision=batch['revision'], entries=entries)

    def test_paired_preview_rebuilt_redacted_and_consent_tied_to_both_columns(self):
        payload = self.paired_request([['缩写90ml','润肤乳'],['润肤乳','']])
        a,b = payload['entries']
        self.assertEqual(len(a['options']),2)
        self.assertEqual(len(b['options']),2)
        site = self.f.fin
        preview = site.call(SALES, dict(payload, mode='preview'))
        self.assertEqual(preview['preview'][0]['表内库存全称'],'润肤乳')
        self.assertNotIn('表内库存全称',preview['preview'][1])
        spoof = dict(a, options=a['options'][::-1])
        site.call(SALES,dict(payload,mode='preview',entries=[spoof]),expected=400)
        body = dict(payload, mode='confirm', receipt=preview['receipt'], api_key=KEY,
                    confirm_self_pay=True, confirm_analysis=True)
        site.call(SALES,dict(body,entries=[a,dict(b,stock_name='润肤乳')]),expected=409)
        self.https.assert_not_called()
        self.reply('{"choices":[1,2]}')
        result = site.call(SALES,body)
        self.assertEqual([s['sku'] for s in result['suggestions']],[None,'JKY:1:2'])
        wire = self.https.return_value.request.call_args.kwargs['body'].decode()
        for private in (SCOPE,KEY,'JKY:','甲厂','8000135','内部资料'):
            self.assertNotIn(private,wire)
        self.assertEqual(site.call(SALES,dict(action='names_list',scope=SCOPE))['mappings'],[])
        self.assertEqual(self.https.call_count,1)

    def test_paired_skip_exact_history_and_changed_catalog(self):
        site=self.f.fin
        unique=self.paired_request([['简称','润肤乳30ml']])
        site.call(SALES,dict(unique,mode='preview'),expected=400)
        grouped=self.paired_request([['简称','润肤乳']])
        site.call(SALES,dict(action='names_save',scope=SCOPE,revision=0,confirmed=True,
                             entries=[dict(grouped['entries'][0],product=self.products[0])]))
        self.rows=[['简称','']]
        existing=self.upload()['rows'][0]
        self.assertEqual(existing['history_sku'],self.products[0]['sku'])
        self.assertFalse(existing['bulk_ok'])
        grouped['revision']=site.call(SALES,dict(action='names_list',scope=SCOPE))['revision']
        site.call(SALES,dict(grouped,mode='preview'),expected=400)
        self.https.assert_not_called()
        req=self.paired_request([['新缩写90ml','润肤乳']])
        consent=site.call(SALES,dict(req,mode='preview'))
        self.reply('{"choices":[2]}')
        response=self.https.return_value.getresponse.return_value
        def changed():
            self.products[1]['spec']='120ml'
            return response
        self.https.return_value.getresponse.side_effect=changed
        site.call(SALES,dict(req,mode='confirm',receipt=consent['receipt'],api_key=KEY,
                            confirm_analysis=True,confirm_self_pay=True),expected=400)
        self.assertEqual(self.https.call_count,1)

    def test_review_is_one_redacted_request_and_never_saves(self):
        for csv in [False, True]:
            self.https.reset_mock()
            body, preview = self.prepare(csv)
            self.reply('{"choices":[2,0]}')
            result = self.f.fin.call(SALES, body)
            self.assertEqual(result['suggestions'], [{'row': 2, 'sku': 'JKY:1:2'}, {'row': 3, 'sku': None}])
            self.https.assert_called_once_with('api.deepseek.com', timeout=25)
            args, kwargs = self.https.return_value.request.call_args
            self.assertEqual(args, ('POST', '/chat/completions'))
            raw = kwargs['body'].decode()
            for private in (KEY, SCOPE, '发票抬头', '1234.56', 'PRIVATE123', '甲厂', '13800138000',
                            '8000135', 'JKY:', '内部资料', 'A1'):
                self.assertNotIn(private, raw)
            provider = json.loads(raw)
            self.assertEqual(provider['model'], 'deepseek-flash')
            self.assertEqual(json.loads(provider['messages'][1]['content']), preview)
            self.assertEqual(self.f.fin.call(SALES, dict(action='names_list', scope=SCOPE))['mappings'], [])
            self.assertNotIn(KEY, repr(list(map(tuple, self.f.db.execute('SELECT details FROM erp_trace')))))
            usage = self.f.fin.call('/api/assistant?view=usage')['members'][0]
            self.assertEqual(usage['total'], (2 if csv else 1) * 330)
            self.assertEqual(usage['details'][0]['purpose'], 'names')

    def test_zero_budget_blocks_cloud_but_keeps_matching_and_preview(self):
        with self.f.db:
            self.f.db.execute('INSERT INTO employee_ai_budgets VALUES(4,0,1)')
        body, _ = self.prepare()
        result = self.f.fin.call(SALES, body, expected=400)
        self.assertIn('额度', result['error'])
        self.https.assert_not_called()

    def test_disabled_roles_transport_and_consent(self):
        body, _ = self.prepare()
        for user in (self.f.ops, self.f.editor, self.f.preview):
            user.call(SALES, body, expected=403)
        for var, value in [('ERP_EMPLOYEE_BYOK', '0'), ('ERP_ASSISTANT_BYOK', '0'),
                           ('ERP_EMPLOYEE_PROVIDERS', 'openai')]:
            with patch.dict(os.environ, {var: value}):
                self.assertFalse(self.upload()['deepseek'])
                self.f.fin.call(SALES, body, expected=403)
        with patch('assistant.secure_transport', return_value=False):
            self.f.fin.call(SALES, body, expected=403)
        for changes in [dict(confirm_analysis=1), dict(confirm_self_pay=False), dict(model='openai'),
                        dict(api_key=''), dict(entries=body['entries']*6), dict(mode='preview')]:
            self.f.fin.call(SALES, dict(body, **changes), expected=400)
        with self.f.db:
            self.f.db.execute('INSERT INTO staff_module_settings VALUES(4,?,1)', ('["sales","finance"]',))
        self.f.fin.call(SALES, body, expected=403)
        self.https.assert_not_called()

    def test_preview_valid_for_only_that_session_and_catalog(self):
        body, _ = self.prepare()
        self.f.admin.call(SALES, body, expected=409)
        self.f.fin.call(SALES, dict(body, receipt=''), expected=409)
        self.f.fin.call(SALES, dict(body, scope='另一家公司'), expected=409)
        self.products[0]['spec'] = '45ml'
        self.f.fin.call(SALES, body, expected=409)
        self.https.assert_not_called()

    def test_bad_response_or_outage_still_allows_manual_review(self):
        body, _ = self.prepare()
        for raw in ['{"choices":[1]}', '{"choices":[3,1]}', '{"choices":[true,1]}',
                    '{"choices":[1,1],"approved":true}', '其他内容']:
            self.reply(raw)
            self.f.fin.call(SALES, body, expected=400)
        self.https.return_value.getresponse.side_effect = TimeoutError(KEY)
        reply = self.f.fin.call(SALES, body, expected=400)
        self.assertNotIn(KEY, str(reply))
        self.assertEqual(self.https.call_count, 6)
        row = body['entries'][0]
        saved = self.f.fin.call(SALES, dict(action='names_save', scope=SCOPE, confirmed=True,
                                  revision=0, entries=[dict(row, product=self.products[1])]))
        self.assertEqual(saved['count'], 1)
        self.f.fin.call(SALES, body, expected=400)
        self.assertEqual(self.https.call_count, 6)

    def test_indistinguishable_options_have_no_recommendation(self):
        self.products[1]['spec'] = self.products[0]['spec']
        body, _ = self.prepare()
        self.reply('{"choices":[1,2]}')
        result = self.f.fin.call(SALES, body)
        self.assertEqual([s['sku'] for s in result['suggestions']], [None, None])

    def test_model_cannot_override_sku_hit_or_unit_conflict(self):
        self.rows[0][3] = 'A1'
        self.rows[1][1] = '90g'
        body, _ = self.prepare()
        self.reply('{"choices":[2,2]}')
        result = self.f.fin.call(SALES, body)
        self.assertEqual([s['sku'] for s in result['suggestions']], [None, None])

    def test_changes_while_waiting_are_rechecked_without_holding_the_database(self):
        import server
        body, _ = self.prepare()
        def response():
            with closing(server.connect()) as db, db:
                db.execute('DELETE FROM erp_sessions WHERE user_id=4')
            return Response(json.dumps({'choices':[{'message':{'content':'{"choices":[1,1]}'}}]}).encode())
        self.https.return_value.getresponse.side_effect = response
        self.f.fin.call(SALES, body, expected=403)
