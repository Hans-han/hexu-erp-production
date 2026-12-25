"""Double-ID lookups are exact by merchandise row. All data and principals are fabricated."""
import base64
import unittest
from urllib.parse import urlencode
import jobs
import order_snapshot as snap
from test_invoice_export import rows
from business_desks import COLLECTION
import test_order_reader as reader
import test_sales_scope as sales
import test_sales_batch as batch
import test_sales_price_sheet as sheet


class Reading(unittest.TestCase):
    setUp=reader.OrderReaderTests.setUp
    collect=reader.OrderReaderTests.collect

    def test_line_identifier_wins_and_ambiguous_header_never_fills_a_gap(self):
        a=reader.sample(1,onlineTradeNo='0012')
        b=reader.sample(2,onlineTradeNo='0012')
        c=reader.sample(3,onlineTradeNo='0012,0013')
        b['goodsDetail']=[dict(b['goodsDetail'][0],subTradeId=i,sourceTradeNo=key)
                          for i,key in enumerate(('0012','0013',''),1)]
        report=self.collect(reader.reply([a,b,c]))
        self.assertEqual([r['web_order_no'] for r in report['rows']],['0012','0012','0013','',''])
        snap.publish(self.path,report)
        self.assertEqual(snap.page(self.path,'JK-00002\t0012')['total'],1)
        self.assertEqual(snap.page(self.path,'JK-00001 0013')['total'],0)
        self.assertEqual(snap.page(self.path,'0012')['total'],2)
        self.assertEqual(snap.page(self.path,'JK-00002')['total'],3)

    def test_both_numbers_are_text_and_tab_supports_nonstandard_codes(self):
        doc=self.collect(reader.reply([reader.sample(1)]))
        row=doc['rows'][0]
        row.update(order_no='0'*120,web_order_no='9'*120,goods_name='精华1 50ml')
        snap.publish(self.path,doc)
        self.assertEqual(snap.page(self.path,'0'*120+' '+'9'*120)['total'],1)
        self.assertEqual(snap.page(self.path,'精华1 50ml')['total'],1)
        row.update(order_no='单号甲',web_order_no='网店乙')
        snap.publish(self.path,doc)
        self.assertEqual(snap.page(self.path,'单号甲\t网店乙')['total'],1)
        for invalid in ('单号甲\t','单号甲\t\t乙','A\nB','0'*121+' 1234'):
            with self.assertRaises(ValueError):
                snap.page(self.path,invalid)


