"""Read-only sales and warehouse checks with isolated snapshots, no outside network."""
from contextlib import closing
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

import test_local_operations as fixture
from qa import invoice_web_screen as web,local_operations as ops


class InventoryOperations(unittest.TestCase):
    def setUp(self):
        self.context=fixture.Operations()
        self.addCleanup(self.context.doCleanups)
        self.context.setUp()
        self.f=self.context.fixture
        self.root=self.context.root
        self.read=self.context.read

    def test_indirect_cycles_duplicate_and_reused_materials(self):
        def link(code,material):
            return dict(feature='绑定产品辅料管理',code=code,material=material,qty=0.001)
        ops.validate_materials([link('A','C'),link('B','C'),link('C','D')])
        for invalid in ([link('A','A')],[link('A','B'),link('A','B')],
                        [link('A','B'),link('B','C'),link('C','A')],[link('A','')]):
            with self.assertRaises(ValueError):
                ops.validate_materials(invalid)

    def sales(self,*extra):
        self.f.start=self.f.start[:10]+' 00:00:00'
        def line(n,**values):
            return self.f.row(n,sku='F3',barcode='008',ordered_at=self.f.start,**values)
        self.f.old(line(1,source_platform='店甲',qty=2),line(2,source_platform='店乙',qty=3),
                   line(3,status='5010',source_platform='店甲',qty=7),
                   *(line(i,**data) for i,data in enumerate(extra,4)))
        self.evidence=patch.object(ops.restock,'read',return_value=({('1','1','8','件'):(1,0,1,20)},''))
        self.evidence.start()
        self.addCleanup(self.evidence.stop)

    def test_two_platforms_share_one_stock_and_floor_and_eta(self):
        self.sales()
        result=self.read('补货建议',platform='店甲',days='2')
        row,=result['rows']
        self.assertEqual(result['platforms'],['店乙','店甲'])
        self.assertEqual((row['sold'],row['platform_sold'],row['target'],row['suggested']),(5,2,15,13))
        self.assertEqual(self.read('全平台补货建议',days='2',floor='17')['rows'][0]['suggested'],15)
        self.assertEqual(self.read('补货建议',platform='店乙',days='2')['rows'][0]['suggested'],13)
        self.assertEqual(self.read('补货建议',platform='无销量')['total'],0)
        self.context.items[0]['useQuantity']=99
        self.context.write_stock()
        report=self.read('全平台补货建议')
        self.assertEqual(report['summary']['no_need'],1)
        self.assertEqual(report['summary']['pending'],1)
        self.assertEqual({r['sku']:r['suggested'] for r in report['rows']},{'F3':0,'F4':None})

    def test_unknown_warehouse_or_conflicting_variant_is_not_auto_ordered(self):
        self.sales(dict(warehouse_name=''))
        self.assertIsNone(self.read('补货建议',query='F3')['rows'][0]['suggested'])
        self.sales(dict(spec='10ml × 2'))
        found=self.read('补货建议',query='F3')['rows'][0]
        self.assertIsNone(found['suggested'])
        self.assertIsNone(found['sold'])

    def test_platform_and_advanced_order_filters_are_scoped(self):
        for params in [dict(feature='订单管理',source='web'),dict(feature='全平台补货建议',platform='店乙'),
                       dict(feature='补货建议',candidate='1'),dict(feature='订单标发',candidate='2'),
                       dict(feature='售后订单',source='x'),dict(feature='商品管理',order_from='2026-01-01'),
                       dict(feature='订单管理',order_from='2026-12-23',order_to='2026-12-22')]:
            with self.assertRaises(ValueError):
                ops._params(params)

    def test_linked_web_refund_one_header_never_books_or_duplicates(self):
        self.f.old(self.f.row(1),self.f.row(2,order_no='S-1',web_order_no='0001'))
        quote=self.root/'quote-web.json'
        quote.write_text('{}')
        quote.chmod(0o600)
        data=dict(version=1,bound=web._bound(self.context.path),loaded_at=str(self.f.now),cases=1,
                  details=2,active=0,pending_quotes=0,active_rows=0,
                  matches=[dict(lines=[self.f.row(i)['line_id'] for i in (1,2)],
                                exact=None,state='success',pending=True,cents=44300)])
        path=self.root/web.FILE
        path.write_text(json.dumps(data))
        path.chmod(0o600)
        result=self.read('售后订单',source='web')
        lead,=result['rows']
        self.assertEqual((lead['source'],lead['refund'],lead['sku']),('web',44300,''))
        self.assertEqual(result['summary']['web_unique'],0)
        self.assertEqual(self.read('售后订单',source='erp')['total'],0)
        self.assertEqual(self.read('售后订单',source='jackyun_platform')['total'],0)
        data['matches'][0]['exact']=self.f.row(2)['line_id']
        path.write_text(json.dumps(data))
        precise=self.read('售后订单',source='web')
        self.assertEqual(precise['rows'][0]['sku'],'F2')
        self.assertEqual(precise['summary']['web_unique'],1)
        quote.write_text('{"changed":true}')
        stale=self.read('售后订单')
        self.assertEqual(stale['summary']['web_source'],'invalid')
        self.assertEqual(stale['rows'],[])

    def test_local_ticket_current_adjustment_without_private_notes(self):
        path=self.root/'tickets.sqlite3'
        row=self.f.row(3)
        ticket=dict(kind='退款',state='已处理',qty=1,refund=66,day='2026-12-22',note='隐私')
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE sd_lines(line_id,day,payload)')
            db.execute('CREATE TABLE sd_adjustment_events(id,line_id,payload)')
            db.execute('INSERT INTO sd_lines VALUES(?,?,?)',(row['line_id'],ticket['day'],json.dumps(dict(source=row,tickets=[]))))
            db.execute('INSERT INTO sd_adjustment_events VALUES(?,?,?)',(1,row['line_id'],json.dumps(dict(source=row,tickets=[ticket]))))
        path.chmod(0o600)
        with patch.dict(os.environ,ERP_DB=str(path)):
            result=self.read('售后订单',source='erp')
        self.assertNotIn('隐私',str(result))
        self.assertEqual(result['rows'][0]['refund'],66)
