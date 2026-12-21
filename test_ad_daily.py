"""Isolated Beijing daily summary for personal Feishu subscriptions."""
import json
import os
import unittest
from unittest.mock import patch

import ad_monitor
import test_ad_monitor as fixtures


YESTERDAY = '2026-12-13'
PREVIOUS = '2026-12-12'


class DailySummary(unittest.TestCase):
    setUp = fixtures.AdMonitorTests.setUp
    save = fixtures.AdMonitorTests.save
    write = fixtures.AdMonitorTests.write

    def summary(self, observation=fixtures.DAY, who=fixtures.ADMIN):
        self.save()
        return ad_monitor.summary(self.db, who, 'day', observation)

    def test_closed_day_only_with_independent_channels_and_no_identity(self):
        self.days[fixtures.DAY] = [fixtures.entry(amount=999999)]
        self.days[YESTERDAY][1]['cost_cents'] = 0
        self.days[PREVIOUS].reverse()
        self.save()
        self.write(fixtures.split())
        self.write(fixtures.split(account_id=fixtures.BID, cost_cents=0, grant='0', standard='0'))
        s = self.summary()
        self.assertEqual((s['start'], s['end'], s['days'], s['reported_days']),
                         (YESTERDAY, YESTERDAY, 1, 1))
        self.assertEqual((s['accounts'], s['active_accounts'], s['complete_accounts']), (2, 1, 2))
        self.assertEqual((s['known_cents'], s['total_cents'], s['previous_cents'], s['diff_cents']),
                         (10000000, 10000000, 20000000, -10000000))
        self.assertEqual((s['grant_cents'], s['non_grant_cents'], s['standard_cents']),
                         (10570, 9989430, 1834))
        self.assertEqual((s['bid_cents'], s['bid_grant_cents']), (22000000, 11200))
        payload = json.dumps(s, ensure_ascii=False)
        for name in (fixtures.AID, fixtures.BID, '某企业', '某账户', '正式推广明细', fixtures.ADMIN['name']):
            self.assertNotIn(name, payload)

    def test_absent_empty_partial_and_real_zero_are_distinct(self):
        del self.days[YESTERDAY]
        for _ in range(2):
            s = self.summary()
            self.assertEqual((s['reported_days'], s['missing_days'], s['accounts']), (0, [YESTERDAY], 0))
            for key in ('total_cents', 'known_cents', 'bid_cents', 'diff_cents', 'active_accounts'):
                self.assertIsNone(s[key])
            self.days[YESTERDAY] = []
        self.days[YESTERDAY] = [fixtures.entry(amount=0), fixtures.entry(fixtures.BID, None)]
        s = self.summary()
        self.assertEqual((s['reported_days'], s['complete_accounts'], s['known_cents']), (1, 1, 0))
        self.assertIsNone(s['total_cents'])
        self.assertIsNone(s['active_accounts'])
        self.assertIsNone(s['diff_cents'])
        self.days[YESTERDAY][1]['cost_cents'] = 0
        s = self.summary()
        self.assertEqual((s['total_cents'], s['active_accounts'], s['diff_cents']), (0, 0, -20000000))

    def test_avoid_changes_for_missing_roster_or_transfers(self):
        a, b = fixtures.entry(), fixtures.entry(fixtures.BID)
        for rows in ([], [a], [a, fixtures.entry('777')], [dict(a, mismatch=True), b],
                     [dict(a, company_id='99'), b], [dict(a, cost_cents=None), b]):
            self.days[PREVIOUS] = rows
            s = self.summary()
            self.assertIsNone(s['previous_cents'])
            self.assertIsNone(s['diff_cents'])
            self.assertEqual(s['total_cents'], 20000000)
        self.days[PREVIOUS] = [a, b]
        self.days[YESTERDAY][0]['mismatch'] = True
        s = self.summary()
        self.assertEqual(s['mismatch_accounts'], 1)
        self.assertIsNone(s['diff_cents'])

    def test_invalid_grant_not_substituted_with_bid_or_commerce(self):
        row = self.days[YESTERDAY][0]
        row.update(roi2_split_issue='sum_mismatch', roi2_grant_cents=500, roi2_non_grant_cents=9999500,
                   bill_grant_mf=600, bill_non_grant_mf=1200, monitor_observed_at=fixtures.NOW.isoformat())
        self.days[YESTERDAY][1].update(roi2_grant_cents=0, roi2_non_grant_cents=10000000,
                                       monitor_observed_at=fixtures.NOW.isoformat())
        s = self.summary()
        self.assertEqual(s['split_issue_accounts'], 1)
        self.assertIsNone(s['grant_cents'])
        self.assertIsNone(s['non_grant_cents'])
        self.assertEqual(s['total_cents'], 20000000)
        del row['roi2_split_issue']
        self.assertEqual(self.summary()['grant_cents'], 500)

    def test_calendar_turns_and_zero_baseline(self):
        for day, yesterday, previous in (('2026-01-01', '2025-12-31', '2025-12-30'),
                                         ('2024-03-01', '2024-02-29', '2024-02-28')):
            self.days = {yesterday:[fixtures.entry(amount=5)], previous:[fixtures.entry(amount=0)]}
            s = self.summary(day)
            self.assertEqual((s['start'], s['previous_cents'], s['diff_cents']), (yesterday, 0, 5))
        for day in ('2026-12-15', '2026-02-29'):
            with self.assertRaises(ValueError):
                self.summary(day)

    def test_access_and_duplicate_rows_fail_closed(self):
        for who in (dict(fixtures.ADMIN, ad_scoped=True), dict(fixtures.ADMIN, name='agent-job'),
                    dict(fixtures.VIEW, name='other'), dict(fixtures.ADMIN, role='customer')):
            with self.assertRaises(PermissionError):
                self.summary(who=who)
        with patch.dict(os.environ, ERP_DEMO='1'), self.assertRaises(PermissionError):
            self.summary()
        with patch.dict(os.environ, ERP_REBATE_AGENT_ID='999'), self.assertRaises(ValueError):
            self.summary()
        self.days[PREVIOUS].append(fixtures.entry())
        with self.assertRaises(ValueError):
            self.summary()
