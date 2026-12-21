"""Test the existing product library and authenticated inventory catalog on a private WSGI app."""
import base64
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import inventory_catalog
import jackyun_report
from test_inventory_catalog import item, START
from test_products import PNG, deck
import test_sales_finance as fixture

ROOT='/api/products/'


class Products(unittest.TestCase):
    def setUp(self):
        self.f=f=fixture.SalesFinance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.editor=f.ops
        self.stock=Path(os.environ['ERP_JKY_INVENTORY_FILE'])
        self.row=self.editor.call(ROOT+'catalog?q=GO-00000')['rows'][0]
        self.sku=self.row['sku']
        self.create=dict(sku=self.sku,brand='测试品牌',signature=self.row['signature'])

    def publish(self,*rows):
        snapshot=inventory_catalog.merge_snapshot(None,dict(start=START,end=START,observed_at=START,rows=list(rows)))
        jackyun_report.publish(self.stock,snapshot)

    def test_catalog_distinct_owner_and_sku_stale_or_conflicting_identity(self):
        self.assertEqual(self.sku,'JKY:1990000000000000019:9900000000000000000')
        self.assertEqual(self.editor.call(ROOT+'catalog?q=00000000')['total'],1)
        other=dict(item(0),warehouseId='2',quantityId='1024',useQuantity=800)
        another=dict(item(1),skuBarcode='00000000')
        self.publish(item(0),other,another)
        page=self.editor.call(ROOT+'catalog')
        self.assertEqual(page['total'],2)
        self.assertEqual(page['rows'][0]['warehouses'],2)
        self.assertFalse(page['rows'][0]['conflict'])
        self.publish(item(0),dict(other,skuBarcode='changed'))
        self.assertTrue(self.editor.call(ROOT+'catalog')['rows'][0]['conflict'])
        self.editor.call(ROOT+'list',self.create,expected=409)
        self.publish(item(0,goodsName='外部已变更'))
        self.editor.call(ROOT+'list',self.create,expected=409)
        self.editor.call(ROOT+'list',dict(self.create,name='伪造'),expected=400)
        self.assertEqual(self.editor.call(ROOT+'list')['rows'],[])
        with patch.dict(os.environ, ERP_JKY_INVENTORY_FILE=''):
            self.assertEqual(self.editor.call(ROOT+'catalog')['state'],'unconfigured')

    def test_permission_bound_notes_sources_and_poster_history(self):
        f=self.f
        self.assertFalse(f.preview.call('/api/session')['can_read_products'])
        self.assertTrue(f.fin.call('/api/session')['can_read_products'])
        self.assertFalse(f.fin.call('/api/session')['can_write_products'])
        self.assertTrue(f.editor.call('/api/session')['can_write_products'])
        f.ops.call(ROOT+'catalog',use_csrf=False,expected=403)
        for path in ('list','detail','asset'):
            f.preview.call(ROOT+path,expected=403)
        for user in (f.preview,f.fin):
            user.call(ROOT+'list',self.create,expected=403)
        self.editor.call(ROOT+'list',self.create)
        note=self.editor.call(ROOT+'notes',dict(sku=self.sku,title='内部笔记',content='确认过的规格'))
        image=f.editor.call(ROOT+'assets',dict(sku=self.sku,filename='货品.png',base64=base64.b64encode(PNG).decode()))
        self.assertEqual(base64.b64decode(f.fin.call(ROOT+'asset?id='+str(image['id']))['base64']),PNG)
        for name in ('第一版','第二版'):
            f.admin.call(ROOT+'drafts',dict(sku=self.sku,title=name,copy='内部试用',
                                            image_id=image['id'],source_id=note['id']))
        doc=f.fin.call(ROOT+'detail?sku='+self.sku)
        self.assertEqual([s['snapshot']['title'] for s in doc['drafts']],['第二版','第一版'])
        self.assertEqual(doc['drafts'][0]['version'],2)
        self.assertEqual(doc['drafts'][0]['snapshot']['source_title'],'内部笔记')
        self.assertEqual(self.editor.call(ROOT+'list?exact_sku='+self.sku)['rows'][0]['name'],self.row['name'])
        self.assertEqual(self.editor.call(ROOT+'list?exact_sku=missing')['rows'],[])
        self.assertNotIn('内部笔记',str(f.preview.call(ROOT+'catalog')))
        for verb in ('web-preview','web-save','approve','edit'):
            f.admin.call(ROOT+verb,dict(sku=self.sku),expected=403)
        with patch.dict(os.environ, ERP_DESK_WRITES='admin'):
            f.ops.call(ROOT+'notes',dict(sku=self.sku,title='不可写',content='内容'),expected=403)

    def test_source_revisions_are_explicit_and_recoverable(self):
        write=self.editor.call
        write(ROOT+'list',self.create)
        note=dict(sku=self.sku,title='同名',content='原始描述')
        first=write(ROOT+'notes',note)
        separate=write(ROOT+'notes',note)
        self.assertNotEqual(first['root_id'],separate['root_id'])
        draft=write(ROOT+'drafts',dict(sku=self.sku,title='首版',source_id=first['id']))
        update=dict(note,previous_id=first['id'],content='更新内容',title='更名')
        self.f.fin.call(ROOT+'notes',update,expected=403)
        write(ROOT+'notes',dict(note,previous_id=first['id']),expected=400)
        second=self.f.editor.call(ROOT+'notes',dict(update,_actor='假身份'))
        write(ROOT+'notes',update,expected=409)
        restore=dict(sku=self.sku,previous_id=second['id'],restore_id=first['id'])
        write(ROOT+'notes',dict(restore,restore_id=separate['id']),expected=400)
        write(ROOT+'notes',dict(restore,content='不允许夹带修改'),expected=400)
        write(ROOT+'links',restore,expected=400)
        write(ROOT+'notes',dict(restore,previous_id=None),expected=400)
        third=write(ROOT+'notes',restore)
        write(ROOT+'notes',restore,expected=409)
        self.assertEqual(third['version'],3)
        doc=self.f.fin.call(ROOT+'detail?sku='+self.sku)
        self.assertEqual(len(doc['sources']),4)
        rows=[s for s in doc['sources'] if s['root_id']==first['id']]
        self.assertEqual([s['version'] for s in rows],[3,2,1])
        self.assertEqual([s['actor'] for s in rows],['employee5','employee6','employee5'])
        self.assertEqual([s['content'] for s in rows],['原始描述','更新内容','原始描述'])
        self.assertEqual(rows[0]['restored_from'],first['id'])
        self.assertEqual(rows[0]['previous_id'],second['id'])
        self.assertEqual(doc['drafts'][0]['snapshot'],draft['snapshot'])

    def test_attachment_history_keeps_originals_and_embedded_image_origin(self):
        write=self.editor.call
        write(ROOT+'list',self.create)
        def upload(name,blob,**kw):
            return dict(sku=self.sku,filename=name,base64=base64.b64encode(blob).decode(),**kw)
        xml='<a:p xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:r><a:t>%s</a:t></a:r></a:p>'
        before=deck(xml%'旧配方',image=True)
        after=deck(xml%'新配方')
        first=write(ROOT+'assets',upload('资料.pptx',before))
        write(ROOT+'assets',upload('图片.png',PNG,previous_id=first['id']),expected=400)
        second=write(ROOT+'assets',upload('改版.pptx',after,previous_id=first['id']))
        write(ROOT+'assets',upload('过时.pptx',after,previous_id=first['id']),expected=409)
        restore=dict(sku=self.sku,previous_id=second['id'],restore_id=first['id'])
        self.f.fin.call(ROOT+'assets',restore,expected=403)
        third=write(ROOT+'assets',restore)
        rows=self.f.fin.call(ROOT+'detail?sku='+self.sku)['sources']
        self.assertEqual(len(rows),4)
        self.assertEqual([r['deck_id'] for r in rows if r['kind']=='image'],[first['id']])
        self.assertEqual(rows[0]['digest'],rows[-1]['digest'])
        self.assertNotEqual(rows[0]['digest'],rows[1]['digest'])
        self.assertTrue(all('blob' not in r for r in rows))
        for saved,blob in ((first,before),(second,after),(third,before)):
            file=self.f.fin.call(ROOT+'asset?id='+str(saved['id']))
            self.assertEqual(base64.b64decode(file['base64']),blob)
        self.assertFalse(self.f.db.execute('PRAGMA foreign_key_check').fetchall())

    def test_legacy_materials_and_sku_boundaries(self):
        write=self.editor.call
        write(ROOT+'list',self.create)
        with self.f.db:
            self.f.db.execute("INSERT INTO product_library VALUES ('OLD','旧品','老品牌','2026-12-10')")
            old=self.f.db.execute("""INSERT INTO product_sources(sku,kind,title,url,created)
                        VALUES ('OLD','link','旧资料','https://example.com/old','2026-12-10')""").lastrowid
        update=dict(sku='OLD',url='https://example.com/new',title='新版',previous_id=old)
        write(ROOT+'links',dict(update,sku=self.sku),expected=400)
        second=write(ROOT+'links',update)
        self.assertEqual((second['root_id'],second['version']),(old,2))
        write(ROOT+'links',dict(sku=self.sku,previous_id=second['id'],restore_id=old),expected=400)
        write(ROOT+'links',dict(sku='OLD',previous_id=second['id'],restore_id=old))
        versions=self.f.fin.call(ROOT+'detail?sku=OLD')['sources']
        self.assertEqual([r['version'] for r in versions],[3,2,1])
        self.assertEqual([r['url'].split('/')[-1] for r in versions],['old','new','old'])
        self.assertIsNone(versions[-1]['actor'])
