"""Offline cross-screen checks for compact advertising, contract and collection flows."""
from urllib.parse import urlencode
from unittest.mock import patch
import unittest

import employee_bridge
import employee_feishu
import server
import test_ad_monitor as ad
import test_business_desks as fixture
import test_collection_desk as pool


class Workspace(unittest.TestCase):
    def setUp(self):
        self.site = fixture.Desks()
        self.addCleanup(self.site.doCleanups)
        self.site.setUp()
        self.admin = self.site.client
        self.preview = self.site.login('preview')
        clock = patch('trade.today',return_value=ad.NOW.date())
        clock.start()
        self.addCleanup(clock.stop)

    def ask(self, text):
        return self.preview.call('/api/assistant', dict(agent='ads', model='builtin',
            messages=[dict(role='user',content=text)]))

    def test_balance_card_and_private_message_match_monitor(self):
        self.admin.call('/api/ad-monitor',ad.balance())
        monitor = self.preview.call('/api/ad-monitor')['rows'][0]
        response = self.ask('千川余额预警')
        self.assertIn('不足两日', response['answer'])
        self.assertNotIn('暂无日报', response['answer'])
        card = response['detail']['card']
        row = card['rows'][0]
        self.assertEqual(row['balance'], monitor['balance_cents'])
        self.assertEqual(row['average'], 10000000)
        self.assertEqual(row['threshold'], 20000000)
        self.assertEqual(row['status'], monitor['status'])
        self.assertNotIn(ad.balance()['reference'], str(response))
        query = card['query']
        query['args']['date'] = '2026-12-13'
        older = self.preview.call('/api/assistant',dict(agent='ads',query=query))
        self.assertIsNone(older['detail']['card']['rows'][0]['balance'])
        query['args']['start'] = '2026-12-01'
        self.preview.call('/api/assistant',dict(agent='ads',query=query),expected=400)
        # No client is invoked: inspect the ERP card at the delivery boundary.
        request = employee_bridge.envelope(employee_feishu._config(),dict(self.site.event,content='千川余额预警'))
        with patch.object(employee_bridge.delivery,'_outbound',return_value={'status':'accepted'}) as mock:
            employee_bridge.inbox(request)
            self.assertEqual(mock.call_args.args[-1]['rows'], card['rows'])
        self.site.cli.assert_not_called()

    def test_missing_balance_and_threshold_equality(self):
        text='账户'+ad.AID+'余额'
        self.assertIn('缺单户余额',self.ask(text)['answer'])
        self.assertEqual(self.ask('账户'+ad.BID+'余额')['detail']['card']['total'],0)
        self.admin.call('/api/ad-monitor',ad.balance(balance='200000.00'))
        self.assertIn('余额充足',self.ask(text)['answer'])
        self.assertIn('千川消耗',self.ask('昨天消耗')['answer'])
        self.assertRaises(server.ResponseError, employee_bridge.inbox,
            employee_bridge.envelope(employee_feishu._config(),
               dict(self.site.event,content='余额预警',sender_id='ou_employee2')))

    def test_effective_rate_is_coverage_checked_and_private(self):
        base = '/api/rebate-contracts'
        terms = dict(client='某企业',product='巨量千川',account_id=ad.AID,customer_bps=125,
                     start_date='2026-12-07',end_date='2026-12-13',reference='private-ref',action='create')
        path = base+'?'+urlencode(dict(client=terms['client'],product=terms['product'],accounts=ad.AID,
            company_id='34',start=terms['start_date'],end=terms['end_date']))
        self.assertFalse(self.admin.call(path)['matched'])
        self.admin.call(base,terms)
        result = self.admin.call(path)
        self.assertEqual(result['customer_bps'],125)
        self.assertIn('对客合同 #',result['source'])
        self.assertNotIn('private-ref',str(result))
        self.preview.call(path,expected=403)
        for other in (path.replace('2026-12-07','2026-12-06'),path.replace('company_id=34','company_id=99'),
                      path.replace(ad.AID,ad.AID+','+ad.BID)):
            denied = self.admin.call(other)
            self.assertFalse(denied['matched'])
            self.assertIsNone(denied['customer_bps'])
        self.admin.call(base,dict(terms,start_date='2026-12-14',end_date='2026-12-20'))
        self.assertIn('多条',self.admin.call(path.replace('2026-12-13','2026-12-14'))['issue'])


class SplitHistory(unittest.TestCase):
    def test_filter_day_and_page_without_disclosing_restricted_receipts(self):
        fx = pool.CollectionTests()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        for n in range(52):
            fx.post(pool.ADMIN,**dict(pool.SPLIT,ref='S-'+str(n)))
        args = dict(view='split',date=pool.DAY,history_day=pool.DAY,account=pool.SPLIT['lines'][0]['account'])
        first, second = fx.read(**args),fx.read(offset='50',**args)
        self.assertEqual((first['total'],len(first['history']),len(second['history'])),(52,50,2))
        self.assertEqual(len({p['ref'] for p in first['history']+second['history']}),52)
        self.assertEqual(fx.read(pool.PREVIEW,**args)['total'],0)
        self.assertEqual(fx.read(**dict(args,history_day='2026-07-03'))['total'],0)
        with self.assertRaises(ValueError):
            fx.read(offset='-1',**args)
