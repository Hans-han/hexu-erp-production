import json
from datetime import timedelta
from unittest.mock import patch
import unittest

import inventory_catalog as inv
import retail_reference as ref
import test_sku_price as fixtures
from test_inventory_catalog import item


class RetailReferenceTests(unittest.TestCase):
    setUp=fixtures.RetailPriceTests.setUp
    stock=fixtures.RetailPriceTests.stock
    get=fixtures.RetailPriceTests.get
    save=fixtures.RetailPriceTests.save

    def collect(self, values):
        with patch.object(ref.prices, '_check_type') as check, patch.object(
                ref.prices, 'read_batch', return_value=values):
            summary=ref.refresh({},inv.now().date())
            check.assert_called_once()
            return summary

    def test_read_only_match_zero_missing_and_no_overwrite(self):
        self.stock(item(1),item(2),item(3),item(4))
        self.assertEqual(self.get()['upstream']['state'],'unavailable')
        self.save(self.get()['rows'][0])
        previous=self.path.read_bytes()
        out=self.collect({item(1)['skuId']:2211,item(2)['skuId']:0,item(3)['skuId']:None})
        self.assertEqual([out[k] for k in ['matched','zero','missing','unmatched']], [2,1,1,1])
        view=self.get()
        self.assertEqual(view['upstream']['matched'],2)
        self.assertEqual(view['priced'],1)
        a,b,c,d=view['rows']
        self.assertEqual((a['price'],a['remote_price']),(2099,2211))
        self.assertEqual(b['remote_price'],0)
        self.assertIn('未返回',c['remote_issue'])
        self.assertIn('未匹配',d['remote_issue'])
        self.assertEqual(self.get(q=item(3)['skuBarcode'])['upstream']['matched'],0)
        self.assertEqual(previous,self.path.read_bytes())
        text=ref._target(self.path).read_text()
        self.assertNotIn('skuBarcode',text)
        self.assertNotIn(item(1)['skuId'],text)
        self.assertFalse(view['price_gateway']['write_enabled'])
        with self.assertRaises(PermissionError):
            self.get(who={'role':'viewer','name':'preview'})

    def test_lost_identity_stale_and_corruption(self):
        self.collect({item(1)['skuId']:2610})
        self.stock(item(1,skuBarcode='changed'))
        self.assertIsNone(self.get()['rows'][0]['remote_price'])
        target=ref._target(self.path)
        doc=json.loads(target.read_bytes())
        doc['observed_at']=(inv.now()-timedelta(hours=13)).strftime(inv.TIME_FORMAT)
        target.write_text(json.dumps(doc))
        self.assertEqual(self.get()['upstream']['state'],'stale')
        doc['prices'][next(iter(doc['prices']))]=True
        target.write_text(json.dumps(doc))
        self.assertEqual(self.get()['upstream']['state'],'error')

    def test_failed_page_never_replaces_snapshot_and_expiration_blocks_network(self):
        self.collect({item(1)['skuId']:400})
        target=ref._target(self.path)
        old=target.read_bytes()
        self.stock(*(item(i) for i in range(1,102)))
        with patch.object(ref.prices, '_check_type') as check, patch.object(ref.prices,'read_batch',
                side_effect=[{item(1)['skuId']:123},ref.prices.PriceError('network')]) as call:
            with self.assertRaises(ValueError):
                ref.refresh({},inv.now().date()-timedelta(days=1))
            check.assert_not_called()
            with self.assertRaises(ref.prices.PriceError):
                ref.refresh({},inv.now().date())
            self.assertEqual(call.call_count,2)
        self.assertEqual(old,target.read_bytes())
