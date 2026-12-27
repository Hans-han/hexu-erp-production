"""In-memory business tests of the batch application and delivery boundaries."""
import json
import sqlite3
import unittest

import invoice_batch
import invoice_export
import test_sales_finance as fixture
import test_invoice_requests as requests


class ReuseIncoming(unittest.TestCase):
    def setUp(self):
        api = self.api = requests.Requests()
        self.addCleanup(api.doCleanups)
        api.setUp()
        self.f = api.f
        self.refs = [dict(line_id=e['line_id'], reuse_incoming=True, review_confirmed=True)
                     for e in api.entries]

    def save(self, i=0):
        self.f.sale('incoming_invoice', i, supplier='测试供方', in_no='00123', incoming='简写',
                    reason='货号一致', in_qty=2, in_amount=4800, confirmed=True,
                    receipt_qty=0, receipt_ref='RK-01', in_diff_reason='整箱分拆', in_diff_confirmed=True)

    def submit(self, rows, status=200, version=None):
        return self.api.write('invoice_batch', rows, self.f.fin, status, version=version)

    def test_double_confirmation_uses_ledger_without_reallocating_receipts(self):
        self.save()
        self.save(1)
        self.f.confirm(self.f.groups()['in'])
        before = self.f.groups()['in']
        self.api.write()
        pending = self.api.pool(status='pending')
        self.assertEqual(pending['total'], 2)
        self.assertTrue(all(r['incoming_invoice']['confirmed'] for r in pending['rows']))
        self.assertEqual(self.submit(self.refs)['count'], 2)
        self.assertEqual(self.api.pool(status='ready')['total'], 2)
        self.assertEqual(self.f.groups()['in'], before)
        for i in range(2):
            line = self.f.line(i)['line']
            out = line['invoice']
            self.assertEqual(out['request']['status'], 'approved')
            self.assertEqual((out['title']['id'], out['note']), (1, '销售备注'))
            self.assertEqual((out['incoming'], out['in_qty'], out['receipt_qty']), ('简写',2,0))
            self.assertEqual(out['in_diff_reason'], '整箱分拆')
            self.assertIsNone(out['issued'])
            self.assertNotIn('handoff', out)
        self.submit(self.refs, 409, version=pending['version'])
        self.submit(self.refs, 400)

    def test_no_unrequested_reuse_no_tamper_no_partial_commit(self):
        self.save()
        first, second = self.refs
        self.f.sale('invoice_kind', kind='专票')
        self.submit([first], 400)
        self.api.write()
        self.api.write('invoice_batch', [first], self.f.ops, 403)
        manual = self.api.approvals[1]
        before = self.api.pool()['version']
        for patch in [dict(reuse_incoming=1), dict(review_confirmed=False), dict(review_confirmed=1),
                      dict(in_no='00123'), dict(title_id=1), dict(note='篡改'), dict(in_amount=4800)]:
            self.submit([manual, dict(first, **patch)], 400)
        self.submit([first, second], 400)
        self.assertEqual(self.api.pool()['version'], before)
        self.assertEqual(self.api.pool(status='pending')['total'], 2)
        self.assertEqual(self.submit([first, manual])['count'], 2)

    def test_reuse_rejected_after_return(self):
        self.save()
        self.api.write()
        self.api.write('invoice_return', self.api.reject, self.f.fin)
        self.submit(self.refs[:1], 400)
        self.assertEqual(self.api.pool(status='returned')['total'], 1)


