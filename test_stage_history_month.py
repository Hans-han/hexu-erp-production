"""Reconcile a full export inside a new private folder. No real ledger or network."""
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from qa import sales_period, stage_history_month as month
from test_local_sales_export import sample


class MonthStage(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.base=self.root/'base'
        self.base.mkdir(mode=0o700)
        self.day=date(2025,2,1)
        self.file=self.root/'test.xlsx'
        self.entry={'下单时间':'2025-02-01 06:00:00','客户编号':'002','物流状态':'已签收'}
        parsed=sample(self.file,self.entry)
        self.row=dict(parsed['rows'][0],line_id='JKY-'+'a'*64,status='6000',status_name='已发货',
                      customer_code='',channel_id='api-channel',barcode='01',source_shop_key='',
                      warehouse_name='原仓',warehouse_code='OLD',allocated_cents=990)
        cache=self.base/'sales-history'
        cache.mkdir(mode=0o700)
        part=dict(mode=1,start=str(self.day)+' 00:00:00',end=str(self.day)+' 23:59:59',rows=[self.row])
        manifest=cache/(str(self.day)+'-1.json')
        manifest.write_text(json.dumps(part))
        manifest.chmod(0o600)
        with patch.object(sales_period,'ROOT',self.base),patch.object(sales_period,'CACHE',cache),patch('builtins.print'):
            sales_period.publish(True,(self.day,self.day))
        self.src=self.base/month.NAME
        for name in ('quote-web.json','invoice-web-screen.json','supplier-catalog.json'):
            path=self.base/name
            path.write_text('{"prior":true}')
            path.chmod(0o600)
        self.out=self.root/'rolling'

    def stage(self,n=1):
        return month.stage(self.file,self.day,self.day,1,n,self.src,self.out,self.base)

    def test_same_identity_refreshes_status_and_adds_new_facts_only_in_copy(self):
        before=self.src.read_bytes()
        result=self.stage()
        self.assertEqual(before,self.src.read_bytes())
        self.assertEqual((result['retained_ids'],result['updated_status'],result['added_codes']),(1,1,1))
        self.assertEqual(result['before_refresh']['completed_goods'],0)
        # The export omitted the gift flag, so completion alone cannot qualify the item.
        self.assertEqual(result['rolling']['completed_goods'],0)
        self.assertEqual(result['rolling']['known_due_cents'],1000)
        self.assertFalse((self.out/'quote-web.json').exists())
        self.assertFalse((self.out/'invoice-web-screen.json').exists())
        self.assertTrue((self.out/'supplier-catalog.json').exists())
        with closing(sqlite3.connect(self.out/month.NAME)) as db:
            self.assertEqual(db.execute('SELECT line_id,status,barcode,allocated_cents,code,channel,warehouse_code '
                                        'FROM lines JOIN crm USING(line_id)').fetchone(),
                             (self.row['line_id'],'9090','01',990,'002','api-channel',''))
            self.assertEqual(db.execute('SELECT source_logistics FROM delivery').fetchone(),('已签收',))
            self.assertEqual(db.execute('SELECT count(*) FROM imported_days').fetchone(),(1,))
        with self.assertRaises(ValueError):self.stage()

    def test_incomplete_count_wrong_identity_or_customer_never_reattach_old_evidence(self):
        before=self.src.read_bytes()
        with self.assertRaises(ValueError):self.stage(2)
        for key in ('web_order_no','sku','ordered_at','spec','gift','sale_cents','source_sale_unit_cents'):
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'旧单缺失'):
                month._merge([self.row],[dict(self.row,**{key:'changed'})])
        sample(self.file,dict(self.entry,货品条码='02'))
        with self.assertRaisesRegex(ValueError,'冲突'):self.stage()
        self.assertFalse(self.out.exists())
        self.assertEqual(before,self.src.read_bytes())
        with self.assertRaisesRegex(ValueError,'冲突'):
            month._merge([dict(self.row,customer_code='A')],[dict(self.row,customer_code='B')])

    def test_identical_duplicates_keep_existing_ids_additions_never_get_old_fields(self):
        first=dict(self.row,web_sub_order_no='1')
        second=dict(self.row,line_id='JKY-'+'c'*64,web_sub_order_no='2')
        fresh=dict(self.row,status='9090')
        added=dict(fresh,line_id='JKY-'+'d'*64,order_no='T002',barcode='')
        merged,stats=month._merge([first,second],[fresh,added,fresh])
        self.assertEqual([(r['line_id'],r['web_sub_order_no']) for r in merged[:2]],
                         [(first['line_id'],'1'),(second['line_id'],'2')])
        self.assertEqual(merged[2]['barcode'],'')
        self.assertEqual((stats['added_orders'],stats['added_lines'],stats['duplicate_rows']),(1,1,2))
        with self.assertRaisesRegex(ValueError,'不同更新'):
            month._merge([first,second],[fresh,dict(fresh,web_sub_order_no='1')])
        with self.assertRaisesRegex(ValueError,'重复明细'):
            month._merge([first,second],[fresh])
        with self.assertRaisesRegex(ValueError,'额外商品'):
            month._merge([first],[fresh,dict(fresh,sku='2')])
