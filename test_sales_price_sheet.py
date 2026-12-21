import base64
import unittest
import jobs
import sales_price_sheet as sheet
import sales_desk as desk
import test_sales_batch as fixture
import test_sales_desk as fx
import test_sales_finance as http


class Sheet(unittest.TestCase):
    def setUp(self):
        self.q=fixture.Batch()
        self.q.setUp()
        self.addCleanup(self.q.doCleanups)
        self.q.other.update(sku='SK2',goods_name='其他')
        self.q.publish(self.q.base,self.q.other)
        self.a=[self.q.base['order_no'],'GOOD01','下游','品牌','平台','3','16.01','26']
        self.b=['NO2','SK2','下游','品牌二','平台','3','18','28.50']

    def call(self,action,**data):
        with self.q.db:
            return desk.handle(self.q.db,fx.FIN,'POST',dict(data,action=action))

    def preview(self,*lines):
        raw='\n'.join(','.join(line) for line in [sheet.HEADER[:8],*lines])
        return self.call('price_sheet_preview',format='csv',content=base64.b64encode(raw.encode()).decode())

    def confirm(self,result,**opts):
        return self.call('batch_sheet',**dict(dict(version=result['version'],confirmed=True,confirm_variance=True,
               rows=[e['values'] for e in result['items']],note='销售合同'),**opts))

    def test_import_repeat_compare_totals_and_audit(self):
        result=self.preview(self.a,self.b)
        self.assertEqual([e['issues'] for e in result['items']],[[],[]])
        self.assertEqual([e['delta'] for e in result['items']],[-200,550])
        self.assertFalse(self.q.f.read('report')['rows'])
        for kw in (dict(confirmed=False),dict(note=''),dict(confirm_variance=False)):
            with self.assertRaises(ValueError):
                self.confirm(result,**kw)
        self.confirm(result)
        self.assertEqual(self.q.f.read('report')['summary']['net'],16350)
        self.assertTrue(all(e['registered'] and not e['issues'] for e in self.preview(self.a,self.b)['items']))
        self.assertEqual(self.q.db.execute('SELECT actor FROM sd_changes ORDER BY id DESC').fetchone()[0],fx.FIN['name'])
        book=self.call('price_sheet_template')
        again=self.call('price_sheet_preview',format='xlsx',**book)
        self.assertTrue(all(e['registered'] and not e['issues'] for e in again['items']))
        self.a[-1]='0'
        self.assertIn('禁止覆盖',self.preview(self.a)['items'][0]['issues'][0])
        with self.assertRaisesRegex(ValueError,'重复'):
            self.confirm(again)

    def test_bad_price_missing_conflict_same_order_and_duplicates(self):
        for i,x in ((1,'xx'),(2,''),(3,'=1+2'),(5,'2'),(6,'-1'),(7,'2.001')):
            line=self.a.copy()
            line[i]=x
            self.assertTrue(self.preview(line)['items'][0]['issues'])
        self.assertTrue(all(e['issues'] for e in self.preview(self.a,self.a)['items']))
        self.q.publish(self.q.base,dict(self.q.other,order_no=self.a[0]))
        self.b[0]=self.a[0]
        self.b[2]='其他'
        result=self.preview(self.a,self.b)
        self.assertTrue(all(e['issues'] for e in result['items']))
        with self.assertRaisesRegex(ValueError,'冲突'):
            self.confirm(result)
        self.assertFalse(self.q.f.read('report')['rows'])

    def test_catalog_rollback_and_snapshot(self):
        self.q.f.write('rule',client='下游',sku='SK2',supply=1800,sale=2900)
        out=self.preview(self.a,self.b)
        self.assertIn('价目',out['items'][1]['issues'][0])
        with self.assertRaisesRegex(ValueError,'价目'):
            self.confirm(out)
        self.assertFalse(self.q.f.read('report')['rows'])
        self.b[-1]='29'
        good=self.preview(self.a,self.b)
        self.q.publish(self.q.base,dict(self.q.other,qty=2))
        with self.assertRaisesRegex(ValueError,'变化'):
            self.confirm(good)

    def test_duplicate_order_sku_demands_exact_template(self):
        self.q.publish(self.q.base,dict(self.q.base,line_id=self.q.other['line_id']))
        self.assertIn('同 SKU',self.preview(self.a)['items'][0]['issues'][0])
        raw=jobs.xlsx(sheet.HEADER,[self.a+[r['line_id'],r['source_signature']] for r in self.q.rows()])
        result=self.call('price_sheet_preview',format='xlsx',content=base64.b64encode(raw).decode())
        self.assertTrue(all(not r['issues'] for r in result['items']))
        self.confirm(result)

    def test_match_across_pages_and_reject_overflow_or_modified_quantity(self):
        many=[dict(self.q.base,line_id='JKY-'+f'{n:064x}',order_no=f'AA{n:03}') for n in range(53)]
        self.q.publish(*many)
        entries=[[r['order_no'],*self.a[1:]] for r in (many[0],many[-1])]
        out=self.preview(*entries)
        self.assertTrue(all(not e['issues'] for e in out['items']))
        self.assertEqual(out['items'][1]['values']['line_id'],many[-1]['line_id'])
        out['items'][1]['values']['qty']=4
        with self.assertRaisesRegex(ValueError,'数量'):
            self.confirm(out)
        self.assertFalse(self.q.f.read('report')['rows'])
        with self.assertRaisesRegex(ValueError,'50 行'):
            self.preview(*([entries[0]]*51))

    def test_xlsx_unit_prices_as_numbers_and_non_text_identifiers(self):
        raw=jobs.xlsx(sheet.HEADER[:8],[[*self.b[:5],3,18.45,28.50]])
        out=self.call('price_sheet_preview',format='xlsx',content=base64.b64encode(raw).decode())
        self.assertEqual(out['items'][0]['values']['supply'],1845)
        self.assertFalse(out['items'][0]['issues'])
        raw=jobs.xlsx(sheet.HEADER[:8],[[1234,*self.b[1:]]])
        with self.assertRaisesRegex(ValueError,'前导零'):
            self.call('price_sheet_preview',format='xlsx',content=base64.b64encode(raw).decode())

    def test_finance_only(self):
        f=http.SalesFinance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        for u in [f.preview,f.ops,f.editor]:
            u.call(desk.API,dict(action='price_sheet_template'),expected=403)
        book=f.fin.call(desk.API,dict(action='price_sheet_template'))
        out=f.fin.call(desk.API,dict(action='price_sheet_preview',format='xlsx',**book))
        self.assertTrue(out['items'])
