"""Account visibility, revisions, and multi-period validation on a disposable ledger."""
import json
import os
from datetime import date
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import order_snapshot
from qa import distribution as d, distribution_sources
import sales_scope
from test_distribution import line


class SharedShop(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE sd_lines(line_id TEXT PRIMARY KEY,day,payload);
            CREATE TABLE sd_adjustment_events(id INTEGER PRIMARY KEY,line_id,payload);
            CREATE TABLE sd_reviewed_assignments(line_id,sku,client,platform,source_hash);
        """)
        self.seller = dict(name='甲', id=2, role='sales', ad_scoped=False)
        self.other = dict(self.seller, name='乙', id=3)
        self.admin = dict(name='主管', id=1, role='admin', ad_scoped=False)
        self.source = {}
        self.add('A','02','甲')
        self.shop = d._digest(d._identity(self.source['A']))
        self.path = Path('offline.sqlite3')
        def scope(db, who, **opts):
            return None if who['role']=='admin' else sales_scope.Scope(who['name'],frozenset())
        for target in (patch.dict(os.environ,ERP_LOCAL_CONTEXT='acceptance',ERP_FULL_SUITE='0',
                                  ERP_JKY_ORDERS_FILE=str(self.path)),
                       patch.object(sales_scope,'for_user',side_effect=scope),
                       patch.object(d.staff_modules,'selection',return_value=None),
                       patch('server.ai_reader',return_value=False),
                       patch.object(d,'_today',return_value=date(2026,12,3)),
                       patch.object(distribution_sources,'_index',side_effect=lambda path:
                                    (self.source,{self.shop:list(self.source)}))):
            target.start()
            self.addCleanup(target.stop)

    def add(self, key, day, owner, **fields):
        row = line(key,day,trade_unit='件',trade_sku='A',web_order_no='web-'+key,**fields)
        raw = {k:row.get(k,'') for k in order_snapshot.COLUMNS}
        raw.update(source_salesperson=owner,source_client='',status='9090',gift=0)
        self.source[key] = dict(row,raw_line=raw)

    def read(self, who, **query):
        return d.request(self.db,who,self.path,dict(group=self.shop,**query))

    def write(self, who, body):
        return d.request(self.db,who,self.path,{},body)

    def proposal(self, group, **kw):
        data = dict(action='confirm',group=self.shop,version=group['version'],client='公司甲',code='ID-A',
                    entity='主体',reference='私有凭证',start='2026-12-01',end='2026-12-03',
                    prices=[dict(product=p['id'],cents=p['min_cents']) for p in group['products']])
        return dict(data,**kw)

    def test_prefill_is_a_scoped_draft_only_and_entity_conflicts_block(self):
        self.source['A'].update(export_client='甲公司',export_entity='甲集团')
        group=self.read(self.seller)
        self.assertEqual(group['prefill'],dict(client='甲公司',code='',entity='甲集团',lines=1,coded=0))
        self.assertEqual(group['linked'],0)
        with self.assertRaisesRegex(ValueError,'结算对象'):
            self.write(self.seller,self.proposal(group))
        self.add('B','03','乙',export_client='乙公司',export_entity='乙集团')
        self.assertIsNone(self.read(self.admin).get('prefill'))
        self.assertNotIn('乙集团',str(self.read(self.seller)))

    def test_alias_change_on_next_import_cannot_reuse_confirmed_terms(self):
        self.source['A'].update(export_client='店铺甲')
        self.write(self.seller,self.proposal(self.read(self.seller)))
        self.assertEqual(self.read(self.seller)['linked'],1)
        self.assertNotIn('origin_name_digest',str(self.read(self.seller)))
        self.source['A']['export_client']='店铺乙'
        self.assertEqual(self.read(self.seller)['linked'],0)
        self.add('B','03','甲',export_client='店铺甲')
        group=self.read(self.seller)
        with self.assertRaisesRegex(ValueError,'客户名称变化'):
            self.write(self.seller,self.proposal(group,action='amend',id=group['agreements'][0]['id']))

    def test_pack_review_reused_for_same_product_only(self):
        self.source.clear()
        pack=dict(spec='30ml',trade_spec='30ml×2',packaging_review=True)
        self.add('A','01','甲',**pack)
        self.add('B','02','甲',**pack)
        group=self.read(self.seller)
        self.assertEqual([p['lines'] for p in group['products']],[2])
        proposal=self.proposal(group)
        self.assertEqual(self.write(self.seller,dict(proposal,action='preview'))['consistent'],0)
        proposal['prices'][0]['packaging_confirmed']=True
        self.assertEqual(self.write(self.seller,dict(proposal,action='preview'))['consistent'],2)
        self.write(self.seller,proposal)
        self.add('C','03','甲',**pack)
        self.add('D','03','甲',**pack,trade_goods_name='30g×2')
        self.add('E','03','甲',**pack,barcode='9002')
        self.add('F','03','甲',**pack,goods_name='另一产品')
        self.add('G','04','甲',**pack)
        page=self.read(self.seller,orders='1')
        self.assertEqual({r['line_id'] for r in page['samples'] if r['consistent']},{'A','B','C'})
        self.assertTrue(all(r['price_cents'] is None for r in page['samples'] if not r['consistent']))

    def test_shared_revision_and_legacy_overlap(self):
        original = self.read(self.seller)
        self.assertTrue(original['can_manage'])
        proposal = self.proposal(original)
        self.write(self.seller,proposal)
        saved = self.read(self.admin)
        self.assertEqual(saved['consistent'],1)
        self.assertEqual(saved['version'],self.read(self.seller)['version'])
        with self.assertRaises(PermissionError):
            self.read(self.other)
        with self.assertRaises(d.Changed):
            self.write(self.admin,proposal)
        self.db.execute("UPDATE local_distribution SET scope='private:2'")
        with self.assertRaisesRegex(ValueError,'重叠'):
            self.write(self.admin,self.proposal(saved))
        self.db.execute("""INSERT INTO local_distribution(scope,shop,identity,details,actor,actor_id)
            SELECT 'pool',shop,identity,details,actor,actor_id FROM local_distribution""")
        conflict = self.read(self.seller,orders='1')['samples'][0]
        self.assertEqual(conflict['state'],'协议有效期重叠')
        self.assertFalse(conflict['linked'])
        self.assertIsNone(conflict['price_cents'])

    def test_mixed_shop_reveals_only_linked_products(self):
        self.add('B','02','乙',sku='B',amount=98123)
        self.write(self.admin,self.proposal(self.read(self.admin)))
        group = self.read(self.seller)
        self.assertEqual((group['lines'],group['consistent']),(1,1))
        self.assertFalse(group['can_manage'])
        page = self.read(self.seller,orders='1')
        self.assertEqual([r['line_id'] for r in page['samples']],['A'])
        self.assertFalse(self.read(self.seller,orders='1',q='web-B')['total'])
        for private in ('98123','私有凭证','ID-A','web-B'):
            self.assertNotIn(private,json.dumps([group,page],ensure_ascii=False))
        self.assertEqual(group['agreements'][0]['actor'],'')
        with self.assertRaises(PermissionError):
            self.write(self.seller,self.proposal(group,action='preview'))

    def test_expiry_covered_by_contiguous_renewal_and_preview(self):
        self.add('B','05','甲')
        self.write(self.seller,self.proposal(self.read(self.seller)))
        old = self.read(self.admin)
        self.assertTrue(old['expiring'])
        self.assertEqual((old['uncovered'],old['renewal']),(1,1))
        page = self.read(self.seller,orders='1',state='待续签')
        self.assertEqual([r['line_id'] for r in page['samples']],['B'])
        with patch.object(d,'_today',return_value=date(2026,12,4)):
            self.assertTrue(self.read(self.seller)['expired'])
        second = self.proposal(old,start='2026-12-04',end='2027-03-31')
        preview = self.write(self.admin,dict(second,action='preview'))
        self.assertEqual(preview['consistent'],2)
        self.assertEqual(self.read(self.seller)['consistent'],1)
        self.write(self.admin,second)
        updated = self.read(self.seller)
        self.assertFalse(updated['expiring'])
        self.assertEqual((updated['uncovered'],updated['renewal'],updated['consistent']),(0,0,2))
        self.assertFalse(self.read(self.seller,orders='1',state='异常')['total'])

    def test_period_identity_evidence_blocks_blank_rows_even_outside_personal_scope(self):
        self.add('B','02','乙',client_code='ID-A')
        self.source['B']['raw_line']['source_client']='公司甲'
        group=self.read(self.admin)
        self.assertEqual(group['candidate'],dict(code='ID-A',client='公司甲'))
        self.assertIsNone(self.read(self.seller)['candidate'])
        for changes in [dict(code=''),dict(code='其他'),dict(client='公司乙')]:
            with self.assertRaisesRegex(ValueError,'有效期内客户'):
                self.write(self.admin,self.proposal(group,**changes))
        self.write(self.admin,self.proposal(group))
        self.assertEqual(self.read(self.seller)['consistent'],1)
        self.add('C','04','乙',client_code='ID-B')
        self.assertEqual(self.read(self.seller)['consistent'],1)
        self.add('C','03','乙',client_code='ID-B')
        self.assertEqual(self.read(self.seller)['consistent'],0)
        visible=self.read(self.seller,orders='1')
        self.assertEqual(visible['total'],1)
        self.assertNotIn('ID-B',json.dumps(visible))
        raw=self.source['A']['raw_line']
        self.assertFalse(d.guard(self.db,raw)['linked'])
        self.assertFalse(d.guards(self.db)(raw)['linked'])
        self.assertEqual(visible['samples'][0]['state'],'有效期内客户归属冲突')

    def test_exclusions_are_scoped_and_no_ambiguous_or_private_suggestions(self):
        self.source['A']['client_code']='ID-A'
        self.source['A']['raw_line']['source_client']='公司甲'
        self.add('B','03','甲')
        self.add('C','03','甲',account='')
        self.add('D','03','乙',account='')
        self.assertIsNotNone(self.read(self.admin)['candidate'])
        self.source['B']['raw_line']['source_client']='公司乙'
        self.assertIsNone(self.read(self.admin)['candidate'])
        self.source['B']['raw_line']['source_client']=''
        self.source['A']['raw_line']['source_client']='客户13812345678'
        self.assertIsNone(self.read(self.admin)['candidate'])
        for who,expected in [(self.admin,2),(self.seller,1)]:
            page=d.request(self.db,who,self.path,{})
            self.assertEqual((page['excluded'],page['excluded_missing']),(expected,expected))
            self.assertNotIn('13812345678',json.dumps(page))

    def test_review_and_posted_prices_override_stale_suggestions(self):
        self.write(self.seller,self.proposal(self.read(self.seller)))
        raw = self.source['A']['raw_line']
        initial = d.guard(self.db,raw)
        self.assertTrue(initial['consistent'])
        def result():
            return self.read(self.admin,orders='1')['samples'][0]
        raw['source_client']='其他公司'
        self.assertEqual(result()['state'],'有效期内客户归属冲突')
        raw['source_client']=''
        self.db.execute('INSERT INTO sd_reviewed_assignments VALUES(?,?,?,?,?)',
                        ('A','B','公司甲','平台',order_snapshot.assignment_hash(raw)))
        self.assertEqual(result()['state'],'已校对 SKU 不一致')
        self.db.execute('UPDATE sd_reviewed_assignments SET source_hash=""')
        self.assertEqual(result()['state'],'归属确认后原单已变')
        self.db.execute('DELETE FROM sd_reviewed_assignments')
        posted = dict(sku='A',client='公司甲',sale=1000,source=raw)
        self.db.execute('INSERT INTO sd_lines VALUES(?,?,?)',('A','2026-12-02',json.dumps(posted)))
        self.assertEqual(result()['state'],'已核价与协议价不一致')
        self.assertTrue(d.guard(self.db,raw)['source_ok'])
        self.db.execute('INSERT INTO sd_adjustment_events(line_id,payload) VALUES(?,?)',
                        ('A',json.dumps(dict(posted,sale=1234))))
        self.assertTrue(result()['consistent'])
        with self.assertRaises(ValueError):
            d.guard(self.db,dict(raw,web_order_no='wrong'))
