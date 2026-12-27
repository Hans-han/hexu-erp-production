"""Offline checks for the private workstation finance bridge."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import jackyun_api as api
import jky_financial as fin
from qa import local_jky_finance as local


START, END = '2026-11-25 00:00:00', '2026-12-24 18:30:00'


def page(rows):
    return dict(code=200, result=dict(data=rows, total=len(rows)))


class LocalFinanceTest(unittest.TestCase):
    payable_scope = '2,7,11,12,13,17,21,22'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.history = self.root / local.HISTORY
        self.app = object()
        self.patch(fin, '_now', return_value=datetime(2026, 12, 24, 19))
        self.patch(local.time, 'sleep')
        self.api = self.patch(api, 'call', side_effect=self.reply)

    def patch(self, target, name, **kwargs):
        p = patch.object(target, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def reply(self, method, params, app, timeout):
        self.assertIs(self.app, app)
        api._check_scope(method, params)
        company = dict(companyId='11', companyName='模拟公司')
        if method == api.COMPANIES:
            return dict(code=200, result=dict(data=dict(company, total=1, pageIndex=0)))
        if method == api.SETTLEMENT:
            batch = []
            if params['gmtCreatedBegin'] == START and params['hasQueryHistory'] == 1:
                header = dict(companyId='11', settleNo='XSJS0001', settleStatus=2010, gmtCreate=START,
                              settleFee='12.34', chargeCurrencyCode='CNY')
                batch = [dict(tradeNo='JKY1,JKY2', tradeSettleOrder=header)]
            return dict(code=200, result=dict(data=dict(tradeSettleOrderDtoList=batch, total=len(batch))))
        if method == api.CONTACTS:
            return page([dict(id='901', role=params['role'], companyInfoList=[{'companyld': '11'}],
                              phone='DO-NOT-KEEP'),
                         dict(id='902', role=params['role'], companyInfoList=[{'companyId': '12'}])])
        if method == fin.METHODS['customer_balance']:
            self.assertEqual('901', params['unitIdsStr'])
            self.assertEqual(('2026-11', '2026-12'), (params['startYearMonth'], params['endYearMonth']))
            self.assertEqual(('11', 'CNY'), (params['companyIds'], params['fcCode']))
            name = {4: '模拟客户', 5: '模拟供应商'}[params['countDim']]
            return page([dict(company, unitId='901', unitName=name, fc_code='CNY',
                              endPeriodBalance='14.30', availableBalance=None)])
        if method == fin.METHODS['sales']:
            self.assertEqual((START, END, '18'), (params['startCreateDate'], params['endCreateDate'],
                                                params['billSource']))
            return page([dict(company, unitName='模拟客户', fcCode='CNY', billDate=START,
                              createDate=END, billNum='XS1', billId='13', billSource='18',
                              billType=40, trValue='12.34', wfSign=1, sourceBillNum='XSJS0001',
                              tradeNo='DO-NOT-KEEP')])
        self.assertEqual(fin.METHODS['payable'], method)
        self.assertEqual((START, END, self.payable_scope),
                         (params['startBillDate'], params['endBillDate'], params['billSource']))
        return page([dict(company, unitName='模拟供应商', billDate=END, billNum='YF', id='7',
                          billSource='22', status=3, recInTrValue=10, payOutTrValue='0.20')])

    def collect(self):
        return local.collect(self.app, self.root, START, END)

    def seed_old_history(self, *, payable='2,11,12,13,21,22', company='11', populated=None):
        scope = dict(companyId=company, sales='18', payable=payable)
        sources = {key: dict(start=START, end=END, rows=[], observed_at=END) for key in ('sales', 'payable')}
        if populated:
            sources[populated]['rows'].append(dict(dict.fromkeys(fin.FIELDS), company='模拟公司',
                                                  unit='模拟单位', bill_no='B1', date=END))
        doc = dict(format=fin.LIVE, scope=scope, sources=sources, failures=dict.fromkeys(fin.DIMENSIONS, 'pending'),
                   attempted_at=END)
        fin._write(self.history, lambda _: fin._validate(doc), mode=0o600)

    def test_automatic_empty_scope_upgrade_reads_both_purchase_sources(self):
        self.seed_old_history()

        def purchase(method, *args, **kwargs):
            payload = self.reply(method, *args, **kwargs)
            if method == fin.METHODS['payable']:
                raw = payload['result']['data'][0]
                return page([dict(raw, billSource=code, id=str(code), billNum='P'+str(code)) for code in (7, 17)])
            return payload

        self.api.side_effect = purchase
        self.assertEqual(2, self.collect()['payable'])
        doc = fin._load(self.history)
        self.assertEqual(self.payable_scope, doc['scope']['payable'])
        self.assertEqual({'P7', 'P17'}, {row['bill_no'] for row in doc['sources']['payable']['rows']})
        self.assertEqual(1, len(local.load_links(self.root)))

    def test_failed_upgrade_keeps_history_and_can_retry(self):
        self.seed_old_history()
        before = self.history.read_bytes()
        for target in ('payable', 'sales'):
            def unavailable(method, *args, **kwargs):
                if method == fin.METHODS[target]:
                    raise OSError()
                return self.reply(method, *args, **kwargs)

            self.api.side_effect = unavailable
            with self.assertRaisesRegex(ValueError, '已保留原财务快照'):
                self.collect()
            self.assertEqual(before, self.history.read_bytes())
            self.assertFalse((self.root / local.LINKS).exists())
            self.assertFalse((self.root / local.SETTLEMENTS).exists())
        self.api.side_effect = self.reply
        self.assertEqual(1, self.collect()['payable'])

    def test_scope_upgrade_refuses_existing_rows_other_sources_or_company(self):
        for params in (dict(populated='sales'), dict(populated='payable'), dict(company='12'), dict(payable='22')):
            self.seed_old_history(**params)
            before = self.history.read_bytes()
            self.api.reset_mock()
            with self.assertRaises(ValueError):
                self.collect()
            self.assertEqual([api.COMPANIES], [c.args[0] for c in self.api.call_args_list])
            self.assertEqual(before, self.history.read_bytes())

    def test_pinned_scope_is_never_automatically_migrated(self):
        self.seed_old_history()
        path = self.root / local.CONFIG
        path.write_text(json.dumps(dict(companyId='11', **local.SOURCES)))
        path.chmod(0o600)
        before = self.history.read_bytes()
        with self.assertRaises(ValueError):
            self.collect()
        self.api.assert_not_called()
        self.assertEqual(before, self.history.read_bytes())
        self.payable_scope = '2,11,12,13,21,22'
        path.write_text(json.dumps(dict(companyId='11', sales='18', payable=self.payable_scope)))
        self.assertEqual(1, self.collect()['payable'])
        self.assertEqual(self.payable_scope, fin._load(self.history)['scope']['payable'])

    def test_private_live_history(self):
        self.assertEqual(dict(sales=1, payable=1, customer_balance=1, supplier_balance=1,
                              links=1, calls=7, settlements=1, settlement_calls=10), self.collect())
        archive = fin._read_json(self.root / local.SETTLEMENTS)
        self.assertEqual(('11', START, END), (archive['company'], archive['start'], archive['end']))
        self.assertEqual(['JKY1', 'JKY2'], archive['rows'][0]['order_nos'])
        self.assertEqual(1234, archive['rows'][0]['amount_cents'])
        self.assertEqual(local.load_links(self.root)[0]['source_bill_no'], archive['rows'][0]['settle_no'])
        self.assertEqual([dict(bill_no='XS1', source_bill_no='XSJS0001')], local.load_links(self.root))
        for path in self.root.iterdir():
            self.assertEqual(0o600, path.stat().st_mode & 0o777)
            self.assertNotIn('DO-NOT-KEEP', path.read_text())
        amounts = dict(sales=('amount_cents', 1234), customer_balance=('amount_cents', 1430),
                       supplier_balance=('amount_cents', 1430), payable=('outgo_cents', 20))
        for kind, (field, value) in amounts.items():
            desk = fin.read(self.history, dict(kind=kind))
            self.assertEqual(value, desk['rows'][0][field])
            self.assertEqual(1, desk['total'])
        self.assertEqual(['模拟客户'], fin.customer_directory(self.history, '11')['names'])
        self.assertEqual([], fin.customer_directory(self.history, '12')['names'])

    def test_nullable_directory_metadata_still_checks_role_and_company(self):
        def directory(method, params, *args, **kwargs):
            payload=self.reply(method, params, *args, **kwargs)
            if method==api.CONTACTS:
                payload['result']['pageInfo']=None
                payload['result']['data'][0].update(changes)
            return payload
        self.api.side_effect=directory
        changes={}
        self.assertEqual(self.collect()['customer_balance'],1)
        for changes,flag in [({'role':'3'},'role_mismatches'),({'companyInfoList':[]},'missing_affiliations')]:
            result=self.collect()
            self.assertEqual((result['customer_balance'],result['supplier_balance']),('validation','validation'))
            report=fin._read_json(self.root/'finance-check.json')
            self.assertTrue(report['contacts1']['null_page_info'])
            self.assertEqual(report['contacts1'][flag],1)
            self.assertNotIn('DO-NOT-KEEP',str(report))

    def test_scope_fails_closed(self):
        for params in [dict(pageIndex=1, pageSize=20), dict(pageIndex=0, pageSize=20, other=''),
                       dict(pageIndex=False, pageSize=20), dict(pageIndex=0, pageSize=21)]:
            with self.assertRaises(ValueError):
                api._check_scope(api.COMPANIES, params)
        self.api.side_effect = None
        self.api.return_value = page([dict(companyId='11'), dict(companyId='12')])
        with self.assertRaises(ValueError):
            self.collect()
        self.assertEqual(1, self.api.call_count)
        self.assertFalse(self.history.exists())

    def test_manual_config_and_window_guards(self):
        path = self.root / local.CONFIG
        path.write_text(json.dumps(dict(companyId='11', **local.SOURCES)))
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.collect()
        path.chmod(0o600)
        with self.assertRaises(ValueError):
            local.collect(self.app, self.root, '2026-11-01 00:00:00', END)
        self.api.assert_not_called()
        self.assertEqual(6, self.collect()['calls'])
        self.assertNotIn(api.COMPANIES, [c.args[0] for c in self.api.call_args_list])
        before = self.history.read_bytes()
        path.write_text(json.dumps(dict(companyId='12', **local.SOURCES)))
        with self.assertRaises(ValueError):
            self.collect()
        self.assertEqual(before, self.history.read_bytes())

    def test_restricted_source_keeps_old_watermark_without_links(self):
        self.collect()
        original = fin._load(self.history)['sources']['sales']

        def restricted(method, *args, **kwargs):
            payload = self.reply(method, *args, **kwargs)
            if method == fin.METHODS['sales']:
                payload['result']['noPrivilegeItem'] = ['trValue']
            if method == api.CONTACTS:
                raise api.UnitsUnsubscribedError()
            return payload

        self.api.side_effect = restricted
        result = self.collect()
        self.assertEqual('validation', result['sales'])
        self.assertEqual('units_unsubscribed', result['customer_balance'])
        self.assertEqual('units_unsubscribed', result['supplier_balance'])
        self.assertEqual(4, result['calls'])
        self.assertEqual(1, result['payable'])
        self.assertEqual([], local.load_links(self.root))
        self.assertEqual(original, fin._load(self.history)['sources']['sales'])

    def test_links_never_guess_or_join_stale_sales(self):
        self.collect()
        links = self.root / local.LINKS
        old = links.read_bytes()

        def ambiguous(method, *args, **kwargs):
            payload = self.reply(method, *args, **kwargs)
            if method == fin.METHODS['sales']:
                payload['result']['data'][0].update(sourceBillNum='XSJS1,XSJS2', trValue=5)
            return payload

        self.api.side_effect = ambiguous
        self.assertEqual(0, self.collect()['links'])
        self.assertEqual([], local.load_links(self.root))
        links.write_bytes(old)
        self.assertEqual([], local.load_links(self.root))

    def test_settlement_failure_does_not_hide_sales_or_publish_partial_rows(self):
        self.collect()
        path = self.root / local.SETTLEMENTS
        original = path.read_bytes()

        def incomplete(method, *args, **kwargs):
            if method == api.SETTLEMENT:
                return dict(code=200, result=dict(data=dict(tradeSettleOrderDtoList=[], total=5)))
            return self.reply(method, *args, **kwargs)

        self.api.side_effect = incomplete
        result = self.collect()
        self.assertEqual('validation', result['settlements'])
        self.assertEqual(1, result['settlement_calls'])
        self.assertEqual(original, path.read_bytes())
        self.assertEqual(1, result['sales'])

    def test_budget_preserves_complete_categories(self):
        self.patch(fin, 'MAX_CALLS', new=6)
        result = self.collect()
        self.assertEqual(6, result['calls'])
        self.assertEqual(6, result['settlement_calls'])
        self.assertEqual('pending', result['settlements'])
        self.assertFalse((self.root / local.SETTLEMENTS).exists())
        self.assertEqual('pending', result['sales'])
        self.assertEqual(1, result['customer_balance'])
        self.assertEqual(1, result['payable'])
        self.assertEqual(1, result['supplier_balance'])
        self.assertEqual([], local.load_links(self.root))
