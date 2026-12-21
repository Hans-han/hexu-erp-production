"""Synthetic contract checks. No credentials, real HTTP calls or account data."""
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import jackyun_api as gateway
import jackyun_price_api as api


APP = dict(app_key='test', app_secret='synthetic-private')
SCOPE = dict(owner_id='123456', company_code='KM001', depart_code='D001',
             group_id='1112223334445556667', price1_only=True)
DETAIL = dict(ownerId='123456', skuId='9112223334445556667', skuBarcode='000123',
              goodsNo='A01', unitName='个', displayUnit='')
TYPE = dict(priceFieldName='price1', priceTypeName='零售价')
OWNER = dict(owner_id=DETAIL['ownerId'])
TYPES = dict(pricetypelist=[
    dict(priceFieldName='price2', priceTypeName='批发价'), TYPE,
    dict(priceFieldName='price3', priceTypeName='会员价'),
    dict(priceFieldName='price4', priceTypeName='价格4'),
    dict(priceFieldName='minPrice', priceTypeName='最低售价')])
RECEIPT = dict(adjustmentNo='TJ202601020008')


def row(cents='19.32', **overrides):
    value = dict(price1=cents, skuId=DETAIL['skuId'], skuBarcode='000123', goodsNo='A01',
                 unitName='个', currencyCode='CNY', isCurrentActive=1)
    value.update(overrides)
    return value


def page(data, **more):
    return dict(code=200, result=dict(data=data, **more))


def read_page(data, msg='成功', **more):
    return dict(page(data, **more), subCode='0030000004', msg=msg)


