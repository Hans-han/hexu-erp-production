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
        change=dict(self.entry,product=self.products[1])
        self.run_action('save',confirmed=True,entries=[change],revision=result['revision'])
        saved=self.run_action('list')
        self.assertEqual(len(saved['mappings']),1)
        self.assertEqual(saved['mappings'][0]['product']['spec'],'90ml')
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
