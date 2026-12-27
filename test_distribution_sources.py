"""Offline tests for Jackyun distributor identity recovery. No credentials, network or sales writes."""
from collections import defaultdict
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZipFile
import json
import os
import shutil
import unittest

import order_snapshot as snap
from order_export_channels import channel_key
from qa import distribution_sources as ds
from test_invoice_source_review import DAY, line, export


class DistributionSourceTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.orders = self.root/'orders.sqlite3'
        self.book = self.root/'example.xlsx'
        self.dest = self.root/ds.FILE
        stack.enter_context(patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_FULL_SUITE='0',
                                       ERP_JKY_ORDERS_FILE=str(self.orders)))
        stack.enter_context(patch.object(snap,'_now',return_value=datetime(2026,12,4)))
        stack.enter_context(patch('socket.socket.connect',side_effect=AssertionError('禁止外联')))
        self.raw = [line(i, source_shop_key=channel_key('门店')) for i in (1,2)]
        self.web = [export(i, **{'客户账号':f'展厅{i}', '下单时间':DAY+' 12:15:00', '金额':'19.98',
                                '货品名称':'商品', '订单类型':'代发货', '客户编号':'', '收货地址':'禁止读取'})
                    for i in (1,2)]
        self.snapshot()
        self.workbook(self.book, self.web)

    def snapshot(self):
        snap.publish(self.orders,dict(start=DAY+' 00:00:00',end=DAY+' 23:59:59',
                                      observed_at=DAY+' 23:59:59',rows=self.raw))

    @staticmethod
    def workbook(path, records):
        sheet = Element('worksheet',xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main')
        body = SubElement(sheet,'sheetData')
        for i, values in enumerate([records[0].keys()]+[r.values() for r in records], 1):
            row = SubElement(body,'row',r=str(i))
            for j, value in enumerate(values):
                c = SubElement(row,'c',r=chr(65+j)+str(i),t='inlineStr')
                SubElement(SubElement(c,'is'),'t').text = value
        with ZipFile(path,'w') as z:
            z.writestr('xl/worksheets/sheet1.xml',tostring(sheet,encoding='utf-8'))

    def publish(self, verify=None):
        return ds.publish(self.orders,self.book,DAY,DAY,verify)

    def test_party_supplement_binds_to_verified_batch_and_filters_pii(self):
        book=self.root/'detail.xlsx'
        self.workbook(book,[dict(self.web[0],客户名称='甲公司',结算对象='甲集团'),
                            dict(self.web[1],客户名称='客户13812345678',结算对象='')])
        self.publish(book)
        # Previous projections retain the verification digest, but no party columns.
        body=json.loads(self.dest.read_bytes())
        self.assertTrue(body.pop('parties'))
        body.pop('digest')
        body['digest']=ds._digest(body)
        self.dest.write_text(json.dumps(body))
        original=self.dest.read_bytes()
        with self.assertRaises(ValueError):
            ds.supplement(self.orders,self.book)
        self.assertEqual(ds.supplement(self.orders,book),dict(lines=2,names=1,entities=1))
        self.assertEqual(self.dest.read_bytes(),original)
        rows=ds.load(self.orders)
        self.assertEqual(rows[self.raw[0]['line_id']]['export_entity'],'甲集团')
        self.assertEqual(rows[self.raw[1]['line_id']]['export_client'],'')
        sidecar=self.root/ds.PARTIES
        text=sidecar.read_text()
        self.assertNotIn('13812345678',text)
        sidecar.write_text(text.replace('甲集团','乙集团')+' ')
        with self.assertRaises(ValueError):
            ds.load(self.orders)

    def test_verified_batch_autofill_is_idempotent(self):
        from qa import verified_sales_import as imp
        verified=self.root/'sales.xlsx'
        records=[dict(r,客户名称='归属甲',结算对象='集团',供应商结算金额='10',收款金额='0',收款状态='',结算时间='',发票号码='') for r in self.web]
        self.workbook(verified,records)
        self.publish(verified)
        target=self.root/imp.fh.FILE
        with self.assertRaises(ValueError):
            imp.refresh(self.orders,self.book)
        self.assertFalse(target.exists())
        result=imp.refresh(self.orders,verified)
        self.assertEqual(result,(2,2,2))
        seen=target.stat().st_ino
        self.assertEqual(imp.refresh(self.orders,verified),result)
        self.assertEqual(target.stat().st_ino,seen)
        target.write_text('{}')
        with self.assertRaises(ValueError):
            imp.refresh(self.orders,verified)
        self.assertEqual(target.read_text(),'{}')
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='other'):
            with self.assertRaises(PermissionError):
                imp.refresh(self.orders,verified)

    def test_two_accounts_on_one_connection_and_no_pii(self):
        self.assertEqual(ds.load(self.orders),{})
        self.assertEqual(self.publish(),2)
        self.assertEqual(self.dest.stat().st_mode & 0o777,0o600)
        self.assertNotIn('禁止读取',self.dest.read_text())
        rows = ds.load(self.orders)
        self.assertEqual({r['account'] for r in rows.values()},{'展厅1','展厅2'})
        self.assertEqual(len({r['source_shop_key'] for r in rows.values()}),1)
        row = rows[self.raw[0]['line_id']]
        self.assertEqual(row['source_sale_unit_cents'],999)
        self.assertIn('缺少同期售后筛查',row['issues'])
        self.assertEqual(row['raw_line']['order_no'],'S1')
        row['raw_line']['order_no'] = 'OTHER'
        row['issues'].clear()
        fresh = ds.load(self.orders)[row['line_id']]
        self.assertEqual(fresh['raw_line']['order_no'],'S1')
        self.assertTrue(fresh['issues'])

    def test_inconsistent_new_export_preserves_previous_file(self):
        self.publish()
        before = self.dest.read_bytes()
        for field, val in [('订单编号','T1'), ('网店订单号','W2'), ('货品编号','Y'), ('货品名称','商品2'),
                           ('规格','60ml'), ('数量','1'), ('下单时间',DAY+' 12:15:01'), ('销售渠道','新门店'),
                           ('单价','9.98'), ('金额','19.97'), ('订单状态','已取消'), ('赠品','是')]:
            with self.subTest(field=field):
                self.workbook(self.book,[{**self.web[0],field:val}, self.web[1]])
                with self.assertRaises(ValueError):
                    self.publish()
                self.assertEqual(self.dest.read_bytes(),before)
        self.workbook(self.book,self.web+self.web[:1])
        with self.assertRaises(ValueError):
            self.publish()

    def test_identical_lines_need_exact_id_or_unique_suborder(self):
        self.raw[1]=dict(self.raw[0],line_id=self.raw[1]['line_id'])
        self.snapshot()
        one,two=self.raw
        a,b=[dict(self.web[0],**{'商品行 ID':r['line_id']}) for r in (one,two)]
        self.workbook(self.book,[b,a])
        self.assertEqual(self.publish(),2)
        previous=self.dest.read_bytes()
        for rows in ([self.web[0]]*2,[a,a],[a,dict(b,**{'商品行 ID':'unknown'})],
                     [a,dict(b,**{'网店订单号':'X'})],[a,dict(b,**{'规格':'60ml'})]):
            self.workbook(self.book,rows)
            with self.assertRaises(ValueError):
                self.publish()
            self.assertEqual(previous,self.dest.read_bytes())
        one['web_sub_order_no']='001'
        two['web_sub_order_no']='002'
        self.snapshot()
        self.workbook(self.book,[dict(self.web[0],网店子订单号=k) for k in ('002','001')])
        self.assertEqual(self.publish(),2)
        self.workbook(self.book,[dict(self.web[0],网店子订单号=k) for k in ('001','001')])
        with self.assertRaises(ValueError):
            self.publish()

    def test_known_line_id_never_overrides_detail_mismatch(self):
        rows=[dict(x,**{'商品行 ID':r['line_id'],'单位':'瓶','货品条码':'001'})
              for r,x in zip(self.raw,self.web)]
        self.workbook(self.book,rows)
        self.assertEqual(self.publish(),2)
        for field,val in [('商品行 ID',self.raw[1]['line_id']),('货品条码','999'),('单位','箱')]:
            self.workbook(self.book,[{**rows[0],field:val},rows[1]])
            with self.assertRaises(ValueError):
                self.publish()

    def test_same_goods_no_spec_with_multiple_barcodes_holds_both(self):
        self.raw[1]['barcode']='002'
        self.snapshot()
        self.publish()
        projected=ds.load(self.orders)
        for r in projected.values():
            self.assertIn('同货号同规格对应多个条码，请核实商品档案',r['issues'])
        self.assertEqual(ds.load(self.orders,selected=[self.raw[0]['line_id']])[self.raw[0]['line_id']]['issues'],
                         projected[self.raw[0]['line_id']]['issues'])

    def test_second_export_must_match_account_and_code(self):
        second = self.root/'verify.xlsx'
        self.workbook(second,[self.web[1],self.web[0]])
        self.publish(second)
        for col in ('客户账号','客户编号','订单类型'):
            self.workbook(second,[self.web[0],dict(self.web[1],**{col:'另一家'})])
            with self.assertRaises(ValueError):
                self.publish(second)

    def test_private_copy_and_wrong_snapshot(self):
        self.publish()
        other = self.root/'copy'
        other.mkdir(mode=0o700)
        for f in (self.orders,self.dest):
            shutil.copyfile(f,other/f.name)
            (other/f.name).chmod(0o600)
        with self.assertRaises(PermissionError):
            ds.load(other/self.orders.name)
        with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(other/self.orders.name)):
            self.assertEqual(len(ds.load(other/self.orders.name)),2)
        with patch.dict(os.environ,ERP_FULL_SUITE='1'):
            with self.assertRaises(PermissionError):
                ds.load(self.orders)
        self.dest.chmod(0o644)
        with self.assertRaises(ValueError):
            ds.load(self.orders)
        self.dest.chmod(0o600)
        self.raw[0]['goods_name']='另一件商品'
        self.snapshot()
        with self.assertRaises(ValueError):
            ds.load(self.orders)

    def test_updated_refund_blocked_until_published_and_rebound_copy_allowed(self):
        quotes = self.root/'quote-web.json'
        quotes.write_text('{}')
        quotes.chmod(0o600)
        refund = self.root/ds.screen.FILE
        doc = dict(version=1, bound=ds.screen._bound(self.orders), order_through=DAY, matches=[])
        refund.write_text(json.dumps(doc))
        refund.chmod(0o600)
        key = self.raw[0]['line_id']
        self.publish()
        self.assertNotIn('存在售后或退款线索',ds.load(self.orders)[key]['issues'])
        doc['matches'].append(dict(state='success',lines=[key]))
        refund.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError,'售后'):
            ds.load(self.orders)
        self.publish()
        self.assertIn('存在售后或退款线索',ds.load(self.orders)[key]['issues'])
        other = self.root/'copy'
        other.mkdir(mode=0o700)
        for f in (self.orders,self.dest,quotes,refund):
            shutil.copy(f,other/f.name)
        doc['bound'] = ds.screen._bound(other/self.orders.name)
        (other/refund.name).write_text(json.dumps(doc))
        with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(other/self.orders.name)):
            self.assertIn('存在售后或退款线索',ds.load(other/self.orders.name)[key]['issues'])

    def test_do_not_match_redacted_account_or_overwrite_source_fields(self):
        self.web[0]['客户账号'] = '甲***'
        self.web[1]['客户账号'] = '13812345678'
        self.workbook(self.book,self.web)
        self.publish()
        self.assertNotIn('13812345678',self.dest.read_text())
        self.assertTrue(all(not row['account'] and row['issues'] for row in ds.load(self.orders).values()))
        doc = json.loads(self.dest.read_text())
        doc['rows'][0][2]='假店铺'
        self.dest.write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            ds.load(self.orders)

    def test_hidden_customer_code_is_not_an_unassigned_account(self):
        self.web[0]['客户编号'] = '13812345678'
        self.workbook(self.book,self.web)
        self.publish()
        self.assertNotIn('13812345678',self.dest.read_text())
        row = ds.load(self.orders)[self.raw[0]['line_id']]
        self.assertFalse(row['account'])
        self.assertTrue(row['issues'])

    def test_exact_variant_unit_requires_unique_agreement(self):
        first = self.raw[0]
        first.update(unit='', barcode='', trade_unit='件',trade_spec='30ml × 2')
        self.snapshot()
        master = {'X':dict(name='商品',variants=[dict(spec='30ml',barcode='0001',skuId='007')])}
        units = defaultdict(set)
        units['X','商品','30ml','0001','007'].add('瓶')
        refs = (master,units,{first['line_id']},DAY)
        with patch.object(ds,'_references',return_value=refs):
            self.publish()
            row = ds.load(self.orders)[first['line_id']]
            self.assertEqual((row['unit'],row['barcode'],row['unit_source']),('瓶','0001','catalog'))
            self.assertEqual(row['raw_line']['unit'],'')
            self.assertTrue(row['packaging_review'])
            self.assertIn('存在售后或退款线索',row['issues'])
            units['X','商品','30ml','0001','007'].add('箱')
            self.publish()
            row = ds.load(self.orders)[first['line_id']]
            self.assertFalse(row['unit'])
            self.assertIn('库存单位或条码待核',row['issues'])
