"""Entirely offline. Each test gets private input snapshots and an isolated ledger."""
from contextlib import ExitStack, closing
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import order_snapshot as snap
import server
from qa import acceptance_reports, customer_price_book as book, invoice_web_screen, local_jky_erp as local
from qa.p0_wsgi import TestClient as LocalClient
from test_invoice_source_review import line, export, quote, DAY

NEXT='2026-12-03'
ADMIN=dict(role='admin',ad_scoped=False,id=7,name='核价管理员')


class CustomerPriceBook(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        folder=self.root/'data'/'jky-private'
        folder.mkdir(mode=0o700,parents=True)
        self.path=folder/'orders.sqlite3'
        self.web=folder/'quote-web.json'
        self.db=self.stack.enter_context(closing(sqlite3.connect(':memory:')))
        self.stack.enter_context(patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_FULL_SUITE='0',
                                            ERP_JKY_ORDERS_FILE=str(self.path)))
        self.stack.enter_context(patch.object(snap,'_now',return_value=datetime(2026,12,4)))
        self.stack.enter_context(patch('socket.socket.connect',side_effect=AssertionError('禁止外联')))
        self.publish([line(1,source_client='甲'),line(2,source_client='甲')],[export(1),export(2)])

    def publish(self,rows,web,quotes=None,day=DAY):
        snap.publish(self.path,dict(start=day+' 00:00:00',end=day+' 23:59:59',
                                    observed_at=day+' 23:59:59',rows=rows))
        self.web.write_text(json.dumps(dict(orders=web,quotes=quotes or [])))
        self.web.chmod(0o600)

    def report(self,day=DAY):
        doc=book.report(self.path,self.db,day,day)
        self.assertEqual(doc['total'],sum(doc[k] for k in
                         ('missing_customer','missing_fields','conflict','matched','pending')))
        self.assertEqual(doc['pending'],sum(g['lines'] for g in doc['groups']))
        self.assertEqual(doc['group_count'],len(doc['groups']))
        self.assertEqual(doc['warning_lines'],sum(g['lines'] for g in doc['flagged_groups']))
        self.assertLessEqual(doc['warning_lines'],doc['conflict'])
        return doc

    def proposal(self,doc=None,index=0):
        doc=doc or self.report()
        g=doc['groups'][index]
        return {'from':doc['start'],'to':doc['end'],'token':g['token'],'starts':g['starts'],'ends':g['ends'],
                'evidence':'已确认合同甲','confirmed':True}

    def write(self,data,who=ADMIN):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return book._write(self.path,self.db,data,who)

    def lookup(self,i):
        return book.lookup(self.path,self.db,line(i)['line_id'])

    def crm(self,client='C',channel='12',i=1):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS crm(line_id TEXT PRIMARY KEY,code TEXT,channel TEXT)')
            db.execute('INSERT OR REPLACE INTO crm VALUES (?,?,?)',(line(i)['line_id'],client,channel))

    def test_jackyun_exact_quote_does_not_create_or_fabricate_a_record(self):
        rows=[line(i,source_client='甲') for i in (1,2)]
        self.publish(rows,[export(1),export(2)],[quote()])
        data=self.report()
        self.assertEqual((data['matched'],data['upstream_matched'],data['pending'],data['records']),(2,2,0,[]))
        group,=data['upstream_groups']
        self.assertEqual((group['evidence'],group['sale'],group['lines']),('吉客云报价 Q',999,2))
        self.assertNotIn('token',group)
        self.assertNotEqual(self.lookup(1)['revision'],self.lookup(2)['revision'])
        self.publish([rows[0]],[export()],[quote(),quote(客户编号='C2')])
        self.assertEqual(self.report()['conflict'],1)
        self.assertIsNone(self.lookup(1))
        for q in (quote(货品条码=''),quote(客户报价单号=''),quote(状态='已失效'),
                  quote(**{'有效时间（止）':rows[0]['ordered_at']}),quote(单位='盒'),quote(销售渠道='不同')):
            self.publish([rows[0]],[export()],[q])
            self.assertEqual(self.report()['upstream_matched'],0)
            self.assertIsNone(self.lookup(1))

    def test_catalog_requires_cny_and_cannot_override_a_different_effective_quote(self):
        self.publish([line(source_client='甲')],[export()])
        self.crm()
        source=self.path.with_name(book.ARCHIVE)
        item=dict(goodsNo='X',skuName='30ml',unit='瓶',barcode='001',
                  editStatusExplain='未修改',quotedPrice='9.99')
        header=dict(mode='按规格报价',customerCode='C',quotationStatusExplain='已生效',channelId=12,
                    quotationNo='CAT-1',expirydateBegin=DAY+' 00:00:00',expirydateEnd='',items=[item])
        def publish(currency):
            source.write_text(json.dumps(dict(rows=[dict(header,currencyCode=currency)])))
            source.chmod(0o600)
        publish('')
        self.assertIsNone(self.lookup(1))
        publish('CNY')
        self.assertEqual(self.lookup(1)['evidence'],'吉客云报价 CAT-1')
        self.assertEqual(self.report()['upstream_matched'],1)
        self.publish([line(source_client='甲')],[export()],[quote()])
        self.crm()
        self.assertIsNone(self.lookup(1))
        self.assertEqual(self.report()['conflict'],1)

    def test_jackyun_price_rechecked_on_save(self):
        self.publish([line(source_client='甲',source_brand='护肤',source_platform='平台甲')],[export()],[quote()])
        sales='/api/sales-desk'
        with patch.object(snap,'_now',return_value=datetime(2026,12,3,9)), \
             patch.object(local,'ROOT',self.root),patch.object(local,'ORDER_FILE',self.path.name), \
             local.workspace(full=True) as pwd,patch.object(server,'application',local.local_app(10180,full=True)):
            admin=LocalClient()
            admin.call('/api/login',dict(username=local.FULL_USER,password=pwd))
            read=lambda:admin.call(sales+'?view=line&line_id='+line()['line_id'])
            doc=read()
            ref=doc['customer_price_book']
            self.assertTrue(ref['suggested'])
            self.assertEqual('吉客云报价 Q',doc['suggestion']['sources']['sale'])
            body=dict(action='line',version=doc['version'],line_id=line()['line_id'],
                      client='甲',brand='护肤',platform='平台甲',sku='X',supply=550,sale=999,
                      freight=0,packing=0,other=0,note='测试供价',confirm_variance=False,
                      prefill_signature=doc['suggestion']['signature'],signature=doc['live']['signature'],
                      price_book_revision=ref['revision'])
            admin.call(sales,dict(body,price_book_revision='jky-'+'0'*64),expected=400)
            admin.call(sales,dict(body,sale=900),expected=400)
            self.assertFalse(read().get('line'))
            admin.call(sales,body)
            saved=read()['line']['price_check']
            self.assertEqual('吉客云报价 Q',saved['sale_quote']['evidence'])
            self.assertNotIn('sale_book_revision',saved)

    def test_confirmation_is_audited_single_use_and_reversible(self):
        before=self.path.read_bytes(),self.web.read_bytes()
        doc=self.report()
        self.assertEqual((2,1,0),(doc['pending'],doc['group_count'],doc['matched']))
        self.assertEqual(2,doc['groups'][0]['lines'])
        self.assertEqual('甲',doc['groups'][0]['client_name'])
        self.assertFalse(set(doc['groups'][0])&{'supply','cost','ids','api_channel','aliases'})
        body=self.proposal(doc)
        self.assertIsNone(self.lookup(1))
        self.assertEqual(2,self.write(body)['lines'])
        self.assertEqual((2,0),(self.report()['matched'],self.report()['pending']))
        for i in (1,2):
            item=self.lookup(i)
            self.assertEqual(('match','甲','C','X',999,1),tuple(item[k] for k in
                             ('state','client_name','client','sku','sale','revision')))
        with self.assertRaises(ValueError):self.write(body)
        undo=dict(action='revoke',revision=1,confirmed=True,evidence='合同录入错误')
        self.write(undo)
        self.assertIsNone(self.lookup(1))
        self.assertEqual(0,self.report()['matched'])
        self.assertEqual('合同录入错误',self.report()['records'][0]['revoked_reason'])
        with self.assertRaises(ValueError):self.write(undo)
        with self.assertRaises(ValueError):self.write(body)
        self.assertEqual(2,self.write(self.proposal())['revision'])
        self.assertEqual(before,(self.path.read_bytes(),self.web.read_bytes()))

    def test_dates_price_variance_and_exact_scope(self):
        self.write(dict(self.proposal(),ends=NEXT))
        rows=[line(i,ordered_at=NEXT+' 08:00:00') for i in range(1,7)]
        rows[1].update(sale_cents=2000,source_sale_unit_cents=1000)
        rows[4].update(spec='50ml')
        rows[5].update(unit='箱')
        self.publish(rows,[export(),export(2,单价='10'),export(3,客户编号='D'),export(4,销售渠道='平台'),
                          export(5,规格='50ml'),export(6)],day=NEXT)
        self.assertEqual(0,self.report(NEXT)['matched'])
        for i in range(1,7):self.assertIsNone(self.lookup(i))
        self.publish([rows[1]],[export(2,单价='10')],day=NEXT)
        self.assertEqual('difference',self.lookup(2)['state'])
        self.publish([rows[0]],[export()],day=NEXT)
        self.assertEqual('match',self.lookup(1)['state'])
        self.assertEqual(1,self.report(NEXT)['matched'])

    def test_no_expired_price_and_no_promotion_of_another_customer(self):
        self.write(self.proposal())
        self.publish([line(ordered_at=NEXT+' 10:00:00')],[export()],day=NEXT)
        self.assertIsNone(self.lookup(1))
        self.assertEqual(1,self.report(NEXT)['pending'])
        with self.assertRaises(ValueError):
            self.write(dict(self.proposal(self.report(NEXT)),starts=DAY))
        self.publish([line()],[export(客户编号='D')])
        self.assertIsNone(self.lookup(1))
        self.assertEqual(1,self.report()['pending'])

    def test_price_day_locked_for_closed_period(self):
        with self.db:
            self.db.execute('CREATE TABLE fin_control(id INTEGER PRIMARY KEY,closed_through TEXT)')
            self.db.execute('INSERT INTO fin_control VALUES (1,?)',(DAY,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.write(self.proposal())
        self.assertFalse(self.report()['records'])

    def test_future_api_order_requires_a_confirmed_channel_and_customer_code(self):
        self.crm()
        self.write(dict(self.proposal(),ends=NEXT))
        self.publish([line(ordered_at=NEXT+' 10:00:00')],[],day=NEXT)
        self.assertIsNone(self.lookup(1))
        for client,channel in [('C','99'),('D','12'),('','12'),('C','0')]:
            self.crm(client,channel)
            self.assertIsNone(self.lookup(1))
        self.crm()
        self.assertEqual('match',self.lookup(1)['state'])
        self.assertEqual(1,self.report(NEXT)['matched'])

    def test_api_cannot_hide_conflicting_web_evidence_or_a_reassigned_client(self):
        self.publish([line(source_client='甲')],[export()])
        self.crm()
        self.write(dict(self.proposal(),ends=NEXT))
        self.assertEqual('甲',self.report()['records'][0]['client_name'])
        for name,web,prices in (
            ('甲',[export(订单状态='已取消')],[]), ('甲',[export(赠品='是')],[]),
            ('甲',[export(数量='3')],[]), ('甲',[export(订单编号='S9')],[]),
            ('甲',[export(网店订单号='W9')],[]), ('甲',[export(销售渠道='另一个网店')],[]),
            ('甲',[export(),export(销售渠道='其他',货品编号='Y')],[]),
            ('乙',[export()],[]), ('乙',[],[]), ('甲',[],[quote(报价='8')]),
            ('甲',[],[quote(),quote()]),
        ):
            with self.subTest(client=name,web=web,prices=prices):
                self.publish([line(source_client=name,ordered_at=NEXT+' 10:00:00')],web,prices,day=NEXT)
                self.crm()
                self.assertIsNone(self.lookup(1))
                self.assertEqual(1,self.report(NEXT)['conflict'])
        for prices in ([],[quote()],[quote(报价='7',销售渠道='其他')],[quote(报价='7',**{'有效时间（止）':NEXT+' 10:00:00'})]):
            self.publish([line(source_client='甲',ordered_at=NEXT+' 10:00:00')],[],prices,day=NEXT)
            self.crm()
            self.assertEqual('match',self.lookup(1)['state'])
            self.assertEqual(1,self.report(NEXT)['matched'])

    def test_legacy_ledger_remains_readable_and_migrates_on_write(self):
        self.db.execute(book.SCHEMA.replace(",\n client_name TEXT NOT NULL DEFAULT ''",""))
        self.assertNotIn('client_name',[r[1] for r in self.db.execute('PRAGMA table_info(local_customer_prices)')])
        self.assertEqual([],self.report()['records'])
        self.write(self.proposal())
        self.assertEqual('甲',self.report()['records'][0]['client_name'])

    def test_other_orders_can_reveal_an_api_channel_reassignment(self):
        self.crm()
        self.write(dict(self.proposal(),ends=NEXT))
        for shop,expected in [('门店',2),('其他门店',0)]:
            self.publish([line(i,ordered_at=NEXT+' 10:00:00',source_client='甲') for i in (1,2)],
                         [export(2,销售渠道=shop)],day=NEXT)
            self.crm()
            self.crm(i=2)
            self.assertEqual(expected,self.report(NEXT)['matched'])
            self.assertEqual(expected,sum(self.lookup(i) is not None for i in (1,2)))

    def test_no_cross_client_or_cross_platform_reference_on_already_assigned_lines(self):
        self.write(self.proposal())
        for key in ('assignment','line','suggestion'):
            for mismatch in (dict(client='乙'),dict(platform='门店'),dict(sku='Y')):
                payload={'live':{'row':{'source_platform':'平台A'}},key:mismatch}
                acceptance_reports._attach_price(payload,self.lookup(1))
                self.assertNotIn('customer_price_book',payload)
        hint=dict(client='甲',sku='X',platform='平台A',sources={},sale=999)
        payload=dict(live=dict(row=dict(source_platform='平台A'),stale=True),suggestion=hint)
        acceptance_reports._attach_price(payload,self.lookup(1))
        self.assertNotIn('suggested',payload['customer_price_book'])
        self.assertEqual({},hint['sources'])

    def test_warning_group_is_visible_but_cannot_be_confirmed(self):
        self.publish([line(trade_spec='30ml×2'),line(2)],[export(),export(2)])
        doc=self.report()
        self.assertEqual((1,1,1),tuple(doc[k] for k in ('pending','conflict','warning_lines')))
        flagged,=doc['flagged_groups']
        self.assertTrue(flagged['warning'])
        self.assertNotIn('token',flagged)
        self.assertFalse(doc['groups'][0]['warning'])
        self.write(self.proposal())
        self.assertEqual('difference',self.lookup(1)['state'])
        self.assertEqual('match',self.lookup(2)['state'])
        self.assertEqual(1,self.report()['matched'])

    def test_ambiguous_sources_never_apply_a_confirmed_price(self):
        self.write(self.proposal())
        for rows,web in [
            ([line(),line(2,order_no='S1',web_order_no='W1')],[export()]),
            ([line()],[export(),export(客户编号='D')]),
            ([line()],[export(),export(货品编号='Y',客户编号='D')]),
            ([line(source_client='甲'),line(2,source_client='乙')],[export(),export(2)]),
            ([line(status='5010')],[export()]),
            ([line(gift=1)],[export()]),
            ([line(gift=None)],[export()]),
        ]:
            self.publish(rows,web)
            self.assertIsNone(self.lookup(1))
            self.assertEqual(0,self.report()['matched'])

    def test_duplicate_and_unverified_evidence(self):
        before=self.proposal()
        self.publish([line(),line(2,source_sale_unit_cents=1000,sale_cents=2000),
                      line(3),line(4,unit=''),line(5)],[export(),export(2,单价='10'),export(3,客户编号=''),
                      export(4),export(5),export(5)])
        report=self.report()
        self.assertEqual((3,1,1,0),tuple(report[k] for k in ('conflict','missing_customer','missing_fields','pending')))
        with self.assertRaises(ValueError):self.write(before)
        for quotes in [[quote(报价='8')],[quote(),quote()]]:
            self.publish([line()],[export()],quotes)
            self.assertEqual(1,self.report()['conflict'])

    def test_tampering_and_existing_rules(self):
        body=self.proposal()
        for change in [dict(confirmed=1),dict(token='stale'),dict(ends=''),dict(ends='2026-11-30'),
                       dict(sale=0),dict(client='新客户'),dict(evidence=' '),dict(actor=1)]:
            with self.assertRaises(ValueError):self.write(dict(body,**change))
        with self.assertRaises(PermissionError):self.write(body,dict(ADMIN,role='sales'))
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='sample'):
            with self.assertRaises(PermissionError):self.report()
        self.db.execute('CREATE TABLE sd_rules(client,sku,starts,ends,sale)')
        with self.db:
            self.db.execute('INSERT INTO sd_rules VALUES(?,?,?,?,?)',('甲','X',DAY,DAY,1000))
        self.assertEqual(2,self.report()['conflict'])
        with self.assertRaises(ValueError):self.write(body)

    def test_refund_signal_blocks_reference(self):
        self.write(self.proposal())
        signal=self.path.with_name(invoice_web_screen.FILE)
        signal.write_text(json.dumps(dict(version=1,bound=invoice_web_screen._bound(self.path),
                                         matches=[dict(state='refunded',lines=[line()['line_id']])])))
        signal.chmod(0o600)
        self.assertEqual((1,1),(self.report()['conflict'],self.report()['matched']))
        self.assertIsNone(self.lookup(1))

    def test_recheck_preview_inside_the_price_write_and_revoke_race(self):
        rows=[line(i,source_client='甲',source_brand='护肤',source_platform='平台甲') for i in (1,2)]
        self.publish(rows+[line(3)],[export(1),export(2),export(3)])
        sales='/api/sales-desk'
        api=book.PATH+'?from='+DAY+'&to='+DAY
        with patch.object(snap,'_now',return_value=datetime(2026,12,3,9)), \
             patch.object(local,'ROOT',self.root),patch.object(local,'ORDER_FILE',self.path.name), \
             local.workspace(full=True) as pwd,patch.object(server,'application',local.local_app(10180,full=True)):
            admin=LocalClient()
            admin.call('/api/login',dict(username=local.FULL_USER,password=pwd))
            rev=admin.call(book.PATH,self.proposal(admin.call(api)))['revision']
            def read(i):
                return admin.call(sales+'?view=line&line_id='+line(i)['line_id'])
            def pricing(i):
                doc=read(i)
                ref=doc['customer_price_book']
                self.assertTrue(ref['suggested'])
                self.assertEqual('客户价格档案 #'+str(rev),doc['suggestion']['sources']['sale'])
                return dict(action='line',version=doc['version'],line_id=line(i)['line_id'],
                            client='甲',brand='护肤',platform='平台甲',sku='X',supply=550,sale=999,
                            freight=0,packing=0,other=0,note='测试供价',confirm_variance=False,
                            prefill_signature=doc['suggestion']['signature'],signature=doc['live']['signature'],
                            price_book_revision=rev)
            one=pricing(1)
            admin.call(sales,dict(one,price_book_revision=True),expected=400)
            admin.call(sales,dict(one,platform='其他平台'),expected=400)
            admin.call(sales,dict(one,platform='门店'),expected=400)
            admin.call(sales,dict(one,client='乙'),expected=400)
            incomplete=read(3)
            self.assertNotIn('suggested',incomplete['customer_price_book'])
            forged=dict(one,line_id=line(3)['line_id'],client='C',platform='门店',
                        prefill_signature=incomplete['suggestion']['signature'],signature=incomplete['live']['signature'])
            admin.call(sales,forged,expected=400)
            self.assertFalse(read(3).get('line'))
            with patch.object(snap,'_now',return_value=datetime(2026,12,12)):
                admin.call(sales,dict(one,stale_ok=True),expected=400)
            admin.call(sales,one)
            self.assertEqual(rev,read(1)['line']['price_check']['sale_book_revision'])
            two=pricing(2)
            admin.call(book.PATH,dict(action='revoke',revision=rev,confirmed=True,evidence='改价'))
            admin.call(sales,two,expected=400)
            self.assertFalse(read(2).get('line'))
            self.assertEqual(rev,read(1)['line']['price_check']['sale_book_revision'])

    def test_local_http_admin_only_real_ledger_and_order_detail(self):
        api=book.PATH+'?from='+DAY+'&to='+DAY
        before=self.path.read_bytes()
        with patch.object(local,'ROOT',self.root),patch.object(local,'ORDER_FILE',self.path.name), \
             local.workspace(full=True) as pwd,patch.object(server,'application',local.local_app(10180,full=True)):
            admin=LocalClient()
            admin.call(api,expected=403)
            admin.call(book.PATH,self.proposal(),expected=403)
            admin.call('/api/login',dict(username=local.FULL_USER,password=pwd))
            body=self.proposal(admin.call(api))
            sales=LocalClient()
            secret=secrets.token_urlsafe(18)
            admin.call('/api/staff/credentials',dict(operation='create',username='price-sales',role='sales',password=secret))
            sales.call('/api/login',dict(username='price-sales',password=secret))
            sales.call(api,expected=403)
            sales.call(book.PATH,body,expected=403)
            with patch.object(admin,'token','invalid'):
                admin.call(book.PATH,body,expected=403)
            self.assertEqual(2,admin.call(book.PATH,body)['lines'])
            admin.call(book.PATH,body,expected=400)
            self.assertEqual(2,admin.call(api)['matched'])
            detail='/api/sales-desk?view=line&line_id='+line()['line_id']
            self.assertEqual('match',admin.call(detail)['customer_price_book']['state'])
            self.assertNotIn('customer_price_book',sales.request(detail)['body'])
            with closing(server.connect()) as db:
                self.assertEqual(0,db.execute('SELECT COUNT(*) FROM sd_lines').fetchone()[0])
            admin.call(book.PATH,dict(action='revoke',revision=1,confirmed=True,evidence='修订'))
            self.assertNotIn('customer_price_book',admin.call(detail))
            self.assertEqual(before,self.path.read_bytes())


if __name__=='__main__':
    unittest.main()
