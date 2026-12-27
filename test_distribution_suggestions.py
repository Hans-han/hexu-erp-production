"""Contract and holdout checks for the local distribution desk."""
import unittest
from copy import deepcopy

from qa import distribution as d
from qa import distribution_suggestions as suggestions
from test_distribution import line


def order(key, day, variant='', **changes):
    fields = dict(trade_spec=variant, trade_unit='件' if variant else '', trade_sku='',
                  packaging_review=bool(variant), source_client='', identity_issue='', booked_sale=None)
    fields.update(changes)
    return line(key,day,**fields)


def agreement(row, **changes):
    rule = dict(id=12,client='甲',code='C',entity='甲结算',start='2026-12-01',end='2026-12-05',
                amounts={row['product']:1234},prices=[dict(product=row['product'],cents=1234,
                                                            packaging_confirmed=True)])
    rule.update(changes)
    return rule


def product(target, *examples, rules=()):
    rows = [target,*examples]
    before = deepcopy((rows, rules))
    products = d._products(rows)
    suggestions.attach(products, rows, rules)
    assert (rows, rules)==before
    return next(p for p in products if p['id']==target['product'])


class SuggestionTest(unittest.TestCase):
    def setUp(self):
        self.base = order('A','01')
        self.new = order('B','02','平台包装30g')
        self.rule = agreement(self.base)

    def test_independent_repeat_does_not_change_strict_or_confirm_an_agreement(self):
        b,c,d=[order(k,day,'30g',sku='B',trade_sku='sku-X',web_order_no='W-'+k)
               for k,day in [('B','02'),('C','03'),('D','04')]]
        self.assertEqual(product(b,c)['suggestions'][0]['source'],'repeat')
        for change in (dict(web_order_no=b['web_order_no']),dict(ordered_at=b['ordered_at']),
                       dict(issues=['售后']),dict(trade_spec='20g'),dict(source_sale_unit_cents=900)):
            self.assertFalse(product(b,dict(c,**change))['suggestions'])
        t=suggestions.rolling([[self.base,b,c,d]])['totals']
        self.assertEqual([t['repeat_groups'],t['repeat_hits'],t['repeat_trial_orders']],[1,1,1])
        self.assertEqual((t['strict_consistent'],t['consistent'],t['priced']),(0,0,0))
        self.assertEqual(suggestions.rolling([[self.base,b,c]])['totals']['repeat_hits'],0)

    def test_observation_is_opt_in_and_contains_no_identity(self):
        item = product(self.new,self.base,order('D','03','平台包装30g',issues=['售后']))
        self.assertTrue(item['packaging_review'])
        self.assertEqual(item['suggestions'],[dict(source='history',agreement_id=None,
            source_product=self.base['product'],source_spec='库存规格 30g · 件（原单缺平台规格）',
            cents=1234,lines=1)])
        self.assertNotIn('packaging_confirmed',item)
        for changes in ({'assigned':['甲']},{'source_client':'甲'},{'client_code':'C'}):
            self.assertFalse(product(dict(self.new,**changes),self.base)['suggestions'])
        for day in ('02','03'):
            self.assertFalse(product(self.new,order('A',day))['suggestions'])

    def test_contradictory_evidence_cannot_generate_offers(self):
        for changes in (dict(sku='B'),dict(spec='30ml'),dict(goods_name='别名'),dict(barcode='B001'),
                        dict(unit='箱'),dict(channel='异渠道'),dict(order_type='异类型'),dict(account='异店'),
                        dict(issues=['退款']),dict(assigned=['乙']),dict(client_code='D'),dict(source_client='乙'),
                        dict(qty=0),dict(amount=1235),dict(sale_cents=2467),dict(booked_sale=900),
                        dict(identity_issue='已核价原单已变')):
            with self.subTest(changes=changes):
                other = order('B','02','平台包装30g',**changes)
                self.assertFalse(product(other,self.base,rules=[self.rule])['suggestions'])
        for changes in (dict(assigned=['乙']),dict(source_client='乙'),dict(amount=1235),
                        dict(booked_sale=900),dict(identity_issue='已核价原单已变')):
            other = order('C','03','平台包装30g',**changes)
            self.assertFalse(product(self.new,self.base,other,rules=[self.rule])['suggestions'])

    def test_agreement_never_crosses_revisions_or_prices_an_already_priced_variant(self):
        base = dict(self.base,assigned=['甲'],client_code='C',booked_sale=1234)
        hint, = product(self.new,base,rules=[self.rule])['suggestions']
        self.assertEqual((hint['agreement_id'],hint['source'],hint['cents']),(12,'agreement',1234))
        for rules in ([dict(self.rule,entity='')], [dict(self.rule,amounts={base['product']:1212})],
                      [self.rule,dict(self.rule,id=13)], [dict(self.rule,end='2026-12-01'),
                       dict(self.rule,id=13,start='2026-12-02',entity='另结算')],
                      [dict(self.rule,amounts={base['product']:1234,self.new['product']:1234})]):
            self.assertFalse(product(self.new,base,rules=rules)['suggestions'])
        self.assertFalse(product(self.new,rules=[self.rule])['suggestions'])

    def test_platform_title_is_checked_without_inferring_unit_conversion(self):
        earlier=order('A','01','原包装',spec='10ml',trade_goods_name='精华液10ml')
        for title in ('精华液10克','精华液10ml×2','精华液2×10ml'):
            later=order('B','02','原包装',spec='10ml',trade_goods_name=title)
            self.assertTrue(suggestions.unit_issue(later))
            self.assertNotEqual(later['product'],earlier['product'])
            self.assertIsNone(d._match(later,[agreement(earlier)])['price_cents'])
            measure=product(later,earlier,rules=[agreement(earlier)])
            self.assertIn('平台标题',measure['measurement_warning'])
            self.assertFalse(measure['suggestions'])
        equivalent=order('C','02','原包装',spec='10ml',trade_goods_name='活动装 10 毫升 3%')
        self.assertEqual(earlier['product'],equivalent['product'])
        self.assertFalse(suggestions.unit_issue(equivalent))
        multipack=order('D','03','10ml×2',spec='10ml')
        self.assertTrue(suggestions.unit_issue(multipack))
        self.assertFalse(product(multipack,earlier)['suggestions'])

    def test_measurements_pack_counts_and_multipliers(self):
        for spec,trade in (('220ml','220g'),('30ml*2','30ml×3'),('3×30ml','30ml×2')):
            target = order('B','02',trade,spec=spec)
            self.assertTrue(suggestions.unit_issue(target))
            item = product(target,order('A','01',spec=spec))
            self.assertTrue(item['measurement_warning'])
            self.assertFalse(item['suggestions'])
        self.assertFalse(suggestions.unit_issue(dict(self.new,spec='30克')))
        old = order('A','01','30g×2')
        for rules in ([agreement(old)],[agreement(old,prices=[])]):
            self.assertFalse(product(order('B','02','30g×3'),old,rules=rules)['suggestions'])
        self.assertFalse(product(self.new,old,rules=[agreement(old,prices=[])])['suggestions'])


