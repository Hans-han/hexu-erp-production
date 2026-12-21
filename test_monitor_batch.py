import unittest
import test_ad_monitor as f

class BulkMonitor(unittest.TestCase):
    setUp=f.AdMonitorTests.setUp
    save=f.AdMonitorTests.save
    report=f.AdMonitorTests.report
    one=f.AdMonitorTests.one
    write=f.AdMonitorTests.write

    def batch(self,*rows,who=f.ADMIN):
        return self.write(dict(action='batch',confirmed=True,rows=list(rows)),who)

    def test_balance_and_idempotence(self):
        a,b=f.balance(),f.balance(account_id=f.BID,balance='200000')
        with self.assertRaises(PermissionError):
            self.batch(a,who=f.VIEW)
        for bad in [a,dict(b,time='22:00'),dict(b,version=2),dict(b,company_id='123'),dict(b,balance='-1'),f.split(account_id=f.BID)]:
            with self.assertRaises(ValueError):
                self.batch(a,bad)
            self.assertIsNone(self.one()['alert'])
        self.assertEqual(self.batch(a,b)['count'],2)
        self.assertEqual([r['alert'] for r in self.report()['rows']],[True,False])
        with self.assertRaises(ValueError):self.batch(a,b)

    def test_partial_split_and_no_fabrication(self):
        self.batch(f.split())
        self.batch(f.split(standard='',grant='11.20',version=1))
        r=self.one()['latest']
        self.assertEqual((r['grant_cents'],r['standard_cents'],r['non_grant_cents']),(1120,1834,9998880))
        self.assertIsNone(self.one()['alert'])
