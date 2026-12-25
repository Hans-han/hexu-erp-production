"""Synthetic, isolated sales desk checks. No tax portal access."""
import base64
from copy import deepcopy
import json
import unittest

import jobs
import staff_modules
import tax_arrange
import tax_export
import test_invoice_export as internal
import test_sales_finance as fixture
from test_tax_intake import attachment


def part(**fields):
    return dict(fields=fields, issues=[], source='模拟')


class Arrange(unittest.TestCase):
    def setUp(self):
        self.book=internal.Workbook()
        self.addCleanup(self.book.doCleanups)
        self.book.setUp()
        f=self.f=self.book.f
        for i in (1,2):
            f.sale('title',title='购方'+str(i)+'有限公司', tax='TEST'+str(i)*14)
            self.book.apply(i-1,title_id=i+1)
        f.confirm(f.groups()['in'])
        self.ids=[s['line_id'] for s in f.source]
        self.version=f.fin.call(fixture.SALES)['version']
        self.lines=[f.line(i)['line'] for i in (0,1)]

    def ask(self, text='', files=None, expected=200, who=None, **changes):
        payload=dict(action='tax_arrange',entries=[{'line_id':k} for k in self.ids],version=self.version,
                     text=text,files=files or [])
        return (who or self.f.fin).call(fixture.SALES,dict(payload,**changes),expected=expected)

    def test_two_orders_three_sources_reversed_no_state_or_material_retained(self):
        excel=jobs.xlsx(['单位','商品和服务税收编码','货号'],[['瓶','0'+'2'*18,'SKU2'],['件','0'+'1'*18,'SKU1']])
        csv='税率,订单号,数量,单价,价税合计\n0.13,SIM-1,3,26,78.00\n6%,SIM-2,3,26,78'
        files=[attachment(excel),attachment(csv.encode(),'税率.csv')]
        before=[self.f.line(i)['line'] for i in (0,1)]
        for batch in (files,files[::-1]):
            result=self.ask(text='销方名称：模拟销售单位有限公司',files=batch)
            self.assertEqual(result['version'],self.version)
            self.assertEqual(len(result['parts']),5)
            extracted={k:{} for k in self.ids}
            for p in result['parts']:
                self.assertEqual(p['issues'],[])
                if p['choices']:
                    self.assertEqual(len(p['choices']),1)
                    extracted[p['choices'][0]].update(p['values'])
            self.assertEqual(extracted[self.ids[0]],dict(rate='13',code='0'+'1'*18,unit='件'))
            self.assertEqual(extracted[self.ids[1]],dict(rate='6',code='0'+'2'*18,unit='瓶'))
            self.assertNotIn('content',json.dumps(result))
        self.assertEqual([self.f.line(i)['line'] for i in (0,1)],before)

    def test_known_text_from_selected_orders(self):
        data=self.ask('SIM-2，3件，13%，SKU2，开专票')
        item=data['parts'][0]
        self.assertFalse(item['issues'],item)
        self.assertEqual(item['choices'],self.ids[1:])
        self.assertEqual(item['values'],dict(rate='13',unit='件'))

    def test_no_guessing_or_overwriting(self):
        for text in ('订单号：SIM-1，税率13%，SKU：SKU2','订单号 SIM-1，数量 4，税率 13%',
                     '订单号 SIM-1，税率：0.13%，单位：盒','订单号 SIM-2，金额 78.01，税点 6%',
                     '订单号 SIM-1，购方税号：TEST22222222222222，税率13%',
                     '订单号 SIM-2，单价 25.99，单位 支','订单号 SIM-2，票种 普票，单位 件',
                     'SKU 未知商品，单位 件','金额：78，税率：6%'):
            with self.subTest(text=text):
                row=self.ask(text=text)['parts'][0]
                self.assertTrue(row['issues'],row)
                self.assertEqual(row['values'],{})
        choice=self.ask(text='税率13%，单位件')['parts'][0]
        self.assertEqual(set(choice['choices']),set(self.ids))
        self.assertFalse(choice['issues'])
        self.assertEqual(choice['values'],dict(rate='13',unit='件'))

    def test_serial_link_uses_header_after_detail_and_checks_conflicts(self):
        detail=part(serial='外部42',code='1'*19,unit='支',rate='0.09')
        header=part(serial='外部42',buyer='购方2有限公司')
        for parts in ([detail,header],[header,detail]):
            matched=tax_arrange.match(self.lines,parts)
            self.assertTrue(all(not m['issues'] for m in matched))
            self.assertEqual([m['choices'] for m in matched if m['values']],[[self.ids[1]]])
        broken=[detail,header,part(serial='外部42',sku='SKU1')]
        self.assertTrue(all(m['issues'] and not m['values'] for m in tax_arrange.match(self.lines,broken)))
        anchored=part(serial=tax_export._serial(self.lines[0]),rate='13')
        self.assertEqual(tax_arrange.match(self.lines,[anchored])[0]['choices'],self.ids[:1])

    def test_later_attachment_can_reference_an_earlier_header(self):
        previous=self.ask('发票流水号 X42，订单号 SIM-2')['parts'][0]['fields']
        later='发票流水号 X42，税率13%，单位 瓶'
        self.assertTrue(self.ask(later)['parts'][0]['issues'])
        match=self.ask(later,links=[previous])['parts'][0]
        self.assertEqual(match['choices'],self.ids[1:])
        self.assertEqual(match['values'],dict(rate='13',unit='瓶'))
        self.ask(later,links=[dict(previous,amount='500')],expected=400)
        self.assertTrue(self.ask(later,links=[dict(previous,order='UNKNOWN')])['parts'][0]['issues'])

    def test_alternate_names_and_identical_sku(self):
        lines=deepcopy(self.lines)
        lines[0]['name_map']=dict(ledger='台账名',incoming='上家简写',product=dict(name='库存全称',code='库存编码'))
        for alias in ('台账名','上家简写','库存全称','商品1'):
            r=tax_arrange.match(lines,[part(product=alias,unit='件')])[0]
            self.assertEqual(r['choices'],self.ids[:1])
            self.assertEqual(r['values'],{'unit':'件'})
        lines[1]['invoice']['name']=lines[0]['invoice']['name']
        lines[1]['sku']=lines[0]['sku']
        self.assertEqual(len(tax_arrange.match(lines,[part(unit='件')])[0]['choices']),1)

    def test_input_permissions_and_snapshot(self):
        for user in (self.f.ops,self.f.editor,self.f.preview):
            self.ask('SKU SKU1',expected=403,who=user)
        self.assertFalse(staff_modules.permits(['sales'],fixture.SALES,{},dict(action='tax_arrange')))
        self.ask('SKU SKU1',expected=400,version=self.version-1)
        self.ask('SKU SKU1',expected=400,entries=[dict(line_id=self.ids[0],amount=10)])
        self.ask('SKU SKU1',expected=400,extra=1)
        self.f.sale('invoice_handoff',reference='TEST-HANDOFF',evidence='模拟凭据',confirmed=True)
        self.ask('SKU SKU1',expected=400,version=self.f.fin.call(fixture.SALES)['version'])

    def test_general_without_original_and_repeat_serial(self):
        doc=self.ask(text='销方：模拟销方有限公司\n单位：支 税率13% 税收分类编码：'+'1'*19+'\nSKU：SKU1')
        vals=doc['parts'][0]['values'].copy()
        data=dict(action='tax_export',version=self.version,mode='general',seller=vals.pop('seller'),confirmed=True,
                  entries=[dict(vals,line_id=self.ids[0])],template='')
        receipt=self.f.fin.call(fixture.SALES,data)
        self.assertIn('待税局校验',receipt['filename'])
        self.assertEqual(receipt['total_cents'],7800)
        self.assertEqual(receipt['serials'],[tax_export._serial(self.lines[0])])
        self.assertTrue(base64.b64decode(receipt['content']).startswith(b'PK'))
        self.f.fin.call(fixture.SALES,dict(data,template='bad'),expected=400)
