import os, sqlite3, tempfile
from datetime import datetime
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock
import jky_goods_brand as b

class ProductBrands(TestCase):
    def test_exact_goods_code_named_brand_and_conflict_fail_closed(self):
        first={'goodsCode':'P1','goodsName':'Test','brandName':'Brand A'}
        self.assertEqual(b.record({'result':{'goodsList':[first]}},'P1'),('Test','Brand A'))
        self.assertIsNone(b.record({'data':[first]},'P2'))
        self.assertIsNone(b.record({'goodsList':[first,{**first,'brandName':'Brand B'}]},'P1'))
        self.assertIsNone(b.record({'goodsList':[{'goodsCode':'P1','goodsName':'Test','brandId':'1'}]},'P1'))
        row={'sku':'P1','goods_name':'Test','source_brand':''}
        cache={'P1':{'name':'Test','brand':'Brand A'}}
        self.assertEqual(b.project(row,cache),('Brand A','吉客云货品档案',False))
        self.assertEqual(b.project({**row,'source_brand':'Brand B'},cache),('Brand B','吉客云订单原单',True))
        self.assertEqual(b.project({**row,'goods_name':'Recycled SKU'},cache),('','',False))

    def test_native_projection_queries_only_sales_sku_and_keeps_source_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            src=p/'orders-export.sqlite3'
            with sqlite3.connect(src) as db:
                db.execute('create table lines(sku,goods_name,source_brand,status)')
                db.execute("insert into lines values('P1','Test','','9090')")
                db.execute("insert into lines values('P2','Cancelled','','5010')")
            os.chmod(src,0o600)
            before=src.read_bytes()
            fetch=Mock(return_value={'code':200,'result':{'data':{'goodsList':[{
                'goodsCode':'P1','goodsName':'Test','brandName':'Brand A','phone':'discard'}]}}})
            self.assertEqual(b.refresh(p,fetch),(1,1,0))
            fetch.assert_called_once_with({'goodsCode':'P1','pageIndex':0,'pageSize':10})
            self.assertEqual(b.cache(p)['P1']['brand'],'Brand A')
            self.assertNotIn('phone',(p/b.FILE).read_text())
            self.assertEqual(src.read_bytes(),before)
            self.assertEqual(b.refresh(p,fetch),(0,0,0))
