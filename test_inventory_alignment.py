"""Finance-only pairing of local order, inventory and invoice fixtures. No external calls."""
import base64
import datetime as dt
import json
import secrets
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from business_desks import SALES
import order_snapshot
import test_invoice_aliases as aliases
import test_sales_finance as finance
from qa.accept_http import HTTP


class InventoryAlignment(unittest.TestCase):
    setUp = aliases.FourNames.setUp
    review = aliases.FourNames.review
    write = aliases.FourNames.write

    def page(self, actor=None, expected=200, **query):
        path = SALES + '?' + urlencode(dict(view='name_alignment', **query))
        result = (actor or self.f.fin).call(path, expected=expected)
        if expected == 200:
            return result['snapshot']

    def alignment(self, number='SIM-1'):
        row, = self.page(q=number)['rows']
        return row['alignment']

    def add_unpriced(self, **fields):
        row = dict(self.f.source[0], line_id='JKY-'+'3'*64, order_no='SIM-3')
        row.update(fields)
        self.f.source.append(row)
        self.f.publish(self.f.source)
        return row

    def import_name(self, supplier='上家甲', name='护肤品·精华30ml'):
        content = base64.b64encode(('品名,SKU\n'+name+',SKU1').encode()).decode()
        parsed = self.f.fin.call(SALES, dict(scope=supplier, action='names_match',
                                             content=content, filename='进票.csv'))
        row, = parsed['rows']
        self.f.fin.call(SALES, dict(scope=supplier, action='names_save',
            entries=[dict(row,product=self.p)], confirmed=True, revision=parsed['revision']))

    def test_finance_only_read_and_filtered_ledger(self):
        f = self.f
        original = f.path.read_bytes()
        before = f.fin.call(SALES)['version']
        for actor in (f.ops, f.preview, f.editor):
            self.page(actor, 403)
        for actor in (f.fin, f.admin):
            result = self.page(actor, until=finance.FIRST, client='客户甲')
            self.assertEqual((result['total'], result['clients']), (1, ['客户甲']))
            row, = result['rows']
            self.assertEqual(row['line_id'], f.source[0]['line_id'])
            self.assertEqual(row['alignment']['product'], self.p)
            self.assertTrue(row['alignment']['priced'])
            self.assertFalse(row['alignment']['mapped'])
            self.assertNotIn('supply', row)
            self.assertEqual(self.page(actor, client='其他客户')['total'], 0)
            self.assertEqual(self.page(actor, q='SIM-2', until=finance.FIRST)['total'], 0)
        self.assertEqual(f.fin.call(SALES)['version'], before)
        self.assertEqual(f.path.read_bytes(), original)

    def test_sales_role_cannot_read_owner_supplier_mapping_even_for_own_orders(self):
        self.import_name()
        password = secrets.token_urlsafe(24)
        self.f.admin.call('/api/staff/credentials', dict(operation='create', username='sales-example',
                          role='sales', password=password))
        sales = HTTP('pair')
        self.addCleanup(sales.close)
        sales.call('/api/login', dict(username='sales-example', password=password))
        row = self.add_unpriced(source_salesperson='sales-example')
        self.page(sales, 403, q=row['order_no'])
        own = sales.call(SALES+'?view=source')['snapshot']['rows']
        self.assertEqual([v['line_id'] for v in own], [row['line_id']])
        self.assertNotIn('alignment', own[0])
        detail = self.f.line(2, sales)
        self.assertNotIn('alias_options', detail)
        self.assertNotIn('上家甲', json.dumps(detail, ensure_ascii=False))

    def test_paged_display_binds_to_the_queried_customer_and_pair(self):
        extra = [dict(self.f.source[1], line_id='JKY-'+format(i,'064x'), order_no=f'P-{i:03d}',
                      source_client='校验客户', web_order_no=f'00{i}') for i in range(1, 53)]
        self.f.publish([*self.f.source, *extra])
        first = self.page(client='校验客户')
        last = self.page(client='校验客户', offset=first['next_offset'])
        self.assertEqual((first['total'], len(first['rows']), len(last['rows'])), (52,50,2))
        self.assertEqual(len({r['line_id'] for r in first['rows']+last['rows']}), 52)
        hit = self.page(q='P-052\t0052', client='校验客户')
        self.assertEqual(hit['total'], 1)
        self.assertEqual(hit['rows'][0]['alignment']['product'], self.catalog[1])
        self.assertFalse(self.page(q='P-052\t0051')['rows'])

    def test_barcode_and_exact_full_name_preserve_source_and_require_human_confirmation(self):
        self.import_name()
        row = self.add_unpriced(sku='外部货号', goods_name='原单缩写', spec='30ml', barcode='1001')
        info = self.alignment('SIM-3')
        self.assertEqual(info['product'], self.p)
        self.assertIn('条码', info['via'])
        self.assertFalse(info['priced'] or info['mapped'] or info['recorded'])
        self.assertEqual((info['supplier'], info['incoming']), ('上家甲', self.fields['incoming']))
        self.assertEqual((info['ledger'], info['outgoing']), ('原单缩写', '原单缩写'))
        options = self.f.line(2)['alias_options']
        self.assertEqual(options['exact'], [self.p['sku']])
        self.assertEqual(options['imports'][0]['sku'], self.p['sku'])
        self.assertNotIn('alias_options', self.f.line(2, self.f.ops))
        self.assertIsNone(self.f.db.execute('SELECT 1 FROM sd_lines WHERE line_id=?',(row['line_id'],)).fetchone())
        self.f.publish([dict(row, sku='', barcode='', spec='', goods_name='山茶保湿精华 30ML')])
        again = self.alignment('SIM-3')
        self.assertEqual(again['product'], self.p)
        self.assertIn('库存全称', again['via'])

    def test_barcode_and_quantity_conflicts_do_not_suggest_a_supplier(self):
        self.import_name()
        self.catalog[1] = dict(self.catalog[1], barcode='1002')
        row = self.add_unpriced()
        for changes in (dict(barcode='1002'), dict(barcode='00000'), dict(spec='90ml'),
                        dict(goods_name='山茶保湿精华90毫升')):
            with self.subTest(changes=changes):
                self.f.publish([dict(row, **changes)])
                info = self.alignment('SIM-3')
                self.assertTrue(info['issue'])
                self.assertFalse(info['product'] or info['incoming'])
                options = self.f.line(2)['alias_options']
                self.assertFalse(options['exact'] or options['imports'])

    def test_multiple_owners_do_not_collapse_but_barcode_can_disambiguate(self):
        self.catalog.append(dict(self.p, sku='JKY:2:12', owner='乙厂', barcode='0011'))
        self.import_name()
        row = self.add_unpriced()
        info = self.alignment('SIM-3')
        self.assertTrue(info['issue'])
        self.assertFalse(info['product'] or info['incoming'])
        self.assertCountEqual(self.f.line(2)['alias_options']['exact'], ['JKY:1:12','JKY:2:12'])
        self.f.publish([dict(row, barcode='0011')])
        other = self.alignment('SIM-3')
        self.assertEqual(other['product']['owner'], '乙厂')
        self.assertFalse(other['incoming'])

    def test_revoked_excel_mapping_and_ambiguous_supplier_do_not_autofill(self):
        self.import_name()
        before = self.alignment()
        self.assertEqual(before['incoming'], self.fields['incoming'])
        self.assertFalse(before['mapped'] or before['recorded'])
        self.assertFalse(self.alignment('SIM-2')['incoming'])
        self.import_name(supplier='上家乙', name='乙方山茶精华30毫升')
        conflict = self.alignment()
        self.assertTrue(conflict['issue'])
        self.assertFalse(conflict['incoming'] or conflict['supplier'])
        for supplier, expected in [('上家乙', '上家甲'), ('上家甲', None)]:
            saved = self.f.fin.call(SALES, dict(scope=supplier,action='names_list'))
            self.f.fin.call(SALES, dict(scope=supplier, action='names_revoke', confirmed=True,
                            id=saved['mappings'][0]['id'], revision=saved['revision']))
            updated = self.alignment()
            self.assertEqual(updated['supplier'], expected)
            self.assertFalse(updated['issue'])

    def test_actual_ticket_then_confirmed_map_outrank_excel_and_retain_privacy(self):
        self.import_name(supplier='不同供方')
        self.f.sale('incoming_invoice', supplier=self.fields['supplier'], incoming=self.fields['incoming'],
                    reason='进项实票', in_no='PROOF-1', in_qty=3, in_amount=4800, confirmed=True)
        actual = self.alignment()
        self.assertEqual((actual['supplier'], actual['incoming']), ('上家甲', self.fields['incoming']))
        self.assertTrue(actual['recorded'])
        self.assertFalse(actual['mapped'])
        self.review()
        mapped = self.alignment()
        self.assertEqual((mapped['ledger'], mapped['outgoing']), (self.fields['ledger'],self.fields['outgoing']))
        self.assertTrue(mapped['recorded'] and mapped['mapped'])
        self.assertNotIn('PROOF-1', json.dumps(mapped, ensure_ascii=False))
        self.assertNotIn('上家甲', json.dumps(self.f.line(who=self.f.ops), ensure_ascii=False))
        self.catalog[0] = dict(self.p, spec='新规格')
        self.assertTrue(self.alignment()['issue'])

    def test_expired_changed_and_missing_snapshots_preserve_ledger(self):
        self.import_name()
        self.review()
        original = self.f.line()['line']['name_map']
        with patch.object(order_snapshot, '_now', return_value=finance.NOW+dt.timedelta(days=2)):
            expired = self.page(q='SIM-2')
            self.assertEqual(expired['state'], 'stale')
            self.assertTrue(expired['rows'][0]['alignment']['issue'])
            self.review(expected=400)
        self.f.publish([dict(self.f.source[0], qty=9)])
        changed = self.alignment()
        self.assertTrue(changed['issue'])
        self.assertFalse(changed['mapped'] or changed['incoming'])
        self.f.publish(self.f.source)
        self.assertEqual(self.f.line()['line']['name_map'], original)
        self.f.path.unlink()
        self.assertEqual(self.page()['rows'], [])

    def test_unpriced_draft_and_exemption_outrank_suggestions_and_never_transfer(self):
        self.import_name()
        row = self.add_unpriced()
        self.f.sale('invoice_need', 2, who=self.f.ops, invoice_need='none')
        self.f.sale('incoming_draft', 2, supplier='草稿供方', incoming='实票缩写',
                    in_no='PRIVATE-DRAFT', signature=self.f.line(2)['live']['signature'])
        info = self.alignment('SIM-3')
        self.assertTrue(info['draft'] and info['exempt'])
        self.assertFalse(info['priced'] or info['recorded'] or info['mapped'])
        self.assertEqual((info['supplier'],info['incoming']), ('草稿供方','实票缩写'))
        self.assertNotIn('PRIVATE-DRAFT', str(info))
        self.f.publish([dict(row, goods_name='另一商品', sku='SKU2')])
        other = self.alignment('SIM-3')
        self.assertFalse(other['draft'] or other['exempt'] or other['incoming'])

    def test_cancelled_lines_never_reuse_excel_suggestions(self):
        self.import_name()
        row = self.add_unpriced()
        for status in ('5010','5020','5030','4121','4122'):
            with self.subTest(status=status):
                self.f.publish([dict(row, status=status)])
                result = self.alignment('SIM-3')
                self.assertTrue(result['issue'])
                self.assertFalse(result['incoming'] or result['recorded'])

    def test_new_contradictory_barcode_blocks_application_after_earlier_mapping(self):
        self.review()
        self.catalog[1] = dict(self.catalog[1], barcode='1002')
        self.f.publish([dict(self.f.source[0], barcode='1002')])
        original = self.f.line()['line']['name_map']
        self.assertTrue(self.alignment()['issue'])
        payload = dict(kind='专票', title_id=1, amount=7800, out_qty=3, in_no='I1', in_amount=4800,
                       incoming=self.fields['incoming'], in_qty=3, name=self.fields['outgoing'])
        self.f.sale('invoice', expected=400, **payload)
        self.assertIsNone(self.f.line()['line']['invoice'])
        self.assertEqual(self.f.line()['line']['name_map'], original)
        self.f.publish([dict(self.f.source[0], barcode='1001')])
        self.f.sale('invoice', **payload)
        self.assertEqual(self.f.line()['line']['invoice']['name'], self.fields['outgoing'])

    def test_batch_rolls_back_other_row_on_new_variant_conflict(self):
        self.write()
        self.review()
        self.f.publish([dict(self.f.source[0], spec='50ml'), self.f.source[1]])
        before = self.f.fin.call(SALES)['version']
        first = dict(self.approvals[0], incoming=self.fields['incoming'])
        self.write('invoice_batch', [self.approvals[1], first], self.f.fin, expected=400)
        self.assertEqual(self.f.fin.call(SALES)['version'], before)
        for i in (0,1):
            self.assertIsNone(self.f.line(i)['line']['invoice'])
        self.f.publish([dict(self.f.source[0], spec='30ml'),self.f.source[1]])
        self.write('invoice_batch', [self.approvals[1], first], self.f.fin)
        self.assertEqual(self.f.line()['line']['invoice']['name'], self.fields['outgoing'])

    def test_uniquely_scoped_template_can_prefill_but_not_approve_another_sale(self):
        self.review()
        row = self.add_unpriced()
        # No client rule may flow to an unpriced row with unknown ownership.
        self.assertFalse(self.alignment('SIM-3')['incoming'])
        self.f.sale('line',2, client='客户甲', brand='品牌', sku=row['sku'], platform='平台',
                    sale=2600, supply=1600, freight=310, packing=50, other=0,
                    signature=self.f.line(2)['live']['signature'])
        info = self.alignment('SIM-3')
        self.assertTrue(info['history'])
        self.assertFalse(info['mapped'] or info['recorded'])
        self.assertEqual(info['incoming'],self.fields['incoming'])
        self.assertEqual(info['outgoing'],row['goods_name'])
        self.f.sale('alias_remove',confirmed=True)
        self.assertFalse(self.alignment('SIM-3')['incoming'])

    def test_unmatched_item_cannot_be_assigned_to_a_contradictory_barcode(self):
        self.catalog[0] = dict(self.p, code='OTHER-SKU')
        self.f.publish([dict(self.f.source[0], barcode='00000')])
        self.assertTrue(self.alignment()['issue'])
        self.review(product=self.catalog[0], expected=400)
        self.assertNotIn('name_map', self.f.line()['line'])

    def test_ambiguous_selection_must_still_match_the_specific_variant(self):
        red = dict(self.p, spec='红色')
        self.catalog[:] = [red, dict(red, sku='JKY:1:14', barcode='0014', spec='绿色')]
        self.f.publish([dict(self.f.source[0], spec='蓝色')])
        self.assertTrue(self.alignment()['issue'])
        for product in self.catalog:
            self.review(product=product, expected=400)
        self.assertNotIn('name_map', self.f.line()['line'])

    def test_manually_confirmed_unmatched_product_remains_resolved_until_catalog_changes(self):
        other = dict(self.p, code='OTHER-SKU')
        self.catalog[0] = other
        self.assertTrue(self.alignment()['issue'])
        self.review(product=other)
        reviewed = self.alignment()
        self.assertTrue(reviewed['mapped'])
        self.assertFalse(reviewed['issue'])
        self.assertEqual(reviewed['product'], other)
        self.assertEqual(reviewed['outgoing'], self.fields['outgoing'])
        self.catalog[0] = dict(other, spec='50ml')
        self.assertTrue(self.alignment()['issue'])

    def test_owner_choice_is_remembered_only_on_the_reviewed_line(self):
        chosen = dict(self.p, sku='JKY:2:12', owner='乙厂', barcode='0011')
        self.catalog.append(chosen)
        self.add_unpriced()
        self.assertTrue(self.alignment()['issue'])
        self.review(product=chosen)
        reviewed = self.alignment()
        self.assertFalse(reviewed['issue'])
        self.assertTrue(reviewed['mapped'])
        self.assertEqual(reviewed['product'], chosen)
        unreviewed = self.alignment('SIM-3')
        self.assertFalse(unreviewed['mapped'])
        self.assertTrue(unreviewed['issue'])
        self.f.sale('alias_remove', confirmed=True)
        self.assertTrue(self.alignment()['issue'])

    def test_simple_equivalent_metric_spec_does_not_merge_pack_or_color_variants(self):
        for spec in ('30毫升','30 ML','0.03L'):
            with self.subTest(spec=spec):
                self.f.publish([dict(self.f.source[0], spec=spec)])
                item = self.alignment()
                self.assertFalse(item['issue'])
                self.assertEqual(item['product'], self.p)
                self.review()
                self.f.sale('alias_remove', confirmed=True)
        for spec in ('30ml×2','30ml 蓝色','30克'):
            with self.subTest(spec=spec):
                self.f.publish([dict(self.f.source[0], spec=spec)])
                self.assertTrue(self.alignment()['issue'])
                self.review(expected=400)

    def test_missing_catalog_is_recoverable_and_does_not_allow_stale_approval(self):
        with patch('invoice_match.catalog', side_effect=ValueError('示例库存不可用')):
            page = self.page()
            self.assertEqual(page['stock_error'], '示例库存不可用')
            self.assertTrue(all(not r['alignment']['product'] for r in page['rows']))
            self.review(expected=400)
        self.assertFalse(self.alignment()['mapped'])

    def test_old_price_with_new_barcode_cannot_bypass_review(self):
        self.catalog[1] = dict(self.catalog[1], barcode='1002')
        self.f.publish([dict(self.f.source[0], barcode='1002')])
        self.assertTrue(self.alignment()['issue'])
        self.review(expected=400)
        self.assertNotIn('name_map', self.f.line()['line'])

    def test_non_numeric_variant_disagreement_blocks_review(self):
        self.catalog[0] = dict(self.p, spec='红色')
        self.f.publish([dict(self.f.source[0], spec='蓝色')])
        self.assertTrue(self.alignment()['issue'])
        self.review(product=self.catalog[0], expected=400)
        self.assertNotIn('name_map', self.f.line()['line'])


if __name__ == '__main__':
    unittest.main()
