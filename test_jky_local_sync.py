import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from qa import jky_budget as meter, local_sync as sync, history_excel as excel
from test_local_sales_export import sample

class Sync(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)

    def test_atomic(self):
        meter.budget(self.root,action='sync',floor=178)
        def call(_):
            try:
                meter.budget(self.root,action='reserve',history=True)
                return 1
            except meter.Exhausted:return 0
        with ThreadPoolExecutor(4) as pool:self.assertEqual(sum(pool.map(call,range(8))),2)
        self.assertEqual(meter.budget(self.root)['available'],90)
        self.assertEqual(meter.budget(self.root,action='sync',floor=240)['state'],'预警')
        self.assertEqual(meter.budget(self.root,action='sync',floor=1)['known'],240)
        with self.assertRaises(meter.Exhausted):
            meter.check(self.root,dict(subCode='0130020806'),meter.today())
        with patch('subprocess.run') as run,self.assertRaises(meter.Exhausted):
            sync.refresh(self.root,'stock')
        run.assert_not_called()
        self.assertEqual(meter.budget(self.root,day='2099-01-01')['history'],180)

    def test_excel(self):
        f=self.root/'test.xlsx'
        d=dt.date(2025,2,1)
        sample(f,{})
        with self.assertRaises(ValueError):excel.ingest(f,d,d,1,self.root)
        sample(f,{'下单时间':str(d)+' 01:00:00'})
        with self.assertRaises(ValueError):excel.ingest(f,d,d,2,self.root)
        self.assertEqual(excel.ingest(f,d,d,1,self.root)['days'],1)
        self.assertEqual(excel.ingest(f,d,d,1,self.root)['days'],0)
        self.assertNotIn('private',(self.root/'sales-history'/(str(d)+'-web.json')).read_text())

    def test_stock(self):
        r=dict(goodsNo='sku',ownerId='1',ownerName='A',warehouseId='2',warehouseName='A',quantityId='4',skuId='3',useQuantity=3,unitName='件')
        sync.store(self.root,'stock.json',dict(end='2025-01-01 00:00:00',rows=[r,dict(r,skuId='6',quantityId='7')]))
        def page(n):
            return lambda p:dict(code=200,result=dict(data=dict(totalResults=n,goodsStockQuantity=[dict(r,useQuantity=9)])))
        path=self.root/'stock.json'
        before=path.read_bytes()
        with self.assertRaises(ValueError):sync.stock_delta(self.root,page(2))
        self.assertEqual(before,path.read_bytes())
        self.assertEqual(sync.stock_delta(self.root,page(1)),1)
        self.assertEqual([x['useQuantity'] for x in json.loads(path.read_text())['rows']],[9,3])

    def test_ranges(self):
        dates=[str(dt.date(2026,7,1)+dt.timedelta(days=i)) for i in range(60) if i!=1]
        result=sync.ranges(dates)
        self.assertEqual(result[0],['2026-07-01']*2)
        self.assertEqual(len(result),3)


