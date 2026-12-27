"""No network or live data. Test the three-warehouse partial evidence guard."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from qa import restock_web as web


class RestockWebTest(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.catalog=dict(end='2026-10-01 10:02:03',rows=[
            dict(ownerId='1',warehouseId='01',warehouseName='A仓',goodsNo='003',goodsName='洗面奶',
                 skuName='10g',skuBarcode='0001',unitName='件',skuId='9',currentQuantity=10,useQuantity=8,
                 lockedQuantity=2)])
        self.data=['A仓','003','洗面奶','10g','0001','件','10.0','7.0','3.0','0.0','测试货主','成品','0','0','0']
        self.digest=web.supply.fingerprint(self.catalog)
        self.stamp='2026-10-02 10:02:03'

    def sheet(self,*rows):
        output=io.BytesIO()
        with ZipFile(output,'w') as z:
            sheet='<worksheet xmlns="some"><sheetData>'
            for i,values in enumerate((web.REQUIRED,*rows),1):
                sheet+='<row r="%d">'%i
                for j,value in enumerate(values):
                    sheet+='<c r="%s%d" t="inlineStr"><is><t>%s</t></is></c>'%(chr(65+j),i,value)
                sheet+='</row>'
            z.writestr('xl/worksheets/sheet1.xml',sheet+'</sheetData></worksheet>')
        return output.getvalue()

    def test_derived_partial_only(self):
        import json
        path=self.root/web.FILE
        obj=web._parse(self.sheet(self.data),self.stamp,self.catalog)
        self.assertNotIn('测试货主',json.dumps(obj,ensure_ascii=False))
        path.write_text(json.dumps(obj));path.chmod(0o600)
        rows,summary=web.read(self.root,self.catalog,self.digest)
        self.assertEqual(summary,dict(state='partial',downloaded_at=self.stamp,rows=1,warehouses=1,changed=1))
        self.assertEqual(rows['1','01','9']['available'],7)
        self.assertEqual(rows['1','01','9']['purchasing'],0)
        self.assertEqual(self.catalog['rows'][0]['useQuantity'],8)
        self.assertEqual(web.read(self.root,self.catalog,'changed'),({},dict(state='invalid')))
        path.chmod(0o644)
        self.assertEqual(web.read(self.root,self.catalog,self.digest),({},dict(state='invalid')))

    def test_missing_conflicting_or_duplicate_evidence_denied(self):
        for i,v in ((0,'其他仓'),(1,'3'),(2,'其他品名'),(3,'10g×2'),(4,'001'),(5,'套'),
                    (7,'8'),(8,'-1'),(9,''),(10,''),(11,'组合装'),(12,'10')):
            row=self.data.copy()
            row[i]=v
            with self.subTest(index=i),self.assertRaises(ValueError):
                web._parse(self.sheet(row),self.stamp,self.catalog)
        with self.assertRaises(ValueError):
            web._parse(self.sheet(self.data,self.data),self.stamp,self.catalog)
        dup=dict(self.catalog,rows=self.catalog['rows']*2)
        with self.assertRaises(ValueError):
            web._parse(self.sheet(self.data),self.stamp,dup)
