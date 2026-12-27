"""Regression for a rate-only preview with tiny, dual-labelled official spend."""
from contextlib import closing, contextmanager, ExitStack
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import agent_read
import auto_profit
import material_feed
from test_material_feed import BASE, ENV, HEADER, POLICY
from test_rebate_contracts import mk_db, mk_who, post

AUTO = dict(BASE, algorithm="auto_2026")


@contextmanager
def fixture():
    """Use the same isolated official feed for the Python and browser tests."""
    with tempfile.TemporaryDirectory() as folder, closing(mk_db()) as db, \
            patch.dict(os.environ, ERP_MATERIAL_FILE=str(Path(folder) / "catalog.json"), **ENV):
        # Both shares round to zero at one-basis-point precision. Reward the
        # original 49 + 49 yuan instead, rounding only the combined amount.
        raw = (HEADER + "2026-01-02,111,777,49.00,是,Y\r\n"
                        "2026-01-02,111,778,1099951.00,否,N\r\n")
        material_feed.publish(raw.encode("utf-8-sig"), "synthetic", POLICY)
        account = dict(advertiser_id="111", customer="甲", company_id="51", mismatch=False)
        yield db, dict(days={
            BASE["ref_start"]: [dict(account, cost_cents=100_000_000)],
            BASE["start"]: [dict(account, cost_cents=110_000_000)],
        })


class SupplementTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.db, self.feed = stack.enter_context(fixture())

    def preview(self, **changes):
        return agent_read.profit(self.feed, dict(AUTO, **changes), contract_db=self.db)

    def create_contract(self):
        post(self.db, dict(action="create", client="甲", product=BASE["product"],
                           account_id="111", start_date=BASE["start"], end_date=BASE["end"],
                           customer_bps=100, reference="合成合同"),
             mk_who(self.db, "finance", "fin"), self.feed)

    def test_only_customer_rate_changes_without_storing_it(self):
        before = self.preview()
        self.assertEqual((before["material"], before["customer"], before["profit"]), (245, None, None))
        self.assertEqual((before["inputs"]["quality_bps"], before["inputs"]["first_bps"]), (0, 0))
        changes = self.db.total_changes
        result = self.preview(supplement_customer_bps=100)
        summary = result["material_summary"]
        self.assertEqual((summary["quality_cents"], summary["first_cents"], summary["overlap_cents"]),
                         (4900, 4900, 4900))
        self.assertEqual(summary, before["material_summary"])
        self.assertEqual((result["material"], result["growth"], result["increment"], result["total"]),
                         (245, None, 150_000, None))
        self.assertEqual((result["customer"], result["profit"]), (1_100_000, None))
        self.assertIn("试算", result["customer_source"])
        self.assertIsNone(result["version"])
        self.assertIsNone(self.preview()["customer"])
        self.assertEqual(self.db.total_changes, changes)

    def test_active_contract_overrides_supplement_including_zero(self):
        self.feed["days"][BASE["ref_start"]][0]["cost_cents"] = 95_000_000
        self.create_contract()
        original = self.preview()
        self.assertEqual((original["material"], original["profit"]), (245, 225_245))
        for rate in (0, 300):
            with self.subTest(rate=rate):
                result = self.preview(supplement_customer_bps=rate)
                for key in ("customer", "customer_source", "material", "total", "profit"):
                    self.assertEqual(result[key], original[key])
                self.assertIn("未采用", "".join(result["issues"]))

    def test_cannot_bypass_partial_contract(self):
        self.create_contract()
        day = "2026-01-03"
        self.feed["days"][day] = [dict(self.feed["days"][BASE["start"]][0], cost_cents=0)]
        with self.assertRaisesRegex(ValueError, "部分日期"):
            self.preview(end=day, supplement_customer_bps=100)
        for rows in self.feed["days"].values():
            rows.append(dict(rows[0], advertiser_id="222"))
        with self.assertRaisesRegex(ValueError, "部分账户"):
            self.preview(account_id="", supplement_customer_bps=100)

    def test_missing_or_changed_official_material_never_means_zero(self):
        self.assertEqual(self.preview(supplement_customer_bps=100)["material"], 245)
        self.feed["days"][BASE["start"]][0]["cost_cents"] += 1
        for present in (True, False):
            with self.subTest(present=present):
                if not present:
                    Path(os.environ["ERP_MATERIAL_FILE"]).unlink()
                result = self.preview(supplement_customer_bps=100)
                self.assertTrue(result["issues"])
                for key in ("material", "total", "profit"):
                    self.assertIsNone(result[key])
                self.assertIsNone(result["inputs"]["quality_bps"])
                self.assertIsNone(result["inputs"]["first_bps"])

    def test_missing_reference_and_true_zero_remain_distinct(self):
        days = self.feed["days"]
        reference = days.pop(BASE["ref_start"])
        missing = self.preview(supplement_customer_bps=100)
        self.assertFalse(missing["complete"])
        self.assertIsNone(missing["profit"])
        self.assertFalse(missing.get("scenarios"))
        days[BASE["ref_start"]] = [dict(reference[0], cost_cents=0)]
        zero = self.preview(supplement_customer_bps=100)
        self.assertTrue(zero["policy_pending"])
        self.assertIsNone(zero["profit"])
        self.assertIsNone(zero["total"])
        self.assertEqual((zero["material"], zero["growth"], zero["increment"], zero["customer"]),
                         (245, None, 1_650_000, 1_100_000))
        self.assertIsNone(zero["version"])
        self.assertNotIn("scenarios", zero)

    def test_integer_basis_points_including_zero_only(self):
        self.feed["days"][BASE["ref_start"]][0]["cost_cents"] = 95_000_000
        for rate in (0, 1, 10_000):
            with self.subTest(rate=rate):
                result = self.preview(supplement_customer_bps=rate)
                self.assertEqual(result["customer"], rate * 11_000)
                self.assertEqual(result["profit"], 1_325_245 - rate * 11_000)
        for rate in (None, False, True, -1, 10_001, 50_000, 0.5, 100.0, "100", [], {}):
            with self.subTest(rate=rate), self.assertRaisesRegex(ValueError, "整数基点"):
                self.preview(supplement_customer_bps=rate)

    def test_two_part_is_not_full_profit_even_with_contract_or_materials(self):
        self.create_contract()
        before = self.preview(rebate_basis="growth_increment")
        self.assertEqual((before["customer"], before["growth"], before["increment"]),
                         (1_100_000, None, 150_000))
        self.assertTrue(before["policy_pending"])
        self.assertIsNone(before["total"])
        self.feed["days"][BASE["ref_start"]][0]["cost_cents"] = 95_000_000
        result = self.preview(rebate_basis="growth_increment")
        self.assertEqual((result["customer"], result["growth"], result["increment"], result["total"]),
                         (1_100_000, 1_100_000, 225_000, 1_325_000))
        self.assertFalse(result["policy_pending"])
        for key in ("material", "profit", "version"):
            self.assertIsNone(result[key])
        self.assertNotIn("material_summary", result)
        self.assertNotIn("scenarios", result)

    def test_cannot_mix_manual_fields_or_save(self):
        for field in ("quality_bps", "first_bps", "customer_bps", "customer_amount", "material_rows",
                      "target_bps", "save"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.preview(supplement_customer_bps=100, **{field: 1})
        for demo in (True, False):
            with self.subTest(demo=demo), self.assertRaisesRegex(ValueError, "代理商"):
                auto_profit.preview(self.db, dict(AUTO, supplement_customer_bps=100),
                                    role="finance", demo=demo)
