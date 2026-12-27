"""All evidence is synthetic and isolated from the workstation snapshot."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import jky_financial as fin
import order_snapshot as snap
from qa import local_jky_finance as local
from qa import local_match as match


START, END = '2026-11-25 00:00:00', '2026-12-24 18:30:00'


class OrderMatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'orders.sqlite3'
        clock = patch.object(fin, '_now', return_value=datetime(2026, 12, 24, 19))
        self.addCleanup(clock.stop)
        clock.start()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE snapshot(format,start,end,observed_at,size)')
            db.execute('INSERT INTO snapshot VALUES(?,?,?,?,?)', (snap.FORMAT, START, END, END, 3))
            db.execute('CREATE TABLE lines(' + ','.join(snap.COLUMNS) + ')')
            db.executemany('''INSERT INTO lines(order_no,ordered_at,source_client,status,sale_cents,web_order_no)
                            VALUES(?,?,?,?,?,?)''',
                           [('JK1', START, '模拟客户', '9090', 1030, '001'),
                            ('JK1', START, '模拟客户', '9090', 370, '002'),
                            ('JK2', START, '模拟客户', '9090', 600, '003')])
            db.execute('CREATE TABLE delivery(order_no TEXT PRIMARY KEY, company, due_cents)')
            db.executemany('INSERT INTO delivery VALUES(?,?,?)',
                           [('JK1', '模拟公司', 1000), ('JK2', '模拟公司', 600)])
        self.path.chmod(0o600)
        self.docs = [dict(settle_no='XSJS01', order_nos=['JK1'], status='已审核', amount_cents=1000,
                          created_at=END, settled_at=None, audited_at=None, document_at=None)]
        self.ar = [dict(dict.fromkeys(fin.FIELDS), company='模拟公司', unit='模拟客户', date=END,
                        bill_type='40', bill_no='B001', amount_cents=1000, writeoff='未核销')]
        self.links = [dict(bill_no='B001', source_bill_no='XSJS01')]

    def publish(self, *, company='11'):
        archive = dict(company=company, start=START, end=END, rows=self.docs)
        sales = dict(start=START, end=END, observed_at=END, rows=self.ar)
        source = dict(format=fin.LIVE, scope=dict(companyId='11', **local.SOURCES), attempted_at=END,
                      sources=dict(sales=sales), failures=dict.fromkeys(fin.KINDS - {'sales'}, 'pending'))
        links = dict(rows=self.links, sales_digest=local._sales_key(fin._validate(source)))
        for filename, obj in ((local.SETTLEMENTS, archive), (local.HISTORY, source), (local.LINKS, links)):
            fin._write(self.root / filename, lambda _: obj, mode=0o600)

    def test_history_subset_checks_all_lines_and_web_ids(self):
        old=self.root/'orders-export.sqlite3'
        old.write_bytes(self.path.read_bytes())
        old.chmod(0o600)
        path=self.root/'orders-partial.sqlite3'
        with closing(sqlite3.connect(self.path)) as db,db:
            self.assertEqual(match._historic_due(db,path,{'JK1'}),{'JK1':1000})
            db.execute("UPDATE lines SET web_order_no='0004' WHERE web_order_no='002'")
            self.assertEqual(match._historic_due(db,path,{'JK1'}),{})
            self.assertEqual(match._historic_due(db,path),{'JK2':600})

    def test_history_due_does_not_carry_across_reassigned_customer_or_company(self):
        old=self.root/'orders-export.sqlite3'
        old.write_bytes(self.path.read_bytes())
        old.chmod(0o600)
        path=self.root/'orders-partial.sqlite3'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE lines SET source_client='新客户' WHERE order_no='JK1'")
            db.execute("UPDATE delivery SET company='新公司' WHERE order_no='JK2'")
            self.assertEqual(match._historic_due(db,path),{})
            self.assertEqual(match._historic_due(db,path,{'JK1','JK2'}),{})
            db.execute("UPDATE lines SET source_client=''")
            db.execute("UPDATE delivery SET company=''")
            self.assertEqual(match._historic_due(db,path),{'JK1':1000,'JK2':600})

    def test_no_documents_is_a_source_gap_not_an_order_level_mismatch(self):
        self.assertEqual('未取得结算单原始数据',self.row()['reason'])
        self.docs.clear()
        self.publish()
        self.assertEqual('结算快照为空，请核对采集范围',self.row()['reason'])
        self.assertEqual('missing',self.row()['status'])
        self.docs.append(dict(settle_no='XSJS01', order_nos=['JK1'], status='已审核', amount_cents=1000,
                              created_at=END, settled_at=None, audited_at=None, document_at=None))
        self.ar.clear()
        self.links.clear()
        self.publish()
        self.assertEqual('销售财务单快照为空，请核对采集范围',self.row()['reason'])
        self.assertIsNone(self.row()['receivable_cents'])
        self.assertEqual('缺少对应结算单',match.read(self.path,{'keyword':'JK2'})['rows'][0]['reason'])

    def row(self):
        return match.read(self.path, dict(keyword='JK1'))['rows'][0]

    def test_exact_chain_counts_header_once_only(self):
        self.publish()
        out = match.read(self.path, dict(limit='1'))
        self.assertEqual(2, out['counts']['all'])
        self.assertEqual(1, out['counts']['matched'])
        self.assertEqual(1, out['counts']['missing'])
        self.assertEqual(1, out['next_offset'])
        self.assertEqual('JK2', match.read(self.path, dict(offset='1'))['rows'][0]['order_no'])
        row = out['rows'][0]
        self.assertEqual('matched', row['status'])
        self.assertEqual(1400, row['sale_cents'])
        self.assertEqual(1000, row['due_cents'])
        self.assertEqual(0, row['difference_cents'])
        self.assertEqual(['001', '002'], row['web_order_nos'])
        for term in ('jk1', 'B001', '002', 'xsjs01'):
            self.assertEqual(1, match.read(self.path, dict(keyword=term))['total'])
        self.assertEqual(0, match.read(self.path, dict(status='review'))['total'])
        self.assertEqual(1, match.read(self.path, dict(status='matched'))['total'])

    def test_amounts_and_missing_cny(self):
        self.ar[0]['amount_cents'] = 1025
        self.publish()
        self.assertEqual('difference', self.row()['status'])
        self.assertEqual(25, self.row()['difference_cents'])
        self.ar[0]['amount_cents'] = 1000
        self.docs[0]['amount_cents'] = 999
        self.publish()
        self.assertEqual('difference', self.row()['status'])
        self.assertEqual(-1, self.row()['settlement_difference_cents'])
        self.docs[0]['amount_cents'] = None
        self.publish()
        self.assertEqual('missing', self.row()['status'])
        self.assertIsNone(self.row()['difference_cents'])

    def test_payable_other_company_and_wrong_client_do_not_become_receivables(self):
        for field, value in [('bill_type', '44'), ('company', '其他公司'), ('unit', '其他客户')]:
            with self.subTest(field=field), patch.dict(self.ar[0], {field: value}):
                self.publish()
                self.assertEqual('review', self.row()['status'])
                self.assertIsNone(self.row()['receivable_cents'])
        self.publish(company='12')
        self.assertEqual('review', self.row()['status'])
        self.assertEqual([], self.row()['bill_nos'])
        self.assertEqual([], self.row()['settlement_nos'])
        self.assertEqual('error', match.read_settlement(self.path, {})['state'])

    def test_consolidated_split_and_repeated_documents_do_not_duplicate_money(self):
        self.docs[0]['order_nos'].append('JK2')
        self.publish()
        out = match.read(self.path, {})
        self.assertEqual(2, out['counts']['review'])
        for row in out['rows']:
            self.assertIsNone(row['settlement_cents'])
            self.assertIsNone(row['receivable_cents'])
        self.docs[0]['order_nos'].pop()
        self.docs.append(dict(self.docs[0], settle_no='XSJS02'))
        self.publish()
        self.assertEqual('review', self.row()['status'])
        self.assertIsNone(self.row()['settlement_cents'])
        self.docs.pop()
        self.ar.append(dict(self.ar[0], bill_no='B002'))
        self.links.append(dict(self.links[0], bill_no='B002'))
        self.publish()
        self.assertEqual('review', self.row()['status'])
        self.assertIsNone(self.row()['receivable_cents'])

    def test_orphan_archive_and_stale_links(self):
        self.links[0]['source_bill_no'] = 'JK1'  # never treat an order number as a settlement
        self.publish()
        self.assertEqual('missing', self.row()['status'])
        self.links[0]['source_bill_no'] = 'XSJS01'
        self.publish()
        target = self.root / local.LINKS
        payload = fin._read_json(target)
        payload['sales_digest'] = 'invalid'
        fin._write(target, lambda _: payload, mode=0o600)
        self.assertEqual('missing', self.row()['status'])
        self.docs[0]['status'] = '已取消'
        self.publish()
        self.assertEqual('review', self.row()['status'])

    def test_legacy_no_delivery_never_substitutes_product_sales(self):
        self.publish()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DROP TABLE delivery')
        row = self.row()
        self.assertEqual('missing', row['status'])
        self.assertIsNone(row['due_cents'])
        self.assertEqual(1400, row['sale_cents'])
        self.assertIsNone(row['difference_cents'])

    def test_observation_only_status_and_no_unexpected_data(self):
        markers = dict(sales=dict(state='ready', total=0, observed_at=END, unexpected='private'),
                       customer_balance=dict(state='error', sync_error='upstream_null'),
                       settlement=dict(state='unconfigured'))
        fin._write(self.root / 'erp-observation.json', lambda _: markers, mode=0o600)
        out = match.read(self.path, {})
        self.assertEqual('observation', out['sources']['sales']['origin'])
        self.assertEqual(0, out['sources']['sales']['total'])
        self.assertEqual('upstream_null', out['sources']['customer_balance']['sync_error'])
        self.assertNotIn('private', str(out))
        self.assertEqual(2, out['counts']['missing'])
        self.publish()
        self.assertEqual('local', match.read(self.path, {})['sources']['sales']['origin'])

    def test_settlement_projection_and_incomplete_evidence(self):
        self.assertEqual('unconfigured', match.read_settlement(self.path, {})['state'])
        self.publish()
        self.assertEqual(0, match.read_settlement(self.path, {'order_no': 'JK'})['total'])
        out = match.read_settlement(self.path, {'order_no': 'JK1'})
        self.assertEqual(self.docs, out['rows'])
        self.assertEqual('ready', out['state'])
        self.docs[0]['private'] = 'do-not-emit'
        self.publish()
        self.assertEqual('error', match.read_settlement(self.path, {})['state'])
        self.assertNotIn('do-not-emit', str(match.read(self.path, {})))

    def test_receiving_uses_completed_positive_headers_without_suggesting_payment(self):
        self.publish()
        result = match.read(self.path, dict(scope='receiving',limit='1'))
        stats = result['receiving']
        self.assertEqual(stats['completed'], 2)
        self.assertEqual(stats['positive'], 2)
        self.assertEqual(stats['due_cents'], 1600)  # JK1 has two lines worth 1400, but its header is 1000.
        self.assertEqual(stats['linked'], 1)
        self.assertEqual(stats['days'], [dict(day=START[:10], positive=2, due_cents=1600, linked=1)])
        self.assertEqual(result['next_offset'],1)
        self.assertEqual(result['rows'][0]['lines'],2)
        self.assertNotIn('received', result['rows'][0])
        self.assertEqual(match.read(self.path,dict(scope='receiving',limit='1',offset='1'))['rows'][0]['order_no'],'JK2')
        self.assertEqual(match.read(self.path,dict(scope='receiving',keyword='002'))['receiving']['due_cents'],1000)
        self.assertEqual(match.read(self.path,dict(scope='receiving',day=END[:10]))['total'],0)
        self.assertEqual(match.read(self.path,dict(scope='receiving',status='matched'))['total'],1)
        self.assertEqual(match.read(self.path,dict(scope='receiving',status='missing'))['total'],1)

    def test_latest_order_activity_does_not_inflate_receiving_or_follow_filters(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE lines SET status='1010',ordered_at=? WHERE order_no='JK1'",(END,))
        params=dict(scope='receiving')
        s=match.read(self.path,params)['receiving']
        self.assertEqual(s['last_order_day'],dict(day=END[:10],total=1,completed=0))
        self.assertEqual(s['last_positive_day'],START[:10])
        self.assertEqual((s['positive'],s['due_cents']),(1,600))
        for f in (dict(day=START[:10]),dict(keyword='JK2')):
            self.assertNotIn('last_order_day',match.read(self.path,{**params,**f})['receiving'])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE lines SET status='9090'")
            db.execute("UPDATE delivery SET due_cents=0")
        s=match.read(self.path,params)['receiving']
        self.assertEqual(s['last_order_day'],dict(day=END[:10],total=1,completed=1))
        self.assertEqual(s['last_positive_day'],'')

    def test_receiving_never_pulls_cancelled_conflicting_unknown_or_zero_headers(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE lines SET status='5010' WHERE web_order_no='001'")
            db.execute("UPDATE delivery SET due_cents=NULL WHERE order_no='JK2'")
        pending = match.read(self.path,dict(scope='receiving'))['receiving']
        self.assertEqual((pending['completed'],pending['positive'],pending['unknown']),(1,0,1))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE delivery SET due_cents=0 WHERE order_no='JK2'")
        pending = match.read(self.path,dict(scope='receiving'))['receiving']
        self.assertEqual((pending['positive'],pending['unknown'],pending['zero']),(0,0,1))
        self.assertEqual(match.read(self.path,{})['total'],2)

    def test_receiving_rejects_invalid_filter_combinations_and_mixed_brand(self):
        for q in [dict(scope='other'),dict(day=START[:10]),dict(scope='receiving',day='2026-02-29')]:
            with self.assertRaises(ValueError):
                match.read(self.path,q)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE lines SET source_brand='品牌甲'")
            db.execute("UPDATE lines SET source_brand='品牌乙' WHERE web_order_no='001'")
        data=match.read(self.path,dict(scope='receiving'))
        self.assertEqual(data['rows'][0]['brand'],'')
        self.assertEqual(match.read(self.path,dict(scope='receiving',keyword='品牌甲'))['total'],1)

    def test_reject_out_of_scope_params(self):
        for params in [dict(offset='-1'), dict(limit='101'), dict(status='x'), dict(keyword='x' * 121),
                       dict(keyword=['a']), dict(company='12')]:
            with self.assertRaises(ValueError):
                match.read(self.path, params)
