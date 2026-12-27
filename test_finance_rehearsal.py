"""Offline safeguards and optional integration exercise for the disposable finance rehearsal."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from qa import finance_rehearsal as rehearsal


class Isolation(unittest.TestCase):
    def test_sample_rejects_multi_line_or_refund_flagged_orders(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'fixture.sqlite3'
            with closing(sqlite3.connect(source)) as db, db:
                db.executescript("""
                    CREATE TABLE snapshot(observed_at, end);
                    INSERT INTO snapshot VALUES('2026-01-31 21:12:00','2026-01-31 20:00:00');
                    CREATE TABLE lines(line_id, order_no, ordered_at, source_salesperson, sku,
                        spec, unit, source_brand, source_platform, sale_cents, status, gift,
                        qty, web_sub_order_no, source_sale_unit_cents, source_shop_key,
                        web_order_no, goods_name);
                """)
                for i in range(9):
                    order = min(i, 7)
                    owner = 'other' if i == 6 else 'same'
                    db.execute("""INSERT INTO lines VALUES(?,?,'2026-01-03 00:00:00',?,
                            'A','10ml','件','B','P',150,'9090',0,1,'SUB',150,'SHOP','WEB','商品')""",
                            (str(i), str(order), owner))
            rows, _, start, _ = rehearsal._sample(source, {'0'})
            self.assertEqual(start, '2026-01-02')
            self.assertEqual([r['line_id'] for r in rows], list('12345'))
            with self.assertRaises(rehearsal.CheckFailed):
                rehearsal._sample(source, {'0', '1'})

    def test_refuse_linked_source_or_collision(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / 'snapshot'
            src.touch(mode=0o600)
            src.write_bytes(b'dummy')
            dest = Path(folder) / 'private'
            dest.mkdir(mode=0o700)
            link = Path(folder) / 'link'
            link.symlink_to(src)
            with self.assertRaises(ValueError):
                rehearsal._copy(link, dest)
            rehearsal._copy(src, dest)
            with self.assertRaises(FileExistsError):
                rehearsal._copy(src, dest)
            self.assertFalse(src.samefile(dest / src.name))

    def test_credential_and_customer_details_are_not_propagated(self):
        with patch.object(rehearsal.TestClient, 'call', side_effect=ValueError(('/api/login', 401, 'private'))):
            with self.assertRaises(rehearsal.CheckFailed) as error:
                rehearsal._login('private', 'private', 'admin')
        self.assertNotIn('private', str(error.exception))


@unittest.skipUnless((rehearsal.PRIVATE / rehearsal.ORDERS).exists(), 'local snapshot not present')
class LocalFinance(unittest.TestCase):
    def test_replay_handoff_to_operator_and_disposal(self):
        original = rehearsal.PRIVATE / rehearsal.ORDERS
        before = rehearsal.local_wms._private_file(original)
        old_now = rehearsal.snap._now
        old_app = rehearsal.server.application
        old_env = dict(os.environ)
        with rehearsal.workspace(local_rules=True) as (password, report):
            self.assertTrue(report['rehearsal'])
            self.assertEqual(report['baseline'], {'pending': 0, 'priced': 0})
            self.assertEqual(report['counts'], dict(pending=1, returned=1, ready=1, issued=1))
            self.assertEqual(len({o['order_no'] for o in report['orders']}), 5)
            self.assertEqual(report['orders'][-1]['status'], 'refund_hold')
            self.assertEqual(os.getenv('ERP_FINANCE_REHEARSAL'), '1')
            self.assertEqual(os.getenv('ERP_LOCAL_RULES'), '1')
            self.assertIsNone(os.getenv('ERP_LOCAL_DEEPSEEK'))
            self.assertIs(rehearsal.server.application, old_app)
            source = rehearsal.local.private_orders()
            self.assertFalse(original.samefile(source))
            ledger = Path(os.environ['ERP_DB'])
            self.assertTrue((source.parent / rehearsal.after.FILE).is_file())
            with patch.object(rehearsal.server, 'application', rehearsal.local.local_app(10180, full=True)):
                admin = rehearsal._login(rehearsal.local.FULL_USER, password, 'admin')
                order = report['orders'][0]
                self.assertEqual(order['status'], 'pending')
                key = order['line_id']
                detail = rehearsal.SALES + '?' + urlencode(dict(view='line', line_id=key))
                summary = rehearsal.SALES + '?view=invoice_summary'
                self.assertEqual(admin(summary)['awaiting_receipt'], 1)
                admin(rehearsal.SALES, dict(action='invoice_ack', version=admin(detail)['version'],
                                           entries=[dict(line_id=key)]))
                self.assertEqual(admin(summary)['awaiting_receipt'], 0)
                admin(rehearsal.SALES, dict(action='invoice_batch', version=admin(detail)['version'],
                                           entries=[dict(line_id=key, reuse_incoming=True, review_confirmed=True)]))
                after = admin(summary)['counts']
                self.assertEqual((after['pending']['count'], after['ready']['count']), (0, 2))
                admin('/api/logout', {})
        self.assertFalse(ledger.exists())
        self.assertFalse(source.parent.exists())
        self.assertEqual(before, rehearsal.local_wms._private_file(original))
        self.assertIs(rehearsal.snap._now, old_now)
        self.assertIs(rehearsal.server.application, old_app)
        self.assertTrue(dict(os.environ) == old_env)


if __name__ == '__main__':
    unittest.main()
