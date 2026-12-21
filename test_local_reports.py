import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import inventory_catalog
import jackyun_report
import local_reports
import order_snapshot
from test_inventory_catalog import item
from test_ad_monitor import entry


class LocalReports(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        now=order_snapshot._now()
        stamp=str(now)
        self.feed={'version':1,'agent_id':90,'days':{str(now.date()-dt.timedelta(days=1)):[entry()]}}
        (self.root/'daily.json').write_text(json.dumps(self.feed))
        jackyun_report.publish(self.root/'catalog.json',inventory_catalog.merge_snapshot(None,
            dict(start=stamp,end=stamp,observed_at=stamp,rows=[item(1,37)])))
        line=dict(line_id='JKY-'+'1'*64,order_no='SIM-1',sku='GO-00001',goods_name='测试商品',
                  ordered_at=stamp,status='9090',qty=2,gift=0,sale_cents=200,amount_cents=200,allocated_cents=200)
        order_snapshot.publish(self.root/'orders.sqlite3',dict(start=str(now-dt.timedelta(hours=1)),
                    end=stamp,observed_at=stamp,rows=[line]))

    def test_localfinance(self):
        before={p.name:p.read_bytes() for p in self.root.iterdir()}
        env=local_reports.resolve(self.root,{})
        with patch.dict(os.environ,env,clear=True),contextlib.redirect_stdout(io.StringIO()):
            counts={s['channel']:s['count'] for s in local_reports.verify()}
        self.assertEqual([counts[k] for k in ('stock','jackyun','qianchuan_spend')],[1,1,1])
        run=subprocess.run([sys.executable,'-B','qa/full_erp.py','--reports',str(self.root),'--check'],
            env={k:v for k,v in os.environ.items() if not k.startswith('ERP_')},capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn('平台已发布报表',run.stdout)
        self.assertNotIn('演练数据核对通过',run.stdout)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_missing_and_conflicting(self):
        with self.assertRaises(ValueError):
            local_reports.resolve(self.root/'empty',{})
        with self.assertRaises(ValueError):
            local_reports.resolve(self.root,{'ERP_JKY_ORDERS_FILE':str(self.root/'unknown')})
        nested=self.root/'hexu-agent-reports'
        nested.mkdir()
        (nested/'daily.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'多个版本'):
            local_reports.resolve(self.root,{})

    def test_mismatched_or_unreadable(self):
        env=local_reports.resolve(self.root,{'ERP_REBATE_AGENT_ID':'91'})
        with patch.dict(os.environ,env,clear=True),self.assertRaises(ValueError):
            local_reports.verify()
        (self.root/'catalog.json').write_text('{}')
        env=local_reports.resolve(self.root,{})
        with patch.dict(os.environ,env,clear=True),contextlib.redirect_stdout(io.StringIO()),self.assertRaises(ValueError):
            local_reports.verify()
