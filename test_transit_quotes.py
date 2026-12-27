"""Offline regression checks for the in-transit counters. Never open a real ledger."""
from contextlib import ExitStack, closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import order_snapshot as snap
from qa import transit_quotes as transit
from test_invoice_source_review import DAY, export, line, quote


def sale(i=1, **kw):
    return line(i, **dict({'status':'6000','order_no':'private-order-'+str(i)}, **kw))


def web(i=1, **kw):
    return export(i, **dict({'订单状态':'发货在途','订单编号':'private-order-'+str(i)}, **kw))


class TransitQuotes(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        root=Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.path=root/'orders.sqlite3'
        self.frame=root/'quote-web.json'
        self.db=root/'local-acceptance'/'local.sqlite3'
        self.db.parent.mkdir(mode=0o700)
        with closing(sqlite3.connect(self.db)) as con,con:
            con.execute('CREATE TABLE erp_settings(key TEXT PRIMARY KEY,value TEXT)')
            con.execute("INSERT INTO erp_settings VALUES ('local_jky_ledger','acceptance-v1')")
        self.db.chmod(0o600)
        for ctx in (patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_FULL_SUITE='0',
                               ERP_JKY_ORDERS_FILE=str(self.path),ERP_DB=str(self.db)),
                    patch('source_calibration.ROOT',root),patch.object(snap,'_now',return_value=datetime(2026,12,3)),
                    patch('socket.socket.connect',side_effect=AssertionError('network forbidden'))):
            self.stack.enter_context(ctx)

    def stage(self,rows=None,web_rows=None,offers=None):
        snap.publish(self.path,dict(start=DAY+' 00:00:00',end=DAY+' 23:59:59',
                                     observed_at=DAY+' 23:59:59',rows=rows or [sale()]))
        doc={'orders':[web()] if web_rows is None else web_rows,
             'quotes':[quote()] if offers is None else offers}
        self.frame.write_text(json.dumps(doc))
        self.frame.chmod(0o600)

    def report(self):
        result=transit.report(self.path.parent,self.path,{})
        if result['state']=='ready':
            self.assertEqual(result['candidates'],result['matched']+result['differences']+result['conflicts'])
            self.assertEqual(result['tax_pending']+result['tax_verified'],result['matched'])
            self.assertEqual(sum(result['reasons'].values()),result['conflicts'])
            self.assertLessEqual(result['candidates'],result['eligible'])
        return result

    def page(self,offset='0'):
        return transit.exceptions(self.path.parent,self.path,{'offset':offset})

    def test_page_is_pinned_to_the_summary_and_never_serializes_customer_fields(self):
        self.stage([sale(i,source_client='private-client') for i in range(1,14)],
                   [web(i) for i in range(1,14)], [quote(报价='12.01')])
        with patch.object(transit,'_orders',wraps=transit._orders) as scan:
            summary=self.report()
            first=self.page()
            later=self.page('10')
            self.assertEqual(scan.call_count,1)
        self.assertNotIn('rows',summary)
        self.assertEqual(summary['variance_cents'],13*(999-1201)*2)
        self.assertEqual((first['total'],first['offset'],later['offset']),(13,0,10))
        self.assertEqual((len(first['rows']),len(later['rows'])),(10,3))
        rows=first['rows']+later['rows']
        self.assertEqual(len({r['line_id'] for r in rows}),13)
        allowed={'line_id','order_no','web_order_no','sku','spec','qty','goods_name','reason','kind',
                 'offer','sale','source_ref','key'}
        for r in rows:
            self.assertEqual((r['kind'],r['sale'],r['offer']),('difference',999,1201))
            self.assertTrue(set(r)<=allowed)
            self.assertTrue(r['reason'])
        self.assertNotIn('private-client',json.dumps(rows))
        first['rows'][0]['reason']='changed'
        self.assertNotEqual(self.page()['rows'][0]['reason'],'changed')
        self.assertEqual(self.page('20')['rows'],[])
        self.stage()
        self.assertEqual(self.page()['rows'],[])

    def test_exception_conflict_omits_all_prices_and_may_omit_task(self):
        self.stage([sale(source_sale_unit_cents=0,sale_cents=0)],[web(单价='0')])
        with patch.object(transit.local_wms,'_open',side_effect=ValueError('unavailable')):
            row,=self.page()['rows']
        self.assertEqual(row['kind'],'conflict')
        self.assertFalse({'offer','sale','source_ref','key'}&set(row))

    def test_signed_difference_weights_quantity_and_skips_conflicts(self):
        self.stage([sale(qty=3,source_sale_unit_cents=1199,sale_cents=3597),
                    sale(2,source_sale_unit_cents=899,sale_cents=1798),
                    sale(3,source_sale_unit_cents=100000,sale_cents=100000)],
                   [web(数量='3',单价='11.99'),web(2,单价='8.99'),web(3,单价='1000')])
        result=self.report()
        self.assertEqual((result['differences'],result['conflicts']),(2,1))
        self.assertEqual(result['variance_cents'],200*3-100*2)

    def test_reference_uses_complete_order_even_when_second_line_is_flagged(self):
        second=sale(2,order_no=sale()['order_no'],web_order_no='W1',sku='Y')
        web2=web(2,订单编号=web()['订单编号'],网店订单号='W1',货品编号='Y')
        self.stage([sale(),second],[web(),web2],[quote(),quote(货品编号='Y',报价='12')])
        row,=self.page()['rows']
        self.assertEqual(row['kind'],'difference')
        self.assertEqual((row['line_id'],row['key']),(second['line_id'],sale()['line_id']))
        self.assertRegex(row['source_ref'],'^[0-9a-f]{64}$')

    def test_offset_and_binding_guards(self):
        self.stage(offers=[quote(报价='12.01')])
        self.assertEqual(self.page()['total'],1)
        for args in ({},{'offset':'0','q':''},{'offset':0},{'offset':'01'},
                     {'offset':'11'},{'offset':'600010'},{'offset':'-10'},{'offset':' 0'}):
            with self.subTest(args=args),self.assertRaises(ValueError):
                transit.exceptions(self.path.parent,self.path,args)
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='reports'),self.assertRaises(ValueError):
            self.page()
        with patch.dict(os.environ,ERP_DB=str(self.path)):
            self.assertEqual(self.page(),{'state':'unavailable'})
        self.frame.chmod(0o644)
        self.assertEqual(self.page(),{'state':'unavailable'})

    def test_eligible_counts_and_private_cache(self):
        self.stage([sale(),sale(2,gift=1),sale(3,status='9090'),sale(4,status='5010'),
                    sale(5,sku='Y'),sale(6,source_sale_unit_cents=799,sale_cents=1598)],
                   [web(),web(2,赠品='是'),web(3,订单状态='已完成'),web(4,订单状态='已取消'),
                    web(5,货品编号='Y'),web(6,单价='7.99')])
        paths=(self.path,self.frame,self.db)
        before=[p.read_bytes() for p in paths]
        result=self.report()
        self.assertEqual(tuple(result[k] for k in ('eligible','candidates','orders','matched','differences',
                         'conflicts','restored','sheets','skus','tax_pending')), (3,2,2,1,1,0,0,1,1,1))
        self.assertEqual(result['coverage_end'],DAY+' 23:59:59')
        for secret in ('private-order-','9.99','商品','门店','W1','line_id','barcode','客户编号'):
            self.assertNotIn(secret,json.dumps(result,ensure_ascii=False))
        result['reasons']['poison']=1
        self.assertEqual(self.report()['reasons'],{})
        self.assertEqual(before,[p.read_bytes() for p in paths])
        self.stage(offers=[quote(报价='10.00')])
        self.assertEqual(self.report()['differences'],1)

    def test_inclusive_start_exclusive_end(self):
        for start,end,count in ((DAY+' 12:15:00','',1),(DAY+' 12:15:01','',0),
                                (DAY+' 01:00:00',DAY+' 12:15:00',0),('','',0)):
            self.stage(offers=[quote(**{'有效时间（起）':start,'有效时间（止）':end})])
            self.assertEqual(self.report()['matched'],count)
        for field in ({'状态':'待审核'},{'作废时间':DAY+' 12:00:00'},{'货品状态':'已变更'}):
            self.stage(offers=[quote(**field)])
            self.assertEqual(self.report()['candidates'],0)
        self.stage(offers=[quote(**{'有效时间（起）':'not-a-date'})])
        self.assertEqual(self.report(),{'state':'unavailable'})

    def test_price_and_identity_conflicts_never_count_as_differences(self):
        for rows,other,offers in (
              ([sale(source_sale_unit_cents=0,sale_cents=0)], [web(单价='0')],[quote(报价='0')]),
              ([sale(sale_cents=999)], [web()],[quote()]),
              ([sale(unit='')], [web()], [quote()]),
              ([sale()], [web(same_source=True)], [quote()]),
              ([sale()], [web(订单状态='已完成')], [quote()]),
              ([sale()], [web(单价='10')], [quote()]),
              ([sale()], [web()], [quote(报价='0')]),
              ([sale()], [web()], [quote(规格='30ml×3')]),
              ([sale()], [web()], [quote(单位='盒')]),
              ([sale()], [web()], [quote(销售渠道='其他渠道')]),
              ([sale()], [web()], [quote(),quote(客户报价单号='another')])):
            with self.subTest(case=offers):
                self.stage(rows,other,offers)
                result=self.report()
                self.assertEqual((result['conflicts'],result['matched'],result['differences']),(1,0,0))

    def test_no_assumption_about_tax_and_currency(self):
        self.stage()
        self.assertEqual(self.report()['tax_verified'],0)
        self.stage(web_rows=[web(是否含税='是')],offers=[quote(是否含税='是')])
        self.assertEqual(self.report()['tax_verified'],1)
        for change in ({'币种':'USD'},{'是否含税':'否'},{'tax_included':False}):
            self.stage(offers=[quote(**change)])
            self.assertEqual(self.report()['reasons'],{'tax_or_currency':1})

    def test_units_require_one_matching_inventory_variant(self):
        for units,matched in (({'瓶'},1),({'瓶','箱'},0),(set(),0)):
            self.stage([sale(unit='',barcode='')])
            book=transit.book
            refs=book._refs(book._signature(self.path))
            catalog={'X':dict(name='商品',variants=[dict(spec='30ml',barcode='001',skuId='9')])}
            inventory={('X','商品','30ml','001','9'):units}
            with patch.object(book,'_refs',return_value=refs._replace(catalog=catalog,units=inventory)):
                result=self.report()
                self.assertEqual((result['restored'],result['matched']),(matched,matched))
                self.assertEqual(result['conflicts'],1-matched)

    def test_crm_customer_must_match_both_order_ids_and_web_export(self):
        for other in ([],[web(客户编号='other')],[web(网店订单号='other')],[web(规格='30ml×2')]):
            self.stage(web_rows=other)
            with closing(sqlite3.connect(self.path)) as db,db:
                db.execute('CREATE TABLE crm(line_id TEXT PRIMARY KEY,code TEXT,channel TEXT)')
                db.execute('INSERT INTO crm VALUES(?,?,?)',(sale()['line_id'],'C','42'))
            self.assertEqual(self.report()['conflicts'],1)

    def test_multiline_siblings_and_duplicate_rows(self):
        row2=sale(2,order_no=sale()['order_no'],web_order_no='W1',sku='Y')
        web2=web(2,订单编号=web()['订单编号'],网店订单号='W1',货品编号='Y')
        offers=[quote(),quote(货品编号='Y')]
        self.stage([sale(),row2],[web(),web2],offers)
        result=self.report()
        self.assertEqual((result['orders'],result['matched'],result['skus']),(1,2,2))
        self.stage([sale(),row2],[web()],offers)
        self.assertEqual(self.report()['matched'],0)
        self.stage([sale(),dict(row2,sku='X')],[web(),web()],offers)
        self.assertEqual(self.report()['conflicts'],2)

    def test_denies_different_owner_scope_and_missing_marker_even_on_cache_hit(self):
        self.stage()
        self.assertEqual(self.report()['matched'],1)
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT='reports'),self.assertRaises(ValueError):
            self.report()
        with self.assertRaises(ValueError):
            transit.report(self.path.parent,self.path,{'customer':'X'})
        with self.assertRaises(ValueError):
            transit.report(self.db.parent,self.path,{})
        with patch.dict(os.environ,ERP_DB=str(self.path)):
            self.assertEqual(self.report()['state'],'unavailable')
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute('DELETE FROM erp_settings')
        self.assertEqual(self.report(),{'state':'unavailable'})

    def test_unsafe_or_missing_evidence_fails_closed(self):
        self.stage()
        self.frame.chmod(0o644)
        self.assertEqual(self.report(),{'state':'unavailable'})
        self.frame.unlink()
        self.assertEqual(self.report(),{'state':'unavailable'})
