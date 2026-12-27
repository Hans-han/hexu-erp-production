"""Offline unit tests for qc_schedule.py."""
import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import marketing_oauth as mo
import oauth_profile as op
import qc_collect as qc
import qc_schedule as qs
from test_qc_collect import _make_bid


class QcScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.days_dir = self.state_dir / "days"
        self.days_dir.mkdir(parents=True, mode=0o700)
        os.chmod(self.state_dir, 0o700)
        self.start_day_path = self.root / "start-day"
        self.qc_profile = op.get_profile("qianchuan")
        self.prof_patch = patch.object(mo, "_PROFILE", self.qc_profile)
        self.prof_patch.start()
        self.addCleanup(self.prof_patch.stop)

    def _write_start_day(self, text, mode=0o600):
        self.start_day_path.write_text(text, encoding="utf-8")
        os.chmod(self.start_day_path, mode)

    def test_missing_start_day_runs_only_yesterday(self):
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", return_value={"status": "created"}
        ) as mock_collect:
            res = qs.run_schedule(
                state_dir=self.state_dir,
                start_day_path=self.root / "nonexistent-start-day",
                min_request_interval=0,
            )
        self.assertEqual(res["yesterday"], "2026-12-13")
        self.assertEqual(res["backfilled"], [])
        mock_collect.assert_called_once()
        self.assertEqual(mock_collect.call_args.kwargs["day"], "2026-12-13")

    def test_normal_schedule_ignores_historical_gaps_even_with_start_day(self):
        self._write_start_day("2026-12-01")
        with patch("qc_collect._beijing_today",return_value=dt.date(2026,12,14)),patch(
            "qc_collect.run_collect",return_value={"status":"created"}
        ) as collect:
            result=qs.run_schedule(state_dir=self.state_dir,start_day_path=self.start_day_path,min_request_interval=0)
        self.assertEqual(result["backfilled"],[])
        self.assertEqual([call.kwargs["day"] for call in collect.call_args_list],["2026-12-13"])

    def test_offline_plan_and_partial_standard_repair(self):
        self._write_start_day('2026-12-01')
        cfg = self.root/'agent.json'
        cfg.write_text(json.dumps(dict(agent_id=90,standard_report=dict(
            account_ids=['1001','1002'],require_all=True,unit='yuan'))))
        cfg.chmod(0o600)
        for n in (11,12):
            day = f'2026-12-{n}'
            bids = [dict(_make_bid(90,aid),standard_day=day,standard_cents=0)
                    for aid in (1001,1002)]
            if n == 11:
                bids[1]['standard_issue'] = 'unavailable'
            saved = self.days_dir / (day+'.json')
            saved.write_text(json.dumps(dict(day=day,agent_id=90,bids=bids,bills=[])))
            saved.chmod(0o600)
        with patch.object(qc,'_beijing_today',return_value=dt.date(2026,12,14)), \
                patch.object(qc,'run_collect',return_value=dict(status='updated',standard_coverage={'requested':2})) as fetch:
            result = qs.plan(self.state_dir,cfg,self.start_day_path,backfill=True)
            fetch.assert_not_called()
            self.assertEqual(result['backfill_days'],['2026-12-11','2026-12-10'])
            self.assertEqual(result['pending_days'],['2026-12-09','2026-12-08','2026-12-07'])
            self.assertEqual(result['standard_accounts'],2)
            live = qs.run_schedule(state_dir=self.state_dir,agent_config_path=cfg,
                                   start_day_path=self.start_day_path,backfill=True)
            self.assertEqual([call.kwargs['day'] for call in fetch.call_args_list],
                             [result['yesterday'],*result['backfill_days']])
            self.assertEqual(live['pending_days'],result['pending_days'])

    def test_schedule_plan_never_runs_the_job_and_backfill_requires_opt_in(self):
        with patch.dict(os.environ,{},clear=True), patch.object(qs,'run_schedule',return_value={}) as run, \
                patch.object(qs,'plan',return_value={}) as plan, patch('builtins.print'):
            self.assertEqual(qs.main(['--plan']),0)
            run.assert_not_called()
            self.assertFalse(plan.call_args.kwargs['backfill'])
            self.assertEqual(qs.main([]),0)
            run.assert_called_once_with(backfill=False)
            os.environ['HEXU_QC_BACKFILL']='1'
            self.assertEqual(qs.main([]),0)
            run.assert_called_with(backfill=True)

    def test_late_check_skips_complete_snapshot_and_rejects_foreign_file(self):
        day = '2026-12-13'
        cfg = self.root/'agent.json'
        cfg.write_text(json.dumps(dict(agent_id=90,standard_report=dict(account_ids=['1001'],unit='fen'))))
        cfg.chmod(0o600)
        target = self.days_dir/(day+'.json')
        def check():
            return qs.run_schedule(state_dir=self.state_dir,agent_config_path=cfg,missing_only=True)
        with patch.object(qc,'_beijing_today',return_value=dt.date(2026,12,14)), \
                patch.object(qc,'run_collect',return_value=dict(status='updated')) as fetch:
            self.assertEqual(check()['yesterday_status'],'updated')
            bid = dict(_make_bid(90,1001),standard_day=day)
            data = dict(day=day,agent_id=90,bids=[bid],bills=[])
            target.write_text(json.dumps(data))
            target.chmod(0o600)
            self.assertEqual(check()['yesterday_status'],'updated')
            bid['standard_cents'] = 0
            target.write_text(json.dumps(data))
            self.assertEqual(check()['yesterday_status'],'already_complete')
            target.write_text(json.dumps(dict(data,agent_id=91)))
            with self.assertRaises(qs.ScheduleError):
                check()
            self.assertEqual(fetch.call_count,2)

    def test_backfill_most_recent_max_two_cross_month_and_respects_start_day(self):
        # Today 2026-12-02 -> yesterday is 2026-12-01.
        # start-day = 2026-11-28. 2026-11-30 already exists.
        # Missing within window >= start-day: 2026-11-29, 2026-11-28 (max 2).
        self._write_start_day("2026-11-28\n")
        (self.days_dir / "2026-11-30.json").write_text("{}", encoding="utf-8")
        called_days = []

        def fake_collect(**kwargs):
            called_days.append(kwargs["day"])
            return {"status": "created"}

        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 2)), patch(
            "qc_collect.run_collect", side_effect=fake_collect
        ):
            res = qs.run_schedule(
                state_dir=self.state_dir,
                start_day_path=self.start_day_path, backfill=True,
                min_request_interval=0,
            )
        self.assertEqual(called_days, ["2026-12-01", "2026-11-29", "2026-11-28"])
        self.assertEqual(
            res["backfilled"],
            [{"day": "2026-11-29", "status": "created"}, {"day": "2026-11-28", "status": "created"}],
        )

    def test_backfill_stops_at_start_day_and_max_two_limit(self):
        # Today 2026-12-14 -> yesterday 2026-12-13.
        # All 6 prior days missing, start-day = 2026-12-12 -> only 2026-12-12 backfilled (never 2026-12-11)
        self._write_start_day("2026-12-12")
        called_days = []

        def fake_collect(**kwargs):
            called_days.append(kwargs["day"])
            return {"status": "created"}

        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", side_effect=fake_collect
        ):
            qs.run_schedule(
                state_dir=self.state_dir,
                start_day_path=self.start_day_path, backfill=True,
                min_request_interval=0,
            )
        self.assertEqual(called_days, ["2026-12-13", "2026-12-12"])

        # With start-day earlier (2026-12-01), still capped at max 2 extra (12-12, 12-11)
        self._write_start_day("2026-12-01")
        called_days.clear()
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", side_effect=fake_collect
        ):
            qs.run_schedule(
                state_dir=self.state_dir,
                start_day_path=self.start_day_path, backfill=True,
                min_request_interval=0,
            )
        self.assertEqual(called_days, ["2026-12-13", "2026-12-12", "2026-12-11"])

    def test_error_stops_immediately_without_further_calls(self):
        self._write_start_day("2026-12-01")
        called_days = []

        def fail_on_second(**kwargs):
            called_days.append(kwargs["day"])
            if len(called_days) == 2:
                raise qc.CollectError("上游限流")
            return {"status": "created"}

        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", side_effect=fail_on_second
        ):
            with self.assertRaises(qc.CollectError):
                qs.run_schedule(
                    state_dir=self.state_dir,
                    start_day_path=self.start_day_path, backfill=True,
                    min_request_interval=0,
                )
        self.assertEqual(called_days, ["2026-12-13", "2026-12-12"])

        # Yesterday failure does not attempt any backfill
        called_days.clear()
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", side_effect=qc.CollectError("昨天失败")
        ) as mock_y:
            with self.assertRaises(qc.CollectError):
                qs.run_schedule(
                    state_dir=self.state_dir,
                    start_day_path=self.start_day_path, backfill=True,
                    min_request_interval=0,
                )
            mock_y.assert_called_once()

    def test_invalid_start_day_permissions_or_format_rejected(self):
        self._write_start_day("2026-12-01", mode=0o644)
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", return_value={"status": "created"}
        ):
            with self.assertRaises(qs.ScheduleError):
                qs.run_schedule(state_dir=self.state_dir, start_day_path=self.start_day_path, backfill=True, min_request_interval=0)

        self._write_start_day("not-a-date", mode=0o600)
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", return_value={"status": "created"}
        ):
            with self.assertRaises(qs.ScheduleError):
                qs.run_schedule(state_dir=self.state_dir, start_day_path=self.start_day_path, backfill=True, min_request_interval=0)


if __name__ == "__main__":
    unittest.main()
