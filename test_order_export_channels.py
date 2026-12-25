"""Exact local export provenance checks for source sales-channel display."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import order_export_channels as channels
import order_snapshot as snap
from qa import import_order_export_channels as importer
import test_sales_desk as fx


class ChannelTests(unittest.TestCase):
    def test_exact_workbook_and_local_gate(self):
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        with TemporaryDirectory() as directory:
            source = Path(directory) / channels.SOURCE
            time = fx.DAY+' 15:02:00'
            observed_row = dict(line_id=fx.LINE, order_no='123456789123456789', sku='KF101',
                                goods_name='演练商品', spec='标准版', gift=0, qty=3, sale_cents=10000,
                                ordered_at=fx.DAY+' 14:00:00', status='9090', amount_cents=None,
                                allocated_cents=None, source_shop_key=channels.channel_key('甲渠道'))
            snap.publish(source, dict(start=fx.DAY+' 12:00:00',end=fx.DAY+' 15:00:00',
                                      observed_at=time,rows=[observed_row]))
            raw={'订单编号':observed_row['order_no'],'货品编号':'KF101','货品名称':'演练商品',
                 '规格':'标准版','数量':'3','金额':'100.00','下单时间':observed_row['ordered_at'],'销售渠道':'甲渠道'}
            with patch.object(importer,'read',return_value=iter([dict(raw,销售渠道='乙渠道')])):
                with self.assertRaises(ValueError):
                    importer.publish('unused',source)
            self.assertFalse((source.parent/channels.FILE).exists())
            with patch.object(importer,'read',return_value=iter([raw])):
                self.assertEqual(importer.publish('unused',source),(1,1))
            with patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'production'}):
                self.assertEqual(channels.load(source,time),{})
            with patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance'}):
                self.assertEqual(channels.load(source,time),{observed_row['source_shop_key']:'甲渠道'})
                self.assertEqual(channels.load(source,fx.DAY+' 15:03:00'),{})
                snap.publish(source,dict(start=fx.DAY+' 12:00:00',end=fx.DAY+' 15:00:00',
                                         observed_at=time,rows=[observed_row]))
                self.assertEqual(channels.load(source,time),{})


class MaintenanceChannelTests(unittest.TestCase):
    setUp=fx.DeskTests.setUp
    publish=fx.DeskTests.publish
    read=fx.DeskTests.read

    def test_advisory_channel_does_not_fill_platform(self):
        row=self.read()['live']['row']
        key=channels.channel_key('吉客云渠道')
        row.update(source_shop_key=key, source_platform='')
        snap.publish(self.source,dict(start=fx.DAY+' 12:00:00',end=fx.DAY+' 16:00:00',
                                     observed_at=fx.DAY+' 16:02:00',rows=[row]))
        with patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance'}),patch.object(channels,'load',return_value={key:'吉客云渠道'}):
            maintained=self.read('maintenance',fx.FIN)['snapshot']['rows'][0]['maintenance_source']
            self.assertEqual(maintained['sales_channel'],'吉客云渠道')
            self.assertEqual(maintained['platform'],'')
            self.assertIn('platform',maintained['needs_input'])
            self.assertNotIn('cost',maintained)
            with self.assertRaises(PermissionError):
                self.read('maintenance',dict(fx.ADMIN,ad_scoped=True))
