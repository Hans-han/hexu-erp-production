"""Synthetic Jackyun order projections and backward compatibility. Never contact an upstream."""
from contextlib import closing
import datetime as dt
from decimal import Decimal
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import jackyun_api
import jky_history
import order_snapshot as snap
import sales_evidence
from test_order_reader import START, END, sample, reply


class SourceFields(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / 'orders.sqlite'
        self.history = Path(tmp.name) / 'history.sqlite'
        clock = patch.object(snap, '_now', return_value=dt.datetime(2026, 12, 14, 16))
        clock.start()
        self.addCleanup(clock.stop)
        env = patch.dict(os.environ, ERP_JKY_SALES_PLATFORM_FIELD='')
        env.start()
        self.addCleanup(env.stop)

    def collect(self, *orders, archive=None):
        def fetch(params):
            jackyun_api._check_scope(jackyun_api.SALES, params)
            self.fields = set(params['fields'].split(','))
            return reply(list(orders), totalResults=len(orders))
        return snap.collect(START, END, fetch, archive=archive)

    def test_projection_and_evidence(self):
        a = sample(1, shopId='SHOP-PRIVATE', onlineTradeNo='00341', seller='模拟销售',
                   customerName='合成企业', customerTypeName='经销商', platformName='模拟平台',
                   shopName='PRIVATE-STORE', receiverName='PRIVATE-BUYER', sellPrice=9999)
        a['goodsDetail'][0].update(specName='中号', barcode='000020', brandName='合成品牌',
                                   sellPrice=Decimal('7.25'), sellTotal='14.50', costPrice=999)
        with patch.dict(os.environ, ERP_JKY_SALES_PLATFORM_FIELD='platformName'):
            report = self.collect(a)
        self.assertTrue({'shopId','platformName','goodsDetail.sellPrice'} <= self.fields)
        self.assertFalse({'shopName','receiverName','sellPrice','goodsDetail.costPrice'} & self.fields)
        row, = report['rows']
        self.assertEqual([row[k] for k in ('source_client', 'source_brand','source_platform','source_salesperson',
                          'sku','spec','barcode','order_no','web_order_no','source_sale_unit_cents','sale_cents')],
                         ['合成企业','合成品牌','模拟平台','模拟销售','SKU-10','中号','000020',
                          'JK-00001','00341',725,1450])
        self.assertRegex(row['source_shop_key'], r'^JKY-[0-9a-f]{64}$')
        snap.publish(self.file, report)
        self.assertNotIn(b'PRIVATE', self.file.read_bytes())
        self.assertEqual(snap.page(self.file)['rows'], [row])
        q = dict(source='jackyun', view='evidence')
        group, = sales_evidence.read(self.file, q)['rows']
        details = sales_evidence.read(self.file, dict(q, detail=group['id']))['rows']
        self.assertEqual(details, [{k:v for k,v in row.items() if k != 'line_id'}])

    def test_no_price_from_header_amount_wrong_currency_or_out_of_range(self):
        orders = []
        for i, value in enumerate([None,0,'1.01','1.001','NaN',False,'-1',1.23,'4.21',10**12]):
            a = sample(i, chargeCurrencyCode='USD' if i==8 else 'CNY', sellPrice=88)
            a['goodsDetail'][0].update(sellPrice=value, sellTotal=19, shareFavourableAfterFee=18)
            orders.append(a)
        report = self.collect(*orders)
        self.assertEqual([r['source_sale_unit_cents'] for r in report['rows']],
                         [None,0,101,None,None,None,None,None,None,None])
        for invalid in (False, '-1', -1, 1.01, 10**14):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                snap.publish(self.file, dict(report, rows=[dict(report['rows'][0], source_sale_unit_cents=invalid)]))

    def test_same_shop_does_not_grant_or_infer_identity(self):
        items = [sample(i, shopId=shop, shopName='PRIVATE', customerTypeName='个人买家',
                        customerCode='000123', receiverName='PRIVATE', creator='PRIVATE')
                 for i,shop in enumerate(('A','A','B',None,'',0,'a/b'))]
        with patch.dict(os.environ, ERP_JKY_SALES_PLATFORM_FIELD='receiverName'):
            rows = self.collect(*items)['rows']
        self.assertNotIn('platformName', self.fields)
        self.assertNotIn('receiverName', self.fields)
        self.assertNotIn('PRIVATE', str(rows))
        self.assertEqual(rows[0]['source_shop_key'], rows[1]['source_shop_key'])
        self.assertNotEqual(rows[0]['source_shop_key'], rows[2]['source_shop_key'])
        for row in rows[3:]:
            self.assertEqual(row['source_shop_key'], '')
        for row in rows:
            for field in ('source_salesperson','source_client','source_platform','barcode','spec'):
                self.assertEqual(row[field], '')

    def test_metadata_signature_binds_every_prefill_field_without_invalidating_old_approvals(self):
        row, = self.collect(sample(1))['rows']
        row['source_sale_unit_cents'] = 0
        v3 = {k:row[k] for k in snap.V3_COLUMNS}
        self.assertTrue(snap.source_matches(v3, row))
        self.assertEqual(snap.source_signature(v3), snap.source_signature(row))
        for k,val in snap.EXTRA_DEFAULTS.items():
            updated = dict(row, **{k:'updated' if val == '' else 1})
            self.assertNotEqual(snap.prefill_signature(row), snap.prefill_signature(updated), k)
        for price in (1,None):
            self.assertFalse(snap.source_matches(row, dict(row, source_sale_unit_cents=price)))

    def test_distributor_choices_exclude_codes_placeholders_and_count_distinct_orders(self):
        named=[sample(i,customerName='模拟商行',customerTypeName='经销商') for i in (1,2)]
        digits=sample(3,customerName='１２３４５６７８９',customerCode='123456789')
        mask=sample(4,customerName='......',customerCode='91')
        report=self.collect(*named,digits,mask)
        # Simulate raw placeholders persisted by prior exporter versions.
        by_order={r['order_no']:r for r in report['rows']}
        for order,name in (('JK-00003','１２３４５６７８９'),('JK-00004','......')):
            self.assertEqual(by_order[order]['source_client'],'')
            by_order[order]['source_client']=name
        row=dict(by_order['JK-00001'],line_id='JKY-'+'7'*64)
        report['rows'].append(row)
        snap.publish(self.file,report)
        grouped=snap.page(self.file,client='模拟商行',until='2026-12-14')
        self.assertEqual(grouped['total'],3)
        self.assertEqual(grouped['order_count'],2)
        self.assertEqual(grouped['client_groups'],[dict(name='模拟商行',orders=2,lines=3)])
        self.assertEqual(grouped['unassigned_orders'],2)
        pending=snap.page(self.file,client=snap.UNASSIGNED,until='2026-12-14')
        self.assertEqual(pending['order_count'],2)
        self.assertTrue(all(not r['client'] for r in pending['rows']))
        self.assertEqual(snap.page(self.file,client='......')['total'],0)

    def test_v3_client_filter_pair_and_amounts_survive_projection(self):
        report = self.collect(sample(1, onlineTradeNo='0001', customerTypeName='企业',
                                     customerName='模拟企业'))
        snap.publish(self.file, report)
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute('UPDATE snapshot SET format=?', (snap.PROFILE_FORMAT,))
            db.execute('ALTER TABLE lines RENAME TO latest_table')
            db.execute('CREATE TABLE lines AS SELECT '+','.join(snap.V3_COLUMNS)+',words FROM latest_table')
        page = snap.page(self.file, 'JK-00001\t0001', client='模拟企业', until='2026-12-14')
        self.assertEqual((page['total'], page['clients'], page['sales_coverage']['unknown_sales']),
                         (1,['模拟企业'],1))
        row, = page['rows']
        self.assertIsNone(row['source_sale_unit_cents'])
        self.assertEqual((row['source_platform'], row['source_shop_key']), ('',''))

    def test_v3_history_may_gain_new_fields_but_cannot_rewrite_old_metadata(self):
        versions = {}
        report = self.collect(sample(1), archive=versions)
        key, = versions
        modified, number, (row,) = versions[key]
        old = {k:row[k] for k in snap.V3_COLUMNS}
        previous = {key:(modified,number,[old])}
        jky_history.record(self.history, 'test', dict(report, rows=[old]), previous)
        with self.assertRaises(ValueError):
            forged = dict(row, source_client='变更客户')
            jky_history.record(self.history, 'test', dict(report, rows=[forged]), {key:(modified,number,[forged])})
        jky_history.record(self.history, 'test', report, versions)
        self.assertEqual(jky_history.read(self.history,dict(order_no=number))['rows'], [row])
        with self.assertRaises(ValueError):
            edited = dict(row, source_sale_unit_cents=33)
            jky_history.record(self.history, 'test', dict(report, rows=[edited]), {key:(modified,number,[edited])})


if __name__ == '__main__':
    unittest.main()
