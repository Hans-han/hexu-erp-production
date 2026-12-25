"""Read-only sales performance against a disposable ledger and synthetic snapshots."""
import json
import unittest

import order_snapshot
import sales_adjustments
import sales_desk
import sales_performance as stats
import sales_workspace
import test_sales_desk as fx

DAY=fx.DAY
TODAY='2026-11-08'


class Performance(unittest.TestCase):
    setUp=fx.DeskTests.setUp
    read=fx.DeskTests.read
    write=fx.DeskTests.write
    publish=fx.DeskTests.publish
    line=fx.DeskTests.line
    ticket=fx.DeskTests.ticket

    def report(self, **args):
        return stats.read(self.db,{'view':'performance',**args})

    def original(self):
        return self.read()['live']['row']

    def source_rows(self, rows):
        order_snapshot.publish(self.source,dict(start=DAY+' 00:00:00', end=TODAY+' 09:00:00',
            observed_at=TODAY+' 09:01:00', rows=rows))

    def test_sale_return_deduplication_and_no_pricing_or_private_remarks(self):
        src=self.original()
        src.update(source_brand='旧品牌',source_client='旧客户',source_salesperson='旧负责人',web_order_no='000987')
        self.source_rows([src,dict(src,line_id='JKY-'+'a'*64,sale_cents=300,source_brand='B'),
                          dict(src,line_id='JKY-'+'b'*64,status='5010',sale_cents=8800),
                          dict(src,line_id='JKY-'+'c'*64,status='4121'),
                          dict(src,line_id='JKY-'+'d'*64,order_no='J-2',source_salesperson='',sale_cents=None)])
        self.line(note='不应出现在业绩')
        self.write('attribution',owner='小陈',spend=500,evidence='分摊凭证')
        self.ticket()
        data=self.report()
        s=data['summary']
        self.assertEqual((data['day'],s['orders'],s['lines'],s['cancelled'],s['pending']),(DAY,2,5,2,1))
        self.assertEqual((s['gross'],s['net'],s['unpriced'],s['known_cents'],s['missing_amounts']),(7800,7800,2,8300,1))
        self.assertEqual((s['unassigned'],data['groups'][0]['owner'],data['groups'][0]['brand']),(1,'小陈','品牌'))
        self.assertEqual(data['owner_coverage'],dict(active_lines=3,unassigned_lines=1,assigned_cents=8300,unassigned_cents=None))
        self.assertEqual(data['groups'][-1]['owner'],'')
        pending = self.report(detail_status='unpriced')
        self.assertEqual(pending['summary'],s)
        self.assertEqual(pending['detail_count'],2)
        self.assertEqual(len(pending['rows']),2)
        self.assertTrue(all(not r['void'] and r['net'] is None for r in pending['rows']))
        with self.assertRaises(ValueError):
            self.report(detail_status='unknown')
        self.assertEqual(self.report(owner='-')['summary']['orders'],1)
        self.assertEqual(self.report(**data['groups'][0]['filters'])['summary']['lines'],1)
        self.ticket(ticket=1,state='已确认',carrier='物流',tracking='000008')
        after=self.report(mode='owner')
        self.assertEqual((after['summary']['net'],after['summary']['refund'],after['summary']['pending']),(5200,2600,0))
        self.assertEqual(after['groups'][0]['net'],5200)
        self.assertEqual(self.report(mode='brand')['groups'][0]['brand'],'品牌')
        text=json.dumps(after,ensure_ascii=False)
        for forbidden in ('supply','margin','packing','freight','bps','evidence','tracking','source_hash',
                          '分摊凭证','不应出现在业绩','000008','_original','fee','spend'):
            self.assertNotIn(forbidden,text)

    def test_today_filters_and_pagination_across_entire_snapshot(self):
        src=self.original()
        rows=[dict(src,line_id='JKY-'+('%064x'%i),source_client=('下游甲' if i<60 else '下游乙'),
                   sale_cents=i,order_no='ORD-'+str(i),source_salesperson='王工') for i in range(1,104)]
        rows.append(dict(src,ordered_at=TODAY+' 08:11:00'))
        self.source_rows(rows)
        first=self.report()
        self.assertEqual(first['summary']['orders'],103)
        self.assertEqual(first['summary']['known_cents'],sum(range(1,104)))
        self.assertEqual(len(first['rows']),50)
        self.assertTrue(first['window']['complete'])
        second=self.report(offset='50')
        third=self.report(offset='100')
        self.assertEqual(len({r['order_no'] for d in (first,second,third) for r in d['rows']}),103)
        self.assertEqual(len(third['rows']),3)
        pick=next(c for c in first['choices']['client'] if c['label']=='下游甲')
        narrowed=self.report(client=pick['key'],offset='50')
        self.assertEqual((narrowed['summary']['orders'],len(narrowed['rows'])),(59,9))
        self.assertEqual(self.report(client='a'*24)['summary']['orders'],0)
        today=self.report(period='today')
        self.assertEqual((today['summary']['orders'],today['day']),(1,TODAY))
        self.assertIsNone(today['summary']['net'])
        self.assertFalse(today['window']['complete'])

    def test_recheck_cancelled_approval_and_labels(self):
        sales_workspace.init(self.db)
        row=self.original()
        self.line()
        for key,label in [('files',{'performance':'团队日报'}),(sales_workspace.product_key(row),{'name':'另一个显示名'})]:
            self.db.execute('INSERT INTO sd_display_history(subject,label,value,actor) VALUES (?,?,?,?)',
                (key,'销售',json.dumps(label),'管理员'))
        line=sales_desk._load(self.db,fx.LINE)
        line['tickets']=[dict(state='已确认',refund=500,qty=1,kind='仅退款')]
        sales_adjustments.append(self.db,1,line,'approved',dict(name='审核'),TODAY)
        data=self.report()
        self.assertEqual(data['file_prefix'],'团队日报')
        self.assertEqual(data['summary']['net'],7300)
        self.assertEqual((data['rows'][0]['display_name'],data['rows'][0]['goods_name']),('另一个显示名','正装'))
        self.source_rows([dict(row,qty=7)])
        self.assertEqual(self.report()['rows'][0]['state'],'原单变更')
        self.assertIsNone(self.report()['summary']['net'])
        self.source_rows([dict(row,status='5030')])
        data=self.report()
        self.assertEqual(data['summary']['orders'],0)
        self.assertIsNone(data['summary']['net'])
        self.source_rows([])
        self.assertEqual(self.report()['window']['unmatched'],1)
        self.assertIsNone(self.report()['summary']['net'])

    def test_unpriced_review_and_invalid_conditions(self):
        row=self.original()
        self.db.execute('INSERT INTO sd_reviewed_assignments VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(
            fx.LINE,order_snapshot.source_signature(row),row['order_no'],row['ordered_at'],row['sku'],
            row['goods_name'],'已确认企业','已确认品牌','自营','销售员',DAY,'凭据'))
        d=self.report()
        self.assertEqual((d['rows'][0]['client'],d['rows'][0]['brand']),('已确认企业','已确认品牌'))
        self.assertEqual(d['summary']['unassigned'],1)
        self.assertIsNone(d['summary']['net'])
        self.assertFalse(d['window']['complete'])
        for args in [dict(mode='fee'),dict(day='2026-02-30'),dict(day='2030-01-01'),dict(day=DAY,period='today'),
                     dict(offset='-50'),dict(offset=18),dict(owner=''),dict(kind='export'),dict(brand=True)]:
            with self.assertRaises(ValueError):
                self.report(**args)
        self.source.unlink()
        d=self.report()
        self.assertEqual(d['window']['state'],'unavailable')
        self.assertIsNone(d['summary']['known_cents'])
        self.source.write_bytes(b'broken')
        self.assertEqual(self.report()['window']['state'],'error')