class PairHttp(unittest.TestCase):
    login=sales.SalesScope.login
    publish=sales.SalesScope.publish
    price=sales.SalesScope.price
    def setUp(self):
        sales.SalesScope.setUp(self)
        # One merged order, a split WEB-0000, two goods lines for the exact pair.
        self.rows[1]['order_no']=self.rows[0]['order_no']
        self.rows[2]['web_order_no']=self.rows[0]['web_order_no']
        self.rows[3].update(order_no=self.rows[0]['order_no'],web_order_no=self.rows[0]['web_order_no'])
        self.rows[2]['goods_name']='JKY-0000 WEB-0000'
        self.publish()
        self.query='JKY-0000\tWEB-0000'

    def read(self,view,**options):
        data=dict(q=self.query,start=sales.DAY,end=sales.DAY)
        return self.client.call(sales.query(view,**dict(data,**options)))

    def test_before_paging_modules_roles_and_export(self):
        self.rows.extend(dict(self.rows[0],line_id='JKY-'+format(i,'064x')) for i in range(101,152))
        self.publish()
        for text in (self.query, self.query.replace('\t','   ')):
            url=sales.query('source',q=text,until=sales.DAY)
            p=self.a.call(url)
            page=p['snapshot']
            self.assertEqual((page['order_count'],page['total'],len(page['rows']),page['next_offset']),(1,53,50,50))
            self.assertEqual(len(self.a.call(url+'&offset=50')['snapshot']['rows']),3)
            self.assertEqual(self.b.call(url)['snapshot']['total'],0)
            self.assertEqual(self.client.call(url)['snapshot']['total'],53)
            for view in ('batch','maintenance'):
                self.assertEqual(self.client.call(sales.query(view,q=text))['snapshot']['total'],53)
            result=self.a.call(sales.query('orders_excel',q=text,until=sales.DAY,total=53,
                    observed_at=page['observed_at'],revision=p['version']))
            header,*lines=rows(result)
            self.assertEqual(len(lines),53)
            self.assertEqual(len({r[header.index('商品行 ID')] for r in lines}),53)
            self.assertEqual({r[header.index('网店订单号')] for r in lines},{'WEB-0000'})
        for query in ('JKY-0000 WEB-000','JKY-0000 WEB-0003','WEB-0000 JKY-0000','JKY-0000 web-0000'):
            self.assertEqual(self.client.call(sales.query('source',q=query))['snapshot']['total'],0)

    def test_report_summary_invoice_and_excel_do_not_match_a_product_or_other_line(self):
        for i in range(4):
            self.price(i,'平台甲')
        for view in ('report','period_summary'):
            data=self.read(view)
            self.assertEqual((data['matched'],data['summary']['net']),(2,15600))
            self.assertEqual(self.read(view,q='JKY-0000 WEB-000')['matched'],0)
        header,*lines=rows(self.read('period_excel'))
        self.assertEqual({r[header.index('商品行 ID')] for r in lines},{sales.ID[0],sales.ID[3]})
        self.assertEqual({r[header.index('网店订单号')] for r in lines},{'WEB-0000'})
        for i in (0,1):
            def save(action,**values):
                self.client.call(sales.API,dict(action=action,line_id=sales.ID[i],
                    version=self.client.call(sales.query('rules'))['version'],**values))
            save('title',title='合成公司'+str(i),tax='ZZ123456789'+str(i))
            title=self.client.call(sales.query('line',line_id=sales.ID[i]))['titles'][0]['id']
            name=self.rows[i]['goods_name']
            save('invoice',title_id=title,kind='专票',name=name,out_qty=3,in_qty=3,amount=7800,
                 incoming=name,in_amount=3900,in_no='X-'+str(i))
        self.assertEqual(self.read('invoice_pool')['total'],1)
        header,first=rows(self.read('invoice_excel'))
        self.assertEqual((first[header.index('订单号')],first[header.index('网店订单号')]),('JKY-0000','WEB-0000'))

    def test_candidates_and_collections_use_the_same_pair(self):
        for i in (0,1):
            live=self.client.call(sales.query('line',line_id=sales.ID[i]))
            self.client.call(sales.API,dict(action='line',version=live['version'],line_id=sales.ID[i],
                signature=live['live']['signature'],client='公司'+str(i),brand='品牌'+str(i),sku=self.rows[i]['sku'],
                platform='网店',sale=2600,supply=1300,freight=50,packing=100,other=0,note='核对',confirm_variance=True))
        def collection(**extra):
            return self.client.call(COLLECTION+'?'+urlencode(dict(q=self.query,**extra)))
        self.assertEqual(collection(view='candidates')['total'],1)
        for i in (0,1):
            self.client.call(sales.API,dict(action='receivable',version=self.client.call(sales.query('rules'))['version'],
                line_id=sales.ID[i],bill='收款'+str(i),company='收款方',issued=sales.DAY,days=1,
                confirmed=True,evidence='核对',amount=7800,received=0))
        only,=collection()['rows']
        self.assertEqual(only['bill'],'收款0')


class MergedPrice(unittest.TestCase):
    def test_previous_customer_does_not_transfer_and_web_change_invalidates_assignment(self):
        f=batch.Attribution()
        self.addCleanup(f.doCleanups)
        f.setUp()
        first=dict(f.f.base,web_order_no='001')
        second=dict(f.f.other,order_no=first['order_no'],web_order_no='002')
        f.f.publish(first,second)
        a,b=f.mapped()
        f.assign([a,dict(b,client='新客户',platform='新平台')])
        self.assertEqual({r['web_order_no']:r['client'] for r in f.f.rows()},{'001':'下游','002':'新客户'})
        f.f.publish(dict(first,web_order_no='003'),second)
        self.assertIn('原单已变',next(r['block'] for r in f.f.rows() if r['web_order_no']=='003'))

    def test_template_keeps_web_order_as_text_and_rejects_edits(self):
        s=sheet.Sheet()
        self.addCleanup(s.doCleanups)
        s.setUp()
        s.q.publish(dict(s.q.base,web_order_no='00017'))
        doc=s.call('price_sheet_template')
        header,row=rows(doc)
        self.assertEqual(header[-1],'网店订单号')
        self.assertEqual(row[-1],'00017')
        row[:8]=s.a
        def preview():
            body=base64.b64encode(jobs.xlsx(header,[row])).decode()
            return s.call('price_sheet_preview',format='xlsx',content=body)['items'][0]
        self.assertEqual(preview()['issues'],[])
        row[-1]='00018'
        self.assertIn('网店订单号与原单不符',preview()['issues'])
