"""No network: both delivery branches use only local sinks."""
from contextlib import ExitStack, closing
from datetime import datetime
import json, os, tempfile, threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from qa import assistant_history, focus, focus_worker as worker
import server, trade

REPORT = {'card':{'metrics':[['订单数',5],['明细行',6],['商品件数',7],['已知销售额（元）',81.23]],
                  'source':'吉客云快照 2026-12-24 · 管理员 · 全部日期 · 全部状态 · 保密客户',
                  'rows':[['不外发明细']]},'answer':'不外发模型回答'}


class WorkerTest(TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.dict(os.environ, dict(
            ERP_DB=str(Path(tmp)/'test.db'), ERP_LOCAL_CONTEXT='acceptance',ERP_COMPACT_ONLY='1',
            ERP_ADMIN_USER='localadmin',ERP_ADMIN_PASSWORD='unit-tests-only-not-real',ERP_DEMO='0'), clear=True))
        server.initialize()
        self.db = self.stack.enter_context(closing(server.connect()))
        self.db.execute("INSERT INTO erp_settings(key,value) VALUES('local_jky_ledger','acceptance-v1')")
        self.user = dict(self.db.execute("SELECT id,name,role,0 AS ad_scoped FROM erp_users WHERE name='localadmin'").fetchone())
        self.auth = self.user,None
        assistant_history.initialize(self.db)
        focus.init(self.db)
        self.db.commit()
        self.ref = assistant_history.history(self.auth,'save',entry=dict(text='保密客户订单明细',plan={}))
        self.gen = self.stack.enter_context(patch.object(worker.agent_brief,'respond',return_value=REPORT))
        self.send = self.stack.enter_context(patch.object(worker.delivery,'_call',return_value=dict(status='accepted',message_id='om_ok')))
        self.target = dict(binding_id='bound',open_id='ou_verified')

    def schedule(self,**values):
        return focus.watches(self.db,self.auth,dict(focus='schedule',ref=self.ref,clock='00:00',**values),None)

    def status(self):
        return focus.watches(self.db,self.auth,dict(focus='list'),None)['watches'][0]

    def real_mock(self):
        self.stack.enter_context(patch.object(worker,'production',return_value=True))
        self.stack.enter_context(patch.object(worker.delivery,'enabled',return_value=True))
        self.resolve = self.stack.enter_context(patch.object(worker.feishu,'target',return_value=self.target))

    def test_missing_period_is_not_a_zero_sale(self):
        self.schedule(preview=True)
        self.gen.return_value=dict(card=dict(REPORT['card'],coverage=dict(days=0,expected=1,through='2026-12-24',missing=0)))
        self.assertEqual(worker.run_due(None),1)
        self.assertEqual(self.status()['state'],'等待数据')
        self.assertFalse(self.status()['preview'])
        self.assertEqual(worker.run_due(None),0)
        self.send.assert_not_called()

    def test_background_no_browser(self):
        self.assertTrue(self.schedule(preview=True)['previewReady'])
        self.assertEqual(worker.run_due(None),1)
        self.assertEqual(worker.run_due(None),0)
        status = self.status()
        self.assertEqual(status['state'],'本机演练成功')
        self.assertIn('81.23',status['preview'])
        self.assertNotIn('保密客户',status['preview'])
        self.assertNotIn('不外发',status['preview'])
        self.send.assert_not_called()

    def test_edit_keeps_receipt(self):
        self.schedule(preview=True)
        worker.run_due(None)
        before=self.status()
        focus.watches(self.db,self.auth,dict(focus='seen',ref=self.ref),None)
        self.schedule(preview=True,minimum=3)
        self.assertEqual(worker.run_due(None),0)
        self.assertEqual(before['preview'],self.status()['preview'])
        self.assertFalse(self.status()['unread'])
        self.gen.assert_called_once()

    def test_receiver_and_user_rechecked(self):
        self.assertRaises(ValueError,self.schedule,feishu=True)
        self.assertRaises(ValueError,self.schedule,open_id='other')
        self.assertRaises(ValueError,self.schedule,preview=1)
        self.assertRaises(server.ResponseError,worker.choice,self.db,(dict(self.user,role='sales'),None),dict(preview=True))
        self.real_mock()
        self.schedule(feishu=True)
        self.resolve.return_value=dict(self.target,binding_id='changed')
        worker.run_due(None)
        self.assertEqual(self.status()['state'],'暂停')
        self.send.assert_not_called()

    def test_verified_recipient(self):
        self.real_mock()
        self.schedule(feishu=True)
        for _ in range(2):
            worker.run_due(None)
            self.assertEqual(self.status()['state'],'飞书已受理')
            self.schedule(feishu=True)
        self.send.assert_called_once()
        payload=self.send.call_args[0][0]
        self.assertEqual(payload['open_id'],'ou_verified')
        self.assertNotIn('保密客户',json.dumps(payload,ensure_ascii=False))

    def test_unconfirmed_no_retry(self):
        self.real_mock()
        self.schedule(feishu=True)
        self.send.side_effect=TimeoutError()
        worker.run_due(None)
        worker.run_due(None)
        self.assertEqual(self.status()['state'],'回执待核对')
        self.send.assert_called_once()

    def test_scope_changed(self):
        self.schedule(preview=True)
        self.db.execute('INSERT INTO erp_disabled_users(user_id) VALUES(?)',(self.user['id'],))
        self.db.commit()
        worker.run_due(None)
        self.assertEqual(self.status()['state'],'暂停')
        self.gen.assert_not_called()

    def test_two_workers_and_threshold(self):
        self.schedule(preview=True,minimum=6)
        end=threading.Event()
        started=threading.Event()
        def pause(*args):
            started.set()
            end.wait(5)
            return REPORT
        self.gen.side_effect=pause
        thread=threading.Thread(target=worker.run_due,args=(None,))
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            self.assertRaises(server.ResponseError,self.schedule,preview=True,minimum=8)
            self.db.rollback()
            self.assertEqual(worker.run_due(None),0)
        finally:
            end.set()
            thread.join()
        self.assertEqual(self.status()['state'],'未达阈值')
        self.assertFalse(self.status()['unread'])
        self.gen.assert_called_once()
        self.send.assert_not_called()

    def test_production_opt_in_verified_scope(self):
        # Do not mock permission resolution. Only the outbound RPC is intercepted.
        del os.environ['ERP_LOCAL_CONTEXT']
        os.environ.update(ERP_FULL_SUITE='1',ERP_SECURE_COOKIE='1',
                          ERP_EMPLOYEE_FEISHU_SEND='1',ERP_EMPLOYEE_FEISHU_ORIGIN='https://erp.invalid',
                          ERP_EMPLOYEE_FEISHU_APP_ID='cli_test',ERP_EMPLOYEE_FEISHU_TENANT_KEY='tenant',
                          ERP_EMPLOYEE_FEISHU_SOCKET='/tmp/hexu-nonexistent-test-socket')
        self.db.execute("INSERT OR REPLACE INTO erp_settings(key,value) VALUES('mode','production')")
        self.db.execute("""INSERT INTO employee_feishu_links
          VALUES(?,'cli_test','tenant','ou_bound','masked','ticket',0)""",(self.user['id'],))
        self.db.commit()
        self.assertRaises(ValueError,self.schedule,feishu=True)
        os.environ['ERP_REPORT_AUTOMATION']='1'
        self.assertTrue(self.schedule(feishu=True)['feishuReady'])
        self.assertEqual(worker.run_due(None),1)
        self.assertEqual(self.status()['state'],'飞书已受理')
        self.assertEqual(self.send.call_args[0][0]['open_id'],'ou_bound')
        self.db.execute('DELETE FROM employee_feishu_links')
        self.db.commit()
        self.assertRaises(ValueError,self.schedule,feishu=True)

    def test_auth_revoked_after_computation(self):
        self.schedule(preview=True)
        def remove(*args):
            self.db.execute('INSERT INTO erp_disabled_users(user_id) VALUES(?)',(self.user['id'],))
            self.db.commit()
            return REPORT
        self.gen.side_effect=remove
        worker.run_due(None)
        self.assertEqual(self.status()['state'],'暂停')
        self.assertFalse(self.status()['preview'])
        self.send.assert_not_called()
