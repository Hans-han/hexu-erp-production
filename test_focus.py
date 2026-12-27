from unittest import TestCase
from unittest.mock import patch
import sqlite3
from qa import focus,assistant_history
import server

class Workbench(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        assistant_history.initialize(self.db)
        focus.init(self.db)
        self.user=dict(id=11,name='甲',role='admin')
        self.other=dict(id=12,name='乙',role='admin')
        self.db.execute("INSERT INTO assistant_history(owner,token,question,entry) VALUES(?,'a','订单','{}')",
                        (assistant_history.identity((self.user,None)),))
        self.db.commit()

    def call(self,op,user=None,**data):
        return focus.watches(self.db,(user or self.user,None),dict(focus=op,ref='a',**data),None)

    def test_schedule(self):
        with patch.object(assistant_history,'history',return_value={'plan':{}}):
            self.assertRaises(ValueError,self.call,'schedule',clock='25:00')
            self.assertEqual(len(self.call('pin')['pins']),1)
            self.call('schedule',clock='00:00',minimum=4)
        with patch.object(focus.agent_brief,'respond',return_value={'card':{'metrics':[['单数',4]]}}) as report:
            self.assertTrue(self.call('tick')['watches'][0]['unread'])
            self.assertFalse(self.call('seen')['watches'][0]['unread'])
            self.assertFalse(self.call('tick')['watches'][0]['unread'])
            self.assertEqual(report.call_count,1)
        self.assertFalse(self.call('stop',self.other)['watches'])
        self.assertEqual(len(self.call('list')['watches']),1)
        self.db.execute('DELETE FROM assistant_history')
        self.assertFalse(self.call('list')['pins'] or self.call('list')['watches'])

    def test_claim(self):
        rows=[dict.fromkeys('line_id order_no web_order_no ordered_at source_client sku goods_name spec'.split(),'x')]
        with patch.object(focus,'staff',return_value={1:'销售'}):
            data=dict(focus='assign',target=1,rev=0,ticket=focus.ticket(rows))
            self.assertEqual(focus.claim(self.db,self.user,rows,data)['rev'],1)
            self.assertRaises(server.ResponseError,focus.claim,self.db,self.user,rows,data)
            self.assertRaises(server.ResponseError,focus.claim,self.db,self.user,rows,dict(data,rev=1,target=22))
            self.assertEqual(focus.claim(self.db,self.user,rows,dict(data,rev=1,target=None))['holder'],'')
