"""Compact financial journal, access and posted values across separate sessions."""
import unittest
import test_sales_finance as fixture
import ads

ROUTE='/api/finance-control'
DAY='2026-12-01'


class Funds(unittest.TestCase):
    def setUp(self):
        self.f=f=fixture.SalesFinance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        with f.db:
            ads.account(f.db,dict(account_id='A',wallet_id='W',client='甲',start_date=DAY))
            f.db.execute("INSERT INTO ad_clients(client) VALUES('乙')")
        self.admin,self.maker=f.admin,f.fin
        self.admin.call(ROUTE,dict(action='enable',reason='内控'))

    def submit(self,kind,amount,expected=200,**values):
        data=dict(action='funds',day=DAY,client='甲',proof='回单档案',kind=kind,amount=amount,confirmed=True)
        return self.maker.call(ROUTE,dict(data,**values),expected=expected)

    def review(self,submitted,expected=200,who=None,action='approve'):
        rid=submitted['pending_approval']
        doc=self.admin.call(ROUTE+'?id='+str(rid))
        self.assertEqual(doc['payload']['_funds_proof'],'回单档案')
        return (who or self.admin).call(ROUTE,dict(id=rid,version=doc['version'],action=action,reason='核对'),expected=expected)

    def test_ledger(self):
        opts=self.maker.call(ROUTE+'?view=funds')
        self.assertTrue(opts['dual'] and opts['reviewer'])
        credit=dict(expected_version=0,reason='合同')
        req=self.submit('credit',10000,**credit)
        self.assertTrue(self.submit('credit',10000,**credit)['duplicate'])
        self.review(req,400,self.maker)
        loan=dict(ref='D-1',due=DAY,owner='销售',account_id='A')
        self.submit('advance',10000,400,**loan)
        self.review(req)
        self.submit('advance',10001,400,**loan)
        self.review(self.submit('advance',10000,**loan))
        self.submit('repay',10001,400,ref='R1',advance_ref='D-1')
        self.submit('repay',100,400,ref='R1',advance_ref='D-1',client='乙')
        self.review(self.submit('repay',3200,ref='R1',advance_ref='D-1'))
        self.submit('deposit',123,400,ref='ｒ1')
        self.review(self.submit('deposit',8000,ref='R2'))
        application=dict(ref='P1',deposit_ref='R2',target='D-1')
        self.submit('apply',6801,400,**application)
        self.review(self.submit('apply',6800,**application))
        row=self.maker.call('/api/ads/advances?date='+DAY)['rows'][0]
        self.assertEqual((row['amount'],row['paid'],row['remaining']),(10000,10000,0))
        self.assertEqual(self.admin.call('/api/ads/deposits?date='+DAY)['rows'][0]['remaining'],1200)
        self.assertEqual(next(r for r in self.maker.call('/api/credit?date='+DAY)['rows'] if r['client']=='甲')['available_cents'],10000)

    def test_duplicate_bank_ref_across_journals(self):
        import prepayments
        for bad in ['A BC','A\u200bBC','AB\ufe0fC','123'*27]:
            self.submit('deposit',100,400,ref=bad)
        self.submit('deposit',100,400,ref='ABC',proof='\u200b')
        self.review(self.submit('deposit',100,ref='ABC'))
        self.submit('deposit',100,400,ref='ａＢＣ')
        with self.assertRaisesRegex(ValueError,'重复'):
            prepayments.guard_collection_ref(self.f.db,'abc')
        # Exact replay from a legacy caller is idempotent.
        data=dict(client='甲',amount=100,ref='ABC',received_on=DAY)
        self.assertTrue(prepayments.register(self.f.db,data)['duplicate'])
        with self.assertRaises(ValueError):
            ads.repay(self.f.db,dict(ref='AbC',date=DAY,advance_ref='L1',amount=100))

    def test_old_pending_must_be_rejected(self):
        import finance_control as fc
        for path in fc.FUNDS_ROUTES - {'/api/credit'}:
            with self.f.db as db:
                uid=db.execute("SELECT id FROM erp_users WHERE name='employee4'").fetchone()[0]
                who=dict(id=uid,name='employee4',role='finance')
                rid=fc.submit(db,path,dict(ref='LOAN',client='甲',date=DAY,due=DAY,amount=50000),who)['pending_approval']
            review=dict(action='approve',reason='已核对',id=rid)
            self.admin.call(ROUTE,review,expected=400)
            review['version']=self.admin.call(ROUTE+'?id='+str(rid))['version']
            self.admin.call(ROUTE,review,expected=400)
            self.admin.call(ROUTE,dict(review,action='reject'))
        self.assertFalse(self.f.db.execute("SELECT 1 FROM ad_advances").fetchall())

    def test_legacy_journals_require_finance(self):
        import compact_finance_guard as guard
        import finance_control as fc
        for route in guard.JOURNALS:
            self.f.editor.call(route,{},expected=403)
        for kind in guard.IMPORTS:
            self.f.editor.call('/api/jobs/import',dict(kind=kind,text=''),expected=403)
        with self.f.db as db:
            uid=db.execute("SELECT id FROM erp_users WHERE name='employee4'").fetchone()[0]
            who=dict(id=uid,name='employee4',role='finance')
            rid=fc.submit(db,'/api/trade/payments',dict(ref='LEGACY'),who)['pending_approval']
            db.execute("DELETE FROM erp_job_roles WHERE user_id=?",(uid,))
        doc=self.admin.call(ROUTE+'?id='+str(rid))
        self.admin.call(ROUTE,dict(action='approve',reason='核对',id=rid,version=doc['version']),expected=400)
        self.assertFalse(self.f.db.execute("SELECT 1 FROM tr_vouchers").fetchall())

    def test_restore_posted_funds(self):
        import dbtools, io, os, sqlite3
        from contextlib import closing
        from pathlib import Path
        self.review(self.submit('deposit',8000,ref='RESTORE'))
        path=Path(os.environ['ERP_DB'])
        target=path.with_name('checked.sqlite')
        stream=io.BytesIO()
        dbtools.backup(path,stream)
        stream.seek(0)
        dbtools.restore(stream,target)
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM erp_sessions').fetchone()[0],0)
            self.assertEqual(db.execute('pragma integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute("SELECT amount FROM customer_deposits WHERE ref='RESTORE'").fetchone()[0],8000)
            self.assertEqual(db.execute('SELECT count(*) FROM fin_requests').fetchone()[0],1)
            self.assertFalse(db.execute('pragma foreign_key_check').fetchall())

    def test_permission_and_race(self):
        for who in (self.f.preview,self.f.ops,self.f.editor):
            who.call(ROUTE+'?view=funds',expected=403)
            who.call(ROUTE,{'action':'funds'},expected=403)
        self.admin.call(ROUTE,use_csrf=False,expected=403)
        self.admin.call('/api/ads/advances',{},expected=403)
        self.admin.call(ROUTE,dict(_funds_proof='bad'),expected=400)
        self.submit('deposit',100,400,ref='x',proof='')
        self.submit('deposit',100,400,ref='x',day='2199-01-01')
        a=self.submit('deposit',100,ref='x')
        self.submit('repay',100,400,ref='X',advance_ref='a')
        self.review(a,action='reject')
        self.assertFalse(self.admin.call('/api/ads/deposits')['rows'])
        b=self.submit('deposit',100,ref='x')
        with self.f.db:
            self.f.db.execute("UPDATE fin_control SET closed_through=?",(DAY,))
        self.review(b,409)
        self.assertFalse(self.admin.call('/api/ads/deposits')['rows'])

    def test_platform_confirmation_requires_policy_proof_and_recheck(self):
        from datetime import timedelta
        start = ads.today().replace(day=1) - timedelta(days=1)
        day = start.isoformat()
        key = '/api/agency-statements?client=%E4%B8%99&month='+day[:7]
        with self.f.db:
            ads.account(self.f.db,dict(account_id='AG',wallet_id='W3',client='丙',start_date=day))
            ads.spend_row(self.f.db,dict(account_id='AG',date=day,spend=10000,eligible=10000))
            ads.add_policy(self.f.db,dict(policy_id='P',client='丙',name='本地政策',mode='flat',
                layer='agency',start_date=day[:7]+'-01',end_date=day,tiers=[dict(min=0,bps=100)]))
        doc=self.maker.call(key)
        p=doc['statement']['rebates']['rows'][0]
        data=dict(client='丙',month=day[:7],period=p['period'],policy_id='P',day=day,reason='确认账单',
                  expected_version=0,statement_hash=doc['digest'])
        self.f.preview.call(key,expected=403)
        self.maker.call(key,use_csrf=False,expected=403)
        self.submit('rebate',90,400,**dict(data,statement_hash='stale'))
        self.submit('rebate',90,400,**dict(data,policy_id='X'))
        req=self.submit('rebate',90,**data)
        self.assertIsNone(self.admin.call(key)['statement']['rebates']['agency']['amount'])
        self.review(req)
        result=self.admin.call(key)
        self.assertEqual(result['statement']['rebates']['agency']['amount'],90)
        self.submit('rebate',120,400,**data)
        self.review(self.submit('rebate',120,**dict(data,expected_version=1,statement_hash=result['digest'])))
        self.assertEqual(self.admin.call(key)['statement']['rebates']['agency']['amount'],120)

    def test_customer_settlement_side_dual_review_and_signed_spread(self):
        from datetime import timedelta
        day = (ads.today().replace(day=1) - timedelta(days=1)).isoformat()
        key = '/api/agency-statements?client=%E4%B8%99&month='+day[:7]
        with self.f.db:
            ads.account(self.f.db,dict(account_id='AG',wallet_id='W3',client='丙',start_date=day))
            ads.spend_row(self.f.db,dict(account_id='AG',date=day,spend=10000,eligible=10000))
            for layer in ('customer','agency'):
                ads.add_policy(self.f.db,dict(policy_id=layer,client='丙',name='政策'+layer,mode='flat',
                    layer=layer,start_date=day[:7]+'-01',end_date=day,tiers=[dict(min=0,bps=100)]))
        def args(doc,layer):
            p=next(x for x in doc['statement']['rebates']['rows'] if x['layer']==layer)
            return dict(client='丙',month=day[:7],period=p['period'],policy_id=p['policy_id'],day=day,
                        reason='核对实结', expected_version=p['version'],statement_hash=doc['digest'])
        doc=self.maker.call(key)
        self.assertIsNone(doc['settled_spread']['amount'])
        self.submit('rebate',60,400,**args(doc,'customer'))
        self.submit('customer_rebate',60,400,**args(doc,'agency'))
        self.review(self.submit('rebate',60,**args(doc,'agency')))
        self.submit('customer_rebate',90,400,**args(doc,'customer'))
        after=self.maker.call(key)
        req=self.submit('customer_rebate',90,**args(after,'customer'))
        self.review(req,400,self.maker)
        self.assertIsNone(self.maker.call(key)['settled_spread']['amount'])
        self.review(req)
        posted=self.maker.call(key)
        self.assertEqual(posted['settled_spread'],dict(amount=-30,issues=[]))
        self.assertEqual(posted['statement']['rebates']['customer']['amount'],90)
        self.review(self.submit('customer_rebate',0,**args(posted,'customer')))
        self.assertEqual(self.maker.call(key)['settled_spread']['amount'],60)

    def test_jackyun_evidence_routes(self):
        path='/api/trade/orders?source=jackyun&view=settlement'
        for url in (path+'&order_no=',path+'&order_no=ABC&order_no=DEF',path+'&view=evidence'):
            self.admin.call(url,expected=400)
        for who in (self.f.fin,self.admin,self.f.preview):
            self.assertEqual(who.call(path)['state'],'unconfigured')
        self.f.ops.call(path,expected=403)
        self.f.fin.call('/api/trade/orders?source=jackyun&view=history',expected=403)
