"""Read-only deadline checks and isolated scheduled sales resumption."""
from contextlib import redirect_stdout
from datetime import datetime,timedelta
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jky_renewal as renewal
import live_sources
import order_snapshot as snap
import sales_reader as reader
from test_order_reader import sample,reply

NOW=datetime(2026,12,21,9,0)
ADMIN={'name':'example','role':'admin'}


def plan(channel='jackyun',before='2026-12-20 23:59:59',until='2026-12-31 23:59:59'):
    return dict(version=1,checked_at='2026-12-21 09:00:00',items=[
        dict(channel=channel,previous=before,task_until=until,web_until=until)])


class RenewalTests(unittest.TestCase):
    def test_only_admin_and_no_config_contents(self):
        with patch.dict(os.environ,dict(ERP_JKY_RETAIL_UNTIL='not-public',
                ERP_JKY_ORDERS_UNTIL='2026-12-27 23:59:59'),clear=True):
            for user,demo in [(None,False),(ADMIN,True),(dict(ADMIN,ad_scoped=True),False),
                              (dict(ADMIN,role='finance'),False)]:
                self.assertNotIn('renewal_plan',live_sources.attach({},user,demo))
            report=live_sources.attach({},ADMIN,False)['renewal_plan']
            rows={c['channel']:c for c in report['channels']}
            self.assertEqual(set(rows),set(renewal.MODULES))
            self.assertEqual(rows['retail']['deadline']['state'],'invalid')
            self.assertEqual(rows['stock']['deadline']['state'],'missing')
            self.assertEqual(rows['jackyun']['deadline']['until'],'2026-12-27 23:59:59')
            self.assertNotIn('not-public',json.dumps(report))

    def test_missing_deadline_and_expired_plan_before_first_file(self):
        with patch.dict(os.environ,dict(ERP_JKY_INVENTORY_FILE='/fixture',
                ERP_JKY_FINANCE_UNTIL='2026-12-20 23:59:59'),clear=True):
            self.assertEqual([(n['name'],n['state']) for n in live_sources.admin_notices(NOW)],
                             [('库存','missing'),('财务','expired')])
            os.environ['ERP_LOCAL_CONTEXT']='sample'
            self.assertEqual([n['name'] for n in live_sources.admin_notices(NOW)],['财务'])

    def test_partial_success_is_not_the_latest_attempt(self):
        earlier='2026-12-19 08:00:00'
        later='2026-12-21 08:00:00'
        with patch.dict(os.environ,dict(ERP_JKY_FINANCE_FILE='/fake',ERP_JKY_SETTLEMENT_FILE='/fake'),clear=True), \
             patch('jky_financial.read',return_value=dict(
                 available_kinds=['payable','sales'],failed_kinds=['payable'],pending_kinds=['payable'],
                 observed_by_kind=dict(payable=earlier,sales=later),batch_attempted_at=later)), \
             patch('jky_settlement.read',return_value=dict(state='stale',sync_error='coverage_lost',
                 attempted_at=later,end=earlier,source_total=2)):
            raw=live_sources.status(ADMIN,False,now=NOW)
            rows={c['channel']:c for c in renewal.overview(raw,NOW)['channels']}
            by_name={c['name']:c for c in rows['supplier']['categories']}
            self.assertEqual(by_name['应付单']['state'],'待续采')
            self.assertEqual(by_name['应付单']['last_success_at'],earlier)
            self.assertEqual(by_name['销售财务单']['last_success_at'],later)
            self.assertIsNone(rows['settlement']['last_success_at'])
            self.assertEqual(rows['settlement']['as_of'],earlier)
            self.assertIn('缺失',rows['settlement']['issue'])

    def test_compare_current_configuration_rejects_drift_and_invalid_values(self):
        with patch.dict(os.environ,dict(ERP_JKY_ORDERS_UNTIL='2026-12-20 23:59:59'),clear=True):
            self.assertEqual(renewal.preflight(plan(),NOW,compare=True)['jackyun']['module'],'sales_reader')
            for value in ['', 'wrong','2026-12-22 16:20:00']:
                os.environ['ERP_JKY_ORDERS_UNTIL']=value
                with self.assertRaises(ValueError):
                    renewal.preflight(plan(),NOW,compare=True)
                self.assertEqual(os.environ['ERP_JKY_ORDERS_UNTIL'],value)

    def test_date_precision_duplicates_invalid_and_expired(self):
        rows=plan()['items']
        valid=plan('retail',None,'2026-12-27')
        self.assertEqual(renewal.preflight(valid,NOW)['retail']['web_key'],'ERP_JKY_RETAIL_UNTIL')
        for doc in (plan(until='2026-12-19 23:59:59'),plan(before='2027-01-01 11:00:00'),
                    plan('retail'),plan('unknown'),plan(until='2026-02-31 23:59:59'),
                    dict(plan(),items=rows*2),dict(plan(),items=[dict(rows[0],web_until='2027-01-01 00:00:00')])):
            with self.subTest(doc=doc),self.assertRaises(ValueError):
                renewal.preflight(doc,NOW)

    def test_expiry_resume_network_failure_and_published_counts(self):
        end=NOW-timedelta(minutes=2)
        start=end-timedelta(hours=24)+reader.SECOND
        stamp=lambda t:t.strftime(snap.TIME_FORMAT)
        with tempfile.TemporaryDirectory() as tmp,patch.object(snap,'_now',return_value=NOW), \
             patch('jackyun_api.call') as remote,patch.dict(os.environ,{},clear=True):
            file=Path(tmp)/'test.sqlite'
            reader.refresh(file,lambda _:reply([sample(77,gmtModified=stamp(start))]),start)
            original=file.read_bytes()
            def fake(params):
                return reply([sample(int(params['endModified'][11:13])+1,gmtModified=params['endModified'])])
            with patch.object(reader,'MAX_CALLS',2):
                self.assertEqual(reader.refresh(file,fake,end,segment_hours=6)['state'],'pending')
            pending=Path(str(file)+'.resume')
            saved=pending.read_bytes()
            modified=NOW.replace(tzinfo=renewal.BJ).timestamp()
            os.utime(file,(modified-60,modified-60))
            os.utime(pending,(modified,modified))
            os.environ.update(ERP_JKY_ORDERS_FILE=str(file),ERP_JKY_ORDERS_UNTIL='2026-12-20 23:59:59')
            with redirect_stdout(io.StringIO()):
                reader.run(SimpleNamespace(until=os.environ['ERP_JKY_ORDERS_UNTIL']))
            row,=live_sources.status(ADMIN,False,now=NOW)
            self.assertEqual((row['count'],row['as_of'],row['resume_at']),(1,stamp(start),stamp(NOW)))
            self.assertEqual(row['deadline']['state'],'expired')
            with self.assertRaises(TimeoutError):
                reader.refresh(file,lambda _:(_ for _ in ()).throw(TimeoutError()),end,segment_hours=6)
            self.assertEqual(file.read_bytes(),original)
            self.assertEqual(pending.read_bytes(),saved)
            prepared=renewal.preflight(plan(),NOW,compare=True)
            os.environ['ERP_JKY_ORDERS_UNTIL']=prepared['jackyun']['web_until']
            self.assertEqual(reader.refresh(file,fake,end,segment_hours=6)['total'],4)
            self.assertFalse(pending.exists())
            self.assertEqual(reader.refresh(file,fake,end,segment_hours=6)['total'],4)
            refreshed,=live_sources.status(ADMIN,False,now=NOW)
            self.assertEqual((refreshed['count'],refreshed['last_success_at']),(4,stamp(NOW)))
            self.assertNotIn('resume_at',refreshed)
            remote.assert_not_called()
