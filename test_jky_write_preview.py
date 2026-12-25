"""Only synthetic fixtures; a transport call fails every rehearsal test."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
import json
import unittest
from unittest.mock import patch

import jackyun_api
import jackyun_price_api as retail
import jky_write_preview as preview

STAMP = int(datetime(2026, 12, 24, 9, tzinfo=jackyun_api.BEIJING).timestamp())
PERIOD = dict(start='2026-12-25', end='2027-01-15')


class WritePreviewTests(unittest.TestCase):
    def setUp(self):
        for target in ('http.client.HTTPSConnection', 'jackyun_api.call',
                       'jackyun_price_api._call', 'jackyun_price_api.sync_price'):
            guard = patch(target, side_effect=AssertionError('仅限本地模拟'))
            self.addCleanup(guard.stop)
            self.addCleanup(guard.start().assert_not_called)
        clock = patch('jky_write_preview.time.time', return_value=STAMP)
        self.now = clock.start()
        self.addCleanup(clock.stop)
        self.book = preview.PreviewBook()
        self.r = preview.demo_source('retail')
        self.q = preview.demo_source('quote')

    def test_retail_uses_same_validated_request_as_worker(self):
        original = deepcopy(self.r)
        with patch.object(retail, 'adjustment_request', wraps=retail.adjustment_request) as build:
            draft = self.book.preview('retail', self.r, 7000)
            build.assert_called_once()
        self.assertEqual(draft['method'], retail.ADJUST)
        self.assertEqual(draft['request'], {
            'companyCode': self.r['companyCode'], 'departCode': self.r['departCode'],
            'currencyCode': 'CNY', 'salesGoodsPriceAdjustmentList': [
                {'skuBarcode': '0000120001', 'price1': 70}]})
        self.assertTrue(draft['demo'] and draft['simulation_only'])
        draft['request']['salesGoodsPriceAdjustmentList'][0]['price1'] = 200
        draft['target_cents'] = 20000
        result = self.book.simulate(draft['token'], self.r)
        self.assertEqual((result['before_cents'], result['after_cents']), (6800, 7000))
        self.assertEqual(result['status'], 'simulated')
        self.assertTrue(result['simulation_only'])
        self.assertNotIn('token', result)
        self.assertEqual(self.r, original)
        self.assertNotIn(retail.ADJUST, jackyun_api.LIMITS)
        self.assertNotIn(preview.QUOTE, jackyun_api.LIMITS)

    def test_new_quote_has_precise_amount_exact_scope_and_no_order_or_cost(self):
        self.q['skuId'] = '2241528963121578240'
        self.q['customerId'] = '2292060099274638208'
        original = deepcopy(self.q)
        draft = self.book.preview('quote', self.q, 4599, **PERIOD)
        self.assertEqual(draft['method'], 'oms.customerQuotation.add')
        self.assertEqual(json.loads(json.dumps(draft['request'])), {
            'customerCode': self.q['customerCode'],
            'tradeQuotation': {
                'customerId': self.q['customerId'], 'companyId': self.q['companyId'],
                'departId': self.q['departId'], 'channelId': self.q['channelId'],
                'quotationType': 0, 'quotationMode': 0, 'currencyCode': 'CNY',
                'expirydateBegin': '2026-12-25 00:00:00', 'expirydateEnd': '2027-01-15 23:59:59'},
            'tradeQuotationGoodsDtoList': [{
                'skuId': self.q['skuId'], 'goodsNo': self.q['goodsNo'],
                'barcode': self.q['skuBarcode'], 'unit': self.q['unitName'], 'quotedPrice': 45.99}]})
        result = self.book.simulate(draft['token'], self.q)
        self.assertEqual((result['before_cents'], result['after_cents']), (4550, 4599))
        self.assertEqual(self.q, original)

    def test_no_guessed_identifiers_or_flags(self):
        for row, dates in ((self.r, {}), (self.q, PERIOD)):
            for key in row:
                missing = row.copy()
                del missing[key]
                with self.subTest(key=key), self.assertRaises(ValueError):
                    self.book.preview(row['kind'], missing, 4000, **dates)
            for key, value in [('unique', 1), ('currencyCode', 'USD'), ('unitName', ''),
                               ('skuId', 9002), ('goodsNo', 'A,B'), ('skuBarcode', ''),
                               ('ownerId', '0'), ('before_cents', None), ('before_cents', True),
                               ('tradeNo', 'TEST'), ('onlineTradeNo', 'X'), ('cost', 1500),
                               ('price2', 30), ('authorized', True), ('app_key', 'synthetic')]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    self.book.preview(row['kind'], {**row, key: value}, 4000, **dates)
            for amount in (0, False, -1, 4550.25, '100', 10**13 + 1):
                with self.assertRaises(ValueError):
                    self.book.preview(row['kind'], row, amount, **dates)

    def test_retail_requires_approved_scope_and_whole_yuan(self):
        for extra in ({'companyCode': ''}, {'departCode': '  '}, {'price1_only': 1},
                      {'priceFieldName': 'price2'}, {'priceTypeName': '成本价'},
                      {'isCurrentActive': 0}, {'isCurrentActive': True}):
            with self.assertRaises(ValueError):
                self.book.preview('retail', dict(self.r, **extra), 7100)
        for target in (6899, self.r['before_cents']):
            with self.assertRaises(ValueError):
                self.book.preview('retail', self.r, target)
        with self.assertRaises(ValueError):
            self.book.preview('retail', self.r, 7100, **PERIOD)

    def test_quote_rejects_unsafe_scope_and_non_flat_prices(self):
        for extra in ({'quotationMode': 1}, {'quotationType': 1}, {'quotationType': False},
                      {'customerCode': ''}, {'customerId': str(2**63)}, {'flatPriceConfirmed': 1},
                      {'channelId': None}, {'departId': 9005}, {'companyId': '0'},
                      {'futurePeriods': None}, {'futurePeriods': [['2026-12-30']]},
                      {'futurePeriods': [['2027-01-15', '2027-01-31']]}):
            with self.assertRaises(ValueError):
                self.book.preview('quote', dict(self.q, **extra), 4100, **PERIOD)

    def test_future_only_and_beijing_midnight(self):
        for dates in ({}, dict(start='2026-12-24', end='2026-12-30'),
                      dict(start='2026-12-26', end='2026-12-25'),
                      dict(start='2026-12-25', end='2027-02-29')):
            with self.assertRaises(ValueError):
                self.book.preview('quote', self.q, 4200, **dates)
        self.q['futurePeriods'] = [['2027-01-16', '2027-02-28']]
        self.now.return_value = STAMP + 15*3600 - 1
        draft = self.book.preview('quote', self.q, 4200, **PERIOD)
        self.now.return_value += 1
        with self.assertRaisesRegex(ValueError, '明天'):
            self.book.simulate(draft['token'], self.q)

    def test_forbidden_targets_and_cross_use(self):
        for kind in ('order', 'supply', 'cost', retail.ADJUST, 'quote', None, []):
            with self.assertRaises(ValueError):
                self.book.preview(kind, self.r, 7000)
        with self.assertRaises(ValueError):
            self.book.preview('retail', self.q, 4600)

    def test_expiry_replay_and_changed_source(self):
        first = self.book.preview('retail', self.r, 7100)
        second = self.book.preview('retail', self.r, 7200)
        for bad in (first['token'], 'invalid', None, [], {}):
            with self.assertRaises(ValueError):
                self.book.simulate(bad, self.r)
        with self.assertRaises(ValueError):
            preview.PreviewBook().simulate(second['token'], self.r)
        self.now.return_value = second['expires_at']
        with self.assertRaisesRegex(ValueError, '过期'):
            self.book.simulate(second['token'], self.r)
        for change in ({'customerCode': 'OTHER'}, {'before_cents': 800}, {'unitName': '箱'},
                       {'skuId': '333'}, {'companyId': '334'}, {'futurePeriods': [list(PERIOD.values())]}):
            draft = self.book.preview('quote', self.q, 4510, **PERIOD)
            with self.assertRaises(ValueError):
                self.book.simulate(draft['token'], dict(self.q, **change))
            with self.assertRaises(ValueError):
                self.book.simulate(draft['token'], self.q)

    def test_freshness_of_non_demo_projection(self):
        for observed in (STAMP+1, STAMP-300, 'invalid', None):
            with self.assertRaises(ValueError):
                self.book.preview('retail', dict(self.r, demo=False, observed_at=observed), 6900)
        row = dict(self.r, demo=False, observed_at=STAMP-299)
        draft = self.book.preview('retail', row, 6900)
        self.now.return_value += 1
        with self.assertRaisesRegex(ValueError, '来源资料已过期'):
            self.book.simulate(draft['token'], row)

    def test_readback_checks_identity_and_amount_in_isolated_database(self):
        retail_draft = self.book.preview('retail', self.r, 7500)
        retail_draft['request']['salesGoodsPriceAdjustmentList'][0]['skuBarcode'] = 'WRONG'
        with self.assertRaises(ValueError):
            preview._readback(retail_draft, self.r)
        for field, value in [('skuId','999'), ('quotedPrice', 47), ('unit', '盒')]:
            quote = self.book.preview('quote', self.q, 4501, **PERIOD)
            quote['request']['tradeQuotationGoodsDtoList'][0][field] = value
            with self.assertRaises(ValueError):
                preview._readback(quote, self.q)

    def test_parallel_replay_consumes_token_once(self):
        draft = self.book.preview('quote', self.q, 4510, **PERIOD)

        def retry(_):
            try:
                return self.book.simulate(draft['token'], self.q)['status']
            except ValueError:
                return 'blocked'

        with ThreadPoolExecutor(4) as pool:
            self.assertCountEqual(list(pool.map(retry, range(8))), ['simulated'] + ['blocked'] * 7)


if __name__ == '__main__':
    unittest.main()
