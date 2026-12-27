import unittest
from qa import distribution as d


def line(key, day, amount=1234, **changes):
    row=dict(channel='渠道',account='店铺',order_type='代发',order_no=key,line_id=key,
             ordered_at='2026-12-'+day+' 14:05:00',client_code='',assigned=[],issues=[],
             sku='A',goods_name='同名商品',spec='30g',unit='件',barcode='A001',trade_spec='30g',
             source_sale_unit_cents=amount,sale_cents=amount*2,qty=2,packaging_review=False)
    row.update(changes)
    return dict(row,product=d._product(row))


class DistributionTest(unittest.TestCase):
    def setUp(self):
        key=line('A','02')['product']
        self.rule=dict(client='客户',code='C',entity='结算公司',start='2026-12-02',end='2026-12-03',
                       amounts={key:1234},prices=[])
    def test_contract_precedence(self):
        match=lambda day,**kw: d._match(line('T',day,**kw),[self.rule])
        for day in ('01','04'):
            self.assertFalse(match(day)['linked'])
        for day in ('02','03'):
            self.assertTrue(match(day)['consistent'])
        for bad in (dict(client_code='C2'),dict(assigned=['另一客户'])):
            self.assertFalse(match('02',**bad)['linked'])
        self.assertFalse(d._match(line('A','02'),[self.rule,self.rule])['linked'])
        for bad in (dict(trade_spec='30g×2'),dict(sku='A1'),dict(unit='组'),dict(barcode='A002'),
                    dict(issues=['售后']),dict(spec='30ml'),dict(goods_name='别名')):
            self.assertIsNone(match('02',**bad)['price_cents'])
        for bad in (dict(sale_cents=2467),dict(amount=1235),dict(packaging_review=True)):
            self.assertTrue(match('02',**bad)['conflict'])
    def test_strict_temporal_holdout(self):
        rows=[line('A','01'),line('B','02'),line('C','02',1320),line('D','03',1320),
              line('E','04',order_type='代销'),line('F','05',issues=['有退款'])]
        stats=d.replay(rows[::-1])['day']['totals']
        self.assertEqual((stats['later'],stats['linked'],stats['blocked'],stats['different'],
                         stats['consistent'],stats['matched_orders']),(5,4,1,2,1,1))
        self.assertEqual(d.replay(rows+[line('G','01',1235)])['day']['totals']['priced'],0)
    def test_reorders_remain_in_context(self):
        rows=[line('A','01'),line('B','02'),line('B','02',sku='B',line_id='B2'),
              line('C','01',account='其他店',amount=500),line('D','02',account='其他店')]
        counts=d.replay(rows)['day']['totals']
        self.assertEqual((counts['consistent'],counts['matched_orders'],counts['different'],counts['missing']),
                         (1,0,1,1))
    def test_pack_approval_is_specific(self):
        rows=[line(str(i),str(i).zfill(2),packaging_review=True,trade_spec='新包装' if i==3 else '原包装')
              for i in range(1,4)]
        stats=d.replay(rows)
        self.assertEqual(stats['day']['totals']['consistent'],0)
        self.assertEqual(stats['packs']['totals']['consistent'],1)
        self.assertEqual(stats['packs']['totals']['missing'],1)
