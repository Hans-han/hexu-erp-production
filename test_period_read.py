import unittest
from unittest.mock import patch
import os
import agent_read
import agent_feed
import rebate_contracts

class PeriodTest(unittest.TestCase):
    def setUp(self):
        self.a=dict(advertiser_id="100",advertiser_name="店",company_id="10",customer="甲",mismatch=False,cost_cents=100000)
        self.b=dict(self.a,customer="乙",company_id="11")
        self.feed=dict(version=1,days={"2026-12-01":[self.a],"2026-12-02":[dict(self.a,cost_cents=115000)]})
        self.scope=dict(client="甲",algorithm="auto_2026",ref_start="2026-12-01",ref_end="2026-12-01",
                        start="2026-12-02",end="2026-12-02",rebate_basis="growth_increment")

    def run_case(self,**kwargs):
        return agent_read.profit(self.feed, dict(self.scope,**kwargs))

    def test_old_period_and_future_account(self):
        original = self.run_case()
        self.feed["days"]["2026-12-03"]=[self.b,dict(self.a,advertiser_id="121")]
        out = self.run_case()
        self.assertEqual(out["scope_ids"],["100"])
        self.assertTrue(out["complete"])
        self.assertEqual(out["total"],original["total"])
        self.assertEqual((out["growth"],out["increment"],out["total"]),(1150,225,1375))
        self.assertIsNone(out["material"])
        self.assertIsNone(out["profit"])
        self.assertIn("1 户",out["scope_notice"])
        for rate, expected in ((100,1150),(0,0)):
            with self.subTest(rate=rate):
                supplement = self.run_case(supplement_customer_bps=rate)
                self.assertEqual((supplement["customer"],supplement["total"]), (expected,1375))
                self.assertIsNone(supplement["profit"])
        self.assertEqual(len(agent_read.profit_directory(self.feed)),3)
        self.assertEqual(len(agent_feed.historical_directory(self.feed,end_day=self.scope["end"])),1)
        for params in (dict(account_id="121"),dict(client="乙"),dict(rebate_basis="other"),dict(supplement_customer_bps=10001)):
            with self.assertRaises(ValueError):
                self.run_case(**params)
        self.feed["days"]["2026-12-02"]=[self.b]
        with self.assertRaises(ValueError):
            self.run_case()

    def test_ambiguous_company_id_blocks_trial_and_contract_without_changing_source(self):
        row=dict(self.a,advertiser_id='101',customer='同一公司编号的另一名称')
        self.feed['days'][self.scope['start']].append(row)
        with self.assertRaisesRegex(ValueError,'归属'):
            self.run_case(account_id='100')
        with self.assertRaisesRegex(ValueError,'归属'):
            rebate_contracts._infer_company_id(self.feed,'甲','100',self.scope['ref_start'],self.scope['end'])
        self.assertFalse(row['mismatch'])
        self.assertEqual(agent_feed.directory(self.feed),[])
        history,=agent_feed.historical_directory(self.feed)
        self.assertFalse(history['is_current'])
        self.assertEqual(history['reported_days'],1)

    def test_gap_transfer_and_duplicate_day(self):
        d=self.feed["days"]
        d["2026-12-10"]=d.pop("2026-12-02")
        d["2026-12-05"]=[dict(self.a,advertiser_id="101")]
        d["2026-12-06"]=[dict(self.b,advertiser_id="101")]
        self.assertEqual(self.run_case(start="2026-12-10",end="2026-12-10")["total"],1375)
        d["2026-12-10"]*=2
        with self.assertRaises(ValueError):
            self.run_case(start="2026-12-10",end="2026-12-11")

    def test_unknown_does_not_turn_into_zero(self):
        self.feed["days"]["2026-11-30"]=[dict(self.a,advertiser_id="110")]
        with self.assertRaises(ValueError):
            self.run_case()
        del self.feed["days"]["2026-11-30"]
        self.feed["days"]["2026-12-01"]=[]
        self.assertIsNone(self.run_case()["total"])
        self.feed["days"]["2026-12-01"]=[dict(self.a,cost_cents=0)]
        result=self.run_case()
        self.assertTrue(result["policy_pending"])
        self.assertEqual((result["growth"],result["increment"]), (None,1725))
        self.assertNotIn("scenarios",result)
        self.assertIsNone(result["total"])
        self.assertIsNone(result["version"])
        with patch.dict(os.environ,ERP_REBATE_AGENT_ID="111"):
            self.feed["agent_id"]=222
            with self.assertRaises(ValueError):
                self.run_case()
