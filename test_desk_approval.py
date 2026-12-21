"""Offline, isolated HTTP contract for maker/checker posting and compact month end."""
import json
import datetime as dt
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from business_desks import SALES, COLLECTION
import test_sales_finance as fixture
import trade
import jky_financial
import test_collection_desk as bills
import test_live_compact_ads as feeds

CONTROL = '/api/finance-control'
END = fixture.FIRST
ENABLE = dict(action='enable', reason='双人核对')


class Approval(unittest.TestCase):
    def setUp(self):
        self.f = fixture.SalesFinance()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.db, self.admin, self.fin = self.f.db, self.f.admin, self.f.fin

    def request(self, who=None):
        pending, = (who or self.admin).call(CONTROL)['pending']
        return pending

    def decide(self, row, who=None, action='approve', expected=200, **changes):
        fields = dict(action=action, id=row['id'], version=row['version'], reason='已核对凭证')
        return (who or self.admin).call(CONTROL, dict(fields, **changes), expected=expected)

    def collect(self, expected=200, **changes):
        bill = self.f.entry()
        fields = dict(action='collect', item=bill['item'], version=bill['version'],
                      amount=5200, payer='代付方', payee='收款方', paid_on=fixture.TODAY,
                      ref='PAY-1', evidence='凭证存档', confirmed=True, submit_for_review=True)
        return self.fin.call(COLLECTION, dict(fields, **changes), expected=expected)

    def preflight(self):
        return self.admin.call(CONTROL+'?through='+END)['preflight']

    def close(self, preflight, expected=200):
        return self.admin.call(CONTROL, dict(action='close', reason='月末核对', through=END,
                               preflight_hash=preflight['preflight_hash']), expected=expected)

    def test_admit_collect_return_and_recompute_are_each_reviewed_once(self):
        f = self.f
        f.admit(submit_for_review=True, expected=400)
        self.admin.call(CONTROL, ENABLE)
        f.admit(expected=400)
        f.admit(submit_for_review=True, amount=8100, expected=400)
        self.assertEqual(self.admin.call(CONTROL)['pending'], [])
        first = f.admit(submit_for_review=True)
        self.assertEqual(first, dict(pending_approval=1, duplicate=False))
        self.assertTrue(f.admit(submit_for_review=True)['duplicate'])
        f.admit(submit_for_review=True, amount=3000, expected=400)
        self.assertFalse(f.pool()['rows'])
        row = self.request()
        self.assertEqual(self.admin.call(CONTROL+'?id=1')['payload']['_desk_context']['order_no'],'SIM-1')
        self.decide(row, self.fin, expected=400)
        self.decide(row, version='bad', expected=409)
        for employee in (f.ops, f.editor, f.preview):
            employee.call(CONTROL+'?id=1', expected=403)
            self.decide(row, employee, expected=403)
        self.close(self.preflight(), expected=400)
        self.decide(row)
        self.decide(row, expected=400)
        self.assertEqual(f.entry()['balance'], 5200)
        self.collect(amount=5300, expected=400)
        self.collect()
        self.assertEqual(f.entry()['balance'], 5200)
        self.assertFalse(self.db.execute('SELECT 1 FROM cd_proofs').fetchone())
        self.decide(self.request())
        self.assertEqual(f.entry()['balance'], 0)
        f.refund(3000)
        proof = dict(original='PAY-1', amount=400, ref='REV-1', paid_on=fixture.TODAY,
                     evidence='凭据', confirmed=True, received=5200)
        f.sale('receipt_return', **proof, submit_for_review=True)
        self.assertEqual(f.entry()['excess'], 400)
        self.decide(self.request())
        self.assertEqual(f.entry()['returned'], 400)
        self.assertEqual(self.preflight()['desk']['blocked_sales'], 1)
        f.admit(amount=0, received=4800, submit_for_review=True)
        self.decide(self.request())
        bill = f.entry()
        self.assertEqual((bill['balance'], bill['received'], bill['status']), (0, 4800, '已收齐'))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM cd_events").fetchone()[0],4)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM cd_proofs WHERE actor='employee4'").fetchone()[0],2)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM fin_requests WHERE maker=4 AND checker=1 AND state='approved'").fetchone()[0],4)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM erp_audit WHERE action LIKE '财务复核 #%'").fetchone()[0],4)
        self.close(self.preflight())
        self.assertEqual(self.fin.call(CONTROL)['closed_through'], END)

    def test_invalidated_roles_sale_version_ownership_and_closed_period(self):
        self.admin.call(CONTROL, ENABLE)
        self.f.admit(submit_for_review=True)
        row = self.request()
        with self.db:
            self.db.execute('INSERT INTO erp_disabled_users VALUES(4)')
        self.decide(row, expected=400)
        with self.db:
            self.db.execute('DELETE FROM erp_disabled_users WHERE user_id=4')
        self.fin.call(SALES,dict(action='rate',platform='平台',bps=560,version=self.fin.call(SALES)['version']))
        self.decide(row, expected=409)
        self.decide(row, action='reject')
        self.assertFalse(self.f.pool()['rows'])
        self.f.admit(submit_for_review=True)
        self.decide(self.request())
        self.collect()
        bill = self.f.entry(self.f.ops)
        self.f.ops.call(COLLECTION, dict(action='claim', item=bill['item'], version=bill['version']))
        self.decide(self.request(), expected=409)
        self.decide(self.request(), action='reject')
        self.collect(paid_on=END)
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?',(END,))
        self.decide(self.request(), expected=409)
        self.assertFalse(self.db.execute('SELECT 1 FROM cd_proofs').fetchone())
        self.assertEqual(self.request()['state'], 'pending')
        self.decide(self.request(), action='reject')
        self.assertFalse(self.db.execute("SELECT 1 FROM fin_requests WHERE state='posting'").fetchone())

    def test_concurrent_independent_requests_keep_their_line_versions(self):
        self.admin.call(CONTROL, ENABLE)
        self.f.admit(submit_for_review=True)
        self.f.admit(index=1,bill='AR-002',submit_for_review=True)
        first, second = self.admin.call(CONTROL)['pending']
        self.decide(second)
        self.decide(first)
        self.assertEqual({r['bill']:r['balance'] for r in self.f.pool()['rows']},
                         {'AR-001':5200,'AR-002':5200})

    def test_same_order_different_skus_require_a_fresh_review(self):
        f = self.f
        f.source.append(dict(f.source[0],line_id='JKY-'+'3'*64,sku='SKU3',goods_name='商品3'))
        f.publish(f.source)
        f.sale('line',2,client='客户甲',brand='品牌',sku='SKU3',platform='平台',
               sale=2600,supply=1600,freight=310,packing=50,other=0,signature=f.line(2)['live']['signature'])
        self.admin.call(CONTROL,ENABLE)
        f.admit(submit_for_review=True)
        f.admit(index=2,bill='AR-003',submit_for_review=True)
        first, second = self.admin.call(CONTROL)['pending']
        self.decide(first)
        self.decide(second,expected=409)
        self.assertEqual(len(f.pool()['rows']),1)
        self.decide(second,action='reject')

    def test_change_to_receipt_evidence_invalidates_pending_return(self):
        f = self.f
        f.admit()
        f.collect(5200)
        f.refund(3000)
        self.admin.call(CONTROL,ENABLE)
        f.sale('receipt_return',original='PAY-001',amount=400,ref='REV-1',paid_on=fixture.TODAY,
               evidence='凭据',confirmed=True,received=5200,submit_for_review=True)
        with self.db:
            self.db.execute("UPDATE cd_proofs SET evidence='重核' WHERE ref='PAY-001'")
        self.decide(self.request(),expected=409)
        self.assertEqual(f.entry()['returned'],0)
        self.decide(self.request(),action='reject')

    def test_rebate_confirmation_revision_invalidates_month_end_even_at_same_amount(self):
        with self.db:
            self.db.execute("INSERT INTO ad_clients(client) VALUES('甲')")
            self.db.execute("INSERT INTO ad_policies VALUES('PP','甲','巨量千川','测试','2026-11-01','2026-11-30','flat','[]')")
        before = self.preflight()
        with self.db:
            self.db.execute("INSERT INTO ad_confirmations VALUES('PP','2026-11',100)")
            self.db.execute("INSERT INTO ad_confirmation_history VALUES('PP','2026-11',1,100,'正常',NULL,NULL)")
            self.db.execute("INSERT INTO ad_confirmations VALUES('PP','2026-Q4',422)")
        self.close(before, expected=400)
        first = self.preflight()
        self.assertEqual(first['desk']['funds'],1)
        with self.db:
            for rev, amount in ((2,200),(3,100)):
                self.db.execute("UPDATE ad_confirmations SET amount=? WHERE policy_id='PP' AND month='2026-11'",(amount,))
                self.db.execute("INSERT INTO ad_confirmation_history VALUES('PP','2026-11',?,?,'重新核实',NULL,NULL)",(rev,amount))
        self.close(first, expected=400)
        self.close(self.preflight())

    def test_no_second_employee_no_enable_and_no_privilege_escape(self):
        with patch.dict(os.environ, ERP_DESK_WRITES='admin'):
            self.admin.call(CONTROL, ENABLE, expected=400)
            self.fin.call(CONTROL, ENABLE, expected=403)
        with patch.dict(os.environ, ERP_GROUP_EDITOR='employee4'):
            self.admin.call(CONTROL, ENABLE, expected=400)
        self.admin.call(CONTROL, ENABLE)
        self.f.admit(who=self.f.ops, submit_for_review=True, expected=403)
        self.f.sale('rate',platform='平台',bps=100,submit_for_review=True,expected=400)
        self.f.admit(_desk_context={},submit_for_review=True,expected=400)
        self.assertEqual(self.fin.call(CONTROL)['pending'], [])

    def test_close_rechecks_sales_and_invoice_evidence(self):
        before = self.preflight()
        self.assertEqual(before['desk']['lines'], 1)
        self.f.admit()
        self.close(before, expected=400)
        self.admin.call(CONTROL, dict(action='close',through=END,reason='没有版本'), expected=400)
        self.f.invoice()
        check = self.preflight()
        self.assertEqual(check['desk']['unverified_invoices'], 2)
        self.close(check, expected=400)
        for group in self.f.groups().values():
            self.f.confirm(group)
        self.assertFalse(self.preflight()['desk']['blocked'])
        self.f.refund(1000)
        check = self.preflight()
        self.assertTrue(check['desk']['blocked'])
        self.close(check, expected=400)
        self.assertEqual(self.fin.call(CONTROL)['closed_through'], '')

    def test_external_confirmation_and_daily_recheck_hold_on_changed_source(self):
        file=Path(os.environ['ERP_DB']).with_name('external.json')
        os.environ['ERP_JKY_FINANCE_FILE']=str(file)
        def publish(day,amount):
            raw=dict.fromkeys(jky_financial.FIELDS)
            raw.update(bill_no='Y000',bill_type='40',company='收款方',unit='往来单位',
                       date=day+' 07:00:00',writeoff='部分核销',amount_cents=amount)
            observed=day+' 08:00:00'
            source=dict(start=day[:7]+'-01 00:00:00',end=observed,rows=[raw] if amount else [])
            file.write_text(json.dumps(dict(format=jky_financial.FORMAT,observed_at=observed,sources=dict(sales=source))))
        def submit(data):
            bill=self.fin.call(COLLECTION)['rows'][0]
            return self.fin.call(COLLECTION,dict(data,item=bill['item'],version=bill['version'],submit_for_review=True))
        self.admin.call(CONTROL, ENABLE)
        publish(fixture.TODAY,6789)
        submit(bills.VERIFY)
        publish(fixture.TODAY,6745)
        self.decide(self.request(),expected=409)
        self.decide(self.request(),action='reject')
        self.assertFalse(self.db.execute('SELECT * FROM cd_verified').fetchone())
        submit(bills.VERIFY)
        self.decide(self.request())
        self.assertEqual(self.fin.call(COLLECTION)['rows'][0]['balance'],5678)
        next_month=dt.datetime(2027,1,1,10)
        with patch.object(trade,'today',return_value=next_month.date()) as today, patch.object(jky_financial,'_now',return_value=next_month) as clock:
            publish('2027-01-01',None)
            recheck=dict(action='recheck',amount=5678,confirmed=True,note='已核对外部收款单')
            submit(recheck)
            today.return_value=dt.date(2027,1,2)
            clock.return_value=dt.datetime(2027,1,2,10)
            publish('2027-01-02',None)
            self.decide(self.request(),expected=409)
            self.decide(self.request(),action='reject')
            submit(recheck)
            self.decide(self.request())
            self.assertTrue(self.fin.call(COLLECTION)['rows'][0]['reviewed'])

    def test_splits_require_two_administrators_and_are_not_wallet_writes(self):
        self.admin.call(CONTROL, ENABLE)
        path = Path(os.environ['ERP_AGENT_FILE'])
        path.write_text(json.dumps(dict(version=1, agent_id=90, days={bills.DAY:[
            feeds.row(), dict(feeds.row('3','8'), customer='乙公司')]})))
        body = dict(bills.SPLIT, submit_for_review=True)
        self.admin.call(COLLECTION, body, expected=400)
        import server, secrets
        password=secrets.token_urlsafe(24)
        with self.db:
            self.db.execute("INSERT INTO erp_users VALUES (7,'other',?,'admin')",(server.hash_password(password),))
        self.admin.call(COLLECTION, body)
        self.fin.call(CONTROL+'?id=1',expected=403)
        self.decide(self.request(), self.fin, expected=400)
        self.assertFalse(self.db.execute('SELECT * FROM cd_splits').fetchone())
        from qa.accept_http import HTTP
        other=HTTP('pair')
        self.addCleanup(other.close)
        other.call('/api/login',dict(username='other', password=password))
        self.decide(self.request(), other)
        self.assertEqual(self.db.execute('SELECT SUM(amount) FROM cd_splits').fetchone()[0],888)
        self.assertFalse(self.db.execute('SELECT * FROM ad_wallets').fetchone())
