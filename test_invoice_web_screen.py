"""Synthetic Jackyun exports only. Refund screening is a warning, not clearance."""
from io import BytesIO
import json
import os
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import jobs
from qa import invoice_web_screen as screen, local_wms, local_platform_after
import test_local_wms as fixtures


def refund(**changes):
    return dict(网店售后单号='CASE-PRIVATE',网店订单号='0001',销售渠道='SHOP-PRIVATE',
                处理状态='待转入审核',退款状态='退款成功',退款金额='1.25',
                退款申请时间='2026-12-24 11:59:00',网店规格编码='SPEC-PRIVATE',
                数量='2',金额='2.00',手机='PHONE-PRIVATE',客户名称='PERSON-PRIVATE') | changes


def source(**changes):
    return dict(订单编号='S-1',网店订单号='0001',销售渠道='SHOP-PRIVATE',订单状态='已完成',
                货品编号='F1',规格='10ml',数量='2',单价='1',赠品='否') | changes


def workbook(rows):
    header=list(rows[0])
    return jobs.xlsx(header, [[r[k] for k in header] for r in rows])


class InvoiceWebScreen(unittest.TestCase):
    def setUp(self):
        fixture=fixtures.LogisticsTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture=fixture
        self.path=fixture.path
        self.ledger=self.path.with_name(screen.FILE)
        self.source=self.path.with_name('quote-web.json')
        self.after=self.path.with_name('refund.xlsx')
        self.quotes=self.path.with_name('quotes.xlsx')
        self.row=fixture.row(1,barcode='SPEC-PRIVATE',trade_sku='SPEC-PRIVATE',source_sale_unit_cents=100)
        self.quote=dict.fromkeys(screen.QUOTES,'') | dict(客户报价单号='QUOTE-PRIVATE',
            状态='已生效',客户编号='CLIENT-PRIVATE',货品编号='F1',报价='1.00')
        self.fixture.old(self.row)
        self.write_source([source()])
        self.write_quotes(self.quote,dict(self.quote,客户报价单号='PENDING-PRIVATE',状态='待审核'))
        self.after.write_bytes(workbook([refund()]))

    def write_source(self,orders):
        screen.store(self.path.parent,self.source.name,dict(orders=orders,quotes=[self.quote]))

    def write_quotes(self,*quotes):
        self.quotes.write_bytes(workbook(quotes))
        # The original quote format includes a second tier-pricing worksheet.
        with ZipFile(self.quotes,'a') as book, ZipFile(BytesIO(jobs.xlsx(['阶梯报价'],[]))) as tier:
            book.writestr('xl/worksheets/sheet2.xml',tier.read('xl/worksheets/sheet1.xml'))

    def load(self,expected=1):
        return screen.collect(self.path,self.quotes,self.after,sheets=2,expected=expected)

    def result(self,*rows):
        return screen.screen(self.path,rows or [self.row],local_wms._private_file(self.ledger))

    def test_merged_header_once_no_allocation_no_clearance(self):
        second=self.fixture.row(2,order_no='S-1',web_order_no='0001',
                                barcode='SPEC2',trade_sku='SPEC2',source_sale_unit_cents=100)
        self.fixture.old(self.row,second)
        self.write_source([source(),source(货品编号='F2')])
        self.after.write_bytes(workbook([refund(),refund(网店规格编码='SPEC2')]))
        self.load()
        output=self.result(self.row,second)
        self.assertEqual((output['details'],output['cases'],output['orders'],output['lines']),(2,1,1,2))
        self.assertEqual((output['success'],output['amount'],output['pending_amount']),(1,125,125))
        self.assertEqual((output['unique'],output['unique_amount']),(0,0))
        self.assertTrue(all('主单候选' in r['reason'] and 'cents' not in r for r in output['samples']))
        self.assertIn('未同步',local_platform_after.invoice_hold(self.row))

    def test_conflicting_duplicate_or_missing_fields_rejected_without_replacing(self):
        self.load()
        prior=self.ledger.read_bytes()
        for changes in [dict(退款金额='0.98'),dict(退款状态='退款关闭'),dict(网店订单号='2'),
                        dict(销售渠道=''),dict(网店售后单号=''),dict(网店订单号=''),dict(退款状态=''),
                        dict(退款金额='0.001'),dict(金额='-1'),dict(数量='1.5')]:
            with self.subTest(changes=changes):
                self.after.write_bytes(workbook([refund(),refund(**changes)]))
                with self.assertRaises(ValueError):self.load()
                self.assertEqual(self.ledger.read_bytes(),prior)

    def test_same_case_and_order_numbers_on_other_channel_are_independent(self):
        second=self.fixture.row(2,web_order_no='0001',barcode='SPEC2',trade_sku='SPEC2',source_sale_unit_cents=100)
        self.fixture.old(self.row,second)
        self.write_source([source(),source(订单编号='S-2',货品编号='F2',销售渠道='OTHER')])
        self.after.write_bytes(workbook([refund(),refund(销售渠道='OTHER',网店规格编码='SPEC2',退款金额='0.33')]))
        self.load(2)
        self.assertEqual(self.result(self.row)['amount'],125)
        self.assertEqual(self.result(second)['amount'],33)
        combined=self.result(self.row,second)
        self.assertEqual((combined['cases'],combined['orders'],combined['unique_paid'],combined['amount']),(2,2,2,158))

    def test_split_duplicate_even_cancelled_or_outside_selection_prevents_exact_match(self):
        for state in ('5030','5010','9090'):
            with self.subTest(state=state):
                split=self.fixture.row(3,state,web_order_no='0001',barcode='SPEC-PRIVATE',
                                       trade_sku='SPEC-PRIVATE',source_sale_unit_cents=100)
                self.fixture.old(self.row,split)
                self.load()
                result=self.result()
                self.assertEqual((result['orders'],result['unique'],result['amount']),(1,0,125))

    def test_weak_spec_qty_or_amount_only_flags_the_header(self):
        for change in [dict(网店规格编码=''),dict(网店规格编码='F1'),dict(数量='1'),dict(金额='1.25')]:
            with self.subTest(change=change):
                self.after.write_bytes(workbook([refund(**change)]))
                self.load()
                out=self.result()
                self.assertEqual((out['amount'],out['unique_paid'],out['unique_amount']),(125,0,0))
        self.fixture.old(dict(self.row,barcode='OTHER'))
        self.after.write_bytes(workbook([refund()]))
        self.load()
        self.assertEqual(self.result()['exact_lines'],0)

    def test_wrong_channel_ambiguous_price_or_future_order_excluded(self):
        for records in [[source(销售渠道='OTHER')],[source(单价='2')],[source(订单状态='已取消')],
                        [source(),source()],[source(订单编号='S-02')],[source(赠品='是')]]:
            with self.subTest(records=records):
                self.write_source(records)
                self.load()
                self.assertEqual(self.result()['lines'],0)
        self.write_source([source()])
        self.after.write_bytes(workbook([refund(退款申请时间='2026-12-24 08:00:00')]))
        self.load()
        self.assertEqual(self.result()['lines'],0)

    def test_reject_invalid_amount_and_unknown_order_time(self):
        for value in ('','坏数据','NaN','-0.05','18.0001'):
            with self.assertRaises(ValueError):
                screen._cases([refund(退款金额=value)])
        cases=screen._cases([refund()])
        candidates=screen._candidates([dict(self.row,ordered_at='')],
            {('S-1','0001','F1','10ml',2):[source()]},cases)
        self.assertEqual(candidates,[])

    def test_pending_vs_paid_other_and_closed_do_not_double_count(self):
        self.after.write_bytes(workbook([refund(),refund(网店售后单号='R2',处理状态='已完成',退款金额='0.12'),
            refund(网店售后单号='R3',处理状态='已关闭',退款状态='退款关闭',退款金额='99.00'),
            refund(网店售后单号='R4',退款状态='未知平台状态',退款金额='88.00')]))
        self.load(4)
        r=self.result()
        self.assertEqual((r['success'],r['pending'],r['closed'],r['other']),(2,1,1,1))
        self.assertEqual((r['amount'],r['pending_amount'],r['unique_amount']),(137,125,137))
        self.assertEqual((r['orders'],r['success_orders'],r['lines'],r['exact_lines']),(1,1,1,1))
        self.assertEqual((r['unique'],r['unique_paid']),(4,2))
        self.assertEqual(len(r['samples']),1)
        self.assertIn('退款成功',r['samples'][0]['reason'])

    def test_no_export_identity_or_personal_fields_retained(self):
        stats=self.load()
        self.assertEqual((stats['active'],stats['active_rows'],stats['pending_quotes']),(1,1,1))
        self.assertNotIn('matches',stats)
        self.assertEqual(self.ledger.stat().st_mode&0o077,0)
        for output in (stats,self.result(),json.loads(self.ledger.read_text())):
            self.assertNotIn('PRIVATE',str(output))
            self.assertNotIn('手机',str(output))

    def test_source_or_snapshot_replaced_invalidates_projection(self):
        self.assertIsNone(screen.screen(self.path,[self.row],None))
        self.load()
        previous=local_wms._private_file(self.ledger)
        self.write_source([source()])
        self.assertEqual(self.result(),{'unavailable':True})
        self.load()
        self.assertEqual(screen.screen(self.path,[self.row],previous),{'unavailable':True})
        self.fixture.old(self.row)
        self.assertEqual(self.result(),{'unavailable':True})

    def test_private_bound_files_only_and_no_live_import(self):
        self.load()
        stamp=local_wms._private_file(self.ledger)
        self.ledger.chmod(0o644)
        self.assertEqual(screen.screen(self.path,[self.row],stamp),{'unavailable':True})
        with patch.dict(os.environ,ERP_FULL_SUITE='1'),self.assertRaises(ValueError):self.load()
        self.source.chmod(0o644)
        with self.assertRaises(ValueError):self.load()

    def test_stale_active_quote_or_truncated_refund_export_keeps_previous_snapshot(self):
        self.load()
        prior=self.ledger.read_bytes()
        with self.assertRaises(ValueError):self.load(2)
        self.write_quotes(dict(self.quote,报价='9.00'),dict(self.quote,客户报价单号='PENDING',状态='待审核'))
        with self.assertRaises(ValueError):self.load()
        self.assertEqual(self.ledger.read_bytes(),prior)


if __name__=='__main__':
    unittest.main()
