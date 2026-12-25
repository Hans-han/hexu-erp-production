"""Synthetic CLI audit -> private artifact -> actual ERP order-line endpoint."""
from contextlib import closing
import datetime as dt
import json
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import jky_order_audit as audit
import order_snapshot as snap
import purchase_flow_evidence as flow
import server
from qa import local_jky_erp as app
from qa.p0_wsgi import TestClient
from test_jky_order_audit import DATA, LINK, ORDER, SAMPLE, UID, WEB


class LocalPurchaseEvidence(unittest.TestCase):
    def test_local_order_line_purchase_verified_and_not_a_posting_or_sales_disclosure(self):
        with tempfile.TemporaryDirectory() as dirname:
            root=Path(dirname)
            folder=root/'data'/'jky-private'
            folder.mkdir(parents=True,mode=0o700)
            path=folder/'orders.sqlite3'
            now=snap._now()
            day=str(now)
            sample=dict(SAMPLE,time=day)
            raw=dict(DATA,trades=[dict(ORDER,tradeTime=day)],time=day)
            row=dict(sample['rows'][0],web_order_no=WEB,ordered_at=day,
                     amount_cents=7700,allocated_cents=6600,gift=0,warehouse_code='A',
                     barcode='0000019',spec='2件',unit='套',source_salesperson='qa-purchase-sales')
            snap.publish(path,dict(start=str(now-dt.timedelta(hours=1)),end=day,
                                  observed_at=day,rows=[row]))
            report=dict(audit.verify(sample,raw,LINK),via='local-cli')
            artifact=folder/'order_audit.json'
            artifact.write_text(json.dumps(report))
            artifact.chmod(0o600)
            before=path.read_bytes()
            with patch.object(app,'ROOT',root),patch('source_calibration.ROOT',folder),app.workspace(full=True) as password,patch.object(server,'application',app.local_app(10180,full=True)):
                admin=TestClient()
                admin.call('/api/login',dict(username=app.FULL_USER,password=password))
                url='/api/sales-desk?view=line&line_id='+UID
                item=admin.call(url)
                facts=item['source_calibration']
                self.assertEqual(facts['purchase_state'],'verified')
                self.assertEqual(facts['purchase']['unit_price'],'5.10')
                self.assertEqual(facts['cost_exact'],'7.567')
                self.assertEqual(facts['purchase_flow']['receipt']['state'],'unlinked')
                bridge=folder/flow.NAME
                identity={k:row[k] for k in flow.IDENTITY}
                entry=dict(line_id=UID,ordered_at=day,qty=2,item=identity,
                           purchase={k:facts['purchase'][k] for k in flow.PURCHASE},
                           receipts=[dict(number='R-001',line_ref='001',qty=2,day=day[:10],
                                         item=identity,evidence_ref='合成收货凭据')],
                           invoice=dict(number='I-001',line_ref='001',supplier_name='合成供方',
                                        evidence_ref='合成正式进项关联凭据'))
                bridge.write_text(json.dumps(dict(format='erp.purchase-flow.v1',source='local-audited-originals',rows=[entry])))
                bridge.chmod(0o600)
                chain=admin.call(url)['source_calibration']['purchase_flow']
                self.assertEqual((chain['receipt']['state'],chain['invoice']['state']),('received','pending_confirmation'))
                self.assertEqual(item['live']['row']['sale_cents'],2246)
                self.assertFalse(item['line'])
                sales_pw=secrets.token_urlsafe(18)
                admin.call('/api/staff/credentials',dict(operation='create',username='qa-purchase-sales',role='sales',password=sales_pw))
                sales=TestClient()
                sales.call('/api/login',dict(username='qa-purchase-sales',password=sales_pw))
                scoped=sales.call(url)
                self.assertNotIn('source_calibration',scoped)
                self.assertNotIn('PUR001',json.dumps(scoped))
                with closing(server.connect()) as db:
                    for name in ('sd_lines','cd_proofs','tr_vouchers'):
                        self.assertEqual(db.execute(f'SELECT count(*) FROM {name}').fetchone()[0],0)
                admin.call('/api/sales-desk',dict(action='line',line_id=UID,signature=item['live']['signature'],
                    version=item['version'],client='合成客户',brand='合成牌',platform='合成平台',
                    sku=row['sku'],supply=510,sale=1123))
                booked=admin.call(url)
                admin.call('/api/sales-desk',dict(action='incoming_invoice',line_id=UID,version=booked['version'],
                           supplier='合成供方',in_no='I-001',incoming=row['goods_name'],
                           in_qty=2,in_amount=1020,confirmed=True))
                after=admin.call(url)
                self.assertEqual(after['source_calibration']['purchase_flow']['invoice']['state'],'linked')
                self.assertEqual(after['source_calibration']['purchase_flow']['invoice']['line_ref'],'001')
                self.assertIsNone(after['line']['invoice'])
                self.assertFalse(after['line'].get('receivable'))
                with closing(server.connect()) as db:
                    for name in ('cd_proofs','tr_vouchers','tr_stock_moves'):
                        self.assertEqual(db.execute(f'SELECT count(*) FROM {name}').fetchone()[0],0)
            self.assertEqual(path.read_bytes(),before)
