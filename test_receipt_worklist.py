"""Offline admin drill-down and per-order task binding for purchase evidence."""
from contextlib import closing
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

import order_snapshot as snap
from qa import order_actions, pending_receipts as receipts, real_finance_check as check
from qa import real_finance_evidence as evidence
from qa.p0_wsgi import TestClient
from test_invoice_source_review import export, line, quote
import test_pending_receipts as fixtures


class ReceiptWorklist(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.PendingReceipts()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.publish()
        self.root=self.f.folder.resolve()
        self.path=self.root/'orders.sqlite3'
        self.ledger=self.root/'local-assistant-acceptance'/'local.sqlite3'
        self.ledger.parent.mkdir(mode=0o700)
        self.ledger.touch(mode=0o600)
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute('CREATE TABLE erp_settings(key TEXT PRIMARY KEY,value TEXT)')
            db.execute("INSERT INTO erp_settings VALUES('local_jky_ledger','acceptance-v1')")
        for cm in (patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_FULL_SUITE='0',
                              ERP_JKY_ORDERS_FILE=str(self.path),ERP_DB=str(self.ledger)),
                   patch.object(evidence.calibration,'ROOT',self.root),
                   patch('socket.socket.connect',side_effect=AssertionError('offline'))):
            cm.start()
            self.addCleanup(cm.stop)
        self.product=line(2,**self.f.row,source_sale_unit_cents=1000)
        self.other=dict(self.product,line_id=line()['line_id'],sku='0002',goods_name='另一商品')
        self.publish(self.product)
        web=self.root/'quote-web.json'
        web.write_text(json.dumps(dict(orders=[export(订单编号=self.product['order_no'],
            网店订单号=self.product['web_order_no'],货品编号='0001',规格='120g',销售渠道='测试渠道',单价='10')],quotes=[])))
        web.chmod(0o600)

    def publish(self,*rows):
        snap.publish(self.path,dict(start='2020-12-02 00:00:00',end='2020-12-03 23:59:59',
                                   observed_at='2020-12-03 23:59:59',rows=list(rows)))

    def read(self,**filters):
        return evidence.worklist(self.root,self.path,filters)

    def test_sales_gaps_are_complete_searchable_and_independent_of_purchase(self):
        # The short exception list on the dashboard deliberately stops at 50.
        web=self.root/'quote-web.json'
        self.publish(*(line(i,ordered_at=self.product['ordered_at']) for i in range(1,57)),
                     line(57,ordered_at=self.product['ordered_at'],source_sale_unit_cents=0,sale_cents=0))
        rows=[export(i,客户编号='' if i<=54 else 'unquoted-party') for i in range(1,58)]
        rows[-1]['单价']='0'
        web.write_text(json.dumps(dict(orders=rows,quotes=[quote()])))
        with patch.object(receipts,'read',side_effect=AssertionError('unneeded purchase scan')):
            result=self.read(kind='customer_missing',offset='50')
            self.assertEqual((result['total'],len(result['rows'])),(54,4))
            self.assertEqual(self.read(kind='no_offer')['total'],3)
            order,=self.read(kind='no_offer',q='Ｗ５７')['rows']
            self.assertEqual(order['line_id'],line(57)['line_id'])
            self.assertNotIn('unquoted-party',json.dumps(order))
            self.assertEqual(order['line_id'],self.read(kind='zero_amount')['rows'][0]['line_id'])
            # Replacing evidence invalidates even a full, previously cached list.
            web.write_text(json.dumps(dict(orders=rows,quotes=[])))
            self.assertEqual(self.read(kind='no_offer')['state'],'missing')

    def test_sales_export_amount_requires_full_order_and_does_not_expose_sample(self):
        from qa import order_finance_hints as hints
        self.f.item[28]='14.50'
        self.f.build()
        self.f.publish()
        book=self.root/'headers.xlsx'
        self.f.sheet(book,hints.FIELDS,[[self.product['order_no'],self.product['web_order_no'],
             '已完成','否','0001','洗面奶','120g','2','10','20','14.50','','0','','']])
        hints.publish(book,self.root)
        from qa import exception_queue as queue
        page=queue.report(self.root,self.path,dict(kind='paired'))
        self.assertEqual((page['state'],page.get('total')),('ready',1))
        gid=page['rows'][0]['group']
        detail=queue.report(self.root,self.path,dict(kind='paired',group=gid))
        self.assertEqual(detail['rows'][0]['line_id'],self.product['line_id'])
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute('DELETE FROM erp_settings')
        self.assertEqual(queue.report(self.root,self.path,dict(kind='paired'))['state'],'unavailable')
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("INSERT INTO erp_settings VALUES('local_jky_ledger','acceptance-v1')")
        result=self.read(kind='corroborated')
        self.assertEqual(result['total'],1)
        order,=result['rows']
        self.assertEqual(order['kind'],'matched')
        self.assertNotIn('movement',order)
        self.assertIn('尚不能认定成本',order['reason'])
        self.assertEqual(self.read()['total'],1)
        self.publish(self.product,self.other)
        self.assertEqual(self.read(kind='corroborated')['total'],0)

    def test_multiline_order_task_binding_and_minimal_projection(self):
        self.publish(self.other,self.product)
        before={p:p.read_bytes() for p in (self.path,self.f.output,self.ledger)}
        result=self.read(kind='matched')
        self.assertEqual(set(result),{'state','start','end','coverage_end','total','offset','rows'})
        row,=result['rows']
        self.assertEqual(set(row),set('line_id order_no web_order_no sku goods_name spec qty ordered_at '
                                      'kind reason key source_ref'.split()))
        self.assertEqual((row['line_id'],row['key']),(self.product['line_id'],self.other['line_id']))
        self.assertIn('含税单价',row['reason'])
        for private in ('IN-001','测试供方','测试渠道','华东一仓','测试公司','测试员工'):
            self.assertNotIn(private,json.dumps(result,ensure_ascii=False))
        record=dict(id='T',feature='运营待办',action='核对订单',title='补证',day='2020-12-03',priority='优先',
                    code=row['key'],order_no=row['order_no'],source_ref=row['source_ref'])
        order_actions.validate_changes([record],[])
        with self.assertRaises(ValueError):
            order_actions.validate_changes([dict(record,code=row['line_id'])],[])
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        # Another product on the same order changed, so a stale task must fail.
        self.publish(dict(self.other,goods_name='修改商品'),self.product)
        with self.assertRaises(ValueError):
            order_actions.validate_changes([record],[])
        self.assertNotEqual(self.read(kind='matched')['rows'][0]['source_ref'],row['source_ref'])

    def test_unconfirmed_observations_only_on_bound_detail_rows(self):
        obs=evidence.receipt_observations
        if obs is None:
            # Source distributions intentionally exclude this reader.
            self.assertNotIn('receipt-observations.json',evidence.INPUTS)
            self.assertNotIn('movement',self.read()['rows'][0])
            with self.assertRaises(ValueError):
                self.read(kind='observed')
            return
        self.f.item[28]='8.00'
        self.f.build()
        self.f.publish()
        item=('IN-001','S-001','0001','件',2,400,800,400,800,'平台A','未计算')
        for invalid in ([item,item],[item[:5]+(401,)+item[6:]],[item[:-1]+('已计算',)],
                        [item[:1]+('OTHER',)+item[2:]],[item[:5]+(500,1000,500,1000)+item[9:]]):
            with self.assertRaises(ValueError):
                obs.publish(self.f.detail,self.root,invalid)
        self.assertEqual(obs.publish(self.f.detail,self.root,[item]),1)
        row,=self.read(kind='observed')['rows']
        self.assertEqual(row['movement']['cost'],400)
        self.assertEqual(row['movement']['taxed'],400)
        self.assertNotIn('supply',row)
        self.assertEqual(row['movement']['status'],'未计算')
        self.assertNotIn('S-001',(self.root/obs.FILE).read_text())
        self.publish(dict(self.product,goods_name='冲突品名'))
        self.assertEqual(self.read(kind='observed')['total'],0)
        self.publish(self.product)
        self.f.item[28]='0.00'
        self.f.build()
        self.f.publish()
        self.assertEqual(self.read(kind='observed')['total'],0)
        self.assertNotIn('movement',self.read()['rows'][0])

    def test_private_recheck_requires_both_original_and_query(self):
        obs=evidence.receipt_observations
        if obs is None:
            self.skipTest('developer reader excluded')
        self.f.item[28]='8.00'
        self.f.build()
        self.f.publish()
        obs.publish(self.f.detail,self.root,[('IN-001','S-001','0001','件',2,400,800,400,800,'平台A','未计算')])
        entry=dict(inouttypeName='采购入库',recId='1',goodsdocNo='IN-001',billNo='S-001',goodsNo='0001',
                   skuBarcode='00009',unitName='件',quantity=2,baceCurrencyCostPrice=4,baceCurrencyCostAmount=8,
                   baceCurrencyWithTaxPrice=4,baceCurrencyWithTaxAmount=8,
                   priceStatus=0,priceStatusName='否',costCalcStatus=1,financeBillStatus=1,
                   financeStatusName='未成本核算',settStatus=0,settStatusName='未结算',
                   detailSettStatus=0,detailSettStatusName='未结算',priceCheckedDate=None)
        api=self.root/'api.json'
        def send(rows,**other):
            api.write_text(json.dumps(dict(code=200,msg='操作成功',subCode='0250000004',result=dict(data=rows,**other))))
            return obs.verify_api(self.f.detail,api,self.root)
        for bad in [dict(goodsNo='0002'),dict(skuBarcode='9'),dict(billNo='S-002'),dict(baceCurrencyCostAmount=9),
                    dict(baceCurrencyWithTaxPrice='4.00001'),dict(unitName='组'),dict(quantity=1),dict(masked=True),
                    dict(priceStatus=False),dict(priceCheckedDate='2026-12-26'),dict(costCalcStatus=21),
                    dict(financeStatusName='已核算'),dict(detailSettStatus=1),dict(settStatusName='已结算')]:
            with self.assertRaises(ValueError):
                send([dict(entry,**bad)])
        for rows in ([],[entry,entry],[{k:v for k,v in entry.items() if k!='priceCheckedDate'}]):
            with self.assertRaises(ValueError):
                send(rows)
        with self.assertRaises(ValueError):
            send([entry],noPrivilegeItem=['quantity'])
        self.assertFalse((self.root/obs.RECHECK).exists())
        self.assertEqual(send([entry]),1)
        signature=self.root/obs.RECHECK
        self.assertNotIn('IN-001',signature.read_text())
        self.assertFalse(signature.stat().st_mode&0o077)
        data=(self.root/obs.FILE).read_bytes()
        self.assertTrue(obs._checked_at(self.root,data,1))
        self.assertIsNone(obs._checked_at(self.root,data+b' ',1))
        self.assertIsNone(obs._checked_at(self.root,data,2))
        self.assertEqual(self.read(kind='observed')['rows'][0]['movement']['status'],'未计算')

    def test_pagination_filters_and_no_rescan(self):
        def another(i,**changes):
            return line(i,ordered_at=self.product['ordered_at'],**changes)
        self.publish(self.product,another(3,gift=1),another(4,status='5010'),
                     *(another(i) for i in range(5,17)))
        with patch.object(receipts,'read',wraps=receipts.read) as scan:
            first=self.read()
            last=self.read(offset='10')
            self.assertEqual((first['total'],len(first['rows']),len(last['rows'])),(13,10,3))
            self.assertEqual(len({r['line_id'] for r in first['rows']+last['rows']}),13)
            self.assertEqual(self.read(kind='unmatched',offset='10')['total'],12)
            self.assertEqual(self.read(offset='20')['rows'],[])
            for q in ('s-001',' 00000000123456789001 ','０００１','洗面','120G'):
                self.assertEqual(self.read(q=q)['rows'][0]['line_id'],self.product['line_id'])
            self.assertEqual(self.read(q='测试供方')['total'],0)
            first['rows'][0]['reason']='changed'
            self.assertNotEqual(self.read()['rows'][0]['reason'],'changed')
            self.assertEqual(scan.call_count,1)
        for invalid in (dict(kind='other'),dict(offset='-10'),dict(offset='01'),dict(offset='1'),
                        dict(offset='600010'),dict(q='a\nb'),dict(q='X'*129),dict(limit='100')):
            with self.assertRaises(ValueError):
                self.read(**invalid)

    def test_classification_follows_purchasing_counters_after_replacement(self):
        for rows,kind,phrase in [
                ([self.product],'matched','已关联'),
                ([self.other],'unmatched','货号'),
                ([dict(self.product,barcode='9')],'conflicts','条码'),
                ([dict(self.product,warehouse_name='')],'conflicts','仓库'),
                ([self.product,dict(self.product,line_id=self.other['line_id'])],'ambiguous','重复')]:
            self.publish(*rows)
            result=self.read(kind=kind)
            aggregate=self.f.stats(*rows)
            self.assertEqual(result['total'],aggregate[kind])
            self.assertTrue(all(phrase in r['reason'] for r in result['rows']))
            self.assertNotIn('rows',aggregate)
        self.publish(self.product)
        self.f.build(items=[self.f.item,self.f.item])
        self.f.publish()
        self.assertIn('多行采购',self.read(kind='ambiguous')['rows'][0]['reason'])

    def test_no_cached_data_on_mismatch_or_corruption(self):
        self.assertEqual(self.read()['state'],'ready')
        with patch.dict(os.environ,ERP_JKY_ORDERS_FILE=str(self.path.with_name('other.sqlite3'))):
            self.assertEqual(self.read(),dict(state='unavailable'))
        with patch.dict(os.environ,ERP_FULL_SUITE='1'):
            with self.assertRaises(ValueError):
                self.read()
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("UPDATE erp_settings SET value='wrong'")
        self.assertEqual(self.read(),dict(state='unavailable'))
        with closing(sqlite3.connect(self.ledger)) as db,db:
            db.execute("UPDATE erp_settings SET value='acceptance-v1'")
        self.f.output.write_text('{}')
        self.assertEqual(self.read(),dict(state='invalid'))
        self.f.output.unlink()
        self.assertEqual(self.read(),dict(state='missing'))
        self.f.publish()
        def swap(*args,**kwargs):
            self.f.output.unlink()
            return {}
        with patch.object(evidence,'_receipt_page',side_effect=swap):
            self.assertEqual(self.read(),dict(state='unavailable'))

    def test_admin_gateway_only_and_separate_aggregate(self):
        api='/api/local-receipt-review'
        obs=evidence.receipt_observations
        if obs is not None:
            self.f.item[28]='8.00'
            self.f.build()
            self.f.publish()
            obs.publish(self.f.detail,self.root,[('IN-001','S-001','0001','件',2,400,800,400,800,'平台A','未计算')])
        with check._workspace(self.path) as (path,admin):
            sales=check.tools._user(admin,'sales')
            queue='/api/local-exceptions'
            with patch('qa.exception_queue._build',side_effect=AssertionError('forbidden scan')):
                self.assertEqual(TestClient().request(queue)['status'],403)
                sales(queue,expected=403)
                admin(queue,{},expected=403)
                admin(queue+'?kind=unknown',expected=400)
                admin(queue+'?offset=0&offset=10',expected=400)
                admin(queue+'?offset=11',expected=400)
            with patch.object(evidence,'_receipt_index',side_effect=AssertionError('forbidden scan')):
                self.assertEqual(TestClient().request(api)['status'],403)
                sales(api,expected=403)
                sales(api+'?kind=observed',expected=403)
                admin(api+'?kind=invalid',expected=400)
                admin(api+'?offset=0&offset=10',expected=400)
                admin(api,{},expected=403)
            target=path.parent/'local-assistant-acceptance'/'local.sqlite3'
            target.parent.mkdir(mode=0o700)
            target.touch(mode=0o600)
            with closing(check.server.connect()) as db,closing(sqlite3.connect(target)) as copy:
                db.backup(copy)
                copy.execute('PRAGMA journal_mode=DELETE')
            with patch.dict(os.environ,ERP_DB=str(target)):
                response=admin(api+'?kind=matched&offset=0&q=0001')
                self.assertEqual(response['total'],1)
                report=admin('/api/local-finance-evidence')
                self.assertEqual(report['pending_receipts']['matched'],1)
                if obs is None:
                    self.assertNotIn('observations',report)
                    admin(api+'?kind=observed',expected=400)
                else:
                    self.assertEqual(report['observations']['matched'],1)
                    sample,=admin(api+'?kind=observed')['rows']
                    self.assertEqual(sample['movement']['taxed'],400)
                    self.assertNotIn('supply',sample)
                self.assertNotIn(self.product['line_id'],json.dumps(report))
                self.assertNotIn(response['rows'][0]['source_ref'],json.dumps(report))


if __name__=='__main__':
    unittest.main()
