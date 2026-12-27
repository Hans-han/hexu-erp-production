"""Exercise batch external invoice recording through the existing sales desk."""
import json
import sqlite3
import unittest

import invoice_batch
import test_sales_finance as fixture


class IssuedBatch(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.entries = [dict(line_id=r['line_id'], title_id=1, kind='专票', name=r['goods_name'], qty=3,
                             amount=7800, out_no='out-001' if i else 'OUT-001', confirmed=True)
                        for i, r in enumerate(f.source)]

    def apply(self, i, *, handoff=True, title_id=1, kind='专票', in_no='IN-1'):
        f = self.f
        entry = self.entries[i]
        entry.update(title_id=title_id, kind=kind)
        f.sale('invoice', i, title_id=title_id, kind=kind, name=entry['name'], incoming=entry['name'],
               amount=entry['amount'], in_qty=3, in_amount=4800, in_no=in_no, out_qty=3)
        if handoff:
            f.sale('invoice_handoff', i, confirmed=True, reference=f'REF-{i}', evidence='财务交接')

    def post(self, entries=None, *, actor=None, version=None, expected=200):
        f = self.f
        body = dict(action='invoice_issued_batch', entries=self.entries if entries is None else entries,
                    version=f.report()['version'] if version is None else version)
        return (actor or f.fin).call(fixture.SALES, body, expected=expected)

    def state(self):
        f = self.f
        return f.report()['version'], list(f.db.execute('SELECT payload FROM sd_lines ORDER BY line_id'))

    def test_successful_same_header_and_optimistic_lock(self):
        self.apply(0)
        self.apply(1)
        version = self.f.report()['version']
        self.post(actor=self.f.ops, expected=403)
        self.assertEqual(self.post(),dict(ok=True, count=2, version=version+1))
        out = self.f.groups()['out']
        self.assertEqual((out['amount'], out['count']), (15600, 2))
        change = self.f.db.execute("SELECT actor,payload FROM sd_changes WHERE action='invoice_issued_batch'").fetchone()
        self.assertEqual(change['actor'], 'employee4')
        self.assertEqual(json.loads(change['payload'])['entries'], self.entries)
        self.post(version=version, expected=409)
        self.post(expected=400)

    def test_invalid_row_or_unchanged_missing_evidence_rolls_back(self):
        self.apply(0)
        self.apply(1)
        before = self.state()
        a,b = self.entries
        cases = [[],[a]*51,[a,a],[a,False],[a,dict(b, illegal=0)]]
        for update in [dict(name='错误品名'),dict(qty=1),dict(confirmed=False),dict(amount=1),
                       dict(out_no='in-1'),dict(title_id=2),dict(kind='普票'),dict(out_no='')]:
            cases.append([a,dict(b,**update)])
        for entries in cases:
            with self.subTest(entries=entries):
                self.post(entries,expected=400)
                self.assertEqual(before, self.state())

    def test_same_number_different_kind_rolls_back(self):
        self.apply(0)
        self.apply(1, kind='普票')
        before = self.state()
        self.post(expected=400)
        self.assertEqual(before, self.state())
        self.entries[1]['out_no'] = 'OUT-2'
        self.assertEqual(self.post()['count'],2)

    def test_same_number_different_title_rolls_back(self):
        self.f.sale('title', title='第二抬头', tax='ZZ0123456789')
        self.apply(0)
        self.apply(1, title_id=2)
        before = self.state()
        self.post(expected=400)
        self.assertEqual(before, self.state())

    def test_handoff_required_and_whole_incoming_invoice_rechecked(self):
        self.apply(0)
        self.f.confirm(self.f.groups()['in'])
        self.apply(1, handoff=False)
        self.post(expected=400)
        self.f.sale('invoice_handoff',1, confirmed=True, reference='REF-1', evidence='财务交接', expected=400)
        self.post(self.entries[:1], expected=400)
        self.f.confirm(self.f.groups()['in'])
        self.f.sale('invoice_handoff',1, confirmed=True, reference='REF-1', evidence='财务交接')
        self.assertEqual(self.post()['count'],2)

    def test_refund_and_closed_period_block_batch(self):
        self.apply(0)
        self.apply(1, in_no='IN-2')
        self.f.refund(100,1)
        before = self.state()
        self.post(expected=400)
        self.assertEqual(before, self.state())
        with self.f.db:
            self.f.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        self.post(self.entries[:1],expected=400)

    def test_duplicate_order_and_sku_outside_pool_filter(self):
        self.apply(0)
        self.apply(1, in_no='IN-2')
        duplicate = self.f.line(1)['line']['source']['line_id']
        with self.f.db:
            line = json.loads(self.f.db.execute('SELECT payload FROM sd_lines WHERE line_id=?',(duplicate,)).fetchone()[0])
            line['source']['order_no'] = self.f.source[0]['order_no']
            line['sku'] = self.f.source[0]['sku']
            self.f.db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?',(json.dumps(line),duplicate))
        self.f.publish([self.f.source[0], line['source']])
        page = self.f.fin.call(fixture.SALES+'?view=invoice_pool&start='+fixture.FIRST+'&end='+fixture.FIRST)
        self.assertTrue(page['rows'][0]['duplicate_handoff'])
        self.post(self.entries[:1], expected=400)

    def test_journal_rejection_rolls_back_all_lines(self):
        self.apply(0)
        self.apply(1)
        before = self.state()
        self.f.db.execute("""CREATE TEMP TRIGGER fail_issued BEFORE INSERT ON sd_changes
                           WHEN NEW.action='invoice_issued_batch' BEGIN SELECT RAISE(ABORT,'模拟写入失败'); END""")
        data = dict(action='invoice_issued_batch',version=before[0], entries=self.entries)
        with self.assertRaises(sqlite3.IntegrityError):
            invoice_batch.submit(self.f.db, dict(role='finance',name='employee4'), data, before[0])
        self.assertEqual(before, self.state())
