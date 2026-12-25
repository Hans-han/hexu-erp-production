"""Workspace labels and two identifiers are presentation metadata, never accounting evidence."""
import base64
import io
import zipfile
import unittest
from unittest.mock import patch
import os
import test_sales_desk as fx
import sales_desk
import order_snapshot

class WorkspaceTests(unittest.TestCase):
    setUp=fx.DeskTests.setUp
    publish=fx.DeskTests.publish
    line=fx.DeskTests.line
    write=fx.DeskTests.write
    read=fx.DeskTests.read

    def test_edit_export_and_restore(self):
        def get():
            return self.read('maintenance',fx.FIN,until=fx.DAY)
        def save(**payload):
            return sales_desk.handle(self.db,fx.FIN,'POST',payload)
        self.line()
        original=get()
        first=original['snapshot']['rows'][0]
        values=dict(name='客户版品名',spec='礼盒装',barcode='000012345')
        edit=dict(action='product_label',signature=first['signature'],line_id=first['line_id'],
                  values=values,version=original['version'])
        for who in (fx.OPS,fx.VIEW):
            with self.assertRaises(PermissionError):
                sales_desk.handle(self.db,who,'POST',edit)
        save(**edit)
        with self.assertRaises(ValueError):
            save(**edit)
        current=get()
        self.assertEqual(current['recent'][0]['actor'],fx.FIN['name'])
        self.assertEqual(current['snapshot']['rows'][0]['display']['name'],values['name'])
        self.assertEqual(current['snapshot']['rows'][0]['goods_name'],first['goods_name'])
        self.assertEqual(self.read()['line']['source']['goods_name'],first['goods_name'])
        self.assertEqual(self.read()['totals']['net'],7800)
        with self.assertRaises(ValueError):
            save(action='file_labels',version=current['version'],values=dict(current['filenames'],orders='../不应写入'))
        save(action='file_labels',version=current['version'],values=dict(current['filenames'],orders='客户出货记录'))
        fresh=get()
        page=fresh['snapshot']
        args=dict(until=fx.DAY,total=str(page['total']),revision=str(fresh['version']),observed_at=page['observed_at'])
        result=self.read('orders_excel',fx.FIN,**args)
        self.assertEqual(result['filename'],'客户出货记录_'+fx.DAY+'.xlsx')
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(result['content']))) as z:
            xml=''.join(z.read(f).decode('utf8') for f in z.namelist() if f.endswith('.xml'))
        for value in (*values.values(),first['goods_name'],'网店订单号','订单编号'):
            self.assertIn(value,xml)
        self.assertNotIn('供货价',xml)
        save(**dict(edit,version=fresh['version'],values=dict.fromkeys(values,'')))
        self.assertFalse(get()['snapshot']['rows'][0]['display']['modified'])
        with self.assertRaises(ValueError):
            self.read('orders_excel',fx.FIN,**args)

    def test_two_ids_and_different_specs(self):
        item=self.read()['live']['row']
        rows=[dict(item,web_order_no='000177',spec='100ml',barcode='006'),
              dict(item,line_id='JKY-'+'5'*64,web_order_no='000178',spec='30ml',barcode='005')]
        order_snapshot.publish(self.source,dict(start=fx.DAY+' 12:00:00',end=fx.DAY+' 16:00:00',
                                               observed_at=fx.DAY+' 16:02:00',rows=rows))
        data=self.read('maintenance',q='000177')
        first,=data['snapshot']['rows']
        self.assertEqual(first['order_no'],item['order_no'])
        self.write('product_label',signature=first['signature'],values=dict(name='大瓶',spec='',barcode=''))
        results=self.read('maintenance',q=item['order_no'])['snapshot']['rows']
        self.assertEqual({r['web_order_no']:r['display']['name'] for r in results},
                         {'000177':'大瓶','000178':item['goods_name']})

    def test_local_source_fill_is_audited_row_only_and_cannot_override_source(self):
        row=self.read()['live']['row']
        row.update(source_client='',source_brand='',source_platform='原平台')
        other=dict(row,line_id='JKY-'+'7'*64)
        def publish():
            order_snapshot.publish(self.source,dict(start=fx.DAY+' 12:00:00',end=fx.DAY+' 16:00:00',
                observed_at=fx.DAY+' 16:02:00',rows=[row,other]))
        def find(doc, key):
            return next(r for r in doc['snapshot']['rows'] if r['line_id']==key)
        publish()
        with patch.dict(os.environ, {'ERP_LOCAL_CONTEXT':'acceptance'}),patch('jky_goods_brand.cache',return_value={}):
            before=self.read('maintenance',fx.FIN)
            first=find(before,row['line_id'])
            self.assertEqual(first['maintenance_source']['needs_input'],['client','brand'])
            edit=dict(action='maintenance_source_fill',line_id=row['line_id'],signature=first['signature'],
                      version=before['version'],values={'brand':'补录品牌'},reason='采购单 123')
            for who in (fx.OPS,fx.VIEW,dict(name='seller',role='sales'),dict(fx.ADMIN,ad_scoped=True)):
                with self.assertRaises(PermissionError):
                    sales_desk.handle(self.db,who,'POST',edit)
            for payload in (dict(edit,values={'platform':'覆盖原平台'}),dict(edit,values={'cost':'1'}),
                            dict(edit,reason=' '),dict(edit,signature='other')):
                with self.assertRaises(ValueError):
                    sales_desk.handle(self.db,fx.FIN,'POST',payload)
            sales_desk.handle(self.db,fx.FIN,'POST',edit)
            with self.assertRaises(ValueError):
                sales_desk.handle(self.db,fx.FIN,'POST',edit)
            report=self.read('maintenance',fx.FIN)
            view=find(report,row['line_id'])
            self.assertEqual(view['source_brand'],'')
            self.assertEqual(view['maintenance_source']['brand'],'补录品牌')
            self.assertEqual(view['maintenance_source']['manual'],['brand'])
            self.assertEqual(view['maintenance_source']['needs_input'],['client'])
            self.assertEqual(find(report,other['line_id'])['maintenance_source']['brand'],'')
            self.assertEqual(report['recent'][0]['values']['reason'],'采购单 123')
            row['source_brand']='后来同步品牌'
            publish()
            updated=find(self.read('maintenance',fx.FIN),row['line_id'])
            self.assertEqual(updated['maintenance_source']['brand'],'后来同步品牌')
            self.assertEqual(updated['maintenance_source']['manual'],[])
        with self.assertRaises(PermissionError):
            sales_desk.handle(self.db,fx.FIN,'POST',dict(edit,version=report['version']))

    def test_maintenance_provenance_and_cost_access(self):
        row=self.read()['live']['row']
        row.update(source_client='原单企业客户',source_brand='原单品牌', source_platform='已确认平台',
                   barcode='009',warehouse_code='W01',unit='件')
        no_source=dict(row,line_id='JKY-'+'7'*64,source_client='',source_brand='',source_platform='')
        order_snapshot.publish(self.source,dict(start=fx.DAY+' 12:00:00',end=fx.DAY+' 16:00:00',
            observed_at=fx.DAY+' 16:02:00',rows=[row,no_source]))
        matched={k:row[k] for k in ('order_no','sku','barcode','warehouse_code','unit','ordered_at','qty')}
        matched.update(cost='43.21')
        with patch.dict(os.environ, {'ERP_LOCAL_CONTEXT':'acceptance'}), patch(
                'source_calibration.report_rows',return_value={row['line_id']:matched}) as get_cost:
            finance=self.read('maintenance',fx.FIN)
            self.assertFalse(finance['can_view_cost'])
            self.assertNotIn('cost',finance['snapshot']['rows'][0]['maintenance_source'])
            get_cost.assert_not_called()
            admin=self.read('maintenance',fx.ADMIN)
            self.assertTrue(admin['can_view_cost'])
            self.assertEqual(admin['snapshot']['total'], 2)
            filtered=self.read('maintenance',fx.ADMIN,profile='known')['snapshot']
            self.assertEqual(filtered['total'], 1)
            self.assertEqual(filtered['rows'][0]['line_id'],row['line_id'])
            source=filtered['rows'][0]['maintenance_source']
            self.assertEqual((source['client'],source['client_source'],source['brand'],source['platform']),
                ('原单企业客户','jackyun','原单品牌','已确认平台'))
            self.assertEqual(source['cost']['cost_cents'],4321)
            self.assertEqual(source['cost']['cost_state'],'verified')
            matched['barcode']='OTHER'
            current=self.read('maintenance',fx.ADMIN,profile='known')['snapshot']['rows'][0]['maintenance_source']['cost']
            self.assertIsNone(current['cost_cents'])
            self.assertEqual(current['cost_state'],'conflict')
        self.assertFalse(self.read('maintenance')['can_view_cost'])
