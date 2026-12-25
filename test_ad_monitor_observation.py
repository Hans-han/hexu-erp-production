"""Account roster and balance revisions against isolated, dated reports."""
import unittest

import test_ad_monitor as fixture
from test_ad_monitor import ADMIN, AID, BID, DAY, balance, entry


NEW = '190000000000987656'
PRIOR = '2026-12-13'


class ObservationTests(unittest.TestCase):
    setUp = fixture.AdMonitorTests.setUp
    save = fixture.AdMonitorTests.save
    report = fixture.AdMonitorTests.report
    write = fixture.AdMonitorTests.write
    one = fixture.AdMonitorTests.one

    def test_new_account_only_identifies_itself_without_yesterdays_spend(self):
        self.days[DAY] = [entry(), entry(BID), entry(NEW, amount=78900)]
        self.save()
        report = self.report(ADMIN)
        self.assertEqual(report['summary']['accounts'], 3)
        row = next(r for r in report['rows'] if r['account_id'] == NEW)
        self.assertTrue(row['editable_balance'])
        self.assertFalse(row['editable_split'])
        self.write(balance(account_id=NEW, balance='200000'))
        report = self.report()
        row = next(r for r in report['rows'] if r['account_id'] == NEW)
        self.assertEqual(row['balance_cents'], 20000000)
        self.assertTrue(row['fresh'])
        self.assertEqual(row['status'], '缺日报')
        self.assertEqual(row['reported_days'], 0)
        self.assertEqual(len(row['missing']), 7)
        self.assertEqual(row['latest'], {})
        self.assertNotIn('balance_reference', row)
        for field in ('total_cents', 'known_cents', 'yesterday_cents', 'previous_cents',
                      'diff_cents', 'avg_cents', 'threshold_cents', 'alert'):
            self.assertIsNone(row[field], field)
        self.assertEqual(report['summary']['known_cents'], 140000000)
        self.assertEqual(report['summary']['complete_accounts'], 2)
        self.assertEqual(self.report(kind='week')['summary']['total_cents'], 140000000)
        self.assertNotIn(NEW, {r['account_id'] for r in self.report(day=PRIOR)['rows']})

    def test_only_new_account_and_unverified_identity(self):
        self.days = {DAY: [dict(entry(NEW), mismatch=True)]}
        self.save()
        row, = self.report(ADMIN)['rows']
        self.assertTrue(row['mismatch'])
        self.assertFalse(row['editable_balance'])
        self.assertIsNone(row['alert'])
        self.assertEqual(row['status'], '核对归属')
        with self.assertRaisesRegex(ValueError, '归属'):
            self.write(balance(account_id=NEW))

    def test_no_stale_manual_replacement_and_same_time_correction(self):
        self.write(balance(balance='250000'))
        with self.assertRaisesRegex(ValueError, '早于已登记'):
            self.write(balance(version=1, time='06:15', balance='500'))
        current = self.one(ADMIN)
        self.assertEqual((current['balance_version'], current['balance_cents'], current['alert']),
                         (1, 25000000, False))
        self.write(balance(version=1, balance='199999.99'))
        self.assertTrue(self.one()['alert'])
        self.write(balance(version=2, time='12:12', balance='200000'))
        current = self.one(ADMIN)
        self.assertEqual((current['balance_version'], current['alert']), (3, False))

    def test_batch_rejects_stale_later_row_and_rolls_back_first(self):
        self.write(balance())
        batch = dict(action='batch', confirmed=True,
                     rows=[balance(account_id=BID), balance(version=1, time='11:59')])
        with self.assertRaisesRegex(ValueError, '第 2 行.*早于已登记'):
            self.write(batch)
        after = {r['account_id']: r for r in self.report(ADMIN)['rows']}
        self.assertEqual(after[AID]['balance_version'], 1)
        self.assertEqual(after[BID]['balance_version'], 0)
        self.assertIsNone(after[BID]['balance_cents'])

    def test_history_uses_only_its_own_date_and_owner(self):
        self.write(balance())
        self.write(balance(day=PRIOR, time='06:15', balance='34'))
        past = self.one(ADMIN, day=PRIOR)
        self.assertTrue(past['fresh'])
        self.assertEqual((past['balance_cents'],past['observed_at']), (3400, PRIOR+' 06:15'))
        self.assertEqual(self.one()['balance_cents'], 19999999)
        self.days[DAY] = [dict(entry(), company_id='55')]
        self.save()
        # An earlier time for a different owner is independent. A transfer
        # must never attach its balance to the previous owner's seven days.
        self.write(balance(version=1, company_id='55', time='11:15'))
        current = self.one()
        self.assertIsNone(current['balance_cents'])
        self.assertEqual(current['status'], '核对归属')
        self.assertEqual(self.one(day=PRIOR)['balance_cents'], 3400)
