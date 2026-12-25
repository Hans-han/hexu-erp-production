"""Cross-page pricing over synthetic, disposable records. No customer API or external service."""
import json
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import order_snapshot
import sales_desk
import sales_groups
import test_sales_desk as fixtures
import test_sales_prefill as samples
import test_sales_finance as http


class Groups(unittest.TestCase):
    def setUp(self):
        t = self.t = samples.Suggestions()
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.db = t.db
        self.publish = t.batch.publish

    def entries(self, n=101):
        return [dict(self.t.row, line_id=f'JKY-{i:064x}', order_no=f'ZZ-{i:04}', web_order_no=f'00{i:06}',
                     barcode='00006', spec='30ml') for i in range(n)]

    def preview(self, **params):
        return self.t.desk.read('price_groups', fixtures.FIN, **params)

    def post(self, group, **params):
        data = dict(group=group['group'], confirmed=True, supply=group['supply'] or 1600)
        return self.t.post('group_price', **dict(data, **params))

    def test_cross_page_complete_excludes_and_audits_exact_selection(self):
        rows = self.entries()
        self.publish(*rows)
        self.t.price()
        scope = dict(client='下游', until=fixtures.DAY, q='ZZ-')
        preview = self.preview(**scope)
        self.assertEqual((preview['total'],preview['blocked']),(101,[]))
        group, = preview['groups']
        self.assertEqual((len(group['orders']),group['qty'],group['supply'],group['sale']),(101,303,1600,2600))
        self.assertEqual(group['sources']['supply'],'基础价')
        self.assertNotIn('originals', group)
        selected = [rows[49]['line_id'], rows[50]['line_id']]
        saved = self.post(group, **scope, exclude=selected)
        self.assertEqual((saved['count'], saved['version']),(99,preview['version']+1))
        self.assertEqual(self.preview()['total'],2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_assignment').fetchone()[0],99)
        receipt = json.loads(self.db.execute("SELECT payload FROM sd_changes WHERE action='group_price'").fetchone()[0])
        self.assertEqual(len(receipt['ids']),99)
        self.assertFalse(set(receipt['ids']).intersection(selected))
        report = self.t.desk.read('report')
        self.assertEqual(report['summary']['net'],99*7800)
        self.assertTrue(all(r['invoice'] is None and not r.get('receivable') for r in report['rows']))
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.post(group, **scope)
        with self.assertRaisesRegex(ValueError,'版本'):
            sales_desk.handle(self.db, fixtures.FIN, 'POST', dict(action='group_price', version=preview['version'],
                              confirmed=True, group=group['group'], supply=1600, **scope))

    def test_one_price_input_for_more_than_ten_pages(self):
        self.publish(*self.entries(603))
        g, = self.preview()['groups']
        self.assertIsNone(g['supply'])
        self.assertEqual(g['sources']['sale'],'吉客云销售单价')
        for error in [dict(note='  '),dict(note='原件', supply=0),dict(note='原件', supply=True),
                      dict(note='原件', confirmed=False),dict(note='原件',sale=8500),
                      dict(note='原件', exclude=['missing']),dict(note='原件',exclude=[o['line_id'] for o in g['orders']])]:
            with self.assertRaises(ValueError):
                self.post(g, **error)
        self.assertEqual(self.post(g, note='协议单价')['count'],603)
        self.assertEqual(self.preview()['total'],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_rules').fetchone()[0],0)
        for row in self.db.execute('SELECT payload FROM sd_lines'):
            line = json.loads(row[0])
            self.assertEqual((line['supply'],line['sale'],line['price_source'],line['note']),(1600,2600,'批量手填','协议单价'))

    def test_different_customer_day_brand_shop_barcode_and_evidence_stay_separate(self):
        fields = [dict(),dict(source_client='二'),dict(source_platform='二'),dict(source_brand='二'),dict(sku='二'),
                  dict(goods_name='二'),dict(source_shop_key='JKY-'+'d'*64),dict(spec='二'),dict(barcode='9'),
                  dict(ordered_at='2026-11-06 13:10:50'),dict(source_sale_unit_cents=None),
                  dict(source_sale_unit_cents=1300,sale_cents=3900),dict(source_salesperson='二')]
        self.publish(*(dict(row, **change) for row,change in zip(self.entries(len(fields)),fields)))
        report = self.preview()
        self.assertEqual((len(report['groups']),report['blocked']),(len(fields),[]))
        self.assertEqual(self.preview(q='ZZ-0004\t00000004')['total'],1)
        self.assertEqual(self.preview(client='二')['total'],1)

    def test_conflicts_are_excluded_not_auto_approved(self):
        rows = self.entries(6)
        rows[0]['source_sale_unit_cents'] = 9999
        rows[1]['source_client'] = ''
        rows[2]['source_platform'] = ''
        rows[2]['source_shop_key'] = ''
        rows[3]['source_brand'] = ''
        rows[4].update(sale_cents=3900,source_sale_unit_cents=1300)
        self.publish(*rows)
        self.t.price()
        result = self.preview()
        self.assertEqual(len(result['blocked']),5)
        g, = result['groups']
        self.assertEqual(len(g['orders']),1)
        with self.assertRaisesRegex(ValueError,'不能'):
            self.post(g,supply=1200)
        self.assertEqual(self.post(g)['count'],1)
        self.assertEqual(self.preview()['total'],5)

    def test_stock_conflicts_only_block_affected_rows_across_pages(self):
        rows = self.entries(103)
        rows[0]['barcode'] = '00007'
        rows[50]['spec'] = '30ml×2'
        rows[51]['spec'] = '0.03L'
        rows[101]['sku'] = 'OTHER'
        rows[102]['barcode'] = '00008'
        self.publish(*rows)
        self.t.contract()
        product = dict(sku='JKY:1:12',code='GOOD01',barcode='00006',spec='30ml',name='正装',owner='演练厂')
        other = dict(product, sku='JKY:1:13',code='GOOD02',barcode='00007')
        with patch('invoice_match.catalog', return_value=[product,other]) as catalog:
            report = self.preview()
            catalog.assert_called_once()
            self.assertEqual(len(report['blocked']),4)
            reasons = {r['order_no']:r['reason'] for r in report['blocked']}
            self.assertIn('货号与条码',reasons['ZZ-0000'])
            self.assertIn('库存规格',reasons['ZZ-0050'])
            self.assertIn('货号与库存条码',reasons['ZZ-0101'])
            self.assertIn('库存条码',reasons['ZZ-0102'])
            self.assertEqual({g['spec'] for g in report['groups']},{'30ml','0.03L'})
            main = next(g for g in report['groups'] if g['spec']=='30ml')
            self.assertEqual(main['sources']['supply'],'合同价')
            self.assertEqual(self.post(main)['count'],98)
            self.assertEqual(len(self.preview()['blocked']),4)

    def test_stock_changed_after_preview_invalidates_batch_but_unrelated_catalog_allows_contract(self):
        self.publish(*self.entries(2))
        self.t.contract()
        p = dict(sku='JKY:1:12',code='GOOD01',barcode='00006',spec='30ml',name='正装',owner='演练厂')
        catalog = [p]
        with patch('invoice_match.catalog',return_value=catalog):
            g, = self.preview()['groups']
            catalog[0] = dict(p, spec='30ml×4')
            with self.assertRaisesRegex(ValueError,'已变化'):
                self.post(g)
            self.assertFalse(self.preview()['groups'])
            catalog[0] = dict(p, code='异货号',name='其他品名',barcode='190')
            with self.assertRaisesRegex(ValueError,'已变化'):
                self.post(g)
            fresh, = self.preview()['groups']
            self.assertEqual(self.post(fresh)['count'],2)

    def test_stock_draft_multipack_mismatch_and_multi_owner_are_individual(self):
        row, second = self.entries(2)
        self.publish(dict(row,spec='30ml×2'),dict(second,barcode=''))
        detail = sales_desk.handle(self.db, fixtures.FIN, 'GET',dict(view='line',line_id=row['line_id']))
        self.t.post('incoming_draft',line_id=row['line_id'],supplier='甲',in_no='01',incoming='正装30ml×4',
                    signature=detail['live']['signature'])
        p = dict(sku='JKY:1:12',code='GOOD01',barcode='00006',spec='30ml×2',name='正装',owner='演练厂')
        other = dict(p, sku='JKY:2:13',barcode='00007',owner='乙',spec='30ml')
        another = dict(other,sku='JKY:3:14',barcode='00008',owner='丙')
        with patch('invoice_match.catalog',return_value=[p,other,another]):
            report=self.preview()
            self.assertFalse(report['groups'])
            self.assertEqual({x['reason'] for x in report['blocked']},{'进项草稿与库存规格不符','多个货主或规格'})

    def test_draft_suppliers_and_ambiguity(self):
        rows = self.entries(3)
        self.publish(*rows)
        for row, supplier in zip(rows,('供方甲','供方乙')):
            line_id = row['line_id']
            detail = sales_desk.handle(self.db, fixtures.FIN, 'GET',dict(view='line',line_id=line_id))
            self.t.post('incoming_draft',line_id=line_id, supplier=supplier, in_no='NO1', incoming='品名',
                        signature=detail['live']['signature'])
        result = self.preview()
        self.assertEqual({g['supplier'] for g in result['groups']},{'供方甲','供方乙'})
        self.assertEqual(len(result['groups']),2)
        self.assertEqual(len(result['blocked']),1)
        self.assertNotIn('context', result['groups'][0])
        self.assertIn('多个供方',result['blocked'][0]['reason'])

    def test_multiple_active_supplier_imports_hold_pricing_until_resolved(self):
        def log(supplier, product):
            self.db.execute("""INSERT INTO invoice_name_log
                (scope,source_key,source_name,source_sku,owner,source_spec,product,actor)
                VALUES(?,'ab','票名','GOOD01','','',?,'财务')""", (supplier,product))
        item = json.dumps(dict(sku='JKY:10:20',code='GOOD01'))
        log('供方甲', item)
        g, = self.preview()['groups']
        log('供方乙', item)
        self.db.commit()
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.post(g,note='人工核对')
        self.assertIn('多个供方',self.preview()['blocked'][0]['reason'])
        log('供方乙', None)
        self.assertEqual(len(self.preview()['groups']),1)

    def test_contract_and_base_conflict_held(self):
        self.t.contract()
        g, = self.preview()['groups']
        self.assertEqual(g['sources']['supply'],'合同价')
        self.t.price(supply=1300)
        report=self.preview()
        self.assertIn('合同',report['blocked'][0]['reason'])
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.post(g)

    def test_changed_filter_and_last_member_or_new_member_invalidate(self):
        rows = self.entries()
        self.publish(*rows)
        self.t.price()
        g, = self.preview()['groups']
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.post(g, client='下游')
        rows[-1]['barcode']='00007'
        self.publish(*rows)
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.post(g)
        self.publish(*self.entries(102))
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.post(g)
        self.assertFalse(self.t.desk.read('report')['rows'])

    def test_mid_commit_failure_or_source_rotation_rolls_back_rows_assignments_and_audit(self):
        rows=self.entries()
        self.publish(*rows)
        self.t.price()
        g, = self.preview()['groups']
        self.db.execute(f"""CREATE TRIGGER abort_last BEFORE INSERT ON sd_lines
              WHEN NEW.line_id='{rows[-1]['line_id']}' BEGIN SELECT RAISE(ABORT,'末行写入失败'); END;""")
        data=dict(action='group_price',group=g['group'],supply=1600,version=1,confirmed=True)
        with self.assertRaisesRegex(sqlite3.IntegrityError,'末行'):
            sales_desk.handle(self.db, fixtures.FIN, 'POST',data)
        self.db.execute('DROP TRIGGER abort_last')
        real=sales_desk.sales_batch.store_prices
        def rotate(db, lines):
            real(db,lines)
            self.publish(*rows[:-1])
        with patch.object(sales_desk.sales_batch,'store_prices',side_effect=rotate):
            with self.assertRaisesRegex(ValueError,'快照已更新'):
                sales_desk.handle(self.db, fixtures.FIN, 'POST',data)
        for table in ('sd_lines','sd_assignment'):
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)
        self.assertEqual(self.t.desk.read('rules')['version'],1)

    def test_only_finance_and_no_silent_truncation(self):
        for role in ('operations','viewer','sales'):
            who = dict(name='operator',role=role)
            with self.assertRaises(PermissionError):
                sales_desk.handle(self.db,who,'GET',dict(view='price_groups'))
            with self.assertRaises(PermissionError):
                sales_desk.handle(self.db,who,'POST',dict(action='group_price',version=0))
        self.publish(*self.entries(3))
        with patch.object(sales_groups,'LIMIT',2):
            with self.assertRaisesRegex(ValueError,'超过'):
                self.preview()
        with self.assertRaisesRegex(ValueError,'跨页分组'):
            self.preview(offset=50)

    def test_wsgi_access_and_version(self):
        f = http.SalesFinance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        row = dict(f.source[0], line_id='JKY-'+'e'*64, order_no='SEPARATE',source_client='甲',source_brand='品牌',
                   source_platform='商城',sale_cents=7800,source_sale_unit_cents=2600)
        f.publish([row])
        scope = dict(q='SEPARATE',until=http.TODAY,client='甲')
        path = sales_desk.API+'?'+urlencode(dict(view='price_groups',**scope))
        f.ops.call(path,expected=403)
        p=f.fin.call(path)
        g,=p['groups']
        body=dict(action='group_price',group=g['group'],version=p['version'],confirmed=True,note='人工报价',supply=1500,**scope)
        f.ops.call(sales_desk.API,body,expected=403)
        self.assertEqual(f.fin.call(sales_desk.API,body)['count'],1)
        self.assertFalse(f.fin.call(path)['groups'])


if __name__ == '__main__':
    unittest.main()
