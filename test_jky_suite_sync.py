"""Offline synthetic checks of the production collector and its private mirror."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import jky_suite_sync as sync
from qa import local_match
import test_jky_settlement as ledger
import test_inventory_catalog as stock


class ReadOnlyJobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root/'settlement.json'
        self.dest = self.root/'settlements-month.json'
        self.finance = self.root/'finance-history.json'
        self.catalog = self.root/'catalog.json'
        for p in (patch.object(sync.finance, '_now', return_value=ledger.NOW),
                  patch('socket.socket.connect', side_effect=AssertionError('offline only'))):
            p.start()
            self.addCleanup(p.stop)

    def ledger_scope(self, company='11'):
        report = dict(format=sync.finance.LIVE,scope=dict(ledger.CONFIG,companyId=company),
                      attempted_at=ledger.NOW.strftime(sync.finance.TIME),
                      failures=dict.fromkeys(sync.finance.KINDS,'pending'),sources={})
        sync.finance._write(self.finance,lambda _:report,mode=0o600)

    def populate(self):
        active = ledger.listen(ledger.response([ledger.document()]))
        def fetch(method, params):
            if params['gmtCreatedBegin'].startswith('2026-01-05') and params['hasQueryHistory']:
                return ledger.response([ledger.document('S2','JY02',gmtCreate='2026-01-07 00:00:00')])
            return active(method,params)
        self.assertEqual(sync.update_settlement(self.source,ledger.CONFIG,fetch,20),2)

    def test_monthly_projection_is_private_compatible_and_cached(self):
        self.populate()
        self.ledger_scope()
        self.assertEqual(self.source.stat().st_mode & 0o777,0o640)
        self.assertNotIn('must-discard',self.source.read_text())
        self.assertTrue(sync.mirror_settlement(self.source,self.dest,self.finance))
        self.assertEqual(self.dest.stat().st_mode & 0o777,0o600)
        view = local_match._settlements(self.root)
        self.assertEqual(view['start'],'2026-01-16 00:00:00')
        self.assertEqual([r['settle_no'] for r in view['rows']],['S1'])
        stamp = sync._stamp(self.dest)
        sync._last = None  # Separate scheduler process, identical content.
        self.assertFalse(sync.mirror_settlement(self.source,self.dest,self.finance))
        with patch.object(sync,'_read',side_effect=AssertionError('cached')):
            self.assertFalse(sync.mirror_settlement(self.source,self.dest,self.finance))
        self.assertEqual(sync._stamp(self.dest),stamp)

    def test_wrong_scope_invalid_json_or_symlink_cannot_replace_projection(self):
        self.populate()
        self.ledger_scope()
        sync.mirror_settlement(self.source,self.dest,self.finance)
        stamp = sync._stamp(self.dest)
        self.ledger_scope('22')
        with self.assertRaises(ValueError):
            sync.mirror_settlement(self.source,self.dest,self.finance)
        self.ledger_scope()
        self.source.write_text('{"rows":[],"rows":[]}')
        with self.assertRaises(ValueError):
            sync.mirror_settlement(self.source,self.dest,self.finance)
        self.source.unlink()
        self.source.symlink_to(self.finance)
        with self.assertRaises(ValueError):
            sync.mirror_settlement(self.source,self.dest,self.finance)
        self.assertEqual(sync._stamp(self.dest),stamp)

    def test_timeout_missing_rows_and_budget_exhaustion_preserve_previous(self):
        self.populate()
        previous = sync._stamp(self.source)
        for fetch in (Mock(side_effect=TimeoutError()),
                      ledger.listen(ledger.response([])),
                      ledger.listen(ledger.response([ledger.document()],hasMore=True,scrollId='1'),
                                    ledger.response([ledger.document('S3')]))):
            with self.assertRaises(ValueError):
                sync.update_settlement(self.source,ledger.CONFIG,fetch,12)
            self.assertLessEqual(fetch.call_count,12)
            self.assertEqual(sync._stamp(self.source),previous)
        self.assertEqual(list(self.root.iterdir()),[self.source])

    def test_inventory_updates_validated_rows_and_keeps_last_good_snapshot(self):
        sync.reports.publish(self.catalog,stock.seed(2),group_read=True)
        def fetch(params):
            sync.api._check_scope(sync.api.STOCK,params)
            if 'skuBarcode' in params:
                return stock.response([stock.item(i,qty=3,lockedQuantity=0) for i in (0,1)])
            return stock.response([])
        self.assertEqual(sync.update_stock(self.catalog,fetch),'complete')
        self.assertEqual(self.catalog.stat().st_mode & 0o777,0o640)
        self.assertNotIn('excluded',self.catalog.read_text())
        self.assertEqual([r['useQuantity'] for r in sync.reports.load_report(self.catalog)['rows']],[3,3])
        stamp = sync._stamp(self.catalog)
        with self.assertRaises(OSError):
            sync.update_stock(self.catalog,Mock(side_effect=[stock.response([]),TimeoutError()]))
        with self.assertRaises(ValueError):
            sync.update_stock(self.catalog,Mock(return_value={'code':401}))
        self.assertEqual(sync._stamp(self.catalog),stamp)

    def test_new_stock_limit_checks_anchors_then_completes_five_hot_batches(self):
        catalog = self.catalog
        sync.reports.publish(catalog,stock.seed(1),group_read=True)
        before = sync._stamp(catalog)
        pending = catalog.with_name('.catalog.json.pending')
        def api_page(method,params,app,timeout):
            self.assertEqual(method,sync.api.STOCK)
            sync.api._check_scope(method,params)
            if 'skuBarcode' in params:
                indexes=[int(code) for code in params['skuBarcode'].split(',')]
            else:
                offset=params['pageIndex']*params['pageSize']
                indexes=range(offset,min(offset+params['pageSize'],701))
            return stock.response([stock.item(i,qty=1,lockedQuantity=0) for i in indexes])
        args=SimpleNamespace(kind='stock',until='2026-02-15 12:00:00',
                             output=catalog,config=None,max_calls=None)
        with patch.object(sync,'_read',return_value={'test':True}), \
                patch.dict(os.environ,CREDENTIALS_DIRECTORY=str(self.root)), \
                patch.object(sync.api,'call',side_effect=api_page) as gateway:
            with self.assertRaises(sync.inventory.Pending):
                sync.run(args)
            self.assertEqual([call.args[1]['pageIndex'] for call in gateway.call_args_list],list(range(5)))
            self.assertEqual(sync._stamp(catalog),before)
            self.assertEqual(pending.stat().st_mode & 0o777,0o600)
            self.assertEqual(len(json.loads(pending.read_text())['rows']),500)
            gateway.reset_mock()
            self.assertEqual(sync.run(args),'partial')
            params=[c.args[1] for c in gateway.call_args_list]
            self.assertEqual([p['pageIndex'] for p in params if 'skuBarcode' not in p],[0,4,5,6,7])
            self.assertEqual(sum('skuBarcode' in p for p in params),5)
            self.assertEqual(gateway.call_count,10)
            self.assertFalse(pending.exists())
            self.assertEqual(len(sync.reports.load_report(catalog)['rows']),701)

    def test_stock_gateway_cannot_overrun_even_if_page_budget_is_bypassed(self):
        args=SimpleNamespace(kind='stock',until='2026-02-15 12:00:00',
                             output=self.catalog,config=None,max_calls=None)
        def repeat(path,fetch):
            for i in range(11):
                try:
                    fetch(dict(skuBarcode='00001',pageIndex=0,pageSize=100))
                except OSError:
                    pass
        with patch.object(sync,'_read',return_value={'test':True}), \
                patch.dict(os.environ,CREDENTIALS_DIRECTORY=str(self.root)), \
                patch.object(sync,'update_stock',side_effect=repeat), \
                patch.object(sync.api,'call',side_effect=TimeoutError()) as gateway:
            with self.assertRaises(ValueError):
                sync.run(args)
            self.assertEqual(gateway.call_count,10)

    def test_explicit_inventory_limit_never_increases_original_budget(self):
        fetch=Mock()
        for limit in (0,-1,True,1.5,21):
            with self.assertRaises(ValueError):
                sync.inventory.refresh(stock.seed(1),fetch,page_limit=limit)
        fetch.assert_not_called()

    def test_uninitialized_expired_or_invalid_budget_never_call_gateway(self):
        args = SimpleNamespace(kind='stock',until='2026-02-14 23:59:59',
                               output=self.catalog,config=None,max_calls=None)
        with patch.object(sync.api,'call') as caller:
            self.assertEqual(sync.run(args),'expired')
            args.until='2026-02-15 12:00:00'
            with self.assertRaises(FileNotFoundError):
                sync.run(args)
            for limit in (0,11,21):
                with self.assertRaises(ValueError):
                    sync.update_settlement(self.source,ledger.CONFIG,caller,limit)
            caller.assert_not_called()

    def test_service_credential_and_methods_are_explicit(self):
        self.ledger_scope()
        credential=self.root/'app.json'
        config=self.root/'scope.json'
        for path,doc in ((credential,{'test':True}),(config,ledger.CONFIG)):
            path.write_text(json.dumps(doc))
            path.chmod(0o600)
        def call(method,params,app,timeout):
            self.assertEqual(app,{'test':True})
            self.assertEqual(method,sync.api.SETTLEMENT)
            sync.api._check_scope(method,params)
            return ledger.response([])
        args = SimpleNamespace(kind='settlement',until='2026-02-15 12:00:00',
                               output=self.source,config=config,max_calls=20)
        with patch.dict(os.environ,CREDENTIALS_DIRECTORY=str(self.root)), \
                patch.object(sync.api,'call',side_effect=call) as caller:
            self.assertEqual(sync.run(args),0)
            self.assertEqual(caller.call_count,12)
            credential.chmod(0o644)
            with self.assertRaises(ValueError):
                sync.run(args)
            self.assertEqual(caller.call_count,12)


class FinanceLinks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/'finance.json'
        self.links=self.root/'finance-links.json'
        self.rows=[self.bill(1,'JY-01')]
        self.masked=False
        self.requests=0
        clock=patch.object(sync.finance,'_now',return_value=ledger.NOW)
        self.now=clock.start()
        self.addCleanup(clock.stop)

    @staticmethod
    def bill(index,number):
        return dict(companyId='11',companyName='测试公司',unitName='测试单位',billNum='XS'+str(index),
                    billId=str(index),billSource='18',billType=40,sourceBillNum=number,
                    createDate='2026-02-02 05:00:00',billDate='2026-02-02 05:00:00',
                    trValue='15.70',fcCode='CNY',contact='omitted',note='omitted')

    def fetch(self,method,params):
        self.requests+=1
        sales=method==sync.finance.METHODS['sales']
        rows=self.rows if sales else []
        size=params['pageSize']
        start=params['pageIndex']*size
        return dict(code=200,result=dict(data=rows[start:start+size],totalResults=len(rows),
                                         noPrivilegeItem=['sourceBillNum'] if sales and self.masked else []))

    def update(self):
        return sync.finance.refresh_current(self.source,ledger.CONFIG,self.fetch,links_output=self.links)

    def load_mirror(self):
        from qa import local_jky_finance as local
        mirror=self.root/'suite'
        mirror.mkdir(mode=0o700,exist_ok=True)
        for path,name in ((self.source,local.HISTORY),(self.links,local.LINKS)):
            dest=mirror/name
            dest.write_bytes(path.read_bytes())
            dest.chmod(0o600)
        return local.load_links(mirror)

    def test_link_projection_single_reference_privacy_and_scope(self):
        self.rows.extend(self.bill(i,n) for i,n in enumerate(('A,B',None,'',123,'A B','A'*121),start=2))
        self.assertEqual(self.update()['sales'],len(self.rows))
        self.assertEqual(self.links.stat().st_mode & 0o777,0o640)
        data=json.loads(self.links.read_text())
        self.assertEqual(set(data),{'sales_digest','rows'})
        self.assertNotIn('omitted',self.links.read_text())
        self.assertNotIn('JY-01',self.source.read_text())
        self.assertEqual(self.load_mirror(),[dict(bill_no='XS1',source_bill_no='JY-01')])
        doc=sync.finance._load(self.source)
        doc['scope']['companyId']='22'
        sync.finance._write(self.source,lambda _:doc)
        self.assertEqual(self.load_mirror(),[])

    def test_failed_or_masked_source_never_publishes_new_links(self):
        self.update()
        stamp=sync._stamp(self.links)
        self.rows[0]['companyId']='22'
        self.assertEqual(self.update()['sales'],'validation')
        self.assertEqual(sync._stamp(self.links),stamp)
        self.assertEqual(self.load_mirror(),[])
        self.rows=[self.bill(2,'JY-02')]
        self.masked=True
        self.update()
        self.assertEqual(sync._stamp(self.links),stamp)
        self.assertEqual(self.load_mirror(),[])

    def test_confirmed_new_pages_bind_only_to_full_current_sales(self):
        self.rows=[self.bill(i,'JY-'+str(i)) for i in range(1,54)]
        self.assertEqual(self.update()['sales'],53)
        self.assertEqual(len(self.load_mirror()),53)
        self.assertEqual(self.requests,5)
        self.rows[1]['billNum']='XS1'
        self.assertEqual(self.update()['sales'],'validation')
        self.assertEqual(self.load_mirror(),[])

    def test_checkpointed_sales_replace_old_links_only_after_full_batch(self):
        self.update()
        previous=self.links.read_bytes()
        self.rows=[self.bill(i,'JY-'+str(i)) for i in range(1,1252)]
        self.requests=0
        self.assertEqual(self.update()['sales'],'pending')
        self.assertLessEqual(self.requests,20)
        self.assertEqual(self.links.read_bytes(),previous)
        self.assertNotIn('JY-',(self.root/'.finance.json.pending').read_text())
        stage=self.root/'.finance.json.pending.links'
        self.assertEqual(stage.stat().st_mode & 0o777,0o600)
        self.assertNotIn('omitted',stage.read_text())
        self.requests=0
        self.assertEqual(self.update()['sales'],1251)
        self.assertLessEqual(self.requests,20)
        self.assertFalse(stage.exists())
        self.assertEqual(self.load_mirror(),[dict(bill_no='XS'+str(i),source_bill_no='JY-'+str(i))
                                             for i in range(1,1252)])

    def test_reference_drift_on_resume_rejects_entire_projection(self):
        self.rows=[self.bill(i,'JY-'+str(i)) for i in range(1,1052)]
        self.assertEqual(self.update()['sales'],'pending')
        self.rows[0]['sourceBillNum']='CHANGED'
        self.assertEqual(self.update()['sales'],'validation')
        self.assertFalse(self.links.exists())

    def test_mask_survives_multiple_checkpoints(self):
        self.rows=[self.bill(i,'JY-'+str(i)) for i in range(1,2252)]
        self.rows[200]['desensitizationItem']=['sourceBillNum']
        self.assertEqual(self.update()['sales'],'pending')
        self.assertNotIn('JY-',(self.root/'.finance.json.pending.links').read_text())
        self.assertEqual(self.update()['sales'],'pending')
        self.assertEqual(self.update()['sales'],2251)
        self.assertFalse(self.links.exists())

    def test_missing_stage_restarts_without_partial_links(self):
        self.rows=[self.bill(i,'JY-'+str(i)) for i in range(1,1052)]
        self.assertEqual(self.update()['sales'],'pending')
        (self.root/'.finance.json.pending.links').unlink()
        self.assertEqual(self.update()['sales'],'pending')
        self.assertFalse(self.links.exists())
        self.assertEqual(self.update()['sales'],1051)
        self.assertEqual(len(self.load_mirror()),1051)

    def test_changed_stage_cannot_supply_evidence(self):
        self.rows=[self.bill(i,'JY-'+str(i)) for i in range(1,1052)]
        self.assertEqual(self.update()['sales'],'pending')
        stage=self.root/'.finance.json.pending.links'
        stage.write_text(stage.read_text().replace('JY-200','OTHER'))
        self.assertEqual(self.update()['sales'],'validation')
        self.assertFalse(self.links.exists())

    def test_unsafe_path_is_rejected_before_collecting(self):
        for target in (self.source,self.root/'app.json',self.root.parent/'finance-links.json'):
            with self.assertRaises(ValueError):
                sync.finance.refresh_current(self.source,ledger.CONFIG,self.fetch,links_output=target)
        self.links.symlink_to(self.source)
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.requests,0)
        self.assertFalse(self.source.exists())


if __name__ == '__main__':
    unittest.main()
