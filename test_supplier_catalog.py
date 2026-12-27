"""Synthetic supplier export. No production files, credentials or API calls."""
from pathlib import Path
import json
import stat
import tempfile
import unittest
from xml.etree import ElementTree as XML
from zipfile import ZipFile

from qa import supplier_catalog as catalog, real_finance_evidence as finance


class SupplierCatalog(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.file=self.folder/'source.xlsx'
        self.target=self.folder/catalog.FILE
        self.prices=['普通','是','是','不保留货号','00001','护手霜','30ml','盒','00000123','1.25','人民币','0.0','不保留备注']
        self.line=dict(sku='00001',goods_name='护手霜',spec='30ml',barcode='00000123',unit='盒',
                       gift=0,qty=1,sale_cents=999)
        self.key=('00001','护手霜','30ml','00000123')
        self.inventory={(*self.key,'01'):{'盒'}}
        self.export([self.prices])

    def export(self,rows,edit=None):
        root=XML.Element('worksheet')
        data=XML.SubElement(root,'sheetData')
        for n,values in enumerate([catalog.HEADERS,*rows],1):
            row=XML.SubElement(data,'row',r=str(n))
            for k,value in enumerate(values):
                numeric=n>1 and k in (9,11)
                cell=XML.SubElement(row,'c',r=chr(65+k)+str(n),t='n' if numeric else 'inlineStr')
                if numeric:
                    XML.SubElement(cell,'v').text=value
                else:
                    XML.SubElement(XML.SubElement(cell,'is'),'t').text=value
        if edit:
            edit(data)
        with ZipFile(self.file,'w') as xlsx:
            xlsx.writestr(catalog.SHEET,XML.tostring(root,encoding='utf-8'))

    def update(self,**kw):
        values=self.prices.copy()
        for k,v in kw.items():
            values[ord(k)-65]=v
        return values

    def test_private_catalog_and_no_identifiers_or_prices_in_cli(self):
        self.assertIn(catalog.FILE,finance.INPUTS)
        self.assertEqual(catalog.read(self.folder,{},{}),dict(state='missing'))
        before=self.file.read_bytes()
        self.assertEqual(catalog.publish(self.file,self.folder),1)
        self.assertEqual(self.file.read_bytes(),before)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode),0o600)
        data=self.target.read_text()
        self.assertNotIn('不保留',data)
        self.assertEqual(json.loads(data)['rows'][0]['barcode'],'00000123')
        counters=catalog.read(self.folder,{'test-private':self.line},self.inventory)
        self.assertEqual(counters['covered'],1)
        for token in ('护手霜','00001','test-private','1.25','cost','supply','groups'):
            self.assertNotIn(token,json.dumps(counters,ensure_ascii=False))
        self.target.chmod(0o644)
        self.assertEqual(catalog.read(self.folder,{},{}),dict(state='invalid'))

    def test_ineligible_rows_are_never_used_as_prices(self):
        for entry in [self.update(J='0'),self.update(A='促销'),self.update(B='否'),self.update(K='美元')]:
            self.export([entry])
            catalog.publish(self.file,self.folder)
            report=catalog.read(self.folder,{1:self.line},self.inventory)
            self.assertEqual(report['eligible'],0)
            self.assertEqual(report['covered'],0)
        self.export([self.prices,self.update(C='否',J='21.5')])
        catalog.publish(self.file,self.folder)
        doc=catalog.read(self.folder,{1:self.line},self.inventory,include_groups=True)
        self.assertEqual((doc['covered'],doc['ambiguous'],doc['default_rows'],doc['groups']),(0,1,1,[]))

    def test_strict_identity_unique_restoration_and_overlap(self):
        catalog.publish(self.file,self.folder)
        sales={1:self.line,2:dict(self.line,barcode='',unit=''),3:dict(self.line,unit='箱'),
               4:dict(self.line,trade_unit='箱'),5:dict(self.line,barcode='123'),
               6:dict(self.line,goods_name='新名称'),7:dict(self.line,spec='50ml'),
               8:dict(self.line,gift=1),9:dict(self.line,combo_role='parent')}
        before=json.dumps(sales)
        result=catalog.read(self.folder,sales,self.inventory,overlap={1,3,7},include_groups=True)
        self.assertEqual((result['direct'],result['restored'],result['covered'],result['overlap']),(2,1,3,1))
        self.assertEqual((result['matched_skus'],result['warnings']),(1,1))
        group,=result['groups']
        self.assertEqual((group['reference'],group['lines'],group['warnings']),('1.25',3,1))
        self.assertNotIn('barcode',group)
        self.assertEqual(before,json.dumps(sales))
        self.inventory[(*self.key,'02')]={'盒'}
        self.assertEqual(catalog.read(self.folder,sales,self.inventory)['restored'],0)

    def test_unsafe_workbook_does_not_replace_verified_projection(self):
        catalog.publish(self.file,self.folder)
        before=self.target.read_bytes()
        for edit in (lambda d: XML.SubElement(d[1][9],'f'),lambda d:d[1][8].set('t','n'),
                     lambda d:d[0][0].set('r','B1'),lambda d:d[0][0].clear()):
            self.export([self.prices],edit)
            with self.assertRaises(ValueError):catalog.publish(self.file,self.folder)
        for value in ('NaN','1e9','-0.5','1.0x'):
            self.export([self.update(J=value)])
            with self.assertRaises(ValueError):catalog.publish(self.file,self.folder)
        self.assertEqual(self.target.read_bytes(),before)


if __name__=='__main__':
    unittest.main()