class PriceAdapterTests(unittest.TestCase):
    def setUp(self):
        # Patch the HTTPS boundary, so tests also exercise the actual signer,
        # serialized API method and parameters, parser, and redaction.
        http = patch.object(api.http.client, 'HTTPSConnection')
        self.connect = http.start()
        self.addCleanup(http.stop)
        self.conn = self.connect.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.getheader.side_effect = lambda k, default=None: default

    def replies(self, *replies):
        self.response.read.side_effect = [
            r if isinstance(r, (Exception, bytes)) else json.dumps(r).encode() for r in replies]

    def requests(self):
        sent = []
        for req in self.conn.request.call_args_list:
            self.assertEqual(req.args, ('POST', gateway.PATH))
            self.assertNotIn(APP['app_secret'], str(req.kwargs))
            fields = parse_qs(req.kwargs['body'].decode('ascii'), strict_parsing=True)
            fields = {k:v[0] for k, v in fields.items()}
            self.assertEqual(fields.pop('sign'), gateway._sign(fields, APP['app_secret']))
            sent.append((fields['method'], json.loads(fields['bizcontent'])))
        return sent

    def submit(self, expected=1932, target=2200, scope=SCOPE, detail=DETAIL, consent=True):
        return api.sync_price(APP, scope, detail, expected, target, authorized=consent)

    def price_error(self, code, operation):
        with self.assertRaises(api.PriceError) as ctx:
            operation()
        self.assertEqual(ctx.exception.code, code)
        self.assertTrue(ctx.exception.message)
        self.assertNotIn('private', str(ctx.exception))

    def test_explicit_authorization_and_local_validation(self):
        self.price_error('unauthorized', lambda:api.sync_price(APP, SCOPE, DETAIL, 1932, 2200))
        for value in ('true', 1, False, None):
            self.price_error('unauthorized', lambda:self.submit(consent=value))
            self.price_error('scope', lambda:self.submit(scope=dict(SCOPE, price1_only=value)))
        for k, value in (('company_code',''), ('depart_code','D1,D2'), ('owner_id','9999'),
                         ('group_id','   '), ('company_code', None)):
            self.price_error('scope', lambda:self.submit(scope={**SCOPE,k:value}))
        for k, value in (('skuBarcode', ' A'), ('skuBarcode', 'A,B'), ('skuBarcode', 'A，B'),
                         ('skuBarcode', ''), ('skuId', 10), ('goodsNo',''), ('ownerId','0')):
            self.price_error('identity', lambda:self.submit(detail={**DETAIL,k:value}))
        self.price_error('unit', lambda:self.submit(detail=dict(DETAIL, unitName='ml', displayUnit='个')))
        for value in (0, True, '2200', -100, 10**13+1, 100.0):
            self.price_error('amount', lambda:self.submit(target=value))
        self.price_error('amount', lambda:self.submit(expected=False))
        self.price_error('precision', lambda:self.submit(target=1999))
        self.connect.assert_not_called()

    def test_read_is_scoped_and_never_adjusts(self):
        self.replies(page([TYPE,dict(priceFieldName='price2',priceTypeName='批发价')]),
                     page([row(19.32)]))
        scope = dict(SCOPE)
        del scope['price1_only'], scope['group_id']
        self.assertEqual(api.read_price(APP,scope,DETAIL),1932)
        requests = self.requests()
        self.assertEqual(requests[0], (api.TYPES,{'bizData':'{}'}))
        self.assertEqual(requests[1], (api.LIST, dict(skuBarcodes='000123', pageIndex=0,
                          pageSize=2,isDeletes='0',cols='skuId,skuBarcode,goodsNo,unitName,currencyCode,isCurrentActive,price1')))
        self.assertEqual(len(requests),2)
        self.assertNotIn(api.ADJUST, gateway.LIMITS)
        with self.assertRaises(ValueError):
            gateway.call(api.ADJUST, dict(pageIndex=0,pageSize=1), APP)
        self.assertEqual(self.connect.call_count,2)

    def test_no_request_if_already_aligned_or_stale(self):
        self.replies(page(TYPE),page([row(22)]), page(TYPE),page([row(18)]))
        result = self.submit(expected=2200)
        self.assertEqual((result['status'],result['before'],result['after']),('unchanged',2200,2200))
        self.price_error('conflict', self.submit)
        self.assertNotIn(api.ADJUST, [m for m,_ in self.requests()])

    def test_owner_only_handles_live_read_contract_without_inventing_codes(self):
        for msg in ('成功', '操作成功', '查询成功', 'success', 'SUCCESS'):
            self.replies(read_page(TYPES, msg, noPrivilegeItem=[], desensitizationItem=None),
                         read_page([row(0)], msg, noPrivilegeItem='', desensitizationItem={}))
            self.assertEqual(api.read_price(APP, OWNER, DETAIL), 0)
        self.assertEqual(OWNER, {'owner_id': DETAIL['ownerId']})
        self.assertEqual([m for m,_ in self.requests()], [api.TYPES, api.LIST]*5)
        for _, request in self.requests():
            self.assertFalse({'companyCode', 'departCode', 'groupId'} & request.keys())

    def test_zero_is_distinct_from_missing_or_null(self):
        missing = row()
        del missing['price1']
        for entry in (missing, row(None), row('')):
            self.replies(read_page(TYPES), read_page([entry]))
            self.price_error('amount', lambda:api.read_price(APP, OWNER, DETAIL))
        self.replies(read_page(TYPES), read_page([row('0.0000')]))
        self.assertEqual(api.read_price(APP, OWNER, DETAIL), 0)

    def test_batch_one_read_for_100_skus_distinguishes_null_zero_and_absent(self):
        details = [dict(DETAIL, skuId=str(i)) for i in range(1, 101)]
        missing = row(skuId='4')
        del missing['price1']
        self.replies(read_page([row(0, skuId='2'), row(skuId='1'), row(None, skuId=3), missing],
                               pageInfo=None, totalCount=4))
        self.assertEqual(api.read_batch(APP, details), {'1':1932, '2':0, '3':None, '4':None})
        self.assertEqual(self.requests(), [(api.LIST, dict(
            skuIds=','.join(d['skuId'] for d in details), pageIndex=0, pageSize=110,
            isDeletes='0', isCurrentActive=1, cols=api._COLUMNS))])

    def test_batch_omits_ambiguous_rows_without_losing_other_skus(self):
        for invalid in (row(), row('1.001'), row(-1), row(True), row(''), row(unitName='盒'),
                        row(isDelete=1), row(isCurrentActive=0), row(ownerId='66'),
                        row(currencyCode='USD'), row(goodsNo='x'), row(skuBarcode='y')):
            entries = [invalid, row(1, skuId='2')]
            if invalid == row():
                entries.extend([row(unitName='盒'), row()])
            self.replies(read_page(entries))
            self.assertEqual(api.read_batch(APP, [DETAIL, dict(DETAIL, skuId='2')]), {'2':100})
        self.replies(read_page([row()]))
        self.assertEqual(api.read_batch(APP, [dict(DETAIL, displayUnit='盒')]), {})
        self.assertEqual({m for m,_ in self.requests()}, {api.LIST})

    def test_batch_rejects_invalid_scope_and_incomplete_or_unexpected_results(self):
        for details in ([], [DETAIL]*101, [DETAIL, DETAIL], [dict(DETAIL, skuId='1,2')],
                        [DETAIL, dict(DETAIL, skuId='2', ownerId='999')]):
            with self.assertRaises(api.PriceError):
                api.read_batch(APP, details)
        self.connect.assert_not_called()
        for reply in (page([row(skuId='77')]), page([row()]*110), page(None), page({}),
                      dict(code=200, result={}), page([row()], hasMore=True),
                      page([row()], total=2), page([row()], pageInfo={'totalCount':2}),
                      page([row()], pageInfo={'totalPages':2}), page([row()], pageInfo={'hasNext':1})):
            self.replies(reply)
            with self.assertRaises(api.PriceError):
                api.read_batch(APP, [DETAIL])
        self.replies(page([]))
        self.assertEqual(api.read_batch(APP, [DETAIL]), {})

    def test_owner_only_never_authorizes_adjustment(self):
        for scope in (OWNER, dict(OWNER, price1_only=True),
                      dict(OWNER, price1_only=True, company_code='KM001'),
                      dict(OWNER, price1_only=True, depart_code='D001')):
            self.price_error('scope', lambda:self.submit(scope=scope))
        for scope in ({}, dict(owner_id='999'), dict(OWNER, group_id='bad'),
                      dict(OWNER, company_code='KM001')):
            self.price_error('scope', lambda:api.read_price(APP, scope, DETAIL))
        self.connect.assert_not_called()

    def test_live_success_code_is_limited_to_known_read_replies(self):
        for result in (read_page(TYPES, '操作不成功'), read_page(TYPES, None),
                       dict(read_page(TYPES), code=500), dict(read_page(TYPES), subCode='0030000005')):
            self.replies(result)
            self.price_error('rejected', self.submit)
        self.assertEqual({m for m,_ in self.requests()}, {api.TYPES})
        self.replies(read_page(TYPES), read_page([row()]), read_page(RECEIPT))
        result = self.submit()
        self.assertEqual((result['status'], result['code']), ('pending', 'rejected'))
        self.assertEqual(sum(m == api.ADJUST for m,_ in self.requests()), 1)

    def test_denied_or_masked_price_fields_block_reads_and_adjustment(self):
        for key in ('noPrivilegeItem', 'desensitizationItem'):
            for info in (['price1'], 'price1', {'field': 'price1'}):
                self.replies(read_page(TYPES, **{key:info}))
                self.price_error('rejected', lambda:api.read_price(APP, OWNER, DETAIL))
                self.replies(read_page(TYPES), read_page([row(0)], **{key:info}))
                self.price_error('rejected', lambda:self.submit(expected=0))
        self.assertNotIn(api.ADJUST, [m for m,_ in self.requests()])

    def test_retail_binding_must_be_unique(self):
        for values in ([], {}, dict(TYPE,priceTypeName='批发价'), [TYPE,TYPE],
                       [TYPE,dict(TYPE,priceFieldName='price4')], dict(pricetypelist=TYPE),
                       dict(pricetypelist=[TYPE, TYPE]), dict(pricetypelist=[TYPE, None]),
                       dict(pricetypelist=[TYPE, dict(TYPE,priceTypeName='批发价')]),
                       dict(pricetypelist=[TYPE, dict(TYPE,priceFieldName='price4')]),
                       dict(TYPE, pricetypelist=[TYPE])):
            self.replies(page(values))
            self.price_error('type', self.submit)
        self.assertEqual(set(m for m,_ in self.requests()),{api.TYPES})

    def test_no_creation_if_missing_duplicate_wrong_scope_currency_unit_or_identity(self):
        for code, result in [
                ('ambiguous',page([])), ('ambiguous',page([row(),row()])),
                ('ambiguous',page([row()],totalCount=9)), ('ambiguous',page([row()],hasMore=True)),
                ('ambiguous',page([row(isCurrentActive=0)])), ('ambiguous',page([row(isDelete=1)])),
                ('identity',page([row(skuId='111')])), ('identity',page([row(goodsNo='B01')])),
                ('identity',page([row(skuBarcode='123')])), ('scope',page([row(ownerId='999')])),
                ('scope',page([row(companyCode='KM002')])), ('scope',page([row(groupId='1')])),
                ('scope',page([row(departCode='new')])), ('unit',page([row(unitName='盒')])),
                ('unit',page([row(currencyCode='HKD')]))]:
            self.replies(page(TYPE),result)
            self.price_error(code,self.submit)
        for invalid in (1.001, '1.001', None, True, -1, '1e6', 10**12):
            self.replies(page(TYPE),page([row(invalid)]))
            self.price_error('amount',self.submit)
        self.assertNotIn(api.ADJUST,[m for m,_ in self.requests()])

    def test_single_sku_uses_complete_page_checks_before_and_after_adjustment(self):
        for meta in (dict(hasNext=True),dict(pages=2),dict(totalPages='2'),
                     dict(pageInfo=dict(hasNext='1')),dict(pageInfo=dict(hasMore=True)),
                     dict(pageInfo=dict(totalCount=2)),dict(pageInfo=dict(totalPages=2))):
            self.replies(page(TYPE),page([row()],**meta))
            self.price_error('ambiguous',self.submit)
        self.assertNotIn(api.ADJUST,[m for m,_ in self.requests()])
        self.replies(page(TYPE),page([row()],pageInfo=dict(totalCount=1,pages=1)),page(RECEIPT),
                     page(TYPE),page([row(22)],pageInfo=dict(total=2)))
        outcome=self.submit()
        self.assertEqual((outcome['status'],outcome['code'],outcome['adjustment_no']),
                         ('pending','ambiguous',RECEIPT['adjustmentNo']))
        self.assertEqual(sum(m==api.ADJUST for m,_ in self.requests()),1)

    def test_worker_rechecks_approval_immediately_before_write(self):
        checks = []
        def revoked():
            checks.append([m for m, _ in self.requests()])
            raise RuntimeError('revoked')
        def send(callback):
            return api.sync_price(APP, SCOPE, DETAIL, 1932, 2200,
                                  authorized=True, before_write=callback)
        self.replies(page(TYPE), page([row()]), page(TYPE), page([row()]))
        with self.assertRaisesRegex(RuntimeError, 'revoked'):
            send(revoked)
        self.assertEqual(checks, [[api.TYPES, api.LIST]])
        self.price_error('unauthorized', lambda:send(lambda:False))
        self.assertNotIn(api.ADJUST,[m for m,_ in self.requests()])
        self.conn.reset_mock()
        self.replies(page(TYPE),page([row()]),page(RECEIPT),page(TYPE),page([row(22)]))
        self.assertEqual(send(lambda:checks.append([m for m,_ in self.requests()]))['status'], 'verified')
        self.assertEqual(checks, [[api.TYPES, api.LIST]]*2)

    def test_exact_write_payload_and_verified_readback(self):
        self.replies(page(TYPE),page([row(price2=40)]),page(RECEIPT),
                     page(TYPE),page([row('22.0000',price2=40)]))
        result = self.submit()
        self.assertEqual(result, dict(status='verified', before=1932, after=2200,
                                     adjustment_no=RECEIPT['adjustmentNo'],code='',message=''))
        requests = self.requests()
        self.assertEqual([m for m,_ in requests],[api.TYPES,api.LIST,api.ADJUST,api.TYPES,api.LIST])
        self.assertEqual(requests[:2],requests[3:])
        self.assertEqual(requests[1][1]['groupId'], SCOPE['group_id'])
        self.assertEqual(requests[2][1],{'companyCode':'KM001','departCode':'D001','currencyCode':'CNY',
                         'salesGoodsPriceAdjustmentList':[{'skuBarcode':'000123','price1':22}]})
        for conn in self.connect.call_args_list:
            self.assertEqual(conn.args,('open.jackyun.com',))
            self.assertEqual(conn.kwargs,dict(timeout=8))

    def test_http_failures_and_invalid_replies_before_adjustment(self):
        self.response.status=302
        self.price_error('network', self.submit)
        self.response.read.assert_not_called()
        self.response.status=200
        for data, code in [
                (dict(code=500,subCode='0130020310',msg='private'), 'unsubscribed'),
                (dict(code=500,msg='private'), 'rejected'), (TimeoutError('private'), 'network'),
                (b'{broken private', 'response'), (b'{"code":200,"code":500}', 'response'),
                (b'{"price1":NaN}', 'response'), (b'x'*(api._LIMIT+1), 'response')]:
            self.replies(data)
            self.price_error(code,self.submit)
        self.assertNotIn(api.ADJUST,[m for m,_ in self.requests()])

    def test_write_failures_are_uncertain_and_never_retried(self):
        for reply, code in [(TimeoutError('private'),'network'), (page({'unknown':True}),'response'),
                            (dict(code=500,subCode='0130020310',msg='private'),'unsubscribed'),
                            (dict(code=500,msg='private'),'rejected'), (b'partial private','response')]:
            self.conn.reset_mock()
            self.replies(page(TYPE),page([row()]),reply)
            result = self.submit()
            self.assertEqual((result['status'],result['code'], result['after']),('pending',code,None))
            self.assertNotIn('private', str(result))
            self.assertEqual([m for m,_ in self.requests()],[api.TYPES,api.LIST,api.ADJUST])

    def test_readback_failure_keeps_reference_and_other_prices_private(self):
        for data, status, code in [
                (TimeoutError('private'),'pending','network'), (page([]),'pending','ambiguous'),
                (page([row(skuId='1')]),'pending','identity'),
                (page([row(19)]),'mismatch','mismatch'),
                (page([row(22,price2=12)]),'mismatch','other_prices')]:
            self.conn.reset_mock()
            self.replies(page(TYPE),page([row()]),page(RECEIPT),page(TYPE),data)
            result=self.submit()
            self.assertEqual((result['status'],result['code']),(status,code))
            self.assertNotIn('price2',str(result))
            self.assertNotIn('private',str(result))
            self.assertEqual(result['adjustment_no'],RECEIPT['adjustmentNo'])
            self.assertEqual(sum(m==api.ADJUST for m,_ in self.requests()),1)
