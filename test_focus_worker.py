"""No network: both delivery branches use only local sinks."""
from contextlib import ExitStack, closing
from datetime import datetime
import json, os, sqlite3, tempfile, threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from qa import assistant_history, focus, focus_archive, focus_worker as worker
import local_archive, sales_scope, server, trade

RESTORE = worker.agent_brief.respond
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

    def archive_fixture(self):
        self.root = server.dbpath().parent/'archive'
        self.gen.return_value = dict(REPORT, card=dict(REPORT['card'],
            kind='brief',title='销售订单 · 按品牌',columns=['品牌','单量'],rows=[['测试品牌',5]],
            total=9, archive=dict(brand='测试品牌',month='2026-01',party='测试客户'),
            coverage=dict(days=1,expected=2,missing=2,through='2026-01-01')))

    def files(self, actor='localadmin'):
        return local_archive.handle(self.root,actor,dict(action='list'))['items']

    def test_archive_opt_in_and_guards(self):
        self.archive_fixture()
        self.assertRaises(ValueError,self.schedule,autoArchive=1)
        self.assertRaises(ValueError,self.schedule,autoArchive=True,actor='other')
        self.assertTrue(self.schedule()['archiveReady'])
        self.assertFalse(self.status()['autoArchive'])
        worker.run_due(None)
        self.assertFalse(self.root.exists())
        self.real_mock()
        self.assertRaises(server.ResponseError,self.schedule,autoArchive=True)
        self.assertFalse(self.schedule(feishu=True)['archiveReady'])
        self.send.assert_not_called()

    def test_actual_refresh_rolling_window_with_isolated_orders(self):
        self.root = server.dbpath().parent/'archive'
        path = self.root.parent/'fixture.sqlite3'
        with closing(sqlite3.connect(path)) as src:
            src.executescript("""
                CREATE TABLE snapshot(start,end,observed_at,size);
                INSERT INTO snapshot VALUES('2024-01-01 00:00:00','2024-01-02 23:59:59','2024-01-03 00:00:00',2);
                CREATE TABLE lines(ordered_at,order_no,sale_cents,qty,source_brand,sku,goods_name,
                                   spec,barcode,combo_role,goods_type,source_client);
                INSERT INTO lines VALUES('2024-01-01 10:00:00','one',200,1,'甲牌','1','甲','','','','','甲公司'),
                                        ('2024-01-02 10:00:00','two',300,2,'乙牌','2','乙','','','','','乙公司');
            """)
        self.gen.side_effect=RESTORE
        text='昨天订单按品牌销售额'
        plan=worker.agent_brief.parse(text,{}, {})
        self.ref=assistant_history.history(self.auth,'save',entry=dict(text=text,plan=plan))
        self.schedule(autoArchive=True)
        for day,brand,client in ((2,'甲牌','甲公司'),(3,'乙牌','乙公司')):
            now = datetime(2024,1,day,9,0,tzinfo=trade.TZ)
            with patch.object(trade,'today',return_value=now.date()):
                self.assertTrue(worker.process(self.db,path,now))
                self.assertFalse(worker.process(self.db,path,now))
            self.assertEqual(self.status()['note'],'1 单')
            item=self.files()[0]
            self.assertEqual((item['brand'],item['party'],item['month']),(brand,client,'2024-01'))
        self.assertEqual(len(self.files()),2)
        self.send.assert_not_called()

    def test_archive_exact_refresh_once_per_day(self):
        self.archive_fixture()
        self.schedule(preview=True,autoArchive=True)
        self.assertEqual(worker.run_due(None),1)
        self.gen.assert_called_once()
        self.assertTrue(self.gen.call_args[0][1]['archive'])
        item, = self.files()
        self.assertEqual((item['party'],item['brand'],item['month']),('测试客户','测试品牌','2026-01'))
        self.assertIn('1/9 行', item['note'])
        rows = local_archive.handle(self.root,'localadmin',
            dict(action='read',id=item['id'],version=1,purpose='preview'))['rows']
        self.assertIn(['测试品牌','5'],rows)
        self.assertIn(['订单数','5'],rows)
        self.assertNotIn('模型回答',str(rows))
        self.assertIn('已存入',self.status()['archiveNote'])
        self.assertNotIn('测试品牌',self.status()['preview'])
        self.schedule(preview=True,autoArchive=True,minimum=1)
        self.assertEqual(worker.run_due(None),0)
        from datetime import timedelta
        self.assertTrue(worker.process(self.db,None,datetime.now(trade.TZ)+timedelta(days=1)))
        self.assertEqual(len(self.files()),2)
        self.send.assert_not_called()

    def test_archive_retry_survives_lost_ack_and_manual_edits(self):
        self.archive_fixture()
        self.schedule(autoArchive=True)
        store=focus_archive.store
        def lost(*args):
            store(*args)
            raise OSError('receipt lost')
        with patch.object(focus_archive,'store',side_effect=lost):
            self.assertEqual(worker.run_due(None),1)
        self.assertEqual(self.status()['state'],'归档待重试')
        self.assertEqual(worker.run_due(None),0)
        item, = self.files()
        local_archive.handle(self.root,'localadmin',dict(action='save',id=item['id'],
            expected=item['updated'],batch='人工编辑',title='保留我的标题'))
        self.gen.return_value['card']['rows']=[['不同版本',1]]
        self.db.execute('UPDATE focus_watch SET lease=0')
        self.db.commit()
        self.assertEqual(worker.run_due(None),1)
        self.assertEqual(self.status()['state'],'站内已提醒')
        item, = self.files()
        self.assertEqual((item['title'],item['version']),('保留我的标题',1))
        self.send.assert_not_called()

    def test_archive_failure_bounded_and_no_lost_alert(self):
        self.archive_fixture()
        self.schedule(autoArchive=True)
        with patch.object(focus_archive,'store',side_effect=OSError('full')) as store:
            for _ in range(3):
                self.db.execute('UPDATE focus_watch SET lease=0')
                self.db.commit()
                self.assertEqual(worker.run_due(None),1)
            self.assertEqual(worker.run_due(None),0)
            self.assertEqual(store.call_count,3)
        self.assertIn('归档失败',self.status()['archiveNote'])
        self.assertEqual(self.status()['state'],'站内已提醒')
        self.assertTrue(self.status()['unread'])
        self.send.assert_not_called()

    def test_no_archive_until_threshold_or_coverage(self):
        self.archive_fixture()
        self.schedule(autoArchive=True,minimum=7)
        self.assertEqual(worker.run_due(None),1)
        self.assertFalse(self.root.exists())
        self.gen.return_value['card']['coverage']['days']=0
        self.gen.return_value['card']['metrics']=[['订单数',None]]
        self.db.execute("UPDATE focus_watch SET last_day=''")
        self.db.commit()
        self.assertEqual(worker.run_due(None),1)
        self.assertEqual(self.status()['state'],'等待数据')
        self.assertTrue(self.status()['unread'])
        self.assertFalse(self.root.exists())

    def test_sales_archive_private_and_revoked_mid_run(self):
        self.archive_fixture()
        server.maintain_user(self.db,'amy','local-tests-only-123','sales')
        user=dict(self.db.execute("SELECT id,name,'sales' role,0 ad_scoped FROM erp_users WHERE name='amy'").fetchone())
        self.auth=user,sales_scope.for_user(self.db,user,orders=True)
        self.ref=assistant_history.history(self.auth,'save',entry=dict(text='测试订单',plan={}))
        self.assertTrue(self.schedule(autoArchive=True)['archiveReady'])
        self.assertEqual(worker.run_due(None),1)
        actor='sales:'+str(user['id'])
        self.assertEqual(len(self.files(actor)),1)
        self.assertFalse(self.files())
        self.ref=assistant_history.history(self.auth,'save',entry=dict(text='新的报告',plan={}))
        self.schedule(autoArchive=True)
        def restrict(grant):
            self.db.execute('INSERT OR REPLACE INTO staff_sales_modules VALUES(?,?,1)',
                            (user['id'],json.dumps(['sales','order_assistant',grant])))
            self.db.commit()
            return self.gen.return_value
        self.gen.side_effect=lambda *args:restrict('orders_excel')
        self.assertEqual(worker.run_due(None),1)
        self.assertRaises(server.ResponseError,self.schedule,autoArchive=True)
        restrict('materials')
        self.assertRaises(server.ResponseError,self.schedule,autoArchive=True)
        self.assertEqual(len(self.files(actor)),1)
        self.send.assert_not_called()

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