class DailyTrialTest(unittest.TestCase):
    def test_no_same_day_credit_and_all_lines_required(self):
        rows = [order('A','01'),order('B','02','新'),order('C','02','新'),
                order('D','03','新'),order('D','03','未知',sku='B',line_id='D-2'),
                order('E','03','新',order_type='其他'),order('F','04','新',issues=['售后'])]
        before = deepcopy(rows)
        r = d.replay(rows[::-1])['rolling']['totals']
        self.assertEqual(rows,before)
        self.assertEqual((r['seed'],r['later'],r['later_orders'],r['linked'],r['consistent'],
                          r['extra_confirmed'],r['missing'],r['matched_orders'],r['blocked']),
                         (1,6,5,5,1,1,3,0,1))
        # Tomorrow's price change may fail, but cannot invalidate yesterday's result.
        r = d.replay(rows+[order('G','05','新',amount=1244)])['rolling']['totals']
        self.assertEqual((r['consistent'],r['different']),(1,1))

    def test_never_derive_a_price_from_a_conflicting_or_unrelated_sale(self):
        for changes in (dict(amount=999),dict(issues=['退款']),dict(booked_sale=888),
                        dict(identity_issue='已归属'),dict(assigned=['乙']),dict(sku='B')):
            r = suggestions.rolling([[order('A','01'),order('B','02','新',**changes),
                                      order('C','03','新')]])['totals']
            self.assertEqual(r['consistent'],0)
        rows = [order('A','01'),order('B','02','新'),order('C','02','新',amount=999),order('D','03','新')]
        r = suggestions.rolling([rows])['totals']
        self.assertEqual((r['extra_confirmed'],r['consistent']),(0,0))

    def test_strict_mode_reserves_units_with_conflicting_dimensions(self):
        rows = [order('A','01'),order('B','02','30ml'),order('C','03','30ml'),
                order('D','03'),order('D','03','30ml',line_id='D-2')]
        r = suggestions.rolling([rows])['totals']
        self.assertEqual((r['extra_confirmed'],r['extra_safe'],r['measurement_groups'],r['measurement_lines'],
              r['consistent'],r['strict_consistent'],r['matched_orders'],r['strict_matched_orders']),
                         (1,0,1,2,3,1,2,0))
        self.assertEqual(suggestions.rolling([[]]),{'stores':[],'totals':{}})


if __name__ == '__main__':
    unittest.main()
