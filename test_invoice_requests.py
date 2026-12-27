"""Offline requests through the real sales desk, including finance handoff."""
import json
import unittest
from urllib.parse import urlencode
import test_sales_finance as fixture
from test_invoice_export import rows as workbook_rows
from business_desks import SALES


class Requests(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.SalesFinance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.entries = [dict(line_id=r['line_id'], kind='专票', title_id=1, note='销售备注') for r in f.source]
        self.approvals = [dict(line_id=r['line_id'], title_id=1, in_no='IN-1', incoming=r['goods_name'],
                               in_qty=3, in_amount=4800) for r in f.source]
        self.reject = [dict(line_id=self.entries[0]['line_id'], reason='请补充备注')]

    def write(self, action='invoice_request', entries=None, actor=None, expected=200, version=None):
        f = self.f
        if version is None:
            version = f.report()['version']
        return (actor or f.ops).call(SALES, dict(action=action, version=version,
                    entries=self.entries if entries is None else entries), expected=expected)

    def pool(self, actor=None, expected=200, **query):
        params = dict(view='invoice_pool', start=fixture.FIRST, end=fixture.SECOND)
        return (actor or self.f.fin).call(SALES+'?'+urlencode(dict(params, **query)), expected=expected)

    def test_receipt_batch_finance_only_atomic_and_tracked(self):
        ack=[dict(line_id=r['line_id']) for r in self.entries]
        f=self.f
        first=self.write()
        code=first['batch']
        self.assertRegex(code,r'^KP-[0-9A-F]{16}$')
        self.assertEqual(self.pool(q=code)['total'],2)
        self.assertEqual(self.pool(view='invoice_summary')['awaiting_receipt'],2)
        self.write('invoice_ack',ack,expected=403)
        self.write('invoice_ack',[dict(ack[0],actor='fake')],f.fin,400)
        self.write('invoice_ack',ack[:1],f.fin)
        self.write('invoice_ack',ack[1:],f.fin,409,version=first['version'])
        self.write('invoice_ack',list(reversed(ack)),f.fin,400)
        self.assertEqual(self.pool()['awaiting_receipt'],1)
        self.write('invoice_ack',ack[1:],f.fin)
        self.assertEqual(self.pool()['awaiting_receipt'],0)
        self.assertEqual(self.pool(status='pending')['total'],2)
        self.assertEqual(self.pool(status='ready')['total'],0)
        q=urlencode(dict(view='invoice_meta',ids=json.dumps([e['line_id'] for e in ack])))
        for item in f.ops.call(SALES+'?'+q)['items']:
            self.assertEqual(item['invoice_request']['batch'],code)
            self.assertEqual(item['timeline'][-1],dict(label='财务签收',actor='employee4',day=fixture.TODAY))
            self.assertNotIn('supply',item)
        self.write('invoice_return',self.reject,f.fin)
        self.write('invoice_ack',ack[:1],f.fin,400)
        resub=self.write(entries=self.entries[:1])
        self.assertNotEqual(code,resub['batch'])
        self.assertEqual(self.pool(q=code)['total'],1)
        self.assertEqual(self.pool(q=resub['batch'])['awaiting_receipt'],1)
        self.write('invoice_batch',self.approvals,f.fin)
        self.assertEqual(self.pool(status='ready')['total'],2)
        self.assertEqual(self.pool(q=code)['rows'][0]['invoice']['request']['received']['actor'],'employee4')

    def test_submit_return_and_resubmit(self):
        f = self.f
        before = self.pool()['version']
        self.assertEqual(self.write()['count'], 2)
        self.write(expected=409, version=before)
        self.write(expected=400)
        self.pool(actor=f.ops, expected=403)
        self.pool(actor=f.preview, expected=403)
        self.write(actor=f.preview, expected=403)
        self.write('invoice_return', self.reject, expected=403)
        self.write('invoice_return', [dict(self.reject[0], reason=' ')], f.fin, 400)
        self.assertEqual(self.pool()['counts']['pending'], dict(count=2,total=15600))
        self.assertEqual(self.pool(view='invoice_excel')['count'], 0)
        self.assertNotIn('ZZ1234567890', str(f.line(who=f.ops)))
        self.write('invoice_return', self.reject, f.fin)
        self.assertEqual(self.pool(status='returned')['rows'][0]['invoice_request']['reason'], '请补充备注')
        self.assertEqual(self.pool(q='SIM-2')['counts']['pending']['count'], 1)
        self.write(entries=[dict(self.entries[0], kind='普票')], actor=f.editor)
        self.assertEqual(self.pool(status='pending')['total'], 2)
        self.assertEqual(f.line()['line']['invoice_kind'], '普票')

    def test_return_preserves_confirmed_customer_type_and_finance_preselection(self):
        f = self.f
        f.sale('invoice_need', invoice_need='special')
        f.sale('invoice_kind', 1, kind='专票')
        self.write()
        for index, line in enumerate(f.source):
            entry = dict(line_id=line['line_id'],reason='请补开票备注')
            self.write('invoice_return', [entry], f.fin)
            saved = f.line(index)['line']
            self.assertEqual(saved['invoice_request']['status'], 'returned')
            self.assertEqual(saved['invoice_request']['reason'], '请补开票备注')
            self.assertEqual(saved['invoice_need'], 'special')
            self.assertEqual(saved['invoice_kind'], '专票')
            self.assertIsNone(saved['invoice'])
            request = dict(self.entries[index],note='按要求补齐备注')
            self.write(entries=[dict(request,kind='普票')],expected=400)
            self.write(entries=[request])
            self.assertEqual(f.line(index)['line']['invoice_request']['kind'], '专票')
        # A deliberate change is possible after return, not a side effect of return.
        self.write('invoice_return', self.reject, f.fin)
        f.sale('invoice_need', invoice_need='normal')
        self.write(entries=[dict(self.entries[0],kind='普票')])
        self.assertEqual(f.line()['line']['invoice_need'], 'normal')

    def test_legacy_requests_keep_ticket_type_until_explicit_change(self):
        self.write(entries=self.entries[:1])
        key = self.f.source[0]['line_id']
        with self.f.db:
            old = json.loads(self.f.db.execute('SELECT payload FROM sd_lines WHERE line_id=?',(key,)).fetchone()[0])
            old['invoice_request'].pop('preselected_kind')
            self.f.db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?',(json.dumps(old,ensure_ascii=False),key))
        self.write('invoice_return',self.reject,self.f.fin)
        self.assertEqual(self.f.line()['line']['invoice_need'],'special')

    def test_atomic_sales_and_three_way_finance(self):
        f = self.f
        f.sale('title', title='另一个抬头')
        a, b = self.entries
        for batch in ([], [a]*51, [a,a], [a,dict(b,title_id=2)], [a,dict(b, amount=1)], [a,dict(b,title_id=100)]):
            self.write(entries=batch, expected=400)
            self.assertEqual(self.pool()['total'], 0)
        self.write()
        f.sale('invoice_kind', kind='普票', expected=400)
        self.write('invoice_batch', self.approvals, expected=403)
        a,b = self.approvals
        for change in [dict(in_amount=0), dict(incoming='错误品名'),dict(in_qty=2)]:
            self.write('invoice_batch', [a, dict(b, **change)], f.fin, 400)
            self.assertEqual(self.pool()['counts']['pending']['count'], 2)
        f.sale('title', title='其他主体', tax='ABC12345678')
        self.write('invoice_batch', [a, dict(b,title_id=3)], f.fin, 400)
        self.write('invoice_batch', self.approvals, f.fin)
        invoice = f.line()['line']['invoice']
        self.assertEqual(invoice['request']['actor'], 'employee5')
        self.assertEqual(invoice['note'], '销售备注')
        ready = self.pool()['counts']['ready']
        excel = self.pool(view='invoice_excel')
        self.assertEqual(ready, dict(count=excel['count'],total=excel['total_cents']))
        self.assertEqual(workbook_rows(excel)[1][12:15], [fixture.TODAY, 'employee5', '销售备注'])
        self.write('invoice_return', self.reject, f.fin, 400)
        f.sale('invoice_handoff', reference='REF-1', confirmed=True, evidence='交接存档')
        self.assertEqual(self.pool(status='handoff')['total'], 1)
        self.assertEqual(self.pool(view='invoice_excel')['count'], 1)
        f.sale('invoice_issued', title_id=1,kind='专票',name='商品1',amount=7800,out_no='OUT-1',qty=3,confirmed=True)
        self.assertEqual(self.pool(status='issued')['total'], 1)
        self.assertNotIn('OUT-1', str(f.line(who=f.ops)))

    def test_changed_net_blocks_and_rejects_until_resubmitted(self):
        f = self.f
        self.write()
        f.refund(300)
        self.assertEqual(self.pool(status='blocked')['total'], 1)
        self.write('invoice_batch', self.approvals, f.fin, 400)
        self.write('invoice_return', self.reject, f.fin)
        self.write(entries=self.entries[:1])
        self.assertEqual(self.pool(status='pending')['counts']['pending']['total'], 15300)
        f.sale('invoice', title_id=1, kind='专票', name='商品1', incoming='商品1', in_qty=3,
               in_no='IN-2', in_amount=4800, out_qty=3, amount=7500)
        self.assertEqual(self.pool(status='ready')['total'], 1)

    def test_stale_or_closed_never_accepted(self):
        f = self.f
        f.publish([f.source[0], dict(f.source[1],status='4121')])
        self.write(expected=400)
        self.assertEqual(self.pool()['total'], 0)
        f.publish(f.source)
        with f.db:
            f.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        self.write(expected=400)
        self.assertEqual(self.pool()['total'], 0)

    def test_whole_invoice_group_blocks_ready_even_outside_filter(self):
        f = self.f
        self.write()
        self.write('invoice_batch', self.approvals[:1], f.fin)
        f.confirm(f.groups()['in'])
        self.write('invoice_batch', self.approvals[1:], f.fin)
        self.assertEqual(self.pool(q='SIM-1')['counts']['blocked']['count'],1)
        self.assertEqual(self.pool(view='invoice_excel',q='SIM-1')['count'],0)

    def test_pagination(self):
        f = self.f
        self.write()
        line = json.loads(f.db.execute('SELECT payload FROM sd_lines WHERE day=?',(fixture.FIRST,)).fetchone()[0])
        copies, source = [], list(f.source)
        for i in range(50):
            key = 'JKY-'+format(i,'064x')
            row = dict(line['source'],line_id=key,order_no=f'BATCH-{i}')
            copies.append((key,fixture.FIRST,json.dumps(dict(line,source=row))))
            source.append(row)
        with f.db:
            f.db.executemany('INSERT INTO sd_lines VALUES(?,?,?)', copies)
        f.publish(source)
        first, last = self.pool(), self.pool(offset=50)
        self.assertEqual(first['counts'],last['counts'])
        self.assertEqual(first['total'],52)
        self.assertEqual(len(last['rows']),2)
        self.assertEqual(len({r['source']['line_id'] for r in first['rows']+last['rows']}),52)

    def test_handoff_batch_checks_live_status_access_rollback_and_audit(self):
        f = self.f
        self.write()
        a, b = [dict(line_id=r['line_id'],reference=f'REF-{i}',evidence='核对凭据',confirmed=True)
                for i,r in enumerate(f.source)]
        def handoff(entries, actor=f.fin, expected=400, version=None):
            return self.write('invoice_handoff_batch',entries,actor,expected,version)
        handoff([a,b])
        self.write('invoice_batch',self.approvals,f.fin)
        before = self.pool()['version']
        handoff([a,b],f.ops,403)
        handoff([a,b],version=before-1,expected=409)
        for bad in [dict(confirmed=False),dict(reference='ref-0'),dict(reference=''),
                    dict(evidence=' '),dict(line_id=a['line_id']),dict(amount=1)]:
            with self.subTest(bad=bad):
                handoff([a,dict(b,**bad)])
                self.assertEqual(self.pool()['version'],before)
                self.assertEqual(self.pool(status='ready')['total'],2)
                self.assertNotIn('handoff',f.line()['line']['invoice'])
        result = handoff([b,a],expected=200)
        self.assertEqual(result['version'],before+1)
        self.assertEqual(result['count'],2)
        self.assertEqual(self.pool(view='invoice_excel')['count'],0)
        self.assertEqual(self.pool(status='handoff')['total'],2)
        for i in (0,1):
            inv=f.line(i)['line']['invoice']
            self.assertEqual(inv['handoff']['reference'],f'REF-{i}')
            self.assertIsNone(inv['issued'])
        handoff([a,b])
        journal=f.db.execute("SELECT payload FROM sd_changes WHERE action='invoice_handoff_batch'").fetchone()
        self.assertEqual(json.loads(journal[0])['entries'],[b,a])

    def test_changed_incoming_group_marks_handoff_for_review_until_reconfirmed(self):
        f=self.f
        self.write()
        self.write('invoice_batch',self.approvals[:1],f.fin)
        f.confirm(f.groups()['in'])
        a,b=[dict(line_id=r['line_id'],reference=f'ACK-{i}',evidence='交接凭据',confirmed=True)
             for i,r in enumerate(f.source)]
        self.write('invoice_handoff_batch',[a],f.fin)
        self.write('invoice_batch',self.approvals[1:],f.fin)
        self.assertEqual(self.pool(status='blocked')['total'],2)
        self.assertEqual(self.pool(status='handoff')['total'],0)
        self.write('invoice_handoff_batch',[b],f.fin,400)
        f.sale('invoice_issued',title_id=1,kind='专票',name='商品1',amount=7800,
               out_no='OUT-1',qty=3,confirmed=True,expected=400)
        f.confirm(f.groups()['in'])
        self.assertEqual(self.pool(status='handoff')['total'],1)
        self.assertEqual(self.write('invoice_handoff_batch',[b],f.fin)['count'],1)
        f.sale('invoice_issued',title_id=1,kind='专票',name='商品1',amount=7800,
               out_no='OUT-1',qty=3,confirmed=True)
