"""SQLite sales desk, distribution, and invoice flow. All records live in temporary databases."""
import json
import os
import unittest
from unittest.mock import patch

import invoice_need
import sales_desk
import test_sales_batch as batch
import test_sales_desk as fixture
from qa import distribution, distribution_sources, sales_catalog


class AgreementFlow(unittest.TestCase):
    def setUp(self):
        self.batch = batch.Batch()
        self.batch.setUp()
        self.addCleanup(self.batch.doCleanups)
        self.f, self.db = self.batch.f, self.batch.db
        self.admin = dict(fixture.ADMIN, id=1, ad_scoped=False)
        original = dict(self.batch.base, unit='件', barcode='6901234567892',
                        sale_cents=7800, source_sale_unit_cents=2600)
        self.batch.publish(original, dict(self.batch.other, unit='件', barcode=original['barcode'], sale_cents=7800, source_sale_unit_cents=2600))
        raw = self.f.read()['live']['row']
        self.row = dict(raw, raw_line=raw, channel='分销', account='渠道甲', order_type='代发',
                        client_code='', packaging_review=False, issues=[])
        self.shop = distribution._digest(distribution._identity(self.row))
        self.db.execute(distribution.SCHEMA)
        sales_catalog.init(self.db)
        self.db.commit()
        index = ({fixture.LINE:self.row}, {self.shop:[fixture.LINE]})
        for context in (patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance'),
                        patch.object(distribution_sources,'_index',return_value=index)):
            context.start()
            self.addCleanup(context.stop)

    def revise(self, price=2600, **changes):
        prices = [] if price is None else [dict(product=distribution._product(self.row),cents=price)]
        contract = dict(client='下游', code='', entity='结算主体甲', start=fixture.DAY, end=fixture.DAY,
                        prices=prices)
        contract.update(changes)
        with self.db:
            self.revoke()
            self.db.execute("""INSERT INTO local_distribution(scope,shop,identity,details,actor,actor_id)
                            VALUES('team',?,'[]',?,'operator',1)""",(self.shop,json.dumps(contract)))

    def revoke(self):
        self.db.execute("UPDATE local_distribution SET ended_at=CURRENT_TIMESTAMP WHERE ended_at IS NULL")

    def detail(self):
        return self.f.read(who=self.admin)

    def token(self):
        return self.detail()['distribution']['token']

    def catalog(self, **args):
        return self.f.read('crosscheck',self.admin,**args)

    def post(self, **args):
        with self.db:
            return sales_desk.handle(self.db,self.admin,'POST',dict(action='crosscheck',**args))

    def test_invoice_need_is_bound_to_agreement_and_revocation_invalidates_review(self):
        before = self.detail()['live']['invoice_token']
        self.revise()
        current = self.detail()['live']['invoice_token']
        for fields in ({},dict(invoice_token=before)):
            with self.assertRaises(ValueError):
                self.f.write('invoice_need', invoice_need='normal', **fields)
        self.f.write('invoice_need',invoice_token=current,invoice_need='none')
        old = self.token()
        self.revise(entity='新结算主体')
        self.assertNotEqual(old,self.token())
        with self.assertRaises(ValueError):
            self.f.line(distribution_token=old)
        self.f.line(distribution_token=self.token())
        self.assertEqual(invoice_need.value(self.detail()['line']), 'pending')
        current = self.detail()['live']['invoice_token']
        self.f.write('invoice_need',invoice_token=current,invoice_need='normal')
        with self.db:
            self.revoke()
        self.assertTrue(self.detail()['distribution_hold'])
        with self.assertRaisesRegex(ValueError,'分销'):
            self.f.invoice()
        with self.assertRaises(ValueError):
            self.f.write('invoice_need',invoice_token=current,invoice_need='special')
        with self.assertRaisesRegex(ValueError,'分销'):
            self.f.write('invoice_need',invoice_token=self.detail()['live']['invoice_token'],invoice_need='normal')
        self.f.line()
        self.assertFalse(self.detail()['distribution_hold'])
        self.assertEqual(invoice_need.value(self.detail()['line']), 'pending')

    def test_missing_or_different_prices_require_single_manual_review(self):
        self.revise(price=None)
        token = self.token()
        for fields in ({},dict(confirm_distribution=True),dict(note='核价依据')):
            with self.assertRaisesRegex(ValueError,'人工复核'):
                self.f.line(distribution_token=token,**fields)
        self.f.line(distribution_token=token,confirm_distribution=True,note='已核实价格')
        view = self.detail()
        self.assertTrue(view['distribution_hold'])
        self.assertNotIn('distribution_review',view['line'])
        with self.assertRaisesRegex(ValueError,'分销'):
            self.f.write('invoice_need',invoice_token=view['live']['invoice_token'],invoice_need='special')
        self.f.write('invoice_need',invoice_token=view['live']['invoice_token'],invoice_need='none')
        self.revise(price=2599)
        with self.assertRaisesRegex(ValueError,'人工复核'):
            self.f.line(distribution_token=self.token())
        self.revise()
        self.f.line(distribution_token=self.token())
        self.assertFalse(self.detail()['distribution_hold'])

    def test_manual_confirmation_cannot_override_identity_or_packaging(self):
        self.revise()
        for change in (dict(client='其他客户'),dict(sku='其他货号')):
            with self.assertRaisesRegex(ValueError,'分销'):
                self.f.line(distribution_token=self.token(),note='核价依据',confirm_distribution=True,**change)
        self.row['packaging_review'] = True
        with self.assertRaisesRegex(ValueError,'分销'):
            self.f.line(distribution_token=self.token(),note='核价依据',confirm_distribution=True)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_lines').fetchone()[0],0)

    def test_batch_pricing_rechecks_whole_selection_on_revision(self):
        self.revise()
        request = [batch.payload(r) for r in self.batch.rows()]
        self.revise(entity='结算主体乙')
        with self.assertRaisesRegex(ValueError,'变化'):
            self.batch.submit(request,note='核价依据')
        request = [batch.payload(r) for r in self.batch.rows()]
        self.revise(price=2699)
        with self.assertRaises(ValueError):
            self.batch.submit(request,note='核价依据')
        with self.assertRaisesRegex(ValueError,'分销'):
            self.batch.submit([batch.payload(r) for r in self.batch.rows()],note='核价依据')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_lines').fetchone()[0],0)
        self.revise()
        self.batch.submit([batch.payload(r) for r in self.batch.rows()],note='核价依据')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM sd_lines').fetchone()[0],2)
        self.assertFalse(self.detail()['distribution_hold'])

    def test_crosscheck_stale_single_and_batch_and_warm_cache(self):
        self.revise()
        self.f.line(distribution_token=self.token())
        item = self.catalog(filter='同价')['rows'][0]
        self.assertTrue(item['batch_eligible'])
        entry = dict(line_id=fixture.LINE,signature=item['signature'])
        self.revise(price=2700)
        self.assertEqual(self.catalog(filter='同价')['total'],0)
        blocked = self.catalog(filter='分销待核')['rows'][0]
        self.assertFalse(blocked['batch_eligible'])
        self.assertNotEqual(blocked['signature'],entry['signature'])
        for entry_to_try in [entry,dict(entry,signature=blocked['signature'])]:
            for args in (dict(operation='confirm',**entry_to_try),
                         dict(operation='batch_confirm',entries=[entry_to_try]),
                         dict(operation='invoice_decision',entries=[entry_to_try],need_invoice=True,invoice_kind='专票')):
                with self.assertRaises(ValueError):
                    self.post(request_id='distribution-batch-0001',**args)
        self.assertEqual(self.db.execute('SELECT count(*) FROM local_price_review_events').fetchone()[0],0)
        self.assertEqual(invoice_need.value(self.detail()['line']), 'pending')

    def test_reconfirm_after_finance_return_keeps_invoice_and_discards_old_title(self):
        self.revise()
        self.f.line(distribution_token=self.token())
        self.f.write('incoming_invoice', supplier='供方甲', in_no='IN-001', incoming='正装',
                     in_qty=3, in_amount=4800, confirmed=True)
        self.f.write('title', title='旧申请抬头', tax='AA12345678')
        def request(action, **fields):
            with self.db:
                return sales_desk.handle(self.db, self.admin, 'POST', dict(action=action,
                    version=self.detail()['version'], entries=[dict(line_id=fixture.LINE, **fields)]))
        request('invoice_request', kind='普票', title_id=1)
        self.revise(entity='新结算主体')
        self.assertNotIn('distribution_rebind', self.detail())
        with self.assertRaisesRegex(ValueError, '分销'):
            request('invoice_ack')
        request('invoice_return', reason='请重新核对协议')
        view = self.detail()
        self.assertIn('distribution_rebind', view)
        row = sales_desk._load(self.db, fixture.LINE)
        old = dict(review_key=view['distribution_rebind'], confirmed=True, reason='修订协议二')
        with self.assertRaises(PermissionError):
            self.f.write('distribution_rebind', who=fixture.OPS, **old)
        for bad in (dict(confirmed=False),dict(reason=''),dict(sale=1)):
            with self.assertRaises(ValueError):
                self.f.write('distribution_rebind', **dict(old,**bad))
        self.revise(price=2666)
        self.assertNotIn('distribution_rebind', self.detail())
        self.revise()
        with self.assertRaises(ValueError):
            self.f.write('distribution_rebind', **old)
        self.f.write('distribution_rebind', **dict(old,review_key=self.detail()['distribution_rebind']))
        stored = sales_desk._load(self.db, fixture.LINE)
        self.assertFalse(self.detail()['distribution_hold'])
        self.assertNotIn('distribution_rebind', self.detail())
        self.assertNotIn('invoice_request',stored)
        self.assertNotIn('invoice_kind',stored)
        self.assertTrue(stored['reselect_title'])
        meta = self.f.read('invoice_meta', self.admin, ids=json.dumps([fixture.LINE]))
        self.assertTrue(meta['items'][0]['reselect_title'])
        self.assertEqual(invoice_need.value(stored),'pending')
        for field in ('incoming_invoice','client','source','sku','sale','supply','brand','platform'):
            self.assertEqual(row[field],stored[field])
        audit, = self.db.execute("SELECT payload FROM sd_changes WHERE action='distribution_rebind'").fetchone()
        self.assertEqual(json.loads(audit)['prior_request'],row['invoice_request'])
        self.assertEqual(json.loads(audit)['reason'],'修订协议二')

    def test_old_terms_block_financial_writes_and_whole_invoice(self):
        self.revise()
        self.f.line(distribution_token=self.token())
        receipt=dict(supplier='供方甲',in_no='IN-001',incoming='正装',in_qty=3,in_amount=4800,confirmed=True)
        self.revise(entity='新结算主体')
        for action,fields in [('incoming_invoice',receipt),('receivable',{}),('receipt_return',{}),
                              ('title',dict(title='旧客户抬头')),('alias_review',{})]:
            with self.subTest(action=action), self.assertRaisesRegex(ValueError,'分销'):
                self.f.write(action, who=self.admin, **fields)
        self.assertNotIn('incoming_invoice',sales_desk._load(self.db, fixture.LINE))
        self.f.line(distribution_token=self.token())
        self.f.write('incoming_invoice',**receipt)
        before,=self.detail()['invoice_groups']
        self.assertFalse(before['issue'])
        self.revise(price=2700)
        group,=self.detail()['invoice_groups']
        self.assertIn('分销',group['issue'])
        self.assertFalse(group['verified'])
        with self.db, self.assertRaisesRegex(ValueError,'分销'):
            sales_desk.handle(self.db,self.admin,'POST',dict(action='invoice_total',side='in',
                number=before['number'],amount=4800,confirmed=True,fingerprint=before['fingerprint'],
                version=self.detail()['version']))

    def test_full_local_gateway_reconfirm_and_ar_lifecycle(self):
        from contextlib import closing
        from qa import local_jky_erp as local
        from qa.p0_wsgi import TestClient
        import server
        with patch.object(local,'private_orders',return_value=self.f.source), \
                patch('qa.prepare_reports.prepare'), local.workspace(full=True) as password, \
                patch.object(server,'application',local.local_app(10180,full=True)),closing(server.connect()) as db, \
                patch.object(self,'db',db):
            client=TestClient()
            client.call('/api/login',dict(username=local.FULL_USER,password=password))
            path='/api/sales-desk'
            def read():
                return client.call(path+'?view=line&line_id='+fixture.LINE)
            def write(action, status=200, **values):
                body=dict(action=action,line_id=fixture.LINE,version=read()['version'],**values)
                return client.call(path,body,expected=status)
            def candidates():
                return client.call('/api/collection-desk?view=candidates')['total']
            def payment():
                return client.call(path+'?view=invoice_meta&ids='+json.dumps([fixture.LINE]))['items'][0]['payment']
            db.execute(distribution.SCHEMA)
            self.revise()
            info=read()
            write('line',client='下游',brand='品牌',sku='GOOD01',platform='平台1',sale=2600,supply=1600,
                  freight=310,packing=50,other=0,signature=info['live']['signature'],distribution_token=info['distribution']['token'])
            write('incoming_invoice',supplier='供方甲',in_no='IN-001',incoming='正装',in_qty=3,in_amount=4800,confirmed=True)
            self.assertEqual(candidates(),1)
            self.assertTrue(payment()['can_confirm'])
            ar=dict(confirmed=True,bill='AR-001',company='我方',issued=fixture.DAY,days=15,received=0,
                    amount=7800,evidence='确认凭据')
            self.revise(entity='新结算主体')
            self.assertEqual(candidates(),0)
            self.assertFalse(payment()['can_confirm'])
            write('receivable',400,**ar)
            review=dict(reason='已核实主体调整及价格',confirmed=True,review_key=read()['distribution_rebind'])
            self.revise(entity='第三次修订')
            write('distribution_rebind',400,**review)
            review['review_key']=read()['distribution_rebind']
            write('distribution_rebind',**review)
            self.assertFalse(read()['distribution_hold'])
            self.assertEqual(candidates(),1)
            write('receivable',**ar)
            self.assertEqual(candidates(),0)
            self.revise(entity='第四次修订')
            self.assertIn('分销',payment()['issue'])
            self.assertIsNone(payment()['balance'])
            self.assertEqual(db.execute("SELECT count(*) FROM cd_events WHERE kind='sales_ar'").fetchone()[0],1)

    def test_damaged_sidecar_allows_read_but_never_approves(self):
        self.revise()
        token = self.token()
        with patch.object(distribution_sources,'_index',side_effect=ValueError('unavailable')):
            self.assertIn('来源不可用', self.detail()['distribution_hold'])
            with self.assertRaises(ValueError):
                self.f.line(distribution_token=token)
            self.assertEqual(self.db.execute('SELECT count(*) FROM sd_lines').fetchone()[0],0)

    def test_unpriced_incoming_draft_does_not_cross_revisions(self):
        self.revise()
        view = self.detail()
        self.f.write('incoming_draft',signature=view['live']['signature'],
                     invoice_token=view['live']['invoice_token'],supplier='原供方',in_no='IN1',incoming='正装')
        self.assertEqual(self.detail()['incoming_draft']['supplier'],'原供方')
        self.revise(entity='新结算主体')
        self.assertIsNone(self.detail().get('incoming_draft'))
        self.assertEqual(self.db.execute('SELECT count(*) FROM sd_incoming_drafts').fetchone()[0],1)

    def test_confirm_then_invoice_with_same_revision(self):
        self.revise()
        self.f.line(distribution_token=self.token())
        item = self.catalog(filter='同价')['rows'][0]
        entry = dict(line_id=fixture.LINE,signature=item['signature'])
        self.post(request_id='distribution-batch-0001',operation='batch_confirm',entries=[entry])
        self.post(request_id='distribution-batch-0002',operation='invoice_decision',
                  need_invoice=True,invoice_kind='专票',entries=[entry])
        self.assertEqual(invoice_need.value(self.detail()['line']), 'special')
