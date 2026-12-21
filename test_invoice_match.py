"""Synthetic local inventory and name-matching checks."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from invoice_match import catalog, rank
import inventory_catalog
import jackyun_report
from test_inventory_catalog import item, START


def product(index,name,**kw):
    return dict(dict(owner='甲',sku='JKY:1:'+str(index),name=name,code='A'+str(index),
                     spec='',barcode='00'+str(index)),**kw)


class Matching(unittest.TestCase):
    def test_snapshot_deduplicates_warehouses_and_skips_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,ERP_JKY_INVENTORY_FILE=tmp+'/inv.json'):
            with self.assertRaises(ValueError):
                catalog()
            path = Path(tmp)/'inv.json'
            other = dict(item(0),warehouseId='123',quantityId='567')
            for row in (other, dict(other,goodsName='冲突')):
                data = inventory_catalog.merge_snapshot(None,dict(start=START,end=START,
                    observed_at=START,rows=[item(0),row,item(1)]))
                jackyun_report.publish(path,data)
                result = catalog()
                self.assertEqual(len(result),2 if row==other else 1)
                self.assertEqual(result[-1]['sku'],'JKY:1990000000000000019:9900000000000000001')
                self.assertEqual(result[-1]['code'],'GO-00001')

    def test_owner_and_alias_disambiguation(self):
        a=product(1,'亮白霜')
        b=product(2,'亮白霜',owner='乙',sku='JKY:2:1',code='A1')
        for alias in ('A1','001','1',a['sku']):
            self.assertEqual(rank([dict(sku=alias,owner='甲',name='')],[a,b])[0][0]['sku'],a['sku'])
        self.assertEqual(rank([dict(name='亮白霜',owner='丙')],[a,b]),[[]])
        candidates=rank([dict(name='亮白霜',sku='A1')],[a,b])[0]
        self.assertEqual(len(candidates),2)
        self.assertTrue(all('同名' in p['reason'] and '多个商品' in p['reason'] for p in candidates))

    def test_similar_chinese_and_spec_difference(self):
        products=[product(1,'柔润修护精华',spec='30ml'),product(2,'柔润修护精华',spec='50ml'),
                  product(3,'指甲油'),product(4,'补水爽肤水 ５００毫升')]
        a,b,c,d=rank([dict(name='*化妆品*柔润修护精华 ５０ 毫升'),
                       dict(name='柔润修复精华'),dict(name='补水爽肤水0.5L'),
                       dict(name='不存在的商品')],products)
        self.assertEqual(a[0]['code'],'A2')
        self.assertIn('冲突',a[1]['reason'])
        self.assertTrue(b)
        self.assertNotIn('冲突',c[0]['reason'])
        self.assertEqual(d,[])

    def test_short_chinese_single_substitution(self):
        best = rank([dict(name='修复水')],[product(1,'修护水')])[0]
        self.assertEqual(best[0]['name'],'修护水')
        self.assertLess(best[0]['score'],100)

    def test_conflicts_and_limits(self):
        products=[product(n,'保湿面霜 30g') for n in range(20)]
        rows=[dict(name='保湿面霜30毫升',sku='A18')]
        matches=rank(rows,products)[0]
        self.assertEqual(len(matches),5)
        self.assertEqual(matches[0]['code'],'A18')
        self.assertIn('冲突',matches[0]['reason'])
        self.assertLess(matches[0]['score'],70)
        self.assertNotIn('confirmed',matches[0])

    def test_optional_reranker_cannot_modify_data_or_invent_matches(self):
        products=[product(1,'修复水'),product(2,'修复水')]
        rows=[dict(name='修复水')]
        local=rank(rows,products)[0]
        def fake(row, candidates):
            candidates[0]['score']=100
            row['name']='替换'
            return [1,0]
        self.assertEqual(rank(rows,products,fake)[0],local[::-1])
        self.assertEqual(rows,[dict(name='修复水')])
        self.assertEqual(rank(rows,products,lambda *_:[1,1])[0],local)
        def unavailable(*_):
            raise TimeoutError
        self.assertEqual(rank(rows,products,unavailable)[0],local)
