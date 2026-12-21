"""Order-by-order outgoing needs, supplier receipt status and sales list projection."""
import json
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

from business_desks import SALES
import test_sales_finance as fixture
import test_invoice_requests as requests


class InvoiceNeed(unittest.TestCase):
    write = requests.Requests.write
    pool = requests.Requests.pool

    def setUp(self):
        requests.Requests.setUp(self)
        self.extra = dict(self.f.source[0], line_id='JKY-'+'c'*64, order_no='SIM-3')
        self.f.publish([*self.f.source, self.extra])

    def meta(self, actor=None):
        ids = [row['line_id'] for row in [*self.f.source, self.extra]]
        answer = (actor or self.f.ops).call(SALES+'?'+urlencode(dict(view='invoice_meta',ids=json.dumps(ids))))
        rows = sorted(answer['items'], key=lambda r:r['line_id']) + answer['unpriced']
        return rows

    def choose(self, need, index=0, expected=200, actor=None, version=None, **changes):
        f = self.f
        row = self.extra if index == 2 else f.source[index]
        if version is None:
            version = f.ops.call(SALES)['version']
        fields = dict(action='invoice_need', invoice_need=need, line_id=row['line_id'], version=version)
        return (actor or f.ops).call(SALES, dict(fields, **changes), expected=expected)

    def price_extra(self):
        f = self.f
        f.source.append(self.extra)
        f.sale('line',2, client='客户甲', brand='品牌', sku=self.extra['sku'], platform='平台',
               sale=2600, supply=1600, freight=310, packing=50, other=0,
               signature=f.line(2)['live']['signature'])

    def test_unpriced_none_is_not_a_ledger_record_and_promotes_on_pricing(self):
        self.assertEqual([r['invoice_need'] for r in self.meta()], ['pending']*3)
        self.choose('none',2)
        self.assertEqual(self.meta()[2]['invoice_need'],'none')
        self.assertEqual(self.f.db.execute('SELECT COUNT(*) FROM sd_lines').fetchone()[0], 2)
        self.assertEqual(self.pool()['total'],0)
        self.price_extra()
        line = self.f.line(2)['line']
        self.assertEqual((line['invoice_need'], line['invoice_status']),('none','无需开票'))
        self.write(entries=[dict(self.entries[0],line_id=self.extra['line_id'])],expected=400)

    def test_source_replacement_cannot_inherit_a_different_product_choice(self):
        f = self.f
        self.choose('normal',2)
        self.assertEqual(self.meta()[2]['invoice_kind'],'普票')
        self.extra = dict(self.extra, goods_name='商品已变更')
        f.publish([*f.source,self.extra])
        self.assertEqual(self.meta()[2]['invoice_need'],'pending')
        self.choose('special',2)
        self.price_extra()
        self.assertEqual(f.line(2)['line']['invoice_kind'],'专票')

    def test_none_blocks_all_outbound_paths_and_is_reversible(self):
        f = self.f
        version = self.choose('none')['version']
        self.choose('special', version=version-1, expected=409)
        self.assertEqual(self.meta()[0]['invoice_need'],'none')
        self.write(expected=400)
        f.sale('invoice_kind',kind='专票',expected=400)
        f.sale('invoice',title_id=1,kind='专票',name='商品1',amount=7800,incoming='商品1',
               in_qty=3,in_amount=4800,out_qty=3,in_no='IN-001',expected=400)
        self.write('invoice_batch',self.approvals[:1],f.fin,400)
        self.assertEqual(self.pool()['total'],0)
        self.choose('normal')
        self.assertEqual(self.meta()[0]['invoice_kind'],'普票')
        self.write(entries=self.entries[:1],expected=400)
        self.choose('special')
        self.write(entries=self.entries[:1])
        self.assertTrue(self.meta()[0]['need_lock'])
        self.choose('none',expected=400)
        self.write('invoice_return',self.reject,f.fin)
        self.assertFalse(self.meta()[0]['need_lock'])
        self.choose('none')
        self.assertEqual(self.pool()['total'],0)
        self.choose('pending')
        self.assertEqual(self.meta()[0]['invoice_need'],'pending')

    def test_receipt_status_does_not_disclose_references_or_create_a_request(self):
        self.choose('none')
        self.f.sale('incoming_invoice', supplier='本地测试供方', in_no='TEST-IN-01',
                    incoming='异名商品', in_qty=3, in_amount=4800, reason='供方规格核实', confirmed=True)
        row = self.meta()[0]
        self.assertEqual((row['incoming_status'],row['name_status'],row['invoice_need']),
                         ('已收票','异名已审核','none'))
        for key in ('异名商品','本地测试供方','TEST-IN-01','供方规格核实'):
            self.assertNotIn(key, str(row))
        self.assertEqual(self.meta(self.f.fin)[0]['incoming_name'],'异名商品')
        self.assertEqual(self.pool()['total'],0)
        self.choose('special')
        self.assertEqual(self.meta()[0]['incoming_status'],'已收票')
        self.f.sale('invoice',title_id=1,kind='专票',name='商品1',amount=7800,incoming='异名商品',
                    in_qty=3,in_amount=4800,out_qty=3,in_no='TEST-IN-01')
        self.assertEqual(self.meta()[0]['name_status'],'异名已审核')

    def test_no_title_not_required_when_none(self):
        with self.f.db:
            self.f.db.execute('DELETE FROM sd_titles')
        self.choose('none')
        row=self.meta()[0]
        self.assertEqual((row['invoice_need'],row['status'],row['need_lock']),('none','none',''))
        self.assertNotIn('抬头', row['hold'])
        self.assertEqual(self.pool()['total'],0)

    def test_reviewed_mapping_is_not_a_receipt(self):
        product = dict(sku='JKY:1:12',code='SKU1',barcode='1001',name='库存商品',owner='甲厂',spec='30ml')
        with patch('invoice_match.catalog',return_value=[product]):
            self.f.sale('alias_review', product=product, supplier='供方', incoming='进项品名',
                        ledger='台账品名', outgoing='销项品名', reason='已经核对规格', confirmed=True)
        row = self.meta()[0]
        self.assertEqual((row['incoming_status'],row['name_status']),('待收票','异名已审核'))
        self.assertNotIn('name_map', row)
        self.assertEqual(row['incoming_name'],'')
        mapping = self.meta(self.f.fin)[0]['name_map']
        self.assertEqual((mapping['incoming'],mapping['product']['name'],mapping['ledger'],mapping['outgoing']),
                         ('进项品名','库存商品','台账品名','销项品名'))

    def test_legacy_invoice_status_and_issue_lock(self):
        self.f.invoice()
        row = self.meta()[0]
        self.assertEqual((row['incoming_status'],row['name_status'],row['invoice_need']),
                         ('已收票','品名一致','special'))
        self.assertTrue(row['need_lock'])
        self.choose('none',expected=400)

    def test_invalid_closed_cancelled_and_readonly(self):
        f = self.f
        self.choose('none',actor=f.preview,expected=403)
        for bad in ('',None,[],True,'issued'):
            self.choose(bad,expected=400)
        self.choose('none',line_id='JKY-'+'f'*64,expected=400)
        self.choose('normal', title='extra',expected=400)
        f.publish([*f.source,dict(self.extra,status='5010')])
        self.assertTrue(self.meta()[2]['need_lock'])
        self.choose('special',2,400)
        f.publish([*f.source,self.extra])
        with f.db:
            f.db.execute('UPDATE fin_control SET closed_through=?',(fixture.FIRST,))
        self.assertTrue(self.meta()[0]['need_lock'])
        self.assertTrue(self.meta()[2]['need_lock'])
        self.choose('none',0,400)
        self.choose('none',2,400)
        self.choose('normal',1)
