"""Offline integration tests of order-level reconciliation, using synthetic snapshots only."""
from contextlib import closing
from datetime import timedelta
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

import order_snapshot as snap
import server
import test_local_stats as stats
import test_real_finance_check as fixture
from qa import auto_match, pending_receipts, real_finance_check as trial, sendable_review


class AutoMatch(unittest.TestCase):
    def setUp(self):
        block = patch('socket.socket.connect', side_effect=AssertionError('禁止外联'))
        block.start()
        self.addCleanup(block.stop)

    def build(self, path):
        with closing(server.connect()) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            before = db.total_changes
            data = auto_match.build(path, db)
            self.assertEqual(db.total_changes, before)
        return data

    def scenario(self):
        f = fixture.RealFinanceCheck()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_complete_source_is_not_consent_to_submit_and_entry_works_once(self):
        f = self.scenario()
        with trial._workspace(f.path) as (path, admin):
            source, = self.build(path)['rows']
            self.assertTrue(source['matched'], source['checks'])
            self.assertFalse(source['sendable'])
            self.assertEqual(source['reasons'], ['尚未核价'])
            sales = trial.SALES
            row = f.row
            key = row['line_id']
            def detail():
                return admin(sales+'?view=line&line_id='+key)
            def save(action, **kw):
                return admin(sales, dict(action=action, line_id=key, version=detail()['version'], **kw))
            save('line', client=row['source_client'], sku=row['sku'], brand=row['source_brand'],
                 platform=row['source_platform'], sale=1123, supply=510, signature=detail()['live']['signature'])
            self.assertIn('开票需求待确认', self.build(path)['rows'][0]['reasons'])
            save('invoice_need', invoice_need='special')
            self.assertIn('缺少可用抬头', self.build(path)['rows'][0]['reasons'])
            save('title', title='测试公司', tax='TAX123456')
            ready, = self.build(path)['rows']
            self.assertEqual(ready['state'], 'ready')
            self.assertEqual(ready['entries'], [dict(line_id=key, title_id=1, kind='专票')])
            with patch.object(snap, '_now', return_value=snap._now()+timedelta(hours=7)):
                expired, = self.build(path)['rows']
                self.assertFalse(expired['sendable'])
                self.assertEqual(expired['entries'], [])
            original = auto_match._facts
            for field in ('quote','customer','supply','amount','priced'):
                def lost_evidence(*args):
                    result=original(*args)
                    result[0][key][field]=False
                    return result
                with self.subTest(field=field), patch.object(auto_match,'_facts',side_effect=lost_evidence):
                    blocked, = self.build(path)['rows']
                    self.assertEqual((blocked['state'],blocked['entries']), ('exception',[]))
                    self.assertNotIn('整单客户、票种或抬头不一致',blocked['reasons'])
            def refund_flag(*args):
                checks, customers, conflicts, _ = original(*args)
                return checks, customers, conflicts, {key}
            with patch.object(auto_match, '_facts', side_effect=refund_flag):
                flagged, = self.build(path)['rows']
                self.assertFalse(flagged['sendable'])
                self.assertEqual(flagged['entries'], [])
                self.assertIn('平台退款待核', flagged['reasons'])
            with closing(server.connect()) as db:
                report = sendable_review.read(path, db, f.day, f.day)
                self.assertEqual(report['sendable_orders'], 1)
                self.assertNotIn(key, json.dumps(report))
            admin(sales, dict(action='invoice_request', version=detail()['version'], entries=ready['entries']))
            done, = self.build(path)['rows']
            self.assertEqual((done['state'], done['entries'], done['sendable']), ('submitted', [], False))

    def test_no_cross_customer_or_duplicate_quote_and_no_stale_evidence(self):
        f = self.scenario()
        with trial._workspace(f.path) as (path, admin):
            with patch.object(snap, '_now', return_value=snap._now()+timedelta(hours=7)):
                item, = self.build(path)['rows']
                self.assertFalse(item['checks']['after_sales'])
                self.assertFalse(item['matched'])
            with patch.object(snap, '_now', return_value=snap._now()+timedelta(days=2)):
                data = self.build(path)
                self.assertTrue(data['stale'])
                self.assertIn('订单快照已过期', data['rows'][0]['reasons'])
            with patch.dict(os.environ, ERP_LOCAL_CONTEXT=''):
                with self.assertRaises(PermissionError):
                    self.build(path)
        f.web['quotes'] *= 2
        f.put('quote-web.json', f.web)
        with trial._workspace(f.path) as (path, admin):
            item, = self.build(path)['rows']
            self.assertFalse(item['checks']['quote'])
            self.assertFalse(item['matched'])
        with closing(sqlite3.connect(f.path)) as db, db:
            db.execute('CREATE TABLE crm(line_id TEXT PRIMARY KEY,code TEXT,channel TEXT)')
            db.execute("INSERT INTO crm VALUES(?,'OTHER','')", (f.row['line_id'],))
        with trial._workspace(f.path) as (path, admin):
            item, = self.build(path)['rows']
            self.assertFalse(item['whole'])
            self.assertFalse(item['checks']['customer'])
            self.assertFalse(item['checks']['quote'])

    def test_skip_undated_cancelled_and_gifts_block_partial_orders(self):
        f = stats.LocalStats()
        self.addCleanup(f.doCleanups)
        f.setUp()
        result = self.build(f.path)
        self.assertEqual((result['range_orders'], result['range_lines']), (4,6))
        self.assertEqual([r['order_no'] for r in result['rows']], ['B', 'A'])
        self.assertEqual(result['line_counts']['identity'], 2)
        self.assertEqual(result['line_counts']['matched'], 0)
        self.assertTrue(all(not r['sendable'] and r['reasons'] for r in result['rows']))
        f.tearDown()
        with closing(sqlite3.connect(f.path)) as db, db:
            db.execute("UPDATE lines SET gift=0,status='6000' WHERE order_no='A' AND gift=1")
        result = self.build(f.path)
        item, = [r for r in result['rows'] if r['order_no']=='A']
        self.assertFalse(item['whole'])
        self.assertFalse(item['sendable'])
        self.assertIn('整单不全或双单号待核', item['reasons'])

    def test_confirmed_relationship_can_fill_missing_code_but_not_an_ambiguous_price(self):
        f = self.scenario()
        f.web['orders'][0]['客户编号'] = ''
        f.web['quotes'] = []
        f.put('quote-web.json', f.web)
        with trial._workspace(f.path) as (path, admin):
            missing, = self.build(path)['rows']
            self.assertFalse(missing['checks']['customer'])
            terms = dict(token='ok', linked=True, entity='结算主体', client='测试客户', code='C',
                         consistent=True, price_cents=1123, conflict=False)
            with patch('qa.distribution.guards', return_value=lambda row: terms):
                matched, = self.build(path)['rows']
                self.assertTrue(matched['matched'])
                self.assertFalse(matched['sendable'])
                terms.update(consistent=False, conflict=True)
                changed, = self.build(path)['rows']
                self.assertFalse(changed['checks']['quote'])
                self.assertFalse(changed['matched'])

    def test_pending_receipts_are_optional_and_never_prove_a_supply_price(self):
        f = self.scenario()
        row = f.row
        (f.folder/'order_audit.json').unlink()
        row['warehouse_name'] = '测试仓库'
        snap.publish(f.path, dict(start=f.day+' 00:00:00', end=row['ordered_at'],
                                  observed_at=row['ordered_at'], rows=[row]))
        with trial._workspace(f.path) as (path, admin):
            missing = self.build(path)
            self.assertFalse(missing['receipt_available'])
            self.assertIsNone(missing['line_counts']['receipt'])
            self.assertFalse(missing['rows'][0]['matched'])
        stamp = row['ordered_at']
        digest = pending_receipts._hash
        link = [digest(row['order_no'],row['web_order_no']), digest(row['sku'],row['spec'],row['qty']),
                digest(row['goods_name'],row['barcode'],row['unit'],row['warehouse_name'],'门店'), stamp, 1020, True]
        f.put(pending_receipts.FILE, dict(format=pending_receipts.FORMAT, loaded_at=stamp, start=stamp,
              end=stamp, headers=1, waiting=1, requires_costing=1, links=[link],
              header_sha256=digest('header'), detail_sha256=digest('rows')))
        with trial._workspace(f.path) as (path, admin):
            found = self.build(path)
            self.assertEqual(found['line_counts']['receipt'], 1)
            item, = found['rows']
            self.assertTrue(found['receipt_available'] and item['checks']['receipt'])
            self.assertFalse(item['checks']['supply'] or item['matched'] or item['sendable'])
            self.assertEqual(item['reasons'], missing['rows'][0]['reasons'])

    def test_exempt_order_is_not_an_exception_or_a_submission(self):
        f = self.scenario()
        with trial._workspace(f.path) as (path, admin):
            doc = admin(trial.SALES+'?view=line&line_id='+f.row['line_id'])
            admin(trial.SALES, dict(action='invoice_need', version=doc['version'],
                                     line_id=f.row['line_id'], invoice_need='none'))
            item, = self.build(path)['rows']
            self.assertEqual((item['state'], item['entries'], item['reasons']), ('exempt', [], []))


if __name__ == '__main__':
    unittest.main()
