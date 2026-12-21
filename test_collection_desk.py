"""Offline end-to-end tests of receivable evidence, assignments and split receipts."""
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import ads
import collection_desk as desk
import prepayments
import server
import trade
from test_live_compact_ads import row as ad

ADMIN = dict(id=1, name='boss', role='admin')
FIN = dict(id=2, name='accts', role='finance')
OPS = dict(id=3, name='ops', role='operations')
PREVIEW = dict(id=4, name='preview', role='viewer')
SECOND = dict(id=5, name='editor', role='editor')
DAY = '2026-07-04'
VERIFY = dict(action='verify', brand='单一品牌', amount=5678, days=1, note='确认单号-A', confirmed=True)
PAY = dict(action='collect', ref='E-1', payer='代付企业', payee='收款方', paid_on=DAY,
           amount=888, evidence='收款单号-0001', confirmed=True)
SPLIT = dict(PAY, action='split', controller='集团', instruction='微信-20260704-01',
             lines=[dict(account='9007199254740993', client='甲公司', company_id='7', amount=765),
                    dict(account='3', client='乙公司', company_id='8', amount=123)])


class PoolSessions(unittest.TestCase):
    def test_employee_claim_race_and_tag_rights_over_http(self):
        from urllib.parse import urlencode
        from test_business_desks import Desks
        from business_desks import COLLECTION as endpoint
        fixture = Desks()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with fixture.db:
            for uid in (4, 5):
                fixture.db.execute("INSERT INTO erp_users SELECT ?,?,password_hash,'editor' FROM erp_users WHERE id=2",
                                   (uid, 'employee'+str(uid)))
            fixture.db.execute("INSERT INTO erp_job_roles VALUES(4,'operations')")
            trade.seed(fixture.db)
        first, second, preview = (fixture.login(u) for u in ('employee4','employee5','preview'))
        row = first.call(endpoint+'?filter=free')['rows'][0]
        claim = dict(action='claim', item=row['item'], version=row['version'])
        self.assertTrue(first.call(endpoint,claim)['ok'])
        second.call(endpoint,claim,expected=409)
        row = first.call(endpoint+'?filter=mine')['rows'][0]
        change = dict(action='tags', item=row['item'], version=row['version'], tags=['催收','A'])
        second.call(endpoint,change,expected=403)
        preview.call(endpoint,change,expected=403)
        first.call(endpoint,change,use_csrf=False,expected=403)
        self.assertTrue(first.call(endpoint,change)['ok'])
        first.call(endpoint,change,expected=409)
        result = first.call(endpoint+'?'+urlencode(dict(tag='催收',filter='mine')))
        self.assertEqual(result['counts']['mine'], 1)
        self.assertEqual(result['rows'][0]['owner'], 'employee4')
        self.assertEqual(result['rows'][0]['tags'], ['催收','A'])


class CollectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.jky = Path(tmp.name, 'fin.json')
        self.ads = Path(tmp.name, 'agent.json')
        for mut in (patch.dict(os.environ, dict(ERP_AGENT_READER='preview', ERP_AGENT_FILE=str(self.ads),
                      ERP_JKY_FINANCE_FILE=str(self.jky)),clear=True),
                    patch.object(desk.jky_financial, '_now', return_value=datetime(2026,7,4,11,30)),
                    patch.object(trade, 'today', return_value=datetime.fromisoformat(DAY).date())):
            mut.start()
            self.addCleanup(mut.stop)
        self.ads.write_text(json.dumps(dict(version=1, agent_id=4, days={
            DAY:[ad(), dict(ad('3','8'),customer='乙公司'), dict(ad('5','10'),mismatch=True)],
            '2026-07-03':[ad(company='4')]})))
        self.source()
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(server.AUTH_SCHEMA)
        server.initialize_audit(db)
        for module in server.MODULES.values():
            module.init(db)
        desk.finance_control.init(db)
        desk.init(db)
        trade.seed(db)

    def source(self, count=1, observed='2026-07-04 10:00:00', **changes):
        r = dict.fromkeys(desk.jky_financial.FIELDS)
        r.update(bill_type='40',company='收款方',unit='往来单位',date='2026-07-01 12:00:00',writeoff='部分核销',amount_cents=6789)
        rows = [dict(r, bill_no='Y'+str(i).zfill(3)) for i in range(count)]
        for item in rows:
            item.update(changes)
        src = dict(start='2026-07-01 00:00:00', end=observed,rows=rows)
        self.jky.write_text(json.dumps(dict(format=desk.jky_financial.FORMAT,
            observed_at=observed,sources=dict(sales=src))))

    def read(self, who=ADMIN, **query):
        return desk.handle(self.db,who,'GET',query)

    def pick(self, who=FIN):
        return self.read(who,origin='吉客云')['rows'][0]

    def post(self, who, row=None, **data):
        if row:
            data.update(item=row['item'],version=row['version'])
        return desk.handle(self.db,who,'POST',dict(data,_actor=who['name']))

    def test_positive_sales_payable_or_untyped_row_cannot_be_verified(self):
        old=self.pick()
        self.source(bill_type='44')
        self.assertEqual(self.read(FIN,origin='吉客云')['total'],0)
        with self.assertRaises(ValueError):
            self.post(FIN,old,**VERIFY)
        doc=json.loads(self.jky.read_text())
        doc['sources']['sales']['rows'][0].pop('bill_type')
        self.jky.write_text(json.dumps(doc))
        unknown=self.pick()
        self.assertIn('方向',unknown['issue'])
        with self.assertRaises(ValueError):
            self.post(FIN,unknown,**VERIFY)

    def test_verified_legacy_snapshot_keeps_evidence_and_pauses_if_payable(self):
        self.post(FIN,self.pick(),**VERIFY)
        self.post(OPS,self.pick(OPS),action='claim')
        self.post(FIN,self.pick(),**PAY)
        legacy=json.loads(self.jky.read_text())['sources']['sales']['rows'][0]
        legacy.pop('bill_type')
        self.db.execute('UPDATE cd_verified SET snapshot=?',(desk._key(legacy),))
        self.assertTrue(self.pick()['active'])
        self.source(bill_type='44')
        for actor in (OPS,FIN):
            line=self.pick(actor)
            self.assertEqual(line['status'],'需复核')
            self.assertIn('应付',line['issue'])
            self.assertEqual(line['balance'],4790)
            self.assertFalse(line['active'])
            self.assertEqual(line['owner'],'ops')
        self.assertEqual(self.pick()['proofs'][0]['amount'],888)
        with self.assertRaises(ValueError):
            self.post(FIN,self.pick(),**dict(PAY,ref='E-2'))

    def test_source_never_infers_unpaid(self):
        for amount,wf in [(None,'未核销'),(250,None),(0,'未核销'),(-1,'部分核销'),(8888,'完全核销')]:
            self.source(amount_cents=amount,writeoff=wf)
            row=self.pick()
            self.assertIsNone(row['balance'])
            with self.assertRaises(ValueError):
                self.post(FIN,row,**VERIFY)
        self.source(count=52)
        self.assertEqual(self.read(PREVIEW,origin='吉客云',offset='50')['total'],52)
        self.assertEqual(len(self.read(PREVIEW,origin='吉客云',offset='50')['rows']),2)
        self.assertEqual(self.read(PREVIEW,origin='吉客云')['groups'],[])
        self.assertEqual(self.read(OPS,origin='吉客云')['rows'],[])
        self.assertFalse(self.read(PREVIEW,client='非此客户')['rows'])
        self.source(count=2,bill_no='duplicate')
        self.assertEqual(self.read(origin='吉客云')['source']['duplicates'],1)
        self.assertEqual(self.read(origin='吉客云')['rows'],[])

    def test_finance_then_sales_claim_and_follow(self):
        self.post(FIN,self.pick(),**VERIFY)
        a = self.pick(OPS)
        self.assertEqual(a['balance'],5678)
        self.assertNotIn('确认单号-A',str(a))
        self.assertEqual(a['status'],'已逾期')
        self.assertEqual(a['due'],'2026-07-02')
        self.post(OPS,a,action='claim')
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.post(SECOND,a,action='claim')
        with self.assertRaisesRegex(ValueError,'认领人'):
            self.post(SECOND,self.pick(SECOND),action='release')
        self.post(OPS,self.pick(OPS),action='follow',note='预计本日到账',next_day=DAY)
        follow=self.read(OPS,filter='follow',client='往来单位')
        self.assertEqual(follow['groups'],[dict(origin='吉客云',client='往来单位',brand='单一品牌',
                                                count=1,amount=5678,late=1)])
        self.assertTrue(follow['rows'][0]['mine'])
        self.assertEqual(self.read(SECOND,filter='mine')['total'],0)
        self.post(OPS,self.pick(OPS),action='release')
        self.assertFalse(self.pick()['owner'])

    def test_partial_proof_duplicates_and_excess(self):
        self.post(FIN,self.pick(),**VERIFY)
        line = self.pick()
        for invalid in (dict(amount=5679),dict(amount=True),dict(amount=0),dict(evidence=''),
                        dict(confirmed=False),dict(payee='错误主体'),dict(paid_on='2026-07-05')):
            with self.assertRaises(ValueError):
                self.post(FIN,line,**dict(PAY,**invalid))
        self.post(FIN,line,**PAY)
        line=self.pick()
        self.assertEqual(line['balance'],4790)
        self.assertEqual(line['proofs'][0]['amount'],888)
        self.assertNotIn(PAY['evidence'],str(self.pick(PREVIEW)))
        with self.assertRaisesRegex(ValueError,'已登记'):
            self.post(FIN,line,**dict(PAY,ref='e-1'))
        self.post(FIN,line,**dict(PAY,ref='E-2',amount=4790))
        self.assertEqual(self.pick()['status'],'已收齐')
        self.assertFalse(self.read(origin='吉客云',filter='open')['rows'])

    def test_tags_follow_bill_and_release_clears_personal_reminders(self):
        self.post(FIN, self.pick(), **VERIFY)
        free = self.pick(OPS)
        self.assertFalse(free['can_tag'])
        self.assertTrue(self.pick(FIN)['can_tag'])
        with self.assertRaises(PermissionError):
            self.post(OPS, free, action='tags', tags=['未认领'])
        self.post(FIN, self.pick(), action='tags', tags=[' 重点 ', 'ＶＩＰ'])
        with self.assertRaisesRegex(ValueError, '已变化'):
            self.post(OPS, free, action='claim')
        self.post(OPS, self.pick(OPS), action='claim', employee_id=SECOND['id'])
        old = self.pick(OPS)
        self.assertEqual(old['tags'], ['重点', 'VIP'])
        self.assertTrue(old['mine'] and old['can_tag'])
        self.assertFalse(self.pick(SECOND)['can_tag'])
        with self.assertRaises(PermissionError):
            self.post(SECOND, self.pick(SECOND), action='tags', tags=['越权'])
        self.post(OPS, old, action='tags', tags=['vip','本周回款'])
        with self.assertRaisesRegex(ValueError, '已变化'):
            self.post(OPS, old, action='tags', tags=['旧窗口'])
        self.post(OPS, self.pick(OPS), action='follow', note='明早打款', next_day=DAY)
        for actor, count in ((OPS,1),(FIN,1),(ADMIN,1),(SECOND,0),(PREVIEW,0)):
            result = self.read(actor, origin='吉客云', tag='ＶｉＰ', filter='follow')
            self.assertEqual((result['total'], result['counts']['follow']), (count, count))
        shared = self.pick(PREVIEW)
        self.assertEqual(shared['tags'], ['VIP','本周回款'])
        self.assertFalse(shared['can_tag'])
        self.assertNotIn('events', shared)
        self.assertNotIn('明早打款', str(shared))
        self.post(ADMIN, self.pick(ADMIN), action='release')
        released = self.read(SECOND, origin='吉客云', filter='free', q='本周回款')['rows'][0]
        self.assertEqual((released['owner'], released['next_day'], released['note']), (None,None,''))
        self.assertIn('明早打款', str(released['events']))
        self.assertEqual(released['tags'], ['VIP','本周回款'])
        self.post(SECOND, released, action='claim')
        self.assertEqual(self.read(SECOND, origin='吉客云', filter='mine')['counts']['follow'], 0)
        self.post(SECOND, self.pick(SECOND), action='tags', tags=[])
        self.assertFalse(self.read(SECOND, origin='吉客云', tag='VIP')['rows'])
        history = self.pick()['events']
        self.assertEqual(history[0]['note'], '已清空标签')
        self.assertIn('重点、VIP', str(history))

    def test_tag_validation_locks_and_permissions(self):
        with self.assertRaisesRegex(ValueError, '已确认'):
            self.post(FIN, self.pick(), action='tags', tags=['需催收'])
        self.post(FIN, self.pick(), **VERIFY)
        row = self.pick()
        for invalid in (None, '标签', 1, [None], [False], [{}], ['x'*17], ['  '], ['a\nb'],
                        ['a、b'], ['a，b'], ['a;b'], ['A','ａ'], ['x',' x '], list('123456789')):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.post(FIN, row, action='tags', tags=invalid)
        with self.assertRaisesRegex(ValueError, '额外字段'):
            self.post(FIN, row, action='tags', tags=['A'], owner_id=OPS['id'])
        with self.assertRaises(PermissionError):
            self.post(PREVIEW, self.pick(PREVIEW), action='tags', tags=['A'])
        with self.assertRaises(ValueError):
            self.read(dict(OPS,ad_scoped=True), tag='A')
        self.assertEqual(self.pick()['version'], row['version'])
        self.post(FIN, row, action='tags', tags=['A','B'])
        with self.assertRaisesRegex(ValueError, '没有变化'):
            self.post(FIN, self.pick(), action='tags', tags=['b','A'])
        with self.assertRaisesRegex(ValueError, '已变化'):
            self.post(FIN, row, **PAY)
        self.db.execute("UPDATE fin_control SET closed_through=?", (DAY,))
        with self.assertRaisesRegex(sqlite3.IntegrityError, '已关闭'):
            self.post(FIN, self.pick(), action='tags', tags=[])
        self.assertEqual(self.pick()['tags'], ['A','B'])

    def test_labels_and_counts_span_pages_without_double_counting_or_chasing_settled_items(self):
        self.source(count=27)
        for index in range(26):
            row = self.read(FIN, q=f'Y{index:03}')['rows'][0]
            self.post(FIN, row, **VERIFY)
        for index in (0,25):
            row = self.read(FIN, q=f'Y{index:03}')['rows'][0]
            self.post(FIN, row, action='tags', tags=['重点','已沟通'] if not index else ['重点'])
        self.post(OPS, self.pick(OPS), action='claim')
        pool = self.read(OPS, origin='吉客云', offset=25)
        self.assertEqual((len(pool['rows']), pool['total']), (1,26))
        self.assertEqual(pool['counts'], dict(all=26,open=26,free=25,mine=1,late=26,
                                              near=0,follow=0,pending=0,closed=0))
        self.assertEqual(pool['tags'], [dict(name='重点',count=2),dict(name='已沟通',count=1)])
        self.assertEqual(pool['groups'][0]['amount'], 26*VERIFY['amount'])
        matching = self.read(FIN, origin='吉客云', tag='重点', filter='free')
        self.assertEqual(matching['counts']['open'],2)
        self.assertEqual(matching['tags'][0]['count'],1)
        self.assertEqual(matching['total'],1)
        self.assertEqual(matching['rows'][0]['bill'],'Y025')
        self.assertEqual(self.read(FIN, origin='吉客云')['counts']['pending'],1)
        self.post(FIN, self.pick(), **dict(PAY,amount=VERIFY['amount']))
        paid = self.read(OPS, origin='吉客云', tag='重点', filter='closed')
        self.assertEqual((paid['total'], paid['counts']['mine'], paid['counts']['open']), (1,0,1))
        self.assertFalse(paid['rows'][0]['can_tag'])
        self.assertFalse(paid['groups'])
        with self.assertRaisesRegex(ValueError, '仅可处理'):
            self.post(FIN, self.read(FIN, q='Y000')['rows'][0], action='tags', tags=['再次催收'])

    def test_snapshot_drift_and_stale(self):
        old = self.pick()
        self.source(amount_cents=7890)
        with self.assertRaises(ValueError):
            self.post(FIN,old,**VERIFY)
        self.post(FIN,self.pick(),**VERIFY)
        self.source(amount_cents=7890,observed='2026-07-01 12:00:00')
        self.assertEqual(self.pick()['status'],'需复核')
        self.source(writeoff='完全核销')
        self.assertFalse(self.pick(OPS)['active'])
        with self.assertRaises(ValueError):
            self.post(FIN,self.pick(),**PAY)

    def test_erp_settlement_is_always_native(self):
        row=self.read(FIN,origin='ERP',filter='open')['rows'][0]
        self.post(FIN,row,action='term',days=3,note='合同约定')
        line=self.read(FIN,q=row['bill'])['rows'][0]
        self.post(FIN,line,**PAY)
        after=self.read(FIN,q=row['bill'])['rows'][0]
        self.assertEqual(after['balance'],line['balance']-PAY['amount'])
        self.assertEqual(trade.order_line(self.db,int(row['item'][1:]))['received_cents'],after['received'])
        self.assertEqual(self.db.execute("SELECT count(*) FROM tr_vouchers WHERE ref='E-1'").fetchone()[0],1)
        with self.assertRaises(ValueError):
            self.post(ADMIN,**SPLIT)

    def test_split_payments_match_owner_and_date(self):
        view=self.read(view='split',date=DAY)
        self.assertEqual(len(view['accounts']),2)
        self.assertFalse(self.read(PREVIEW,view='split')['access']['split'])
        before=self.db.execute("SELECT count(*) FROM ad_wallets").fetchone()[0]
        for invalid in (dict(amount=890),dict(instruction=''),dict(paid_on='2026-07-03'),dict(lines=[]),
                        dict(lines=[dict(SPLIT['lines'][0],client='串户',amount=888)]),
                        dict(lines=[dict(SPLIT['lines'][0],amount=444)]*2)):
            with self.assertRaises(ValueError):
                self.post(ADMIN,**dict(SPLIT,**invalid))
        self.assertFalse(self.read(view='split')['history'])
        self.post(ADMIN,**SPLIT)
        self.post(ADMIN,**dict(SPLIT,ref='E-2'))
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_wallets").fetchone()[0],before)
        self.assertFalse(self.read(PREVIEW,view='split')['history'])
        self.assertFalse(self.read(view='split',client='未选择')['history'])
        self.assertFalse(self.read(view='split',client='乙公司',account='9007199254740993')['history'])
        receipts=self.read(view='split',account='9007199254740993')['history']
        self.assertEqual(len(receipts),2)
        self.assertEqual(sum(v['amount'] for v in receipts[0]['lines']),888)
        with self.assertRaisesRegex(sqlite3.IntegrityError,'该流水号已登记'):
            self.db.execute("INSERT INTO tr_vouchers VALUES ('E-1','ar','甲','2026-07-04',888,'x')")

    def test_month_rollover_preserves_owner_and_requires_fresh_finance_evidence(self):
        self.post(FIN,self.pick(),**VERIFY)
        self.post(OPS,self.pick(OPS),action='claim')
        self.post(FIN,self.pick(),**PAY)
        review = dict(action='recheck', confirmed=True, amount=4790, note='外部对账单 A01')
        self.source(bill_no='Y002')
        # Disappearing inside the original window does not permit recertification.
        with self.assertRaisesRegex(ValueError,'历史应收'):
            self.post(FIN,self.read(FIN,q='Y000')['rows'][0],**review)
        now = datetime(2026,8,1,12)
        with (patch.object(trade,'today',return_value=now.date()) as clock,
              patch.object(desk.jky_financial,'_now',return_value=now) as timestamp):
            snap = json.loads(self.jky.read_text())
            snap['observed_at']='2026-08-01 10:00:00'
            snap['sources']['sales'].update(start='2026-08-01 00:00:00',end=snap['observed_at'],rows=[])
            self.jky.write_text(json.dumps(snap))
            self.db.execute("UPDATE fin_control SET closed_through='2026-07-31'")
            mine = self.read(OPS,filter='mine')
            self.assertEqual((mine['total'],mine['groups']),(1,[]))
            self.post(OPS,mine['rows'][0],action='follow',note='待财务核对',next_day='2026-08-01')
            self.assertEqual(self.read(OPS,filter='follow')['total'],1)
            self.assertEqual(self.pick()['status'],'需复核')
            payment = dict(PAY,ref='E-2',paid_on='2026-08-01',amount=890)
            with self.assertRaisesRegex(ValueError,'仅可处理'):
                self.post(FIN,self.pick(),**payment)
            for who in (OPS,SECOND,PREVIEW):
                with self.assertRaisesRegex(PermissionError,'岗位'):
                    self.post(who,self.pick(who),**review)
            for invalid in (dict(confirmed=False),dict(note=''),dict(amount=5678)):
                with self.assertRaises(ValueError):
                    self.post(FIN,self.pick(),**dict(review,**invalid))
            self.db.execute("UPDATE fin_control SET dual=1")
            with self.assertRaisesRegex(ValueError,'双人审批'):
                self.post(FIN,self.pick(),**review)
            self.db.execute("UPDATE fin_control SET dual=0")
            old = self.pick()
            self.post(FIN,old,**review)
            self.assertTrue(self.pick()['active'])
            self.assertEqual(self.pick()['balance'],4790)
            for who in (OPS,PREVIEW):
                self.assertNotIn(review['note'],str(self.pick(who)))
            with self.assertRaisesRegex(ValueError,'已变化'):
                self.post(FIN,old,**payment)
            with self.assertRaisesRegex(sqlite3.IntegrityError,'已关闭'):
                self.post(FIN,self.pick(),**dict(payment,paid_on=DAY))
            self.post(FIN,self.pick(),**payment)
            self.assertEqual(self.pick()['balance'],3900)
            tomorrow = datetime(2026,8,2,9)
            clock.return_value=tomorrow.date()
            timestamp.return_value=tomorrow
            self.assertFalse(self.pick()['active'])
            self.assertTrue(self.pick()['can_review'])
            self.post(FIN,self.pick(),**dict(review,amount=3900))
            self.post(FIN,self.pick(),**dict(payment,ref='E-3',amount=3900,paid_on='2026-08-02'))
            self.assertEqual(self.pick()['status'],'已收齐')
            self.assertFalse(self.pick()['can_review'])

    def test_split_guards_legacy_payment_routes_in_both_directions(self):
        row=self.read(FIN,origin='ERP',filter='open')['rows'][0]
        payment=dict(side='ar',order_id=int(row['item'][1:]),amount=888,paid_on=DAY,ref='Ｅ－１')
        trade.enter_payment(self.db,payment)
        with self.assertRaisesRegex(ValueError,'流水号已登记'):
            self.post(ADMIN,**SPLIT)
        self.post(ADMIN,**dict(SPLIT,ref='E-2'))
        for ref in ('Ｅ－２','e-２','e-2','E-2'):
            with self.assertRaisesRegex(ValueError,'流水号已登记'):
                trade.enter_payment(self.db,dict(payment,ref=ref))
            with self.assertRaisesRegex(ValueError,'流水号已登记'):
                prepayments.register(self.db,dict(ref=ref,amount=888,received_on=DAY,client=row['client']))
            with self.assertRaisesRegex(ValueError,'流水号已登记'):
                ads.repay(self.db,dict(ref=ref,advance_ref='预付款',amount=888,date=DAY))
        self.assertEqual(len(self.read(view='split')['history']),1)
        self.assertEqual(self.read(FIN,q=row['bill'])['rows'][0]['received'],row['received']+888)

    def test_locks_and_user_permissions(self):
        for who,error in ((FIN,ValueError),(OPS,PermissionError),(PREVIEW,PermissionError),
                          (dict(ADMIN,ad_scoped=True),ValueError),(dict(ADMIN,name='preview'),PermissionError)):
            with self.assertRaises(error):
                self.post(who,**SPLIT)
        for who in (OPS,PREVIEW):
            with self.assertRaises(PermissionError):
                self.post(who,self.pick(),**VERIFY)
        self.db.execute("UPDATE fin_control SET dual=1")
        with self.assertRaisesRegex(ValueError,'双人审批'):
            self.post(ADMIN,**SPLIT)
        self.db.execute("UPDATE fin_control SET dual=0,closed_through='2026-07-03'")
        with self.assertRaisesRegex(sqlite3.IntegrityError,'已关闭'):
            self.post(FIN,self.pick(),**VERIFY)
        self.db.execute("UPDATE fin_control SET closed_through='2026-07-04'")
        with self.assertRaisesRegex(sqlite3.IntegrityError,'已关闭'):
            self.post(ADMIN,**SPLIT)
