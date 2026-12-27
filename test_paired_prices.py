"""Independent price evidence for receipt-corroborated sales. No network."""
from decimal import Decimal
from types import SimpleNamespace
import os
import unittest
from unittest.mock import patch

from qa import paired_prices as pp
from test_invoice_source_review import DAY,line,quote


class PairedPrices(unittest.TestCase):
    def setUp(self):
        self.row=line()
        self.party=dict(client_code='C',channel='门店',unit='瓶',barcode='001')
        self.key=('X','商品','30ml','001','瓶')
        self.catalog=({self.key:[Decimal(700)]},DAY)
        self.receipt=dict(unchanged=True,qty=2,settled=0,party_hash='same',paired_cents=1400)
        self.sheet=dict(审核时间=DAY+' 02:00:00',有效起始时间='',有效截止时间='')
        self.sheets=({self.row['line_id']},{(self.key,'same'):[(self.sheet,700)]})

    def supplier(self,**changes):
        return pp._supplier(**dict(dict(row=self.row,party=self.party,receipt=self.receipt,
            catalog=self.catalog,sheets=self.sheets,link=None),**changes))

    def test_current_catalog_and_sheet_are_never_a_purchase(self):
        result=self.supplier()
        self.assertEqual(result['supplier_reference_cents'],700)
        self.assertTrue(result['supplier_match'])
        self.assertTrue(result['supplier_sheet'])
        self.assertIn('有效期',result['supplier_reason'])
        self.assertNotIn('supplier_cents',result)
        # The sole independent purchase value has priority over a catalogue.
        verified=self.supplier(link={'unit_price':'6.89'})
        self.assertEqual(verified['supplier_cents'],689)
        self.assertEqual(verified['supplier_reference_cents'],700)

    def test_no_cross_vendor_or_out_of_window_sheet(self):
        result=self.supplier(receipt=dict(self.receipt,party_hash='different'))
        self.assertFalse(result['supplier_sheet'])
        self.assertTrue(result['supplier_match'])
        self.sheet['有效截止时间']=self.row['ordered_at']
        self.assertFalse(self.supplier()['supplier_sheet'])
        self.sheet.update(有效截止时间='',审核时间=DAY+' 14:00:00')
        self.assertFalse(self.supplier()['supplier_sheet'])

    def test_no_ambiguous_price_or_product_or_noncent_rounding(self):
        for values in [[Decimal('700.1')],[700,700],[]]:
            result=self.supplier(catalog=({self.key:values},DAY))
            self.assertNotIn('supplier_reference_cents',result)
            self.assertIsNone(result['supplier_match'])
        for fields in [dict(barcode='002'),dict(spec='30ml*2'),dict(unit='盒'),
                       dict(combo_role='child'),dict(gift=1)]:
            result=self.supplier(row=dict(self.row,**fields))
            self.assertNotIn('supplier_reference_cents',result)
            self.assertIsNone(result['supplier_match'])

    def test_do_not_compare_partial_receipt_or_adjusted_amount(self):
        for change in [dict(settled=1),dict(qty=1),dict(unchanged=False)]:
            result=self.supplier(receipt=dict(self.receipt,**change))
            self.assertIsNone(result['supplier_match'])
            self.assertNotIn('supplier_cents',result)
        self.assertFalse(self.supplier(receipt=dict(self.receipt,paired_cents=1399))['supplier_match'])

    def test_customer_identity_and_strict_quote_required(self):
        item=dict(client='C',channel='门店',sku='X',spec='30ml',barcode='001',unit='瓶',
                  api_channel='',sale=999,quote=('Q',DAY,''),ordered_at=self.row['ordered_at'],warning='')
        refs=SimpleNamespace(quotes={('C','X'):[quote()]},api={},archive={})
        def check(party,available):
            return pp._customer(self.row,party,available,refs,{'C'},{'X'})
        ready={self.row['line_id']:item}
        self.assertEqual(check(self.party,ready)['customer_cents'],999)
        for change in [dict(client_code=''),dict(client_code='D'),dict(channel='其他')]:
            self.assertNotIn('customer_cents',check(dict(self.party,**change),ready))
        self.assertIn('其他客户',check(dict(self.party,client_code='D'),ready)['customer_reason'])
        self.assertNotIn('customer_cents',check(self.party,{}))
        item['quote']=None
        self.assertNotIn('customer_cents',check(self.party,ready))
        item['quote']=('Q',DAY,'')
        refs.quotes['C','X']=[quote(报价='10')]
        self.assertNotIn('customer_cents',check(self.party,ready))

    def test_unbound_or_production_paths_fail_before_reading(self):
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_FULL_SUITE='1'), \
             patch.object(pp.distribution,'_index',side_effect=AssertionError('source read')):
            with self.assertRaises(ValueError):
                pp.inspect_prices('orders.sqlite3',{})
