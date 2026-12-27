"""Every test builds its own temporary sales and ERP databases."""
import datetime
import json
import unittest
from unittest.mock import patch

import order_snapshot
import sales_desk as desk
import test_sales_desk as fixture
import test_sales_finance as http


def payload(r, **opts):
    row = dict(line_id=r['line_id'], signature=r['signature'], client='下游',
               platform='平台1', brand='品牌', supply=1600, sale=2600)
    row.update(opts)
    return row


class Batch(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.DeskTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.db = f.db
        self.base = f.read()['live']['row']
        self.other = dict(self.base, order_no='NO2', line_id='JKY-'+'9'*64)
        self.publish(self.base, self.other)

    def publish(self,*rows):
        order_snapshot.publish(self.f.source,dict(start=fixture.DAY+' 10:00:00', end=fixture.DAY+' 15:00:00',
                               observed_at=fixture.DAY+' 15:02:00',rows=list(rows)))

    def rows(self):
        return self.f.read('batch', fixture.FIN)['snapshot']['rows']

    def submit(self,rows,**opts):
        data = dict(action='batch_price', rows=rows, note='', confirmed=True, version=self.f.read()['version'])
        with self.db:
            return desk.handle(self.db,fixture.FIN,'POST',dict(data,**opts))

    def test_filtered_batch_preserves_exact_lines(self):
        key = self.other['line_id']
        def filtered(**params):
            return self.f.read('batch', fixture.FIN, **params)
        summary = filtered(summary='1')
        self.assertEqual(set(summary['ids']), {key,self.base['line_id']})
        self.assertNotIn('snapshot',summary)
        for q in ('','NO2'):
            page = filtered(q=q, ids=json.dumps([key]))['snapshot']
            self.assertEqual(page['total'], 1)
            self.assertEqual(page['rows'][0]['order_no'], 'NO2')
        for ids in ([], [key,key], [self.base['line_id']]):
            with self.assertRaises(ValueError):
                filtered(q='NO2', ids=json.dumps(ids))
        self.publish(self.base)
        with self.assertRaisesRegex(ValueError, '原单范围已变化'):
            filtered(ids=json.dumps([key]))

    def test_batch_preserves_draft_on_only_its_own_item(self):
        self.f.write('rule', client='下游', sku='GOOD01', sale=2600, supply=1600)
        self.f.write('incoming_draft', supplier='演练上家', in_no='IN-001', incoming='测试缩写',
                     signature=self.f.read()['live']['signature'])
        self.submit([payload(r) for r in self.rows()])
        self.assertEqual(self.f.read()['incoming_draft']['in_no'], 'IN-001')
        self.assertFalse(self.f.read()['line'].get('incoming_invoice'))
        other = desk.handle(self.db, fixture.FIN, 'GET', dict(view='line', line_id=self.other['line_id']))
        self.assertFalse(other.get('incoming_draft'))

    def test_price_priority_preserved_totals_and_no_accounting_side_effect(self):
        self.f.write('rule', client='下游', sku='GOOD01', sale=2500, supply=1600)
        self.f.write('rule', client='下游', sku='GOOD01', sale=2600, supply=1600,
                     starts=fixture.DAY, ends=fixture.DAY)
        self.f.write('rate', platform='平台1', bps=125)
        rows=self.rows()
        self.assertTrue(all(not r['client'] and not r['brand'] for r in rows))
        request=[payload(r) for r in rows]
        version=self.submit(request)['version']
        self.assertEqual(self.f.read()['version'],version)
        self.assertTrue(all(r['registered']['sale']==2600 for r in self.rows()))
        report=self.f.read('report')
        self.assertEqual(report['summary']['net'],15600)
        self.assertEqual(report['summary']['fee'],196)
        for row in report['rows']:
            self.assertIn('活动价',row['price_source'])
            self.assertIsNone(row.get('receivable'))
            self.assertIsNone(row['invoice'])
            self.assertIsNone(row['margin'])
            self.assertEqual(row['source']['sale_cents'],8000)
        with self.assertRaisesRegex(ValueError,'重复'):
            self.submit(request)
        self.assertEqual(self.db.execute('SELECT actor FROM sd_changes ORDER BY id DESC').fetchone()[0],fixture.FIN['name'])

    def test_exact_assignment_no_guess_from_one_customer_or_shared_sku(self):
        self.f.line()
        same = dict(self.base,line_id='JKY-'+'a'*64)
        wrongtime = dict(self.base,line_id='JKY-'+'c'*64,ordered_at=fixture.DAY+' 14:00:01')
        renamed = dict(self.other,line_id='JKY-'+'b'*64,goods_name='新名称')
        self.publish(same,wrongtime,renamed,self.other,self.base)
        rows={r['line_id']:r for r in self.rows()}
        self.assertEqual(rows[same['line_id']]['client'],'下游')
        self.assertEqual(rows[same['line_id']]['platform'],'平台1')
        self.assertEqual(rows[wrongtime['line_id']]['client'],'')
        self.assertEqual(rows[self.other['line_id']]['client'],'')
        self.assertEqual(rows[self.other['line_id']]['brand'],'品牌')
        self.assertEqual(rows[renamed['line_id']]['brand'],'')
        self.db.execute('DELETE FROM sd_assignment')
        desk.init(self.db)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_assignment').fetchone()[0],1)
        self.f.line(brand='修正品牌', client='修正客户', note='新客户价格已核对')
        self.assertEqual(next(r['client'] for r in self.rows() if r['line_id']==same['line_id']),'修正客户')
        self.assertEqual(next(r['brand'] for r in self.rows() if r['line_id']==same['line_id']),'修正品牌')

    def test_cancelled_missing_or_changed_basis_cannot_assign_a_replacement(self):
        self.f.line()
        new = dict(self.base,line_id='JKY-'+'a'*64)
        self.publish(self.base,new)
        before = next(r for r in self.rows() if r['line_id']==new['line_id'])
        self.assertEqual((before['client'],before['platform'],before['brand']),('下游','平台1','品牌'))
        for original in (None, dict(self.base,status='5010'),dict(self.base,status='4121'),
                         dict(self.base,status='5030'),dict(self.base,qty=1)):
            with self.subTest(original=original):
                self.publish(*([original,new] if original else [new]))
                current = next(r for r in self.rows() if r['line_id']==new['line_id'])
                self.assertEqual((current['client'],current['platform'],current['brand']),('','',''))
                self.assertNotEqual(current['signature'],before['signature'])
                self.assertEqual(current['source_signature'],before['source_signature'])
                with self.assertRaisesRegex(ValueError,'变化'):
                    self.submit([payload(before)], note='旧批次')
        self.submit([payload(current,client='新客户',platform='新平台',brand='新品牌')], note='新凭据')
        final = next(r for r in self.rows() if r['line_id']==new['line_id'])
        self.assertEqual(final['registered']['client'],'新客户')
        self.assertNotEqual(final['signature'],current['signature'])
        self.assertEqual(final['source_signature'],current['source_signature'])
        self.publish(dict(new,qty=1))
        self.assertNotEqual(self.rows()[0]['source_signature'],current['source_signature'])

    def test_pending_cancellation_rejected_for_both_pricing_paths(self):
        self.publish(dict(self.base,status='4121'))
        row = self.rows()[0]
        self.assertIn('取消中',row['block'])
        with self.assertRaisesRegex(ValueError,'取消中'):
            self.submit([payload(row)],note='核价')
        with self.assertRaisesRegex(ValueError,'取消中'):
            self.f.line()
        self.assertFalse(self.f.read('report')['rows'])

    def test_voided_application_editable_until_actual_invoice_ever_recorded(self):
        f = self.f
        f.line()
        f.write('title', title='模拟抬头', tax='')
        f.invoice()
        evidence = dict(confirmed=True, evidence='测试交接凭据')
        f.write('invoice_withdraw', **evidence)
        f.line(note='仍可调整')
        f.invoice()
        f.handoff()
        f.issued()
        f.write('invoice_correct', mode='full', out_no='OUT-001', credit_no='RED-2',
                amount=7800, qty=3, **evidence)
        f.invoice()
        f.write('invoice_withdraw', **evidence)
        with self.assertRaisesRegex(ValueError,'不能再改价'):
            f.line(sale=2900)

    def test_catalog_conflict_and_unknown_product(self):
        self.db.execute('CREATE TABLE product_library(sku TEXT PRIMARY KEY,name TEXT,brand TEXT)')
        self.db.execute("INSERT INTO product_library VALUES('GOOD01','正装','品牌')")
        self.assertTrue(all(r['brand']=='品牌' and not r['block'] for r in self.rows()))
        self.f.line(brand='另一个品牌')
        self.assertIn('冲突',self.rows()[1]['block'])
        with self.assertRaisesRegex(ValueError,'冲突'):
            self.submit([payload(self.rows()[1])],note='核价')

    def test_hand_price_needs_same_item_and_evidence(self):
        a,b=[payload(r) for r in self.rows()]
        with self.assertRaisesRegex(ValueError,'依据'):
            self.submit([a,b])
        with self.assertRaisesRegex(ValueError,'手填单价'):
            self.submit([a,dict(b,client='另一个客户')],note='确认')
        self.assertEqual(self.f.read('report')['rows'],[])
        self.submit([a,b],note='协议价格甲')
        self.assertEqual(self.f.read()['line']['price_source'],'批量手填')

    def test_conflict_atomicity_changes_stale_close_and_void(self):
        a,b=[payload(r) for r in self.rows()]
        for data in ([a,a],[],[a,dict(b,brand='不同品牌')],[a,dict(b,supply=True)],
                     [a,dict(b,unexpected=1)],[a,dict(b,signature='0'*64)],[a]*51):
            with self.assertRaises(ValueError):
                self.submit(data,note='核价')
        with self.assertRaises(ValueError):
            self.submit([a,b],note='核价',confirmed=1)
        for change in (dict(status='5010'),dict(gift=1),dict(sku=''),dict(goods_name='')):
            self.publish(self.base,dict(self.other,**change))
            self.assertTrue(self.rows()[1]['block'])
            with self.assertRaises(ValueError):
                self.submit([payload(r) for r in self.rows()],note='核价')
        self.publish(self.base,dict(self.other,qty=2))
        with self.assertRaisesRegex(ValueError,'变化'):
            self.submit([a,b],note='核价')
        self.publish(self.base,self.other)
        with patch.object(order_snapshot,'_now',return_value=datetime.datetime(2026,11,9,10)):
            with self.assertRaisesRegex(ValueError,'超过'):
                self.submit([a,b],note='核价')
        self.f.write('rule',client='下游', sku='GOOD01', sale=2600, supply=1600)
        with self.assertRaisesRegex(ValueError,'版本'):
            self.submit([a,b],version=0)
        with self.assertRaisesRegex(ValueError,'价目表'):
            self.submit([a,dict(b,sale=2602)],note='核价')
        self.db.execute('UPDATE fin_control SET closed_through=?',(fixture.DAY,))
        self.db.commit()
        with self.assertRaisesRegex(ValueError,'关账'):
            self.submit([a,b])
        self.assertEqual(self.f.read('report')['rows'],[])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_assignment').fetchone()[0],0)


class BatchHTTP(unittest.TestCase):
    def test_identity_and_receivables(self):
        f=http.SalesFinance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.publish(f.source+[dict(f.source[0],line_id='JKY-'+'c'*64)])
        url=desk.API+'?view=batch'
        page=f.fin.call(url)
        item=next(r for r in page['snapshot']['rows'] if not r['block'])
        self.assertEqual((item['client'],item['brand']),('客户甲','品牌'))
        body=dict(action='batch_price',version=page['version'],rows=[payload(item,client='客户甲',platform='平台')],
                  note='采购合同',confirmed=True)
        for user in (f.preview,f.ops,f.editor):
            user.call(url,expected=403)
            user.call(desk.API,body,expected=403)
        f.fin.call(desk.API,body,use_csrf=False,expected=403)
        f.fin.call(desk.API,body)
        self.assertTrue(all(r['registered'] for r in f.fin.call(url)['snapshot']['rows']))
        self.assertEqual(f.db.execute('SELECT COUNT(*) FROM cd_events').fetchone()[0],0)


class Attribution(unittest.TestCase):
    def setUp(self):
        self.f=Batch()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.db=self.f.db

    def mapped(self):
        return [{k:v for k,v in payload(r).items() if k not in ('sale','supply')} for r in self.f.rows()]

    def assign(self,rows,who=fixture.FIN,**opts):
        with self.db:
            data=dict(action='batch_assign',rows=rows,confirmed=True,note='下游排期表',version=self.f.f.read()['version'])
            return desk.handle(self.db,who,'POST',dict(data,**opts))

    def test_mapping_only_no_financial_effect_then_explicit_pricing(self):
        a,b=self.mapped()
        self.assign([a,dict(b,client='异地客户',platform='其他渠道')])
        self.assertEqual(self.db.execute('SELECT count(*) FROM sd_lines').fetchone()[0],0)
        rows=self.f.rows()
        self.assertTrue(all(r['assignment']['evidence']=='下游排期表' for r in rows))
        self.assertEqual({r['client'] for r in rows},{'下游','异地客户'})
        for row in rows:
            line = desk.handle(self.db, fixture.FIN, 'GET', dict(view='line', line_id=row['line_id']))
            self.assertEqual(line['assignment'], {k:row[k] for k in ('client','brand','platform','sku')})
        for row in rows:
            self.f.f.write('rule',client=row['client'],sku=row['sku'],supply=1600,sale=2600)
        body=[payload(r,client=r['client'],platform=r['platform']) for r in self.f.rows()]
        self.f.submit(body)
        self.assertEqual(self.db.execute('SELECT count(*) FROM sd_reviewed_assignments').fetchone()[0],0)
        self.assertEqual(self.f.f.read('report')['summary']['net'],15600)
        self.assertTrue(all(r['sale_cents']==8000 for r in self.f.rows()))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM sd_changes WHERE action='batch_assign'").fetchone()[0],1)

    def test_bad_batch_never_partially_saved(self):
        a,b=self.mapped()
        for rows in ([a,a],[a,dict(b,brand='另一个品牌')],[a,dict(b,sale=1)],
                     [a,dict(b,signature='other')],[a,dict(b,client='')]):
            with self.assertRaises(ValueError):
                self.assign(rows)
        for role in (fixture.OPS,fixture.VIEW):
            with self.assertRaises(PermissionError):
                self.assign([a],who=role)
        for opts in [dict(confirmed=1),dict(note='')]:
            with self.assertRaises(ValueError):
                self.assign([a],**opts)
        self.assertEqual(self.db.execute('SELECT count(*) FROM sd_reviewed_assignments').fetchone()[0],0)

    def test_stale_evidence_and_protected_single_edit(self):
        self.assign(self.mapped())
        with self.assertRaisesRegex(ValueError,'已确认'):
            self.f.f.line(client='其他人')
        self.f.publish(dict(self.f.base,qty=4),self.f.other)
        changed=next(r for r in self.f.rows() if r['line_id']==self.f.base['line_id'])
        self.assertIn('原单已变',changed['block'])
        with self.assertRaisesRegex(ValueError,'已确认'):
            self.f.submit([payload(changed)],note='变更')
        self.f.f.write('batch_unassign',fixture.FIN,confirmed=True,note='原单调整')
        reset=next(r for r in self.f.rows() if r['line_id']==self.f.base['line_id'])
        self.assertFalse(reset['block'])
        self.assertFalse(reset['client'])
