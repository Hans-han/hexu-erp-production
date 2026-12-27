import unittest
from unittest.mock import patch
import invoice_aliases
import test_invoice_requests as requests
import test_invoice_export as export


class FourNames(unittest.TestCase):
    write = requests.Requests.write
    pool = requests.Requests.pool
    export = export.Workbook.export

    def setUp(self):
        requests.Requests.setUp(self)
        self.p = dict(sku='JKY:1:12',code='SKU1',barcode='1001',name='山茶保湿精华',owner='甲厂',spec='30ml')
        self.catalog = [self.p,dict(self.p,sku='JKY:1:13',code='SKU2',spec='50ml')]
        mock = patch('invoice_match.catalog',return_value=self.catalog)
        mock.start()
        self.addCleanup(mock.stop)
        self.fields = dict(product=self.p,supplier='上家甲',incoming='护肤品·精华30ml',
                           ledger='山茶精华30毫升装',outgoing='保湿精华液',reason='核对合同、规格及条码',confirmed=True)

    def review(self,expected=200,who=None,**changes):
        self.f.sale('alias_review',expected=expected,who=who,**dict(self.fields,**changes))

    def test_review_batch_export_and_record(self):
        self.write(entries=self.entries[:1])
        self.review()
        row=self.pool(q='保湿精华液')['rows'][0]
        self.assertEqual(row['name_map']['ledger'],self.fields['ledger'])
        self.assertEqual(row['source']['goods_name'],'商品1')
        self.assertNotIn('name_map', self.f.line(who=self.f.ops)['line'])
        self.write('invoice_batch',self.approvals[:1],self.f.fin,400)
        entry=dict(self.approvals[0],incoming=self.fields['incoming'])
        self.write('invoice_batch',[entry],self.f.fin)
        header,values=export.rows(self.export())
        result=dict(zip(header,values))
        self.assertEqual(result['申请开票品名'],'保湿精华液')
        self.assertEqual(values[21:26],['上家甲','护肤品·精华30ml','山茶保湿精华','山茶精华30毫升装','保湿精华液'])
        self.catalog.clear()
        self.assertEqual(self.export()['count'],1)
        actual=dict(title_id=1,kind='专票',out_no='OUT-1',qty=3,amount=7800,confirmed=True)
        self.f.sale('invoice_handoff',reference='TEST-H-X',confirmed=True,evidence='交接凭据')
        self.f.sale('invoice_issued',name='商品1',expected=400,**actual)
        self.f.sale('invoice_issued',name='保湿精华液',**actual)
        self.review(expected=400)

    def test_scope_revocation_and_conflict(self):
        self.review(403,who=self.f.ops)
        self.review(400,confirmed=False)
        self.review(400,incoming='护肤品50ml')
        self.review(400,product=self.catalog[1])
        self.review(400,product=dict(self.p,name='其他'))
        self.review()
        line=self.f.line()['line']
        self.assertEqual(len(invoice_aliases.options(self.f.db,line)['templates']),1)
        self.assertFalse(invoice_aliases.options(self.f.db,dict(line,client='其他客户'))['templates'])
        self.f.sale('alias_remove',confirmed=True)
        self.assertFalse(self.f.line()['alias_options']['templates'])
        self.assertNotIn('name_map',self.f.line()['line'])

    def test_explicit_pack_counts_protect_supplier_sales_and_ledger(self):
        product = self.catalog[0] = dict(self.p, spec='30ml×2')
        self.fields.update(product=product,incoming='上游 0.03L x 2支', ledger='台账 30 毫升 * 2',
                           outgoing='销项 2×30ml')
        for key,value in [('incoming','上游 30ml×3'), ('ledger','台账 30 ML x 3'), ('outgoing','销项 4×30毫升')]:
            self.review(expected=400, **{key:value})
        self.assertNotIn('name_map', self.f.line()['line'])
        self.review()
        verified = self.f.line()['line']
        invoice_aliases.verify(verified,self.fields['incoming'],self.fields['outgoing'])
        # Old mappings with explicit conflicts also need re-review.
        mapped = dict(verified['name_map'],ledger='台账 30ml×4')
        with self.assertRaisesRegex(ValueError,'包装倍数'):
            invoice_aliases.verify(dict(verified,name_map=mapped),self.fields['incoming'],self.fields['outgoing'])

    def test_legacy_pack_conflicts_cannot_enter_batch_or_history(self):
        import json
        self.catalog[0]=dict(self.p,spec='30ml×2')
        self.fields.update(product=self.catalog[0],incoming='进项 30ml×2')
        self.write(entries=self.entries[:1])
        self.review()
        f=self.f
        with f.db:
            key=f.source[0]['line_id']
            saved=json.loads(f.db.execute('SELECT payload FROM sd_lines WHERE line_id=?',(key,)).fetchone()[0])
            saved['name_map']['outgoing']='销项 30ml×3'
            f.db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?',(json.dumps(saved),key))
            f.db.execute('UPDATE sd_name_rules SET snapshot=? WHERE id=?',
                         (json.dumps(saved['name_map']),saved['name_map']['id']))
        self.assertFalse(f.line()['alias_options']['templates'])
        self.write('invoice_batch',[dict(self.approvals[0],incoming=self.fields['incoming'])],f.fin,400)
        self.assertFalse(f.line()['line']['invoice'])

    def test_single_and_stale(self):
        self.review()
        payload=dict(kind='专票',title_id=1,amount=7800,out_qty=3,in_no='I1',in_amount=4800,
                     incoming=self.fields['incoming'],in_qty=3,name=self.fields['outgoing'])
        self.f.sale('invoice',expected=400,**dict(payload,name='错误'))
        self.catalog[0]=dict(self.p,spec='50ml')
        self.f.sale('invoice',expected=400,**payload)
        self.catalog[0]=self.p
        self.f.sale('invoice',**payload)
        self.assertEqual(self.f.line()['line']['invoice']['name'],'保湿精华液')

    def test_legacy_conflict_preserved_but_never_suggested(self):
        import json
        import invoice_names
        db=self.f.db
        row=dict(name='精华90ml')
        with db:
            db.execute("""INSERT INTO invoice_name_log
                        (source_key,scope,source_name,source_sku,owner,source_spec,product,actor)
                        VALUES(?,?,?,'','','',?,'旧版')""",
                       (invoice_names._key(row),'上家甲',row['name'],json.dumps(self.p)))
        self.assertFalse(self.f.line()['alias_options']['imports'])
        result=invoice_names.run(db,dict(action='names_list',scope='上家甲'),{})
        self.assertTrue(result['mappings'][0]['conflict'])
        self.assertEqual(result['mappings'][0]['product'],self.p)

    def test_uploaded_alias_and_scoped_history(self):
        from business_desks import SALES
        import base64
        f=self.f
        scope={'scope':'上家甲'}
        content=base64.b64encode('品名,SKU\n护肤品·精华30ml,SKU1'.encode()).decode()
        parsed=f.fin.call(SALES,dict(scope,action='names_match',content=content,filename='进票.csv'))
        row=parsed['rows'][0]
        self.assertEqual(row['options'][0]['sku'],self.p['sku'])
        f.fin.call(SALES,dict(scope,action='names_save',entries=[dict(row,product=self.p)],
                             confirmed=True,revision=parsed['revision']))
        detail=f.line()
        self.assertEqual(detail['alias_options']['imports'][0]['incoming'],self.fields['incoming'])
        self.assertFalse(f.line(1)['alias_options']['imports'])
        self.assertNotIn('name_map',detail['line'])
        self.review()
        from urllib.parse import urlencode
        import json
        url=SALES+'?'+urlencode(dict(view='invoice_meta',ids=json.dumps([f.source[0]['line_id']])))
        self.assertEqual(f.fin.call(url)['items'][0]['name_map']['outgoing'],self.fields['outgoing'])
        self.assertNotIn('name_map',f.ops.call(url)['items'][0])
        before=f.line()
        self.assertTrue(before['alias_options']['templates'])
        current=f.fin.call(SALES,dict(scope,action='names_list'))
        f.fin.call(SALES,dict(scope,action='names_revoke',id=current['mappings'][0]['id'],
                             confirmed=True,revision=current['revision']))
        after=f.line()
        self.assertFalse(after['alias_options']['templates'])
        self.assertFalse(after['alias_options']['imports'])
        self.assertEqual(after['line']['name_map'],before['line']['name_map'])
