"""Offline checks: seller evidence is distinct from the access-control decision."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import order_snapshot
from qa import auto_owners as owners, auto_dispatch as dispatch
import test_auto_dispatch as base


class OwnerEvidence(unittest.TestCase):
    def setUp(self):
        f=base.Dispatch()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.db=f.db
        self.f=f
        self.order=base.order('A','','',whole=True)
        self.items={}
        for row in self.order['lines']:
            row['source_shop_key']='K'
            self.items[row['line_id']]=dict(raw_line=row.copy(),client_code='C',channel='渠道甲')
        self.history=({'K':{'甲'}},{('K','C'):{('2026-11-30 09:00:00','P','甲')}})

    def groups(self,reviewed=None):
        return owners._groups([self.order],self.items,self.history,reviewed or {})

    def test_suggestions_never_assign_or_change_scope(self):
        self.assertEqual(self.groups()['suggestions'],[dict(owner='甲',orders=1)])
        self.assertEqual(self.groups()['channels'],[dict(label='渠道甲',orders=1,customers=1,prior_owners=1)])
        self.assertIsNone(dispatch.reconcile(self.db,[self.order],1)['A']['user_id'])
        changes=self.db.total_changes
        routes=dispatch.snapshot(self.db,[self.order])
        self.assertEqual(routes['A']['reason_code'],'no_owner')
        self.assertEqual(changes,self.db.total_changes)
        self.assertNotIn('甲',json.dumps(routes,ensure_ascii=False))

    def test_no_guessing_from_channel_another_customer_or_a_future_order(self):
        for entries in ({('2026-11-29','Y','乙'),('2026-11-30','P','甲')},
                        {('2026-12-19','Y','甲')},{('2026-11-01','A','甲')}):
            self.history[1]['K','C']=entries
            self.assertEqual(self.groups()['candidates'],0)
        self.history[1]['K','C']={('2026-10-01','Y','甲')}
        self.items['A-0']['client_code']=''
        self.assertEqual(self.groups()['candidates'],0)
        self.items['A-0']['client_code']='D'
        self.assertEqual(self.groups()['candidates'],0)
        self.items['A-0']['raw_line']['web_order_no']='other'
        self.assertEqual(self.groups()['channels'],[])

    def test_coherent_current_manager_review_is_not_an_authorization(self):
        reviewed={r['line_id']:dict(owner='甲',token=order_snapshot.prefill_signature(r)) for r in self.order['lines']}
        self.assertEqual(self.groups(reviewed)['reviewed'],1)
        self.assertEqual(self.groups(reviewed)['candidates'],0)
        self.assertIsNone(dispatch.reconcile(self.db,[self.order],1)['A']['user_id'])
        reviewed['A-0']['owner']='乙'
        self.assertEqual(self.groups(reviewed)['reviewed'],0)
        reviewed['A-0']['owner']='甲'
        reviewed['A-0']['token']='stale'
        self.assertEqual(self.groups(reviewed)['reviewed'],0)
        self.assertEqual(self.groups(reviewed)['candidates'],0)

    def test_empty_masks_and_account_binding_diagnostics(self):
        for label in ('销售待核','—','共享订单池','甲＊＊','甲…','乙 ','未知',' null','Ｎ／Ａ'):
            self.assertFalse(owners.valid_owner(label))
        orders=[self.order,base.order('B','丙'),base.order('C','丙'),base.order('D','甲')]
        totals=owners.summary(self.db,orders,dispatch.snapshot(self.db,orders))
        self.assertEqual(totals['unbound'],[dict(owner='丙',orders=2)])
        self.assertEqual(totals['unassigned'],1)
        self.assertIsNone(totals['candidates'])
        with patch.dict(os.environ,ERP_FULL_SUITE='1'):
            self.assertRaises(PermissionError,owners.summary,self.db,orders,{})

    def test_history_uses_only_private_current_snapshot_and_rechecks_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'orders-partial.sqlite3'
            def refresh(person):
                if target.exists():
                    target.unlink()
                conn=sqlite3.connect(target)
                conn.executescript("""
                   CREATE TABLE crm(line_id TEXT PRIMARY KEY,code TEXT);
                   CREATE TABLE lines(line_id TEXT PRIMARY KEY,source_shop_key TEXT,source_salesperson TEXT,
                       ordered_at TEXT,order_no TEXT,status TEXT,gift INTEGER);
                   INSERT INTO crm VALUES('A','C'),('B','C'),('D','C');
                   INSERT INTO lines VALUES('B','K','丙','2026-11-01','Z','5010',0),
                     ('D','K','丁','2026-11-01','Y','9090',1);
                """)
                conn.execute("INSERT INTO lines VALUES('A','K',?,'2026-11-01','P','9090',0)",(person,))
                conn.commit()
                conn.close()
                target.chmod(0o600)
            with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(target)),patch.object(
                    owners.distribution_sources,'_index',return_value=(self.items,{})):
                routes=dispatch.snapshot(self.db,[self.order])
                for person in ['甲','乙']:
                    refresh(person)
                    result=owners.summary(self.db,[self.order],routes)
                    self.assertEqual(result['suggestions'],[dict(owner=person,orders=1)])
                target.chmod(0o644)
                self.assertIsNone(owners.summary(self.db,[self.order],routes)['candidates'])