class FinanceWindow(TestCase):
    left='2026-11-25'
    right='2026-12-25'
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.fake('qa.local_sync.fin._now',return_value=dt.datetime(2026,12,26,12))
        self.connection=self.fake('qa.local_sync.http.client.HTTPSConnection')
        self.key=self.fake('qa.local_sync.subprocess.run')
        self.key.return_value.stdout=b'{"fake":"NEVER_PRINT"}'
        self.fake('qa.local_sync.time.sleep')
        self.read=self.fake('qa.local_sync.api.call',side_effect=self.reply)
        self.fake('qa.local_sync.ROOT',self.root)
        self.simulate=''
        self.config=dict(companyId='11',**sync.finance.SOURCES)
        self.snapshot=dict(format=sync.fin.LIVE,scope=self.config,attempted_at='2026-12-24 21:38:55',
            sources=dict(sales=dict(start='2026-11-25 00:00:00',end='2026-12-24 21:36:44',
                observed_at='2026-12-24 21:38:54',rows=[])),
            failures=dict.fromkeys(sync.fin.KINDS-{'sales'},'pending'))
        sync.fin._write(self.root/sync.finance.HISTORY,lambda _:self.snapshot,mode=0o600)

    def fake(self,target,*a,**kwargs):
        p=patch(target,*a,**kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def run_window(self):
        return sync.finance_window(self.root,self.left,self.right)

    def reply(self,method,p,app,timeout):
        self.assertEqual(sync.api._meter.get(),(meter,self.root))
        self.assertEqual('NEVER_PRINT',app['fake'])
        sync.api._check_scope(method,p)
        if method==sync.api.COMPANIES:
            return dict(code=200,result=dict(data=[dict(companyId='11')],total=1))
        if method==sync.api.SETTLEMENT:
            rows=[]
            if p['gmtCreatedBegin'].startswith(self.left) and p['hasQueryHistory']==0:
                rows=[dict(tradeNo='Trade',tradeSettleOrder=dict(companyId='11',
                    settleNo='Settlement',settleStatus=2010,gmtCreate=p['gmtCreatedBegin'],
                    settleFee=20,chargeCurrencyCode='CNY'))]
            return dict(code=200,result=dict(data=dict(tradeSettleOrderDtoList=rows,
                        total=len(rows)+int(self.simulate=='partial'))))
        self.assertEqual(method,sync.fin.METHODS['sales'])
        self.assertEqual(p['startCreateDate'],self.left+' 00:00:00')
        self.assertEqual(p['endCreateDate'],self.right+' 23:59:59')
        sales=[dict(companyId='11',companyName='模拟公司',billId='123',billNum='Bill',
                    sourceBillNum='Other' if self.simulate=='orphan' else 'Settlement',
                    unitName='模拟单位',billDate=p['startCreateDate'],billSource='18',
                    billType=44 if self.simulate=='wrong_direction' else 40,
                    createDate=p['startCreateDate'],trValue=20,wfSign=0,fcCode='CNY')]
        if self.simulate=='empty':sales.clear()
        if self.simulate=='masked':sales[0]['noPrivilegeItem']=['trValue']
        return dict(code=200,result=dict(data=sales,total=len(sales),hasNext=self.simulate=='more'))

    def test_success_and_preserve_previous_evidence(self):
        result=self.run_window()
        self.assertTrue(result['published'])
        self.assertEqual((result['calls'],result['linked_orders']),(11,1))
        self.assertEqual(self.connection.return_value.connect.call_count,1)
        self.assertEqual(self.key.call_count,1)
        self.assertIsNone(sync.api._meter.get())
        _,orders,bills=sync.local_match._evidence(self.root)
        self.assertEqual(orders['Trade'][0]['amount_cents'],2000)
        self.assertEqual(bills['Settlement'][0]['bill_no'],'Bill')
        for path in self.root.glob('*.json'):
            self.assertEqual(0,path.stat().st_mode&0o077)
            self.assertNotIn('NEVER_PRINT',path.read_text())
        before=sync._window_files(self.root)
        with self.assertRaises(sync.WindowStop):self.run_window()
        self.assertEqual(sync._window_files(self.root),before)
        self.assertEqual(self.key.call_count,1)

    def test_missing_scope_uses_company_lookup(self):
        (self.root/sync.finance.HISTORY).unlink()
        self.assertEqual(self.run_window()['calls'],12)
        self.assertEqual(self.read.call_args_list[0].args[0],sync.api.COMPANIES)

    def test_date_budget_and_network_before_key(self):
        for bad in ('2026-11-24','2026-12-26','2026-12-32','2026-12-24 00:00:00'):
            with self.assertRaises(sync.WindowStop):sync.finance_window(self.root,bad,self.right)
        self.connection.assert_not_called()
        self.connection.return_value.connect.side_effect=OSError('NEVER_PRINT')
        with self.assertRaisesRegex(sync.WindowStop,'网络'):self.run_window()
        meter.budget(self.root,action='sync',floor=260)
        with self.assertRaisesRegex(sync.WindowStop,'预算'):self.run_window()
        self.assertEqual(self.connection.call_count,1)
        self.key.assert_not_called()
        self.read.assert_not_called()

    def test_empty_uncertain_and_incomplete_leave_old_bytes(self):
        before=(self.root/sync.finance.HISTORY).read_bytes()
        for case in ['partial','masked','more','empty','orphan','wrong_direction']:
            self.simulate=case
            with self.subTest(case=case):
                if case in ('partial','masked','more'):
                    with self.assertRaises((ValueError,sync.WindowStop)):self.run_window()
                else:
                    self.assertFalse(self.run_window()['published'])
                self.assertEqual((self.root/sync.finance.HISTORY).read_bytes(),before)
                self.assertFalse((self.root/sync.finance.LINKS).exists())
                self.assertFalse((self.root/sync.finance.SETTLEMENTS).exists())
                self.assertFalse(list(self.root.glob('.finance-window-*')))

    def test_rollback_incomplete_publication(self):
        original=sync.os.replace
        def fail_sales(src,dst):
            if dst==self.root/sync.finance.HISTORY:raise OSError()
            return original(src,dst)
        self.fake('qa.local_sync.os.replace',side_effect=fail_sales)
        before=sync._window_files(self.root)
        with self.assertRaises(OSError):self.run_window()
        self.assertEqual(sync._window_files(self.root),before)

    def test_cli_sanitizes_network_and_api_errors(self):
        import io
        from contextlib import redirect_stderr
        self.fake('sys.argv',['local_sync','finance-window','--start',self.left,'--end',self.right])
        self.fake('qa.local_sync.os.environ',{})
        self.read.side_effect=OSError('NEVER_PRINT')
        err=io.StringIO()
        with redirect_stderr(err),self.assertRaises(SystemExit):sync.main()
        self.assertNotIn('NEVER_PRINT',err.getvalue())
        self.assertIn('失败',err.getvalue())
