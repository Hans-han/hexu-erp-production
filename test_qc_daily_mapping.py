"""Offline checks with synthetic monthly workbooks only."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

import qc_daily_mapping as mapping
from test_qc_workbook import make, monthly


def sheet(month, payer, brand):
    return monthly(month).replace("主体甲", payer).replace("品牌甲", brand)


class DailyMapping(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book = Path(tmp.name) / "synthetic.xlsx"
        self.target = Path(tmp.name) / "secret-location.json"
        env = patch.dict(os.environ, ERP_QC_DAILY_MAPPING=str(self.target))
        env.start()
        self.addCleanup(env.stop)

    def run_tool(self, *sheets):
        self.book.write_bytes(base64.b64decode(make(*sheets)))
        with redirect_stdout(StringIO()) as out:
            mapping.main([str(self.book), str(self.target)])
        return out.getvalue()

    def test_recent_visible_sheet_by_date_only(self):
        message = self.run_tool(
            ("月表甲", sheet(9, "主体", "新品牌"), "visible"),
            ("月表乙", sheet(12, "主体", "隐藏品牌"), "hidden"),
            ("月表丙", sheet(8, "旧主体", "旧品牌"), "visible"))
        self.assertIn("2026-09-02", message)
        self.assertNotIn("新品牌", message)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertEqual(mapping.load(), ({}, {"主体": "新品牌"}))
        raw = self.target.read_text()
        for value in ("78", "2026", "隐藏", "旧主体", "总计", "SUM", "月表甲"):
            self.assertNotIn(value, raw)

    def test_ambiguous_empty_and_duplicate(self):
        message = self.run_tool(*[
            (f"表{i}", sheet(7, payer, brand), "visible")
            for i, (payer, brand) in enumerate([
                ("甲", "品牌1"), ("甲", "品牌2"), ("乙", ""), ("乙", "品牌1"),
                ("丙", "品牌1"), ("丙", "品牌1"), ("", "品牌2"), ("丁", "待核")])])
        self.assertIn("冲突 3 个", message)
        self.assertIn("缺回款主体 1 行", message)
        self.assertEqual(mapping.load(), ({}, {"丙": "品牌1"}))

    def test_never_fall_back_to_prior_month(self):
        self.run_tool(("旧", monthly(9), "visible"), ("新", sheet(10, "主体甲", ""), "visible"))
        self.assertEqual(mapping.load(), ({}, {}))

    def test_manual_override_and_duplicate_json_key(self):
        self.run_tool(("月表", monthly(), "visible"))
        data = json.loads(self.target.read_text())
        account = "12345678901234567890"
        data["by_account"][account] = {"payer": "主体乙", "brand": "品牌乙"}
        self.target.write_text(json.dumps(data))
        self.assertEqual(mapping.load(), ({account: ("主体乙", "品牌乙")}, {"主体甲": "品牌甲"}))
        for raw in ('{"version":1,"by_customer":{"A":"甲","A":"乙"},"by_account":{}}',
                    json.dumps(dict(data, by_account={"012": {"payer": "主体", "brand": "品牌"}})),
                    json.dumps(dict(data, by_customer={"甲": " "})), json.dumps(dict(data, version=True)),
                    json.dumps(dict(data, by_account={account: {"payer": "甲", "brand": "品牌", "other": 1}})),
                    "invalid-json", "{}", "null"):
            self.target.write_text(raw)
            with self.assertRaises(ValueError):
                mapping.load()

    def test_legacy_rows_never_become_verified_and_v2_requires_dated_evidence(self):
        fields=dict(payer='甲',brand='品牌',company_id='34',valid_from='2026-12-01',
                    valid_to='2026-12-25',evidence_ref='本地凭据编号')
        self.target.write_text(json.dumps(dict(version=1,by_customer={},by_account={'12':{'payer':'甲','brand':'品牌'}})))
        self.assertEqual(mapping.load_verified(),({}, {}, 'legacy_unverified'))
        for key in ('valid_from','valid_to','evidence_ref','company_id'):
            doc=dict(version=2,by_customer={},by_account={'12':[{k:v for k,v in fields.items() if k!=key}]})
            self.target.write_text(json.dumps(doc))
            self.assertEqual(mapping.load_verified(),({}, {}, 'invalid'))
        self.target.write_text(json.dumps(dict(version=2,by_customer={},by_account={'12':[fields]})))
        bindings,_,_=mapping.load_verified()
        row=dict(advertiser_id='12',company_id='34',customer='甲',mismatch=False)
        self.assertEqual(mapping.resolve(bindings,row,'2026-12-25'),(('甲','品牌'),'verified'))
        self.assertEqual(mapping.resolve(bindings,row,'2026-12-26'),(None,'outside_term'))
        self.assertEqual(mapping.resolve(bindings,dict(row,company_id='35'),'2026-12-25'),(None,'conflict'))

    def test_absent_and_unreadable_are_different(self):
        with self.assertRaises(ValueError) as err:
            mapping.load()
        self.assertNotIn(str(self.target), str(err.exception))
        with patch.dict(os.environ, ERP_QC_DAILY_MAPPING=""):
            self.assertEqual(mapping.load(), ({}, {}))

    def test_cannot_clobber_file_or_symlink(self):
        for symlink in (False, True):
            if symlink:
                self.target.symlink_to(self.book)
            else:
                self.target.write_text("original")
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()) as err:
                self.run_tool(("月表", monthly(), "visible"))
            self.assertIn("已存在", err.getvalue())
            self.assertNotIn(str(self.target), err.getvalue())
            self.assertEqual(self.target.read_bytes(), self.book.read_bytes() if symlink else b"original")
            self.target.unlink()
            self.assertEqual(list(self.book.parent.iterdir()), [self.book])

    def test_dates(self):
        for header in (["2026年2月1日", "2/28/26"], ["2/28/2026", "2-1"]):
            self.assertEqual(mapping._latest_day(header).isoformat(), "2026-02-28")
        for header in (["1/1"], ["2/29/26"], ["2026-12-31", "2027-1-1"]):
            with self.assertRaises(ValueError):
                mapping._latest_day(header)
