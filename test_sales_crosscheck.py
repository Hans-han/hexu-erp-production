"""Verify isolated comparison data, two editable draft prices and one-click matching."""
from unittest import TestCase
from qa.sales_catalog import comparison, review_price
import sqlite3


class CardPrice(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE local_price_review_events (
            id INTEGER PRIMARY KEY,actor INTEGER,line TEXT,signature TEXT,operation TEXT,
            origin_value INTEGER,sales_value INTEGER,reason TEXT,request_id TEXT,
            UNIQUE(actor,request_id))""")
        self.who={'id':1}
        self.row=dict(line_id='A',gift=False,status='9090')
        self.item=dict(signature='stamp',price_unit='件',comparison='两边同价',
                       source_sale_unit_cents=1950,local_sale_unit_cents=1950)
        self.req=dict(request_id='card-acceptance-0001')

    def test_unknown_and_converted_fields_are_not_equal(self):
        self.assertEqual(comparison(0,0,'套',True),'两边同价')
        self.assertEqual(comparison(200,200,'',True),'规格或单位待核')
        self.assertEqual(comparison(200,200,'套',False),'规格或单位待核')
        self.assertEqual(comparison(200,None,'套',True),'缺一方价格')
        self.assertEqual(comparison(1950,2000,'件',True),'两边价差')

    def test_one_click_writes_audit_only_and_is_idempotent(self):
        p=dict(self.req,operation='confirm')
        self.assertEqual(review_price(self.db,self.who,self.row,self.item,p)['operation'],'confirm')
        self.assertTrue(review_price(self.db,self.who,self.row,self.item,p)['duplicate'])
        self.assertEqual(self.db.execute('SELECT operation,origin_value,sales_value FROM local_price_review_events')
                         .fetchall(),[('confirm',1950,1950)])
        for status in ('4121','5010'):
            with self.assertRaises(ValueError):
                review_price(self.db,self.who,dict(self.row,status=status),self.item,p)

    def test_draft_keeps_both_sides_separate_and_does_not_confirm_difference(self):
        item=dict(self.item,comparison='两边价差',local_sale_unit_cents=2000)
        with self.assertRaises(ValueError):
            review_price(self.db,self.who,self.row,item,dict(self.req,operation='confirm'))
        p=dict(self.req,operation='draft',origin_cents=1900,sales_cents=1950,reason='校对活动价')
        review_price(self.db,self.who,self.row,item,p)
        self.assertEqual(self.db.execute('SELECT operation,origin_value,sales_value FROM local_price_review_events')
                         .fetchall(),[('draft',1900,1950)])
        self.assertEqual((item['source_sale_unit_cents'],item['local_sale_unit_cents']),(1950,2000))
        for invalid in (dict(p,origin_cents=1901),dict(p,origin_cents=1.5),dict(p,reason='')):
            with self.assertRaises(ValueError):
                review_price(self.db,self.who,self.row,item,invalid)

    def test_changed_source_does_not_reuse_effective_price(self):
        import order_snapshot
        from qa.sales_catalog import current_local_price
        base=dict.fromkeys(order_snapshot.BASE_COLUMNS)
        base.update(self.row,sku='A',qty=1,unit='套',spec='新版',source_sale_unit_cents=1950)
        self.assertEqual(current_local_price(base,(1950,'A',base)),(1950,'两边同价'))
        for change in (dict(unit='盒'),dict(qty=2),dict(spec='另一版'),dict(source_sale_unit_cents=1700)):
            with self.subTest(change=change):
                self.assertEqual(current_local_price(dict(base,**change),(1950,'A',base)),
                                 (None,'原单已变，需重新核价'))

    def test_dashboard_quote_and_effective_variances_are_disjoint_filters(self):
        from unittest.mock import patch
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from qa import sales_catalog
        import order_snapshot, json, os
        with TemporaryDirectory() as directory:
            p=Path(directory)/'synthetic.sqlite3'
            columns=order_snapshot.COLUMNS
            first=dict.fromkeys(columns,'')
            first.update(line_id='A',order_no='ORDER-123',web_order_no='WEB-123',sku='P',spec='a',goods_name='样品',
                         qty=1,sale_cents=100,allocated_cents=100,amount_cents=100,gift=0,unit='盒',
                         status='9090',ordered_at='2026-12-24',source_sale_unit_cents=100)
            second=dict(first,line_id='B',order_no='ORDER-124',web_order_no='WEB-124')
            with sqlite3.connect(p) as source:
                source.execute('CREATE TABLE snapshot(format)')
                source.execute('INSERT INTO snapshot VALUES (?)',(order_snapshot.FORMAT,))
                source.execute('CREATE TABLE lines('+','.join(columns)+')')
                source.executemany('INSERT INTO lines VALUES('+','.join('?' for _ in columns)+')',
                                   [[row[k] for k in columns] for row in (first,second)])
            self.db.execute('CREATE TABLE sd_lines(line_id,day,payload)')
            self.db.execute('CREATE TABLE sd_adjustment_events(id,line_id,payload)')
            self.db.execute('INSERT INTO sd_lines VALUES(?,?,?)',('B','2026-12-24',json.dumps(dict(sale=150,sku='P',source=second))))
            self.db.execute('DROP TABLE local_price_review_events')
            who=dict(id=1,role='admin')
            refs={'lines':{'A':{'quoteState':'价差','suggestions':[{'number':'Q1','unit':'盒','amount':'2',
                'reason':'吉客云客户编号、双单号与商品已核对'}]}}}
            with patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance','ERP_JKY_ORDERS_FILE':str(p)}), \
                 patch.object(sales_catalog,'_ADMIN_WARM',None), \
                 patch.object(sales_catalog.catalog_prices,'read',return_value=refs), \
                 patch.object(sales_catalog.jky_goods_brand,'cache',return_value={}), \
                 patch.object(sales_catalog.jky_goods_brand,'project',return_value=('品牌',None,False)) as project:
                query=lambda **args:sales_catalog.handle(self.db,who,'GET',dict(view='crosscheck',**args))
                price=query(filter='原单与ERP价差')
                quote=query(filter='原单与报价价差')
                self.assertEqual([r['line_id'] for r in price['rows']],['B'])
                self.assertEqual([r['line_id'] for r in quote['rows']],['A'])
                self.assertEqual(quote['rows'][0]['quote_cents'],200)
                self.assertEqual(quote['rows'][0]['sheet'],'Q1')
                project.reset_mock()
                self.assertEqual([r['line_id'] for r in query(q='web-123')['rows']],['A'])
                self.assertEqual(project.call_count,1)

                self.db.commit()
                project.reset_mock()
                cold=query()
                self.assertEqual(project.call_count,2)
                project.reset_mock()
                self.assertEqual(query(filter='原单与报价价差')['total'],1)
                query(offset=30)
                self.assertEqual(project.call_count,0)
                # Mutating a caller's DTO does not poison the shared cache.
                cold['rows'][0]['memo']='injected'
                self.assertNotEqual(query()['rows'][0]['memo'],'injected')
                # A changed note invalidates even with the same snapshot.
                signature=cold['rows'][0]['signature']
                self.db.execute('INSERT INTO local_sales_checks VALUES(?,?,?,?,?,?)',
                    (who['id'],'A',signature,'crosscheck','复核记录','2026-12-25'))
                self.db.commit()
                self.assertEqual(query()['rows'][0]['memo'],'复核记录')
                self.assertEqual(project.call_count,2)
                project.reset_mock()
                # An immutable order snapshot replacement (even in-place test
                # edit) at the same path must not return old row amounts.
                with sqlite3.connect(p) as source:
                    source.execute("UPDATE lines SET source_sale_unit_cents=109 WHERE line_id='A'")
                self.assertEqual(query()['rows'][0]['source_sale_unit_cents'],109)
                self.assertEqual(project.call_count,2)
                project.reset_mock()
                with patch.object(sales_catalog.staff_modules,'selection',return_value=['crosscheck']), \
                     patch.object(sales_catalog.sales_scope,'for_user') as scope:
                    scope.return_value.visible.return_value=['B']
                    sales=sales_catalog.handle(self.db,dict(id=2,role='sales'),'GET',dict(view='crosscheck'))
                    self.assertEqual([r['line_id'] for r in sales['rows']],['B'])
                    self.assertEqual(sales['counts']['全部'],1)
                    self.assertEqual(project.call_count,1)
                project.reset_mock()
                self.assertEqual(query()['counts']['全部'],2)
                self.assertEqual(project.call_count,0)

                self.db.execute("UPDATE sd_lines SET payload=? WHERE line_id='B'",
                                (json.dumps(dict(sale=100,sku='P',source=second)),))
                self.db.commit()
                self.assertEqual(query(filter='同价')['total'],1)
                self.assertEqual(project.call_count,2)
                draft_line=query(filter='同价')['rows'][0]
                review_price(self.db,who,second,draft_line,dict(operation='confirm',request_id='cache-audit-00001'))
                self.db.commit()
                project.reset_mock()
                self.assertEqual(query(filter='同价')['rows'][0]['price_review']['operation'],'confirm')
                self.assertEqual(project.call_count,2)
                # Production-size representation: same count, exact price/
                # audit signatures, brand and pinned-order behavior.
                expected=[query(**params) for params in ({},{'filter':'同价'},{'brand':'品牌','line':'B'},{'filter':'已处理'},{'offset':1},{'line':'B','offset':1})]
                with patch.object(sales_catalog,'_MAX_WARM_ROWS',1),patch.object(sales_catalog,'_ADMIN_WARM',None):
                    cases=({}, {'filter':'同价'}, {'brand':'品牌','line':'B'}, {'filter':'已处理'}, {'offset':1}, {'line':'B','offset':1})
                    self.assertEqual([query(**params) for params in cases],expected)
                    project.reset_mock()
                    query(filter='同价')
                    self.assertEqual(project.call_count,1)
                    self.assertEqual(query(q='样品')['counts']['全部'],2)
                    self.assertEqual(query(q='样品',offset=1)['rows'][0]['line_id'],'B')
                    # Earlier edit to A's source invalidated its prior note.
                    self.assertEqual(query(q='复核记录')['total'],0)
                    self.db.execute('UPDATE local_sales_checks SET signature=? WHERE line=?',
                                    (query(q='web-123')['rows'][0]['signature'],'A'))
                    self.db.commit()
                    self.assertEqual(query(q='复核记录')['total'],1)
                    self.assertEqual(query(q='web-124')['rows'][0]['line_id'],'B')
                    self.assertEqual(query(q='不存在')['total'],0)
                    self.db.execute("DELETE FROM local_price_review_events")
                    self.db.commit()
                    self.assertFalse(query(filter='同价')['rows'][0]['price_confirmed'])


class BatchFlow(TestCase):
    def setUp(self):
        import os
        from unittest.mock import patch
        import test_sales_finance as fixture

        class Context(fixture.SalesFinance):
            def publish(self, rows, *args, **kw):
                for row in rows:
                    row.setdefault('unit','件')
                    row.setdefault('source_sale_unit_cents',2600)
                    row['sale_cents']=7800
                    row.setdefault('source_brand','样例品牌')
                return super().publish(rows,*args,**kw)

        self.f=Context()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.context=patch.dict(os.environ,{'ERP_LOCAL_CONTEXT':'acceptance'})
        self.context.start()
        self.addCleanup(self.context.stop)
        self.url=fixture.SALES

    def get(self, **args):
        from urllib.parse import urlencode
        return self.f.admin.call(self.url+'?'+urlencode(dict(view='crosscheck',**args)))

    def entries(self):
        rows=self.get()['rows']
        self.assertEqual(len(rows),2)
        self.assertTrue(all(r['batch_eligible'] for r in rows),rows)
        return [{k:r[k] for k in ('line_id','signature')} for r in rows]

    def post(self,op,entries,expected=200,**extra):
        return self.f.admin.call(self.url,dict(action='crosscheck',operation=op,
            request_id='case-'+op+'-0123456789',entries=entries,**extra),expected=expected)

    def test_indexed_search_keeps_cross_brand_hits_and_order(self):
        import sqlite3
        from qa.sales_catalog import _search_index
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE lines(line_id,order_no,web_order_no,sku,goods_name,spec,barcode)')
        db.executemany('INSERT INTO lines VALUES(?,?,?,? ,?,?,?)',[
            ('1','A','','SKU','普通','',''),('2','B','','','甲牌 联名','',''),('3','B','','','普通','','')])
        index=dict(total={'全部':['2','3','1']},by_brand={'甲牌':{'全部':['1']},'乙牌':{'全部':['2','3']}},
                   brands=[dict(name='甲牌',orders=1,lines=1),dict(name='乙牌',orders=1,lines=2)])
        result=_search_index(db,'*',index,'甲牌')
        self.assertEqual(result['total']['全部'],['2','1'])
        self.assertEqual(result['by_brand']['乙牌']['全部'],['2'])
        self.assertEqual(_search_index(db,'*',index,'sku')['total']['全部'],['1'])
        self.assertEqual(len(index['total']['全部']),3)

    def test_mixed_decisions_are_one_batch(self):
        entries=self.entries()
        self.post('batch_confirm',entries)
        a,b=[r['line_id'] for r in entries]
        for bad in ({a:'专票'},{a:'专票',b:'未知'}):
            self.post('invoice_decision',entries,expected=400,decisions=bad)
            self.assertEqual(self.get(filter='待确认开票')['total'],2)
        self.post('invoice_decision',entries,decisions={a:'普票',b:'无需开票'})
        self.assertEqual([r['invoice_decision'] for r in self.get()['rows']],['普票','无需开票'])

    def test_brand_batch_and_actual_invoice_choices(self):
        self.assertEqual(self.get()['brands'],[dict(name='样例品牌',orders=2,lines=2)])
        self.assertEqual(self.get(brand='样例品牌')['total'],2)
        self.assertEqual(self.get(brand='样例')['total'],0)
        self.assertEqual({k:self.get()['counts'][k] for k in ('待处理','可确认','已处理')},
                         {'待处理':0,'可确认':2,'已处理':0})
        self.assertEqual(self.get(filter='可确认',brand='样例品牌')['total'],2)
        self.assertEqual(self.get(filter='可确认',offset=30)['rows'],[])
        entries=self.entries()
        self.post('invoice_decision',entries,expected=400,need_invoice=True,invoice_kind='专票')
        self.assertEqual(self.post('batch_confirm',entries)['count'],2)
        self.assertEqual(self.get(filter='待确认开票')['total'],2)
        self.assertEqual(self.get(filter='待处理')['total'],2)
        self.assertEqual(self.get(filter='可确认')['total'],0)
        self.post('invoice_decision',entries[:1],need_invoice=True,invoice_kind='专票')
        self.post('invoice_decision',entries[1:],need_invoice=False)
        self.assertEqual([r['invoice_decision'] for r in self.get()['rows']],['专票','无需开票'])
        self.assertEqual(self.get(filter='待确认开票')['total'],0)
        self.assertEqual(self.get(filter='已处理')['total'],2)
        self.assertEqual(self.get(filter='待处理')['total'],0)
        self.assertEqual(self.f.line(1)['line']['invoice_kind'],'专票')
        self.assertEqual(self.f.line(0)['line']['invoice_need'],'none')
        self.assertIsNone(self.f.line(1)['line']['invoice'])

    def test_stale_or_duplicate_line_rejects_whole_batch(self):
        first,second=self.entries()
        for entries in ([first,first],[first,dict(second,signature='e'*64)]):
            self.post('batch_confirm',entries,expected=400)
            self.assertEqual(self.get(filter='待确认开票')['total'],0)
        self.post('batch_confirm',[first,second])
        # A brand filter is exact and doesn't count the same order twice.
        self.f.source[0]['order_no']=self.f.source[1]['order_no']
        self.f.publish(self.f.source)
        self.assertEqual(self.get()['brands'],[dict(name='样例品牌',orders=1,lines=2)])
        self.post('invoice_decision',[first,second],need_invoice=False,expected=400)
        self.assertEqual(self.f.line(1)['line']['invoice_need'],'pending')

    def test_invoice_submission_rolls_back_when_later_line_is_locked(self):
        entries=self.entries()
        self.post('batch_confirm',entries)
        self.f.invoice(0)
        self.post('invoice_decision',entries,need_invoice=False,expected=400)
        self.assertEqual(self.f.line(1)['line']['invoice_need'],'pending')
        self.assertIsNotNone(self.f.line(0)['line']['invoice']['issued'])

    def test_ready_rows_continue_to_the_existing_batch_request(self):
        from urllib.parse import urlencode
        import test_sales_finance as dates
        entries=self.entries()
        self.post('batch_confirm',entries)
        self.post('invoice_decision',entries,need_invoice=True,invoice_kind='专票')
        request=[dict(line_id=x['line_id'],kind='专票',title_id=1,note='模拟批量申请') for x in entries]
        result=self.f.admin.call(self.url,dict(action='invoice_request',entries=request,
                                version=self.f.report()['version']))
        self.assertEqual(result['count'],2)
        queue=self.f.fin.call(self.url+'?'+urlencode(dict(view='invoice_pool',status='pending',
                              start=dates.FIRST,end=dates.SECOND)))
        self.assertEqual(queue['total'],2)
        self.assertTrue(all(row['invoice_request']['status']=='pending' for row in queue['rows']))
        self.assertIsNone(self.f.line(0)['line']['invoice'])

    def test_legacy_and_batch_refuse_unfinished_or_zero_price(self):
        import json
        for idx,status,price in ((0,'1010',2600),(1,'9090',0)):
            src=self.f.source[idx]
            src.update(status=status,source_sale_unit_cents=price)
            self.f.publish(self.f.source)
            current=self.f.line(idx)['live']['row']
            with self.f.db:
                payload=json.loads(self.f.db.execute('SELECT payload FROM sd_lines WHERE line_id=?',(src['line_id'],)).fetchone()[0])
                payload.update(source=current,sale=price)
                self.f.db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?',(json.dumps(payload),src['line_id']))
            row=next(x for x in self.get()['rows'] if x['line_id']==src['line_id'])
            self.assertEqual(row['comparison'],'两边同价')
            self.assertFalse(row['batch_eligible'])
            self.assertIn('原单尚未完成' if idx==0 else '零价',row['confirm_block_reason'])
            entry={k:row[k] for k in ('signature','line_id')}
            self.f.admin.call(self.url,dict(action='crosscheck',operation='confirm',
                request_id='legacy-invalid-1234',**entry),expected=400)
            self.post('batch_confirm',[entry],expected=400)
            self.assertEqual(self.f.db.execute('SELECT COUNT(*) FROM local_price_review_events').fetchone()[0],0)

    def test_closed_period_allows_price_audit_but_never_offers_invoice(self):
        import test_sales_finance as dates
        entries=self.entries()
        with self.f.db:
            self.f.db.execute('UPDATE fin_control SET closed_through=?',(dates.SECOND,))
        confirmed=self.post('batch_confirm',entries)
        self.assertEqual(confirmed['count'],2)
        self.assertEqual(confirmed['invoice_line_ids'],[])
        self.assertTrue(all('关账' in confirmed['invoice_blocks'][e['line_id']] for e in entries))
        self.assertEqual(self.get(filter='待确认开票')['total'],0)
        self.assertTrue(all(r['price_confirmed'] and '关账' in r['invoice_block_reason'] for r in self.get()['rows']))
        self.post('invoice_decision',entries,need_invoice=False,expected=400)
        self.assertEqual(self.f.line(0)['line']['invoice_need'],'pending')
