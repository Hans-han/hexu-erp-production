import unittest
import test_ad_monitor as f
import ad_monitor


def checked(**changes):
    return f.split(**dict(dict(action='check_split', customer='某企业', non_grant='99894.30',
                               standard_grant='3.34',standard_non_grant='15.00'), **changes))


class CheckDaily(unittest.TestCase):
    setUp=f.AdMonitorTests.setUp
    save=f.AdMonitorTests.save
    report=f.AdMonitorTests.report
    one=f.AdMonitorTests.one
    write=f.AdMonitorTests.write

    def batch(self,*rows,who=f.ADMIN):
        return self.write(dict(action='batch',confirmed=True,rows=list(rows)),who)

    def test_standard_and_total_isolated_and_readback(self):
        self.batch(checked(),checked(account_id=f.BID,standard_grant='0',standard_non_grant='18.34'))
        s=ad_monitor.summary(self.db,f.ADMIN,'day',f.DAY)
        self.assertEqual((s['active_accounts'],s['active_customers'],s['total_cents']),(2,1,20000000))
        self.assertEqual((s['grant_cents'],s['non_grant_cents']),(21140,19978860))
        self.assertEqual((s['standard_cents'],s['standard_grant_cents'],s['standard_non_grant_cents']),(3668,334,3334))
        self.assertIsNone(self.report(kind='week')['summary']['standard_grant_cents'])
        self.assertNotIn('split_reference',self.one())
        self.assertEqual(self.one(f.ADMIN)['split_reference'],'正式推广明细')
        self.assertEqual(self.one()['latest']['standard_non_grant_cents'],1500)
        with self.assertRaises(ValueError):self.batch(checked(version=1))
        self.write(f.split(version=1,standard='99'))
        self.assertIsNone(self.one()['latest']['standard_grant_cents'])

    def test_statement_invalid_or_stale_blocks_batch(self):
        with self.assertRaises(PermissionError):self.batch(checked(),who=f.VIEW)
        for changes in [dict(customer='乙企业'),dict(day='2026-12-10'),dict(non_grant='0'),
                        dict(standard_non_grant='15.01'),dict(standard_grant=''),dict(cost_cents=0),
                        dict(company_id='99'),dict(version=1),dict(reference='')]:
            with self.assertRaises(ValueError):self.batch(checked(),checked(account_id=f.BID,**changes))
            self.assertIsNone(self.one()['latest']['standard_cents'])
        self.write(f.split(standard='99'))
        with self.assertRaises(ValueError):self.batch(checked(version=1))
        self.assertEqual(self.one()['latest']['standard_cents'],9900)

    def test_strict_source_precedence_and_obsolete_evidence(self):
        row=self.days['2026-12-13'][0]
        row.update(monitor_observed_at=f.NOW.isoformat(),roi2_grant_cents=10570,roi2_non_grant_cents=9989430)
        self.save()
        with self.assertRaises(ValueError):self.batch(checked(grant='105.71',non_grant='99894.29'))
        self.batch(checked())
        details=self.one()['latest']
        self.assertEqual(details['grant_source'],'方舟昨日全域')
        self.assertEqual(details['standard_grant_cents'],334)
        row['cost_cents']+=1
        self.save()
        self.assertIsNone(self.one()['latest']['standard_grant_cents'])
        self.assertTrue(self.one()['latest']['obsolete'])

    def test_prior_table_upgrade_and_partial_corrections(self):
        ad_monitor.init(self.db)
        self.batch(checked())
        self.batch(f.split(standard='',grant='0',version=1))
        self.assertEqual(self.one()['latest']['standard_grant_cents'],334)
        self.assertEqual(self.one()['latest']['grant_cents'],0)
