"""Synthetic, offline Jackyun contact/finance join and sales desk access tests."""
import datetime as dt
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import jky_financial as fin
import jackyun_api as api
import test_jky_settlement as fixture
import test_sales_scope as sales


def fetch(method, params):
    api._check_scope(method, params)
    buyer = params.get('role')=='1' or params.get('countDim')==4
    name = '示例客户' if buyer else '示例供方'
    if method == api.CONTACTS:
        rows = [dict(id=98111, role=params['role'], companyInfoList=[{'companyId':11}], phone='隐私号码', unitName=name),
                dict(id=98112, role=params['role'], companyInfoList=[{'companyld':'22'}], unitName='异主体'),
                dict(id=98113, role=params['role'], companyInfoList=[{'companyld':'11'}], unitName=name+'新户')]
    elif method == fin.METHODS['customer_balance']:
        if 'unitIdsStr' in params:
            assert params['unitIdsStr']=='98111,98113'
        rows = [dict(companyId='11',companyName='本公司',unitId='98111',unitName=name,fc_code='CNY',endPeriodBalance='0')]
    else:
        rows = []
    return dict(code=200,result=dict(data=rows,total=len(rows)))


class Directory(fixture.Local):
    def read(self, company='11'):
        return fin.customer_directory(self.file, company)

    def collect(self, src=fetch, **kwargs):
        call = Mock(side_effect=src)
        fin.refresh_current(self.file,fixture.CONFIG,call,balance_units=True,**kwargs)
        return call

    def test_explicit_field_and_company_gate_without_extra_request(self):
        regular = self.collect()
        self.assertEqual(self.read()['names'],['示例客户'])
        self.assertFalse(self.read()['complete'])
        self.assertNotIn('新户',self.file.read_text())
        opt = self.collect(customer_name_field='unitName')
        self.assertEqual(opt.call_args_list,regular.call_args_list)
        self.assertEqual(self.read(),dict(names=['示例客户','示例客户新户'],state='ready',
                                         observed_at=fixture.NOW.strftime(fin.TIME),complete=True))
        for value in ('隐私号码','异主体','示例供方新户','98111','98112','98113'):
            self.assertNotIn(value,self.file.read_text())
        self.assertNotIn('新户',str(fin.read(self.file,dict(kind='customer_balance'))))
        self.assertEqual(self.read('22')['names'],[])
        self.now.return_value += dt.timedelta(hours=25)
        self.assertEqual(self.read()['state'],'stale')
        self.assertEqual(self.read()['names'],[])

    def test_disabled_by_default_including_old_snapshots(self):
        call=Mock(side_effect=fetch)
        fin.refresh_current(self.file,fixture.CONFIG,call)
        self.assertFalse(any(c.args[0]==api.CONTACTS for c in call.call_args_list))
        self.assertEqual(self.read()['state'],'unavailable')
        call.reset_mock()
        for options in (dict(customer_name_field='unitName'),dict(balance_units=True,customer_name_field='phone')):
            with self.assertRaises(ValueError):
                fin.refresh_current(self.file,fixture.CONFIG,call,**options)
        call.assert_not_called()

    def test_mismatched_name_field_missing_proof_and_duplicate_names(self):
        for kind in ('mismatch','no_balance_rows','duplicates'):
            def altered(method,p):
                data=fetch(method,p)
                if method==api.CONTACTS:
                    rows=data['result']['data']
                    if kind=='mismatch':
                        rows[0]['unitName']='别名'
                    if kind=='duplicates':
                        rows[2]['unitName']=rows[0]['unitName']
                elif method==fin.METHODS['customer_balance'] and kind=='no_balance_rows':
                    data['result']=dict(data=[],total=0)
                return data
            self.collect(altered,customer_name_field='unitName')
            self.assertEqual(self.read()['names'],['示例客户'] if kind=='mismatch' else [])
            self.assertFalse(self.read()['complete'])

    def test_failed_sync_removes_choices_without_breaking_finance(self):
        self.collect(customer_name_field='unitName')
        def removed(method,p):
            if method==api.CONTACTS:
                raise api.UnitsUnsubscribedError('不可显示')
            return fetch(method,p)
        self.collect(removed,customer_name_field='unitName')
        self.assertEqual(self.read()['names'],[])
        self.assertEqual(fin.read(self.file,{'kind':'customer_balance'})['sync_error'],'units_unsubscribed')
        self.assertNotIn('不可显示',str(self.read()))


class DirectoryHttp(unittest.TestCase):
    login=sales.SalesScope.login
    publish=sales.SalesScope.publish

    def setUp(self):
        sales.SalesScope.setUp(self)
        self.file=Path(os.environ['ERP_DB']).with_name('finance.json')
        fin.refresh_current(self.file,fixture.CONFIG,fetch,balance_units=True,customer_name_field='unitName')
        os.environ.update(ERP_JKY_FINANCE_FILE=str(self.file),ERP_JKY_CUSTOMER_COMPANY_ID='11')

    def test_admin_customer_suggestions_are_neither_filters_nor_sales_accessible(self):
        line=sales.query('line',line_id=sales.ID[0])
        for path in (line,sales.query('rules'),sales.query('batch')):
            data=self.client.call(path)
            self.assertEqual(data['customer_directory']['names'],['示例客户','示例客户新户'])
            self.assertNotIn('示例供方',str(data))
        self.assertNotIn('customer_directory',self.client.call(sales.query('batch',summary='1')))
        for who in (self.client,self.a):
            self.assertNotIn('示例客户新户',str(who.call(sales.query('source'))))
        self.assertNotIn('customer_directory',self.a.call(line))
        os.environ.pop('ERP_JKY_CUSTOMER_COMPANY_ID')
        self.assertNotIn('customer_directory',self.client.call(line))

    def test_finance_must_also_have_finance_module(self):
        os.environ['ERP_UNIFIED_ADMIN']='0'
        self.client.call(sales.STAFF+'/credentials',dict(operation='create',username='financeDD',
            role='finance',password=self.password))
        finance=self.login('financeDD')
        self.assertTrue(finance.call(sales.query('rules'))['customer_directory']['names'])
        user=next(u for u in self.client.call(sales.STAFF)['rows'] if u['name']=='financeDD')
        self.client.call(sales.SCOPE,dict(username='financeDD',version=user['version'],modules=['sales']))
        fresh=self.login('financeDD')
        self.assertNotIn('customer_directory',fresh.call(sales.query('rules')))
