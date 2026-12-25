import base64
import unittest
from unittest.mock import patch
import jobs
from business_desks import SALES
import test_sales_finance as fixture
from test_invoice_match import product

class Names(unittest.TestCase):
    def setUp(self):
        self.f=f=fixture.SalesFinance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.products=[product(1,'润肤乳',spec='30ml'),product(2,'润肤乳',spec='90ml')]
        mock=patch('invoice_match.catalog',return_value=self.products)
        mock.start()
        self.addCleanup(mock.stop)
        self.body=dict(filename='对照.xlsx',content=base64.b64encode(
            jobs.xlsx(['品名','SKU','货主'],[['润肤乳30毫升','A1','甲'],['沐浴露','','']])).decode())
        self.entry=dict(name='润肤乳30毫升',sku='A1',owner='甲',product=self.products[0])
    def run_action(self,action,scope='供应商甲',expected=200,**kwargs):
        return self.f.fin.call(SALES,dict(action='names_'+action,scope=scope,**kwargs),expected=expected)

    def test_import_review_rematch_revoke_and_isolation(self):
        before=self.f.report()
        match=self.run_action('match',**self.body)
        self.assertEqual(match['rows'][0]['options'][0]['sku'],'JKY:1:1')
        self.assertFalse(match['rows'][1]['options'])
        self.assertFalse(self.run_action('list')['mappings'])
        params=dict(entries=[self.entry],revision=match['revision'])
        self.run_action('save',expected=400,**params)
        result=self.run_action('save',confirmed=True,**params)
        self.run_action('save',expected=400,confirmed=True,**params)
        self.assertFalse(self.run_action('list',scope='乙')['mappings'])
        updated=self.run_action('match',**self.body)
        self.assertTrue(updated['rows'][0]['previous'])
        self.assertIn('历史映射',updated['rows'][0]['options'][0]['reason'])
        self.run_action('save',expected=400,confirmed=True,revision=result['revision'],
                        entries=[dict(self.entry,product=self.products[1])])
        alternate=product(3,'润肤乳新版',spec='30ml',code='A1')
        self.products.append(alternate)
        change=dict(self.entry,product=alternate)
        self.run_action('save',confirmed=True,entries=[change],revision=result['revision'])
        saved=self.run_action('list')
        self.assertEqual(len(saved['mappings']),1)
        self.assertEqual(saved['mappings'][0]['product'],alternate)
        self.run_action('revoke',confirmed=True,id=saved['mappings'][0]['id'],revision=saved['revision'])
        self.assertFalse(self.run_action('list')['mappings'])
        self.assertEqual(self.f.report(),before)

    def test_private_uploads(self):
        with patch.dict('os.environ', ERP_FINANCE_FILES_MIB='1'):
            for _ in range(2):
                self.run_action('match',**self.body)
        self.assertEqual(self.f.db.execute('SELECT COUNT(*) FROM finance_uploads').fetchone()[0],2)
        self.assertEqual(self.f.db.execute('SELECT COUNT(*) FROM finance_objects').fetchone()[0],1)

    def test_changed_and_conflicting_targets(self):
        for other in [self.products[1],dict(self.products[0],name='不存在')]:
            self.run_action('save',expected=400,confirmed=True,revision=0,
                            entries=[self.entry,dict(self.entry,product=other)])
            self.assertFalse(self.run_action('list')['mappings'])
        self.run_action('save',confirmed=True,revision=0,entries=[self.entry])
        self.products[0]=dict(self.products[0],spec='40ml')
        self.assertTrue(self.run_action('match',**self.body)['rows'][0]['stale'])

    def test_separate_specs_do_not_overwrite_one_another(self):
        data=base64.b64encode('品名,规格型号\n润肤乳,30ml\n润肤乳,90ml'.encode()).decode()
        rows=self.run_action('match',filename='spec.csv',content=data)['rows']
        self.assertEqual([r['options'][0]['sku'] for r in rows],['JKY:1:1','JKY:1:2'])
        self.run_action('save',confirmed=True,revision=0,entries=[dict(row,product=p) for row,p in zip(rows,self.products)])
        self.assertEqual(len(self.run_action('list')['mappings']),2)

    def test_csv_and_excel_route(self):
        data=base64.b64encode('品名,SKU\n润肤乳,A2'.encode()).decode()
        self.assertEqual(self.run_action('match',filename='test.csv',content=data)['rows'][0]['sku'],'A2')
        f=self.f
        name=f.source[0]['goods_name']
        f.sale('invoice',title_id=1,kind='专票',name=name,incoming=name,in_qty=3,
               in_amount=4800,out_qty=3,amount=7800,in_no='IN-001')
        doc=f.fin.call(SALES+'?view=invoice_excel&start='+fixture.FIRST+'&end='+fixture.SECOND)
        self.assertEqual((doc['count'],doc['total_cents']),(1,7800))
        self.assertTrue(base64.b64decode(doc['content']).startswith(b'PK'))

    def pair(self, *rows, columns=('发票品名','吉客云库存全称'), **kwargs):
        return self.run_action('match',filename='供方映射.xlsx',
            content=base64.b64encode(jobs.xlsx(columns,rows)).decode(),**kwargs)

    def test_two_columns_unique_ambiguous_missing_and_reupload(self):
        args = [('产品1','润肤乳30ml'),('产品2','润肤乳'),('产品3','不存在'),('产品4',''),('产品5','润肤乳 90ＭＬ')]
        read=self.pair(*args)
        a,b,c,d,e=read['rows']
        self.assertEqual([r['bulk_ok'] for r in read['rows']],[True,False,False,False,True])
        self.assertEqual((a['name'],a['stock_name'],a['exact_sku']),('产品1','润肤乳30ml','JKY:1:1'))
        self.assertEqual(e['exact_sku'],'JKY:1:2')
        self.assertEqual(len(b['options']),2)
        for r in [b,c,d]:
            self.assertNotIn('exact_sku',r)
            self.assertTrue(r['issue'])
        self.assertFalse(self.run_action('list')['mappings'])
        result=self.run_action('save',revision=read['revision'],confirmed=True,entries=[
            dict(a,product=self.products[0],bulk=True),dict(e,product=self.products[1],bulk=True)])
        self.assertEqual(result['count'],2)
        self.assertTrue(self.pair(*args)['rows'][0]['unchanged'])
        self.assertEqual(self.run_action('save',revision=result['revision'],confirmed=True,
                         entries=[dict(a,product=self.products[0])])['count'],0)
        self.assertEqual(len(self.run_action('history',entry=a)['history']),1)

    def test_bulk_checks_sku_owner_spec_measure_and_duplicate_alias(self):
        cols=('上家发票简称','极客云库存名称','SKU','货主','规格型号')
        data=self.pair(('产品1','润肤乳','A1','甲','30ml'),('产品2','润肤乳30ml','A2','',''),
            ('产品3','润肤乳30ml','','乙',''),('产品4','润肤乳30ml','','','90ml'),
            ('产品5 90ml','润肤乳30ml','','',''),columns=cols)['rows']
        self.assertEqual([r['bulk_ok'] for r in data],[True,False,False,False,False])
        self.assertEqual(data[0]['exact_sku'],self.products[0]['sku'])
        dup=self.pair(('相同','润肤乳30ml'),('相同','润肤乳90ml'))['rows']
        self.assertTrue(all(not r['bulk_ok'] for r in dup))
        self.run_action('save',expected=400,revision=0,confirmed=True,
            entries=[dict(r,product=p,bulk=True) for r,p in zip(dup,self.products)])
        self.assertFalse(self.run_action('list')['mappings'])

    def test_changed_mapping_requires_separate_review_and_keeps_audit(self):
        a=self.pair(('产品1','润肤乳30ml'))['rows'][0]
        self.run_action('save',revision=0,confirmed=True,entries=[dict(a,product=self.products[0],bulk=True)])
        changed=self.pair(('产品1','润肤乳90ml'))
        b=changed['rows'][0]
        self.assertFalse(b['bulk_ok'])
        self.assertEqual(b['previous']['product'],self.products[0])
        params=dict(revision=changed['revision'],confirmed=True)
        self.run_action('save',expected=400,entries=[dict(b,product=self.products[1],bulk=True)],**params)
        result=self.run_action('save',entries=[dict(b,product=self.products[1])],**params)
        history=self.run_action('history',entry=a)['history']
        self.assertEqual([h['product'] for h in history],self.products[::-1])
        self.assertFalse(self.run_action('history',scope='其他上游',entry=a)['history'])
        self.run_action('revoke',revision=result['revision'],id=history[0]['id'],confirmed=True)
        self.assertIsNone(self.run_action('history',entry=a)['history'][0]['product'])
        self.assertEqual(self.run_action('list')['inactive'][0]['name'],'产品1')
        self.assertFalse(self.run_action('list')['mappings'])

    def test_inactive_needs_explicit_individual_review(self):
        entry=dict(name='缩写',stock_name='润肤乳30ml',product=self.products[0])
        self.run_action('save',revision=0,confirmed=True,entries=[entry])
        current=self.run_action('list')
        result=self.run_action('revoke',id=current['mappings'][0]['id'],
                               revision=current['revision'],confirmed=True)
        row=self.pair(('缩写','润肤乳30ml'))['rows'][0]
        self.assertTrue(row['inactive'])
        self.assertFalse(row['bulk_ok'] or row['unchanged'])
        self.assertTrue(self.pair(('缩写','润肤乳30ml'),scope='乙')['rows'][0]['bulk_ok'])
        for extra in ({},{'bulk':True},{'bulk':True,'reactivate':True}):
            self.run_action('save',revision=result['revision'],confirmed=True,expected=400,
                            entries=[dict(entry,**extra)])
        self.run_action('save',revision=result['revision'],confirmed=True,
                        entries=[dict(entry,reactivate=True)])
        self.assertTrue(self.pair(('缩写','润肤乳30ml'))['rows'][0]['unchanged'])
        self.assertEqual(len(self.run_action('history',entry=entry)['history']),3)

    def test_history_only_for_current_exact_candidates(self):
        entry=dict(name='缩写',product=self.products[1])
        self.run_action('save',revision=0,confirmed=True,entries=[entry])
        row=self.pair(('缩写','润肤乳'))['rows'][0]
        self.assertEqual(row['history_sku'],self.products[1]['sku'])
        self.assertFalse(row['bulk_ok'] or row['unchanged'])
        self.assertNotIn('history_sku',self.pair(('缩写','其他商品'))['rows'][0])
        self.products[1]=dict(self.products[1],spec='100ml')
        self.assertNotIn('history_sku',self.pair(('缩写','润肤乳'))['rows'][0])

    def test_measure_conflict_blocks_entire_save(self):
        valid=dict(name='产品1 0.03升',product=self.products[0])
        conflict=dict(name='乳液90毫升',product=self.products[0])
        self.run_action('save',confirmed=True,revision=0,expected=400,entries=[valid,conflict])
        self.assertFalse(self.run_action('list')['mappings'])
        self.run_action('save',confirmed=True,revision=0,expected=400,
                        entries=[dict(name='产品1',spec='90ml',product=self.products[0])])
        self.run_action('save',confirmed=True,revision=0,entries=[valid])
        matched=self.pair(('乳液90毫升','润肤乳30ml'))
        self.assertEqual(matched['rows'][0]['measures'],['90ml'])
        self.assertEqual(matched['stock_measures'][self.products[0]['sku']],['30ml'])

    def test_pack_sizes_block_conflicting_import_even_after_human_selection(self):
        self.products[0]=dict(self.products[0],spec='30ml×2')
        item=self.pair(('乳液30毫升*3','润肤乳30ml×2'))['rows'][0]
        self.assertIn('规格',item['issue'])
        self.assertIn('30ml×3',item['measures'])
        self.run_action('save',revision=0,confirmed=True,expected=400,entries=[dict(item,product=self.products[0])])
        self.run_action('save',revision=0,confirmed=True,entries=[dict(name='乳液 2 X 0.03L',product=self.products[0])])

    def test_snapshot_rechecked_before_bulk_save(self):
        a=self.pair(('产品1','润肤乳30ml'))['rows'][0]
        self.products.append(product(4,'润肤乳',spec='30ml',owner='另一货主'))
        self.run_action('save',revision=0,confirmed=True,expected=400,entries=[dict(a,product=self.products[0],bulk=True)])
        self.assertFalse(self.run_action('list')['mappings'])

    def test_template_and_scope_directory_restricted(self):
        import io,zipfile
        raw=base64.b64decode(self.run_action('template',scope='')['content'])
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            xml=book.read('xl/worksheets/sheet1.xml').decode()
            self.assertLess(xml.index('发票品名'),xml.index('吉客云库存全称'))
        self.run_action('save',revision=0,confirmed=True,entries=[self.entry])
        self.assertEqual(self.run_action('sources',scope='')['sources'],['供应商甲'])
        for action in ('names_template','names_sources','names_history'):
            self.f.ops.call(SALES,dict(action=action,scope='供应商甲',entry=self.entry),expected=403)