class InvoiceBatch(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.entries = []
        for i, row in enumerate(f.source):
            f.sale('invoice_kind', i, kind=('专票', '普票')[i])
            self.entries.append(dict(line_id=row['line_id'], title_id=1, in_no='00000012345678901234',
                                     incoming=row['goods_name'], in_qty=3, in_amount=4800))

    def submit(self, entries=None, version=None):
        if version is None:
            version = self.f.report()['version']
        data = dict(action='invoice_batch', version=version,
                    entries=self.entries if entries is None else entries)
        return invoice_batch.submit(self.f.db, dict(role='finance', name='employee4'), data, version)

    def state(self):
        return (self.f.report()['version'], list(self.f.db.execute('SELECT payload FROM sd_lines ORDER BY line_id')))

    def test_50_line_sales_route_then_excel_export(self):
        f = self.f
        template = json.loads(f.db.execute('SELECT payload FROM sd_lines WHERE day=?', (fixture.FIRST,)).fetchone()[0])
        copies, source, entries = [], list(f.source), list(self.entries)
        for i in range(48):
            key = 'JKY-' + format(i, '064x')
            row = dict(template['source'], line_id=key, order_no='SIM-BATCH-'+str(i))
            copies.append((key, fixture.FIRST, json.dumps(dict(template, source=row), ensure_ascii=False)))
            source.append(row)
            entries.append(dict(self.entries[0], line_id=key))
        with f.db:
            f.db.executemany('INSERT INTO sd_lines VALUES(?,?,?)', copies)
        f.publish(source)
        version = f.report()['version']
        request = dict(action='invoice_batch', version=version, entries=entries)
        result = f.fin.call(fixture.SALES, request)
        self.assertEqual(result, dict(ok=True, version=version+1, count=50))
        url = fixture.SALES+'?view=invoice_excel&start='+fixture.FIRST+'&end='+fixture.SECOND
        book = f.fin.call(url)
        self.assertEqual((book['count'], book['total_cents'], book['unchecked']), (50, 390000, 50))
        self.assertEqual(book['version'], result['version'])
        self.assertTrue(book['content'].startswith('UEs'))
        f.fin.call(fixture.SALES, request, expected=409)
        self.assertEqual(f.fin.call(url)['count'], 50)

    def test_derived_amounts_and_export(self):
        self.f.refund(300)
        self.entries[1].update(in_qty=2, in_diff_confirmed=True, in_diff_reason='组合装件数已复核')
        version = self.f.report()['version']
        self.assertEqual(self.submit(), dict(ok=True, count=2, version=version + 1))
        report = [self.f.line(i)['line']['invoice'] for i in range(2)]
        self.assertEqual([(r['amount'],r['kind'],r['out_qty']) for r in report],[(7500,'专票',3),(7800,'普票',3)])
        self.assertTrue(all(r['issued'] is None and not r.get('handoff') for r in report))
        self.assertEqual(report[1]['in_diff_reason'], '组合装件数已复核')
        row = self.f.db.execute("SELECT payload FROM sd_changes WHERE action='invoice_batch'").fetchone()
        self.assertEqual(len(json.loads(row[0])['entries']), 2)
        book = invoice_export.build(self.f.db, dict(start=fixture.FIRST,end=fixture.SECOND), dict(finance=True))
        self.assertEqual((book['count'],book['total_cents']),(2,15300))
        with self.assertRaisesRegex(ValueError,'版本已变化'):
            self.submit(version=version)
        with self.assertRaisesRegex(ValueError,'已有开票申请'):
            self.submit()

    def test_invalid_batch_does_not_write_anything(self):
        before = self.state()
        a,b = self.entries
        invalid = [[], [a]*51, [a,a], [a,None], [a,dict(b, amount=50)], [a,dict(b,in_qty=2)],
                   [a,dict(b,in_amount=4801)], [a,dict(b,incoming='错误品名')], [a,dict(b,title_id=100)]]
        for entries in invalid:
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                self.submit(entries)
            self.assertEqual(self.state(), before)

    def test_record_write_failure_rolls_back_other_writes(self):
        before = self.state()
        self.f.db.execute("""CREATE TEMP TRIGGER reject_batch BEFORE INSERT ON sd_changes
                           WHEN NEW.action='invoice_batch' BEGIN SELECT RAISE(ABORT,'模拟写入失败'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.submit()
        self.assertEqual(self.state(), before)

    def test_missing_kind_and_closed_period_block_batch(self):
        self.f.sale('invoice_kind',1,kind='')
        with self.assertRaisesRegex(ValueError,'票种'):
            self.submit()
        self.f.sale('invoice_kind',1,kind='普票')
        with self.f.db:
            self.f.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        with self.assertRaisesRegex(ValueError,'关账'):
            self.submit()
        self.assertIsNone(self.f.line(1)['line']['invoice'])

    def test_existing_application_is_never_overwritten(self):
        self.submit([self.entries[1]])
        self.f.refund(100,1)
        before = self.state()
        with self.assertRaisesRegex(ValueError,'已有开票申请'):
            self.submit()
        self.assertEqual(self.state(), before)

    def test_changed_source_on_second_line_blocks_first(self):
        self.f.publish([self.f.source[0],dict(self.f.source[1],status='4121')])
        before = self.state()
        with self.assertRaisesRegex(ValueError,'第 2 行'):
            self.submit()
        self.assertEqual(self.state(),before)
