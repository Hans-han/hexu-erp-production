"""Isolated sales pricing, returns, invoice and export source contracts."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

import order_snapshot
import sales_desk as desk

LINE = 'JKY-'+'8'*64
DAY = '2026-11-07'
ADMIN = dict(name='operator', role='admin')
VIEW = dict(name='preview', role='viewer')
FIN = dict(name='finance-a', role='finance')
OPS = dict(name='sales-a', role='operations')


class DeskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name)/'orders.sqlite'
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE fin_control (id INTEGER PRIMARY KEY, closed_through TEXT)")
        self.db.execute("INSERT INTO fin_control VALUES (1, '')")
        desk.init(self.db)
        for context in (patch.dict(os.environ, dict(ERP_JKY_ORDERS_FILE=str(self.source),
                       ERP_AGENT_READER='preview', ERP_AGENT_FILE='feed'), clear=True),
                       patch.object(order_snapshot,'_now',return_value=datetime(2026,11,8,10)),
                       patch.object(desk.trade,'today',return_value=datetime(2026,11,8).date())):
            context.start()
            self.addCleanup(context.stop)
        self.publish()

    def publish(self, status='9090', qty=3):
        row = dict(line_id=LINE, order_no='123456789123456789', sku='GOOD01', goods_name='正装', gift=0,
                   ordered_at=DAY+' 14:00:00', status=status, qty=qty, sale_cents=8000, amount_cents=0, allocated_cents=7400)
        order_snapshot.publish(self.source, dict(start=DAY+' 12:00:00', end=DAY+' 15:00:00',
                                              observed_at=DAY+' 15:02:00', rows=[row]))

    def read(self, view='line', who=ADMIN, **args):
        if view=='line':
            args['line_id']=LINE
        elif view=='report':
            args.setdefault('start', DAY)
            args.setdefault('end', DAY)
        return desk.handle(self.db,who,'GET',dict(view=view,**args))

    def write(self, action, who=ADMIN, **data):
        if action not in ('rule','rate'):
            data['line_id']=LINE
        data.setdefault('version', self.read('rules')['version'])
        with self.db:
            return desk.handle(self.db,who,'POST',dict(data, action=action, _actor='override'))

    def line(self, **kw):
        obj=dict(client='下游',brand='品牌',sku='GOOD01',platform='平台1',sale=2600,supply=1600,
                 freight=310,packing=50,other=0,signature=self.read()['live']['signature'])
        self.write('line', **dict(obj, **kw))

    def ticket(self, **kw):
        obj=dict(kind='退货退款', state='处理中',ticket=0,qty=1,day=DAY,refund=2600,note='发起退货')
        self.write('after',**dict(obj, **kw))

    def invoice(self, **kw):
        obj=dict(title_id=1,kind='普票',name='正装',amount=7800,out_qty=3,
                 incoming='正装',in_qty=3,in_amount=4800,in_no='IN-001')
        self.write('invoice',**dict(obj,**kw))

    def handoff(self):
        self.write('invoice_handoff',reference='REF-'+str(self.read()['version']),confirmed=True,evidence='已交给财务')

    def issued(self, **kw):
        obj=dict(title_id=1,kind='普票',name='正装',amount=7800,qty=3,out_no='OUT-001',confirmed=True)
        self.write('invoice_issued',**dict(obj,**kw))

    def test_slot_precedence_fee_snapshot_and_mapping(self):
        self.write('rule', FIN, client='下游', sku='GOOD01', sale=3700,supply=1600)
        self.write('rule', client='下游', sku='GOOD01', sale=2600,supply=1600,starts=DAY,ends='2026-11-10')
        with self.assertRaisesRegex(ValueError, '重叠'):
            self.write('rule',client='下游',sku='GOOD01',sale=2600,supply=1600,starts='2026-11-10',ends='2026-11-11')
        self.write('rate',platform='平台1',bps=250)
        self.line()
        self.write('rate',platform='平台1',bps=300)
        a=self.read()
        self.assertIn('活动价',a['line']['price_source'])
        self.assertEqual((a['totals']['gross'],a['totals']['margin'],a['totals']['fee']),(7800,2445,195))
        self.assertEqual(a['line']['source']['amount_cents'],0)
        with self.assertRaisesRegex(ValueError,'备注'):
            self.line(sku='新货号')
        self.line(sku='新货号',note='映射修正')
        self.assertEqual(self.read()['line']['sku'],'新货号')
        self.assertEqual(self.read()['live']['row']['sku'],'GOOD01')
        self.assertEqual(self.read('source',q='123456789')['snapshot']['total'],1)
        self.assertEqual(self.db.execute('SELECT actor FROM sd_changes ORDER BY id DESC').fetchone()[0],'operator')

    def test_no_payment_from_jackyun_and_unknowns_stay_null(self):
        self.line(freight=None)
        s=self.read('report',FIN,q='品牌')['summary']
        self.assertEqual(s['gross'],7800)
        self.assertIsNone(s['fee'])
        self.assertIsNone(s['freight'])
        self.assertIsNone(self.read()['totals']['margin'])
        self.assertFalse(self.read('report',q='别的客户')['rows'])
        self.assertEqual(self.read('report',start='2026-11-08',end='2026-11-09')['summary'],{})

    def test_read_only_original_and_concurrent_changes(self):
        sig=self.read()['live']['signature']
        self.publish(qty=8)
        with self.assertRaisesRegex(ValueError,'已经更新'):
            self.line(signature=sig)
        self.line()
        with self.assertRaisesRegex(ValueError,'版本已变化'):
            self.write('rate',version=0,platform='平台1',bps=300)
        self.publish(status='5010')
        with self.assertRaisesRegex(ValueError,'已有更新'):
            self.line()
        self.source.unlink()
        self.assertEqual(self.read('report')['rows'][0]['source']['qty'],8)

    def test_staff_registration_restricted_to_approved_price(self):
        self.assertIsNone(self.read(who=OPS)['line'])
        with self.assertRaises(PermissionError):
            self.line(who=OPS)
        self.line()
        self.line(who=OPS,note='补充说明')
        self.assertEqual(self.read(who=OPS)['live']['row']['qty'],3)
        self.assertEqual(self.read('report',FIN)['rows'][0]['note'],'补充说明')
        with self.assertRaises(PermissionError):
            self.write('rule',OPS,client='下游',sku='GOOD01',sale=1000,supply=500)
        self.write('title',FIN,title='测试抬头')
        self.publish(status='5010')
        with self.assertRaisesRegex(ValueError,'已有更新'):
            self.line(who=OPS)
        with self.assertRaisesRegex(ValueError,'原单有变'):
            self.invoice(who=FIN)

    def test_permissions_and_masking(self):
        self.line()
        self.write('title',title='客户公司',tax='ABC1234567')
        result=self.read(who=VIEW)
        self.assertTrue(result['checks']['registered'])
        self.assertNotIn('ABC1234567',json.dumps(result))
        self.assertNotIn('line',result)
        self.assertNotIn('rules',result)
        self.assertEqual(self.read('source',FIN)['snapshot']['total'],1)
        with self.assertRaises(PermissionError):
            self.read('report',VIEW)
        for who in (VIEW,dict(VIEW,role='editor'),dict(ADMIN,ad_scoped=True),dict(ADMIN,role='customer'),OPS):
            with self.assertRaises(PermissionError):
                self.write('rate',who,platform='平台1',bps=100)

    def test_closed_and_cancelled(self):
        self.publish(status='5010')
        with self.assertRaisesRegex(ValueError,'已取消'):
            self.line()
        self.publish()
        self.db.execute('UPDATE fin_control SET closed_through=?',(DAY,))
        self.db.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError,'关闭'):
            self.line()

    def test_after_sales_counts_do_not_repeat(self):
        self.line()
        self.ticket()
        self.assertEqual(self.read()['totals']['refund'],0)
        with self.assertRaisesRegex(ValueError,'物流'):
            self.ticket(ticket=1,state='已确认')
        self.ticket(ticket=1,state='已确认',carrier='快递',tracking='111')
        with self.assertRaisesRegex(ValueError,'处理中'):
            self.ticket(ticket=1,state='已取消')
        self.ticket(kind='仅退款',state='已确认',refund=150)
        self.ticket(kind='换货',state='已确认',refund=0,carrier='物流',tracking='222',replacement='223')
        self.ticket(kind='拦截',state='已确认',carrier='快递',tracking='333')
        a=self.read('report')['summary']
        self.assertEqual((a['net'],a['refund'],a['in_qty'],a['out_qty']),(2450,5350,3,1))
        with self.assertRaisesRegex(ValueError,'实物件数'):
            self.ticket()
        with self.assertRaisesRegex(ValueError,'退款超出'):
            self.ticket(kind='仅退款',refund=2500)

    def test_multi_title_and_invoice_reconciliation(self):
        self.line()
        self.write('title',title='第一抬头')
        self.write('title',title='第二抬头',tax='ABC1234567')
        self.assertEqual(len(self.read()['titles']),2)
        with self.assertRaisesRegex(ValueError,'税号'):
            self.invoice(kind='专票')
        with self.assertRaisesRegex(ValueError,'净额'):
            self.invoice(amount=8400)
        with self.assertRaisesRegex(ValueError,'抬头'):
            self.invoice(title_id=3)
        with self.assertRaisesRegex(ValueError,'品名'):
            self.invoice(kind='专票',title_id=2,in_qty=1,incoming='试样')
        self.assertIsNone(self.read()['line']['invoice'])
        self.invoice(kind='专票',title_id=2)
        a=self.read()['line']['invoice']
        self.assertEqual(a['flags'],[])
        self.assertEqual(a['title']['title'],'第二抬头')
        with self.assertRaisesRegex(ValueError,'重复'):
            self.invoice()
        self.ticket()
        self.assertTrue(self.read()['line']['invoice']['review'])
        with self.assertRaisesRegex(ValueError,'未完成'):
            self.invoice()

    def test_invoice_kind_drafts_are_private_versioned_and_locked_on_application(self):
        self.line()
        self.assertEqual(self.read()['line']['invoice_status'], '未选票种')
        for kind in ('专票', '普票', '', '专票'):
            self.write('invoice_kind', FIN, kind=kind)
            row = self.read('report', FIN)['rows'][0]
            self.assertEqual(row['invoice_kind'], kind)
            self.assertEqual(row['invoice_status'], '待申请' if kind else '未选票种')
            self.assertIsNone(row['invoice'])
        for bad in (None, '增值税', 0, True):
            with self.assertRaises(ValueError):
                self.write('invoice_kind', FIN, kind=bad)
        with self.assertRaisesRegex(ValueError, '版本'):
            self.write('invoice_kind', FIN, kind='普票', version=1)
        for who in (OPS, dict(name='edit', role='editor'), VIEW, dict(VIEW,role='admin')):
            with self.assertRaises(PermissionError):
                self.write('invoice_kind', who, kind='普票')
            with self.assertRaises(PermissionError):
                self.issued(who=who)
        self.write('title', title='第二抬头', tax='ABC1234567')
        with self.assertRaisesRegex(ValueError,'票种'):
            self.invoice()
        self.invoice(kind='专票')
        with self.assertRaisesRegex(ValueError,'锁定'):
            self.write('invoice_kind', FIN, kind='')
        self.handoff()
        self.issued(kind='专票')
        for result in (self.read(who=OPS)['line'], self.read('report',OPS)['rows'][0]):
            self.assertIsNone(result['invoice'])
            self.assertFalse({'invoice_kind','invoice_qty','invoice_status'} & result.keys())
            self.assertNotIn('OUT-001',str(result))

    def test_invoice_issued_requires_matched_request_and_actual_invoice(self):
        self.line()
        self.write('title', title='客户公司')
        self.write('title', title='另一抬头')
        with self.assertRaisesRegex(ValueError,'申请'):
            self.issued()
        for fields in (dict(in_no=''),dict(in_no='@123'),dict(incoming='新名称'),dict(name='新名称'),
                       dict(name='新名称',incoming='新名称'),dict(in_amount=7800),dict(in_amount=None),
                       dict(out_qty=2),dict(out_qty=True),dict(in_qty=None),dict(in_diff_confirmed=True)):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.invoice(**fields)
        self.invoice()
        row = self.read('report')['rows'][0]
        self.assertEqual(row['invoice_status'],'待核对销项票')
        self.assertIsNone(row['invoice']['issued'])
        with self.assertRaisesRegex(ValueError,'先登记财务交接'):
            self.issued()
        self.assertIsNone(self.read()['line']['invoice']['issued'])
        self.handoff()
        version = self.read()['version']
        for fields in (dict(title_id=2),dict(out_no='in-001'),dict(out_no=''),dict(out_no='A'*65),
                       dict(name='正装A'),dict(kind='专票'),dict(amount=4800),dict(qty=2),dict(confirmed=1),
                       dict(confirmed=False),dict(version=version-1),dict(actor='伪造')):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.issued(**fields)
        self.assertEqual(self.read()['version'], version)
        self.issued(who=FIN)
        row = self.read('report')['rows'][0]
        self.assertEqual(row['invoice_status'],'三方一致')
        self.assertEqual(row['invoice']['issued']['actor'],FIN['name'])
        self.assertEqual(row['invoice']['issued']['day'],'2026-11-08')
        with self.assertRaisesRegex(ValueError,'重复'):
            self.issued()
        self.ticket(who=OPS, kind='仅退款', state='已确认', refund=50)
        self.assertEqual(self.read()['line']['invoice_status'],'需复核')
        with self.assertRaisesRegex(ValueError,'覆盖'):
            self.invoice(amount=7750)
        self.assertEqual(self.read()['line']['invoice']['issued']['amount'],7800)

    def test_quantity_exception_requires_matching_supply_total_confirmation_and_evidence(self):
        self.line()
        self.write('title',title='客户公司')
        for fields in ({},dict(in_diff_reason='折算'),dict(in_diff_confirmed=True),
                       dict(in_diff_confirmed=1,in_diff_reason='折算'),
                       dict(in_diff_confirmed=True,in_diff_reason='折算',in_amount=4799)):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.invoice(in_qty=1, **fields)
        self.invoice(who=FIN,in_qty=1,in_diff_confirmed=True,in_diff_reason='按 3 件一组折算')
        self.assertEqual(self.read()['line']['invoice_status'],'待核对销项票')
        self.handoff()
        self.issued()
        row = self.read('report')['rows'][0]
        self.assertEqual(row['invoice_status'],'已核差异')
        self.assertEqual(row['invoice']['actor'],FIN['name'])
        self.assertEqual(row['invoice']['in_diff_reason'],'按 3 件一组折算')
        self.assertEqual(row['invoice']['issued']['qty'],3)

    def test_invoice_number_can_span_lines_but_not_conflicting_headers(self):
        self.line()
        self.write('title', title='客户公司', tax='ABC1234567')
        self.write('title', title='第二抬头')
        self.invoice()
        self.handoff()
        self.issued(out_no='OUT_001')
        for suffix, client, title_id, kind in (('1','下游',1,'普票'),('2','下游',1,'专票'),
                                               ('3','下游',2,'普票'),('4','另一客户',3,'普票')):
            with self.subTest(suffix=suffix), patch(__name__+'.LINE','JKY-'+suffix*64):
                self.publish()
                self.line(client=client)
                if client != '下游':
                    self.write('title',title='客户公司',tax='ABC1234567')
                self.invoice(title_id=title_id,kind=kind,in_no='IN-MULTI-'+suffix)
                self.handoff()
                if suffix == '1':
                    self.issued(out_no='out_001')
                else:
                    with self.assertRaisesRegex(ValueError,'其他客户、抬头或票种'):
                        self.issued(out_no='out_001',kind=kind,title_id=title_id)
                    self.assertIsNone(self.read()['line']['invoice']['issued'])
                    self.issued(out_no='out-'+suffix,kind=kind,title_id=title_id)
                self.assertEqual(self.read()['line']['invoice_status'],'三方一致')

    def test_invoice_net_quantity_and_amount_after_returns(self):
        self.line()
        self.write('title', title='客户公司')
        self.invoice()
        self.ticket(state='已确认',carrier='快递',tracking='111')
        self.ticket(kind='仅退款',state='已确认',refund=150)
        self.ticket(kind='换货',state='已确认',refund=0,carrier='物流',tracking='222',replacement='223')
        self.ticket(kind='拦截',state='已确认',carrier='快递',tracking='333')
        row=self.read()['line']
        self.assertEqual((row['invoice_status'],row['invoice_qty']),('需复核',1))
        with self.assertRaisesRegex(ValueError,'复核'):
            self.issued()
        with self.assertRaisesRegex(ValueError,'净件数'):
            self.invoice(amount=2450)
        self.invoice(amount=2450,out_qty=1)
        self.handoff()
        self.issued(amount=2450,qty=1)
        self.assertEqual(self.read()['line']['invoice_status'],'三方一致')

    def test_legacy_invoice_requires_supplement_before_issuing(self):
        self.line()
        self.write('title',title='客户公司')
        self.invoice()
        line = desk._load(self.db, LINE)
        del line['invoice_kind']
        for field in ('in_no','out_qty','issued','actor','day','in_diff_reason','in_diff_confirmed'):
            del line['invoice'][field]
        self.db.execute('UPDATE sd_lines SET payload=?',(json.dumps(line),))
        self.db.commit()
        r = self.read('report')['rows'][0]
        self.assertEqual((r['invoice_kind'],r['invoice_status']),('普票','需复核'))
        self.assertIn('历史申请',r['invoice']['flags'][0])
        with self.assertRaisesRegex(ValueError,'复核'):
            self.issued()
        self.assertEqual(desk._load(self.db, LINE),line)
        self.invoice()
        self.handoff()
        self.issued()
        self.assertEqual(self.read()['line']['invoice_status'],'三方一致')
        self.publish(qty=4)
        self.assertEqual(self.read()['line']['invoice_status'],'需复核')

    def test_invoice_new_actions_respect_closing_and_source(self):
        self.line()
        self.write('title',title='客户公司')
        self.publish(qty=4)
        with self.assertRaisesRegex(ValueError,'原单有变'):
            self.write('invoice_kind', FIN, kind='专票')
        self.publish()
        self.invoice()
        self.publish(qty=4)
        with self.assertRaisesRegex(ValueError,'原单有变'):
            self.issued()
        self.publish()
        self.db.execute('UPDATE fin_control SET closed_through=?',(DAY,))
        self.db.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError,'关闭'):
            self.issued()
        with self.assertRaisesRegex(sqlite3.IntegrityError,'关闭'):
            self.write('invoice_kind',FIN,kind='专票')

    def test_amounts_and_extra_input(self):
        for bad in (-1, True, 12.1, '10',10001):
            with self.assertRaises(ValueError):
                self.write('rate', platform='平台1',bps=bad)
        with self.assertRaisesRegex(ValueError,'额外字段'):
            self.line(order_no='伪造订单')
        self.assertEqual(self.read()['version'],0)

    def test_staff_by_plan_only_and_no_invoice_access(self):
        editor = dict(name='editor-a', role='editor')
        self.write('rule', FIN, client='下游', sku='GOOD01', sale=2600, supply=1600)
        self.write('rule', FIN, client='下游', sku='GOOD01', sale=2500, supply=1600, starts=DAY, ends=DAY)
        self.write('rate', FIN, platform='平台1', bps=250)
        self.assertEqual(self.read('source',editor)['snapshot']['total'],1)
        opts = dict(sale=2500,freight=None,packing=None,other=None)
        for change in (dict(sale=2600),dict(sale=1),dict(sku='错'),dict(client='错'),
                       dict(supply=0),dict(freight=0),dict(other=100)):
            with self.assertRaises(PermissionError):
                self.line(who=OPS,note='改',**dict(opts,**change))
        self.line(who=OPS,**opts)
        self.assertIn('活动价',self.read(who=editor)['line']['price_source'])
        self.write('rate', FIN, platform='平台1', bps=500)
        self.line(who=editor,note='补备注',**opts)
        self.assertEqual(self.read()['line']['bps'],250)
        with self.assertRaises(PermissionError):
            self.line(who=OPS,note='改',**dict(opts,sale=1))
        with self.assertRaises(PermissionError):
            self.write('title',editor,title='非授权')
        self.write('title',FIN,title='仅财务可见',tax='ABC1234567')
        with self.assertRaises(PermissionError):
            self.invoice(who=OPS,amount=7500)
        self.invoice(who=FIN,amount=7500)
        for user in (editor,OPS):
            for view in ('line','report'):
                result=self.read(view,user)
                self.assertNotIn('titles',result)
                self.assertNotIn('ABC1234567',str(result))
                self.assertNotIn('仅财务可见',str(result))
        self.ticket(who=editor)
        self.assertTrue(self.read(who=FIN)['line']['invoice']['review'])

    def test_source_quarantine_and_archived_invoice(self):
        self.line()
        self.write('title',title='抬头')
        self.invoice()
        self.publish(status='5010')
        r=self.read('report',FIN)
        self.assertEqual((r['summary'],r['held']),({},1))
        self.assertIn('取消',r['rows'][0]['hold'])
        self.assertTrue(r['rows'][0]['invoice']['review'])
        with self.assertRaisesRegex(ValueError,'原单有变'):
            self.ticket()
        self.publish()
        self.assertEqual(self.read('report',FIN)['summary']['net'],7800)
        self.assertFalse(self.read(who=FIN)['line']['invoice']['review'])
        with patch.dict(os.environ,dict(ERP_JKY_ORDERS_FILE='')):
            self.assertIn('同步窗口',self.read(who=OPS)['line']['hold'])
            self.assertEqual(self.read('report',FIN)['held'],1)
            with self.assertRaisesRegex(ValueError,'同步窗口'):
                self.invoice()
        with patch.object(order_snapshot,'_now',return_value=datetime(2026,11,9,10)):
            self.assertIn('24 小时',self.read('report',FIN)['rows'][0]['hold'])
            with self.assertRaisesRegex(ValueError,'24 小时'):
                self.invoice()

    def test_deduplicate_ticket_and_wait_for_margin(self):
        self.write('rate',platform='平台1',bps=250)
        self.line()
        self.ticket(kind='仅退款',reference='RF-1')
        self.assertIsNone(self.read()['totals']['margin'])
        self.ticket(kind='仅退款',state='已确认',ticket=1,reference='RF-1')
        for ref in ('','ＲＦ-１','rf-1'):
            with self.assertRaisesRegex(ValueError,'已有'):
                self.ticket(kind='仅退款',state='已确认',reference=ref)
        self.ticket(kind='仅退款',state='已确认',reference='RF-2')
        self.ticket(kind='换货',state='已确认',refund=0,carrier='物流',tracking='ABC',replacement='OUT')
        with self.assertRaisesRegex(ValueError,'物流单号'):
            self.ticket(kind='拦截',state='已确认',refund=0,carrier='物流',tracking='ＡＢＣ')
        self.assertEqual(self.read('report')['summary']['net'],2600)

    def roll(self, rows=None, day='2026-11-08', start=None):
        order_snapshot.publish(self.source,dict(start=start or day+' 00:00:00',end=day+' 09:00:00',
                               observed_at=day+' 09:05:00',rows=rows or []))

    def check_args(self):
        return dict(order_no='123456789123456789', source_hash=self.read()['line']['source_hash'],
                    day=desk.trade.today().isoformat(), evidence='对账档案／11-08-01', confirmed=True)

    def test_legacy_cancelling_line_cannot_be_revived_after_rollover(self):
        self.line()
        with self.db:
            self.db.execute("UPDATE sd_lines SET payload=json_set(payload,'$.source.status','4121')")
        self.roll()
        self.assertFalse(self.read()['line']['reviewable'])
        with self.assertRaisesRegex(ValueError,'取消'):
            self.write('recheck',FIN,**self.check_args())

    def test_check_rollover_valid_one_beijing_day(self):
        self.line()
        self.write('title', FIN, title='下游企业')
        args=self.check_args()
        self.assertFalse(self.read()['line']['reviewable'])
        with self.assertRaisesRegex(ValueError,'窗口内'):
            self.write('recheck',FIN,**args)
        self.roll()
        self.assertTrue(self.read('report',FIN)['rows'][0]['reviewable'])
        self.assertFalse(self.read(who=OPS)['line']['reviewable'])
        with self.assertRaisesRegex(ValueError,'超出同步窗口'):
            self.ticket()
        for user in (OPS, VIEW, dict(name='editor',role='editor')):
            with self.assertRaises(PermissionError):
                self.write('recheck',user,**args)
        for invalid in (dict(day=DAY),dict(order_no='1234'),dict(source_hash='0'*64),
                        dict(confirmed=1),dict(confirmed=False),dict(evidence=''),dict(version=0)):
            with self.assertRaises(ValueError):
                self.write('recheck',FIN,**dict(args,**invalid))
        self.write('recheck',FIN,**args)
        for user in (FIN,ADMIN,OPS):
            ledger=self.read('report',user)
            self.assertEqual(ledger['summary']['net'],7800)
            self.assertTrue(ledger['rows'][0]['reviewed_today'])
        for user in (OPS,VIEW):
            self.assertNotIn(args['evidence'],str(self.read(who=user)))
        self.assertNotIn(args['evidence'],str(self.read('report',OPS)))
        self.assertEqual(self.read()['line']['last_check'],
                         dict(day=args['day'],actor=FIN['name'],evidence=args['evidence']))
        with self.assertRaisesRegex(ValueError,'已复核'):
            self.write('recheck',ADMIN,**args)
        self.invoice(who=FIN)
        self.ticket(who=OPS,kind='仅退款',state='已确认',day='2026-11-08')
        self.assertEqual(self.read('report',FIN)['summary']['net'],5200)
        with patch.object(desk.trade,'today',return_value=datetime(2026,11,9).date()), \
                patch.object(order_snapshot,'_now',return_value=datetime(2026,11,9,10)):
            self.roll(day='2026-11-09')
            self.assertEqual(self.read('report')['summary'],{})
            self.assertTrue(self.read()['line']['reviewable'])
            self.assertFalse(self.read()['line']['reviewed_today'])
            with self.assertRaisesRegex(ValueError,'今日'):
                self.write('recheck',FIN,**args)
            self.write('recheck',ADMIN,**dict(args,day='2026-11-09'))
            self.assertEqual(self.db.execute('SELECT count(*) FROM sd_rechecks').fetchone()[0],2)

    def test_archival_check_never_overrides_changed_corrupt_or_stale_source(self):
        self.line()
        args=self.check_args()
        original=self.read()['line']['source']
        def blocked():
            self.assertFalse(self.read()['line']['reviewable'])
            self.assertTrue(self.read('report')['rows'][0]['hold'])
            with self.assertRaises(ValueError):
                self.write('recheck',FIN,**args)
            with self.assertRaises(ValueError):
                self.ticket()
        self.roll(start=DAY+' 13:00:00')
        blocked()  # the order falls within this window, its disappearance is anomalous
        self.roll([dict(original,line_id='JKY-'+'a'*64)])
        blocked()  # same order, different line
        self.roll([dict(original,qty=4)])
        blocked()
        self.roll([dict(original,status='5010')])
        blocked()
        with patch.dict(os.environ,dict(ERP_JKY_ORDERS_FILE='')):
            blocked()
        self.source.write_bytes(b'not-a-snapshot')
        blocked()
        self.roll()
        with patch.object(order_snapshot,'_now',return_value=datetime(2026,11,9,10)):
            blocked()
        self.write('recheck',FIN,**args)
        self.roll([dict(original,status='5010')])
        blocked()
        self.assertFalse(self.read()['line']['reviewed_today'])
        with patch.dict(os.environ,dict(ERP_JKY_ORDERS_FILE='')):
            blocked()

    def test_archival_check_closed_month_reporting_only(self):
        self.line()
        self.write('title', FIN, title='下游企业')
        self.db.execute("UPDATE fin_control SET closed_through='2026-11-30'")
        self.db.commit()
        stored = self.db.execute('SELECT payload FROM sd_lines').fetchone()[0]
        with patch.object(desk.trade,'today',return_value=datetime(2026,12,1).date()), \
                patch.object(order_snapshot,'_now',return_value=datetime(2026,12,1,10)):
            self.roll(day='2026-12-01')
            self.write('recheck', FIN, **self.check_args())
            result = self.read('report', FIN, start='2026-11-01', end='2026-11-30')
            self.assertEqual(result['summary']['net'],7800)
            self.assertTrue(result['rows'][0]['closed'])
            with self.assertRaisesRegex(sqlite3.IntegrityError,'关闭'):
                self.ticket(day='2026-12-01')
            with self.assertRaisesRegex(sqlite3.IntegrityError,'关闭'):
                self.invoice(who=FIN)
            self.assertEqual(self.db.execute('SELECT payload FROM sd_lines').fetchone()[0],stored)
