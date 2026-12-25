"""Synthetic local snapshots only. No real files, ERP accounts or network calls."""
from pathlib import Path
import json
import tempfile
import unittest

import jky_snapshot_view as viewer


def item(**fields):
    return dict(dict(ownerId='1',skuId='100',goodsName='模拟精华',goodsNo='AA',
                     skuBarcode='001',skuName='30ml',unitName='瓶',useQuantity='2',
                     warehouseId='8'),**fields)


def sale(**fields):
    return dict(dict(sku='AA',goods_name='模拟商品',spec='0.03L',barcode='001',status='9090',gift=0,
                     qty=2,sale_cents=4000,source_sale_unit_cents=2000,day='2026-12-01'),**fields)


def snapshot(*rows):
    return dict(end='2026-12-01 19:00:00',rows=list(rows))


class Snapshot(unittest.TestCase):
    def test_one_identity_multiple_warehouses_and_multiple_prices(self):
        data=viewer.build(snapshot(item(),item(warehouseId=9,useQuantity='6.5')),
                          snapshot(item(price1_cents=2500)),
                          snapshot(sale(),sale(source_sale_unit_cents=None,sale_cents=5200),sale()))
        r,=data['products']
        self.assertEqual((r['retail'],r['stock'],r['matched']),(2500,'8.5',3))
        self.assertEqual(r['units'],{2000:2})
        self.assertEqual(r['means'],{2600:1})
        self.assertIn('多种成交价',r['issues'])
        self.assertIn('成交与零售不同',r['issues'])

    def test_unusable_price_reasons_and_order_evidence(self):
        for value,reason,issue in [(0,'','零售价为零'),(None,'吉客云未返回零售价','吉客云未返回零售价'),
                                   (None,'私密备注','价目资料待核')]:
            data=viewer.build(snapshot(item()),snapshot(item(price1_cents=value,issue=reason)),
                              snapshot(sale(),sale(barcode='',spec='',sale_cents=0)))
            self.assertIsNone(data['products'][0]['retail'])
            self.assertIn(issue,data['products'][0]['issues'])
            self.assertEqual(data['counts']['verified_both'],1)
            self.assertEqual(data['counts'].get('zero_price',0),int(value==0))
            self.assertEqual(data['counts']['invalid'],1)

    def test_conflicts_never_supply_a_price(self):
        p=item(price1_cents=2500)
        for prices in ([dict(p,goodsName='不同品名')],[dict(p,skuBarcode='0002')],[p,p],
                       [dict(p,skuId='101')],[dict(p,issue='不公开')],[dict(p,price1_cents=True)]):
            data=viewer.build(snapshot(item()),snapshot(*prices),snapshot())
            self.assertIsNone(data['products'][0]['retail'])
        data=viewer.build(snapshot(item(),item(warehouseId='10',skuName='30ml×2')),
                          snapshot(p),snapshot(sale()))
        self.assertEqual(data['counts']['unmatched'],1)
        self.assertIsNone(data['products'][0]['retail'])
        self.assertEqual(data['products'][0]['stock'],'')
        data=viewer.build(snapshot(item(),item(ownerId='2',skuBarcode='002')),snapshot(p),snapshot(sale()))
        self.assertEqual(len(data['products']),2)
        self.assertEqual(data['counts']['unmatched'],1)

    def test_never_guess_pricing(self):
        data=viewer.build(snapshot(item()),snapshot(),snapshot(
            sale(gift=1),sale(status='5010'),sale(status='4121'),sale(gift=None),
            sale(barcode='999'),sale(spec='30ml×2'),sale(sku='',goods_name='模拟精华'),
            sale(source_sale_unit_cents=1900),sale(source_sale_unit_cents=None,sale_cents=4001),
            sale(qty=0),sale(sale_cents=None)))
        self.assertEqual(data['counts']['excluded'],3)
        self.assertEqual(data['counts']['unmatched'],4)
        self.assertEqual(data['counts']['invalid'],4)
        row=data['products'][0]
        self.assertFalse(row['units'] or row['means'] or row['retail'])

    def test_missing_optional_files_and_private_output(self):
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder)
            original=json.dumps(snapshot(item(goodsName='</script>模拟',source_client='不要披露',secret='不要披露')))
            with self.assertRaisesRegex(ValueError,'库存文件'):
                viewer.export(folder)
            (folder/'stock.json').write_text(original)
            path=viewer.export(folder)
            html=path.read_text()
            self.assertNotIn('不要披露',html)
            self.assertNotIn('</script>模拟',html)
            self.assertIn('未下载',html)
            self.assertIn("default-src 'none'",html)
            self.assertNotIn('fetch(',html)
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertEqual((folder/'stock.json').read_text(),original)
            (folder/'sales.json').write_text('{')
            self.assertIn('文件不可用',viewer.export(folder).read_text())
            (folder/'prices.json').write_text(json.dumps(snapshot(item(price1_cents=6000,issue='不要披露'))))
            (folder/'sales.json').write_text(json.dumps(snapshot(sale(source_client='不要披露'))))
            self.assertNotIn('不要披露',viewer.export(folder).read_text())


if __name__=='__main__':
    unittest.main()
