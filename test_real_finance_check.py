"""Only synthetic positive cases: no business fixtures or persistent databases."""
from datetime import timedelta
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

import jky_order_audit as audit
import order_snapshot as snap
from qa import real_finance_check as check, local_platform_after as after
from qa import real_finance_evidence as evidence
from qa.p0_wsgi import TestClient
from types import SimpleNamespace
import purchase_flow_evidence as flow
from test_invoice_source_review import export, quote
from test_jky_order_audit import DATA, LINK, ORDER, SAMPLE, UID, WEB


class RealFinanceCheck(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.folder=Path(td.name)
        self.path=self.folder/'orders.sqlite3'
        now=snap._now()
        self.day=str(now.date())
        stamp=str(now)
        self.row=row=dict(SAMPLE['rows'][0],web_order_no=WEB,web_sub_order_no='0007',ordered_at=stamp,
                         amount_cents=2246,allocated_cents=2246,source_sale_unit_cents=1123,gift=0,
                         warehouse_code='A',barcode='0000019',spec='2件',unit='套',source_brand='测试品牌',
                         source_salesperson='测试业务员',source_platform='测试平台',source_client='测试客户',
                         source_shop_key='JKY-'+'f'*64)
        snap.publish(self.path,dict(start=str(now-timedelta(hours=1)),end=stamp,observed_at=stamp,rows=[row]))
        self.audit=dict(audit.verify(dict(SAMPLE,time=stamp),dict(DATA,trades=[dict(ORDER,tradeTime=stamp)],
                                                            time=stamp),LINK),via='local-cli')
        self.put('order_audit.json',self.audit)
        spec=dict(货品编号=row['sku'],规格=row['spec'])
        self.web=dict(orders=[export(**spec,订单编号=row['order_no'],网店订单号=WEB,单价='11.23')],
                      quotes=[quote(**spec,报价='11.23',单位='套',货品条码=row['barcode'],
                                    **{'有效时间（起）':self.day+' 00:00:00'})])
        self.put('quote-web.json',self.web)
        self.platform=dict(format=after.FORMAT,method=after.METHOD,observed_at=stamp,rows=[],
                           verified_orders=[{k:row[k] for k in after.IDENTITY[:3]}])
        self.put(after.FILE,self.platform)
        inv=dict(number='TEST-IN-1',line_ref='001',supplier_name='测试供应商',evidence_ref='原件-进项')
        identity={k:row[k] for k in flow.IDENTITY}
        allocation=dict(line_id=UID,ordered_at=stamp,qty=2,item=identity,
                        purchase={k:self.audit['rows'][0]['purchase_link'][k] for k in flow.PURCHASE},
                        receipts=[dict(number='TEST-R-01',line_ref='001',qty=2,day=self.day,
                                       item=identity,evidence_ref='原件-收货')],invoice=inv)
        self.put(flow.NAME,dict(format='erp.purchase-flow.v1',source='local-audited-originals',rows=[allocation]))
        self.doc=dict({k:row[k] for k in check.IDENTITY},client_code='C',channel='门店',
                      request=dict(kind='专票',tax='TEST00000000000001',title='测试购买方',evidence_ref='原件-开票需求'),
                      incoming=dict(inv,qty=2,name=row['goods_name'],amount_cents=1020,currency='CNY',state='已审核'))
        self.originals()

    def put(self,name,doc):
        file=self.folder/name
        file.write_text(json.dumps(doc))
        file.chmod(0o600)

    def originals(self):
        self.put(check.ORIGINALS,dict(format=check.FORMAT,rows=[self.doc]))

    def replay(self):
        files={f:f.read_bytes() for f in self.folder.iterdir()}
        result=check.run(self.path,self.day,self.day)
        self.assertEqual(files,{f:f.read_bytes() for f in self.folder.iterdir()})
        for secret in (WEB,UID,'TEST-IN-1','测试购买方','测试业务员','TEST00000000000001'):
            self.assertNotIn(secret,json.dumps(result,ensure_ascii=False))
        self.assertEqual(result['complete'],result['isolated_trial']['pending'])
        return result

    def test_verified_in_disposable_ledger(self):
        for _ in range(2):
            result=self.replay()
            self.assertEqual(result['complete'],1,result)
            self.assertEqual(result['complete_orders'],1)
            self.assertEqual(result['empty_ledger_preflight']['sendable_orders'],0)
            self.assertEqual(tuple(result['delivery_checks'][k] for k in
                                   ('eligible_orders','identity_orders','quote_orders','purchase_orders','incoming_orders')),
                             (1,1,1,1,1))
            self.assertEqual(result['orders_with_settlement'],0)
            self.assertEqual(result['isolated_trial'],dict(read_details=1,stale_details=0,rejected_unpriced=1,
                                                           rejected_stale=0,rejected_incomplete=1,
                                                           rejection_fields={'supply':1},probe_changes=0,
                                                           priced=1,sent=1,pending=1))

    def test_title_lookup_uses_sales_desk_tax_form_and_keeps_originals(self):
        self.doc['request']['tax']=' test00000000000001 '
        self.originals()
        normalized=evidence._request_fields(self.doc['request'])
        self.assertEqual(normalized['tax'],'TEST00000000000001')
        self.assertEqual(self.doc['request']['tax'],' test00000000000001 ')
        self.assertEqual(self.replay()['isolated_trial']['pending'],1)
        self.doc['request'].update(kind='普票',tax='')
        self.originals()
        self.assertEqual(self.replay()['isolated_trial']['pending'],1)

    def test_bad_request_never_priced_or_sent_as_complete(self):
        raw=self.doc['request']
        for changes in (dict(tax=''),dict(tax=' '),dict(tax='abc'),dict(tax='ABC-12345'),
                        dict(tax='A'*25),dict(title='甲'*121),dict(evidence_ref='证'*201),
                        dict(kind='普票',tax='123'),dict(kind='不需要')):
            self.assertIsNone(evidence._request_fields(dict(raw,**changes)))
        self.assertIsNone(evidence._request_fields(['bad input']))
        self.assertIsNotNone(evidence._request_fields(dict(raw,title='甲'*120,evidence_ref='证'*200,tax='A'*24)))
        raw['tax']='abc'
        self.originals()
        report=self.replay()
        self.assertEqual((report['missing']['invoice_request'],report['missing']['incoming']),(1,0))
        self.assertEqual((report['complete'],report['isolated_trial']['priced']),(0,0))

    def test_allocation_cannot_override_receipt_number_and_product_checks(self):
        flow_doc=json.loads((self.folder/flow.NAME).read_bytes())
        # The audit index allows punctuation that the incoming desk rejects.
        flow_doc['rows'][0]['invoice']['number']='TEST.12'
        self.put(flow.NAME,flow_doc)
        self.doc['incoming']['number']='TEST.12'
        self.originals()
        self.assertEqual(flow._document(self.folder)[0],'ready')
        report=self.replay()
        self.assertEqual((report['missing']['incoming'],report['missing']['invoice_request']),(1,0))
        self.assertEqual(report['isolated_trial']['priced'],0)
        flow_doc['rows'][0]['invoice']['number']='TEST-IN-1'
        self.put(flow.NAME,flow_doc)
        self.doc['incoming']['number']='TEST-IN-1'
        item=dict(client='C',channel='门店')
        with patch.object(evidence.desk.incoming_invoice,'_check_product',side_effect=ValueError('规格冲突')):
            req,inv=evidence._documents(self.folder,self.row,item,self.doc,self.audit['rows'][0]['purchase_link'])
            self.assertIsNotNone(req)
            self.assertIsNone(inv)

    def test_real_fields_only_fresh_negative_probes(self):
        stamp=self.row['ordered_at']
        payload=check._incomplete_price(self.row,dict(version=0,live=dict(signature='snapshot')))
        self.assertEqual(payload['sale'],self.row['source_sale_unit_cents'])
        self.assertNotIn('supply',payload)
        self.assertNotIn('stale_ok',payload)
        for missing,reason in [('source_client','client'),('source_platform','platform')]:
            row=dict(self.row,**{missing:''})
            snap.publish(self.path,dict(start=stamp,end=stamp,observed_at=stamp,rows=[row]))
            report=self.replay()['isolated_trial']
            self.assertEqual(report['rejection_fields'],{reason:1})
            self.assertEqual((report['rejected_incomplete'],report['rejected_unpriced']),(1,1))
            self.assertEqual((report['rejected_stale'],report['probe_changes'],report['priced'],report['pending']),
                             (0,0,0,0))

    def test_only_matching_private_ledger_and_live_time_checks(self):
        with check._workspace(self.path) as (path,admin):
            api='/api/local-finance-evidence'
            sales=check.tools._user(admin,'sales')
            with patch.object(evidence,'_scan',side_effect=AssertionError('forbidden scan')):
                self.assertEqual(TestClient().request(api)['status'],403)
                sales(api,expected=403)
                admin(api+'?line_id='+UID,expected=400)
                admin(api,{},expected=403)
            folder=path.parent/'local-assistant-acceptance'
            folder.mkdir(mode=0o700)
            target=folder/'local.sqlite3'
            target.touch(mode=0o600)
            def backup():
                with closing(check.server.connect()) as db,closing(sqlite3.connect(target)) as copy:
                    db.backup(copy)
                    copy.execute("PRAGMA journal_mode=DELETE")
            backup()
            # A valid but unrelated temporary DB must not appear as "0".
            self.assertEqual(evidence.summary(path),dict(state='unavailable'))
            with patch.dict(os.environ,ERP_DB=str(target)):
                before=evidence.report(path.parent,path,{})
                self.assertEqual(before['state'],'ready')
                self.assertEqual(admin(api),before)
                self.assertEqual(tuple(before[k] for k in ('purchased','quoted','invoice_verified',
                                                           'after_verified','registered','priced')),(1,1,1,1,0,0))
                with patch.object(snap,'_now',return_value=snap._now()+timedelta(hours=7)):
                    self.assertEqual(evidence.summary(path)['after_verified'],0)
                with patch.dict(os.environ,ERP_FULL_SUITE='1'):
                    self.assertEqual(evidence.summary(path),dict(state='unavailable'))
                with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(self.path)):
                    self.assertEqual(evidence.summary(path),dict(state='unavailable'))
            _,prepared,rows=evidence._scan(path,self.day,self.day,trial=True)
            check._exercise(admin,prepared,rows,1)
            backup()
            with patch.dict(os.environ,ERP_DB=str(target)):
                snapshot=evidence.summary(path)
                self.assertEqual((snapshot['registered'],snapshot['priced'],snapshot['in_progress']),(1,1,1))
                self.assertEqual(snapshot['finance_ready_orders'],1)
                self.assertEqual(snapshot['sendable_orders'],0)
                self.assertNotIn(UID,json.dumps(snapshot))
                with closing(sqlite3.connect(target)) as db,db:
                    db.execute("DELETE FROM erp_settings WHERE key='local_jky_ledger'")
                self.assertEqual(evidence.summary(path),dict(state='unavailable'))

    def test_missing_and_conflicting_documents_are_not_filled_in(self):
        self.doc['client_code']='其他客户'
        self.originals()
        self.assertEqual(self.replay()['missing']['invoice_request'],1)
        self.doc['client_code']='C'
        self.doc['incoming']['amount_cents']=1021
        self.originals()
        self.assertEqual(self.replay()['missing']['incoming'],1)
        self.doc['incoming']['amount_cents']=1020
        self.doc['request']=None
        self.originals()
        self.assertEqual(self.replay()['missing']['invoice_request'],1)

    def test_no_guess_from_vendor_reference_or_unrelated_quote(self):
        self.audit['rows'][0].pop('purchase_link')
        self.assertTrue(self.audit['rows'][0]['supply_ref'])
        self.put('order_audit.json',self.audit)
        self.web['quotes'][0]['销售渠道']='其它渠道'
        self.put('quote-web.json',self.web)
        self.put(evidence.SUPPLIER,self.supplier())
        result=self.replay()
        self.assertEqual((result['missing']['purchase'],result['missing']['customer_quote'],result['complete']),(1,1,0))
        self.assertEqual(result['supplier_quote_covered'],1)
        self.assertNotIn('supplier_groups',result)

    def supplier(self):
        item=dict(货品编号=self.row['sku'],货品名称=self.row['goods_name'],规格='2件',条码='0000019',单位='套',
                  数量='1',含税金额='5.10',**{'供应商报价(含税)':'5.10'})
        sheet=dict(报价单号='SUP-01',供应商编号='V03',供应商='测试供应商',结算公司='测试公司',
                   状态='已审核',报价类型='货品报价',币种='人民币',有效起始时间='',有效截止时间='',
                   报价时间=self.day+' 00:00:00',审核时间=self.day+' 00:00:00',明细=[item])
        return dict(format=evidence.SUPPLIER_FORMAT,source='吉客云网页供应商报价单只读核对',
                    observed_day=self.day,excluded=[dict(报价单号='SUP-00',状态='作废')],sheets=[sheet])

    def test_supplier_reference_never_infers_a_price_or_matches_a_conflicting_variant(self):
        source=self.supplier()
        self.put(evidence.SUPPLIER,source)
        row=self.row
        variant=(row['sku'],row['goods_name'],row['spec'],row['barcode'])
        refs=SimpleNamespace(units={(*variant,'1'):{'套'}})
        def stats(*rows):
            return evidence._supplier_stats(self.folder,dict(enumerate(rows)),refs)
        counters=stats(row,dict(row,barcode='',unit=''),dict(row,barcode='19'),dict(row,unit='箱'),
                       dict(row,spec='3件'),dict(row,gift=1),dict(row,trade_unit='箱'))
        self.assertEqual(tuple(counters['supplier_'+k] for k in ('quotes','quote_lines','quote_covered',
                         'quote_direct','quote_restored','quote_warnings','quote_excluded','quote_undated')),
                         (1,1,3,2,1,1,1,1))
        self.assertTrue(all(type(n) is int for n in counters.values()))
        groups=[]
        evidence._supplier_stats(self.folder,{1:row,2:dict(row,trade_unit='箱'),3:dict(row,gift=1)},refs,groups=groups)
        self.assertEqual(len(groups),1)
        self.assertEqual((groups[0]['lines'],groups[0]['warnings'],groups[0]['reference']),(2,1,'5.10'))
        self.assertEqual(groups[0]['issues'],{'商品单位与交易单位不一致':1})
        self.assertNotIn('order_no',groups[0])
        refs.units[(*variant,'2')]={'箱'}
        self.assertEqual(stats(dict(row,barcode='',unit=''))['supplier_quote_covered'],0)
        sheet=source['sheets'][0]
        for override in (dict(状态='作废'),dict(币种='美元'),dict(报价单号='SUP-00'),
                         dict(有效起始时间=str(snap._now()+timedelta(days=1))),
                         dict(有效截止时间=row['ordered_at'])):
            self.put(evidence.SUPPLIER,dict(source,sheets=[dict(sheet,**override)]))
            self.assertEqual(stats(row)['supplier_quote_covered'],0)
        self.put(evidence.SUPPLIER,dict(source,sheets=[sheet,dict(sheet,报价单号='SUP-02')]))
        self.assertEqual(stats(row)['supplier_quote_ambiguous'],1)
        self.assertEqual(stats(row)['supplier_quote_covered'],0)

    def test_purchase_must_be_unique_and_match_both_order_numbers(self):
        row=self.audit['rows'][0]
        counts={tuple(row['purchase_link'][k] for k in flow.PURCHASE):1}
        self.assertIsNotNone(evidence._purchase(self.row,{UID:row},counts))
        for change in ({'web_order_no':'other'},{'sub_no':'7'},{'order_no':'other'},
                       {'amount_checked':'true'},{'status':'已取消'},{'total':'22.45'},
                       {'barcode':'19'},{'qty':3}):
            self.assertIsNone(evidence._purchase(self.row,{UID:dict(row,**change)},counts))
        self.assertIsNone(evidence._purchase(self.row,{UID:row},dict.fromkeys(counts,2)))
        too_high='50000000000.01'
        over=dict(row,supply=too_high,purchase_link=dict(row['purchase_link'],unit_price=too_high))
        self.assertIsNone(evidence._purchase(self.row,{UID:over},counts))

    def test_complete_documents_cannot_override_expiry(self):
        with patch.object(snap,'_now',return_value=snap._now()+timedelta(hours=26)):
            result=self.replay()
        self.assertTrue(result['stale'])
        self.assertEqual(result['after_sales'],dict(expired=1))
        trial=result['isolated_trial']
        self.assertEqual((trial['priced'],trial['rejected_stale'],trial['rejected_incomplete'],trial['probe_changes']),
                         (0,1,0,0))

    def test_refund_or_missing_platform_check_cannot_enter_finance(self):
        self.platform['rows']=[dict({k:self.row[k] for k in after.IDENTITY},case_id='R-1',state='refund_reported',
                                    observed_day=self.day,refund_cents=1)]
        self.put(after.FILE,self.platform)
        self.assertEqual(self.replay()['after_sales'],dict(conflict=1))
        (self.folder/after.FILE).unlink()
        self.assertEqual(self.replay()['after_sales'],dict(missing=1))

    def test_unbound_screen_and_duplicate_proof_stop_replay(self):
        self.put(check.screen.FILE,dict(bound=[],matches=[]))
        with self.assertRaises((check.tools.CheckFailed,ValueError)):
            self.replay()
        (self.folder/check.screen.FILE).unlink()
        self.put(check.ORIGINALS,dict(format=check.FORMAT,rows=[self.doc,self.doc]))
        with self.assertRaises((check.tools.CheckFailed,ValueError)):
            self.replay()


if __name__=='__main__':
    unittest.main()
