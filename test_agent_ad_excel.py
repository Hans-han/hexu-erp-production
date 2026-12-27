"""Offline integration, including the same digest checked by the React test."""
import base64
from contextlib import closing
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
from xml.etree.ElementTree import fromstring
from zipfile import ZipFile

import ad_monitor
from local_archive import _preview_xlsx
from qa import agent_ad_excel as excel
import server
import trade

TODAY='2026-12-14'
PRIOR='2026-12-07'
NOW=datetime(2026,12,14,11,30,tzinfo=trade.TZ)
ADMIN=dict(id=1,name='localadmin',role='admin',ad_scoped=False)
PAYLOAD=dict(batch='ad_excel',day=TODAY,limit=10,cents=None,customer='',compare=True,
             proof='42ab4874521cf2a2ab3de969673402e7ab8fe7c2b6aa3893974dc9a6b06b44ae')


def entry(day,aid,full,customer='测试公司',key='34'):
    return dict(advertiser_id=aid,company_id=key,customer=customer,mismatch=False,advertiser_name='测试账户',
                cost_cents=full,standard_cents=2000,promotion_day=day,promotion_source='qianchuan_daily',
                standard_grant_cents=100,standard_non_grant_cents=1900,roi2_day=day,roi2_source='qianchuan_daily',
                roi2_grant_cents=1000,roi2_non_grant_cents=full-1000)


class ReportTest(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.feed=Path(tmp.name)/'feed.json'
        env=patch.dict(os.environ,dict(ERP_DB=str(Path(tmp.name)/'erp.db'),
            ERP_AGENT_FILE=str(self.feed),ERP_LOCAL_CONTEXT='acceptance',ERP_COMPACT_ONLY='1'),clear=True)
        env.start()
        self.addCleanup(env.stop)
        clock=patch.object(ad_monitor,'_now',return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        with closing(server.connect()) as db,db:
            ad_monitor.init(db)
        self.days={TODAY:[entry(TODAY,'11',10000)],PRIOR:[entry(PRIOR,'12',5000),
                   entry(PRIOR,'11',90000,'曾经的归属','88')]}
        self.flush()

    def flush(self):
        self.feed.write_text(json.dumps(dict(version=1,agent_id=90,days=self.days)))

    def error(self,status,p=PAYLOAD,auth=(ADMIN,None)):
        with self.assertRaises(server.ResponseError) as caught:
            excel.read(auth,p)
        self.assertEqual(caught.exception.status,status)

    def test_collection_status_only_for_monitor_admin(self):
        from qa import jky_assistant
        def check(auth):
            raw=b'{"batch":"ad_status"}'
            env={'PATH_INFO':'/api/agent/chat','CONTENT_TYPE':'application/json',
                 'CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw)}
            with patch.object(jky_assistant,'access',return_value=auth):
                status,body,*_=jky_assistant.request(env,'POST')
                self.assertEqual(status,200)
                return json.loads(body)
        self.assertEqual(check((ADMIN,None))['state'],'unconfigured')
        for blocked in [(dict(ADMIN,role='sales'),None),(dict(ADMIN,ad_scoped=True),None),(ADMIN,object())]:
            with self.assertRaises(server.ResponseError) as denied:
                check(blocked)
            self.assertEqual(denied.exception.status,403)

    def test_match_frontend_and_transfer(self):
        from qa import jky_assistant
        data=json.dumps(PAYLOAD).encode()
        env={'PATH_INFO':'/api/agent/chat','CONTENT_TYPE':'application/json',
             'CONTENT_LENGTH':str(len(data)),'wsgi.input':io.BytesIO(data)}
        with patch.object(jky_assistant,'access',return_value=(ADMIN,None)) as auth:
            status,body,*_=jky_assistant.request(env,'POST')
            self.assertEqual(status,200)
            self.assertEqual(auth.call_count,2)
        result=json.loads(body)
        self.assertIn(TODAY,result['name'])
        with ZipFile(io.BytesIO(base64.b64decode(result['content'],validate=True))) as doc:
            root=fromstring(doc.read('xl/worksheets/sheet1.xml'))
            rows=[[''.join(cell.itertext()) for cell in row] for row in root.findall('.//{*}row')]
        self.assertEqual(rows[1],[ '1',TODAY,'测试公司','34','1','120.0','100.0','20.0',
                         '待核','待核','11.0','109.0','今日快照，非全天',PRIOR,'70.0'])
        self.assertNotIn('曾经的归属',str(rows))
        self.assertIn('（元）',str(rows[0]))

    def test_stale_sources(self):
        self.error(409,dict(PAYLOAD,proof='0'*64))
        self.error(409,dict(PAYLOAD,cents=12000))
        for row,key,value in ((self.days[PRIOR][0],'company_id','88'),(self.days[TODAY][0],'cost_cents',9999),
                              (self.days[TODAY][0],'advertiser_id','77'),(self.days[TODAY][0],'mismatch',True)):
            initial=row[key]
            row[key]=value
            self.flush()
            self.error(409)
            row[key]=initial

    def test_reject_invalid_scope_and_parameters(self):
        with patch.object(ad_monitor,'_day_snapshot') as read:
            for change in (dict(role='sales'),dict(ad_scoped=True),dict(name='preview')):
                self.error(403,auth=(dict(ADMIN,**change),None))
            self.error(403,auth=(ADMIN,object()))
            for change in (dict(limit=101),dict(compare=1),dict(cents=False),dict(row='forged')):
                self.error(400,dict(PAYLOAD,**change))
            with patch.dict(os.environ,ERP_AGENT_FILE=''):
                self.error(403)
            read.assert_not_called()

    def test_aggregate_tags_and_reject_equal_offsetting_change(self):
        self.days[TODAY].append(entry(TODAY,'15',6000))
        self.flush()
        def attach(_,d,aid,day):
            return dict(d,promotion_cents=d['total_cents']+d['standard_cents'],quality_cents=0,
                        first_cents=1000 if aid=='11' else 0)
        with patch.object(excel.qc_spend.Materials,'attach',attach):
            with closing(server.connect()) as db:
                groups=excel._groups(db,ADMIN,NOW.date(),NOW,'测试公司')
            self.assertEqual(groups['34'][2:9],[20000,16000,4000,500,0,2200,17800])
            p=[TODAY,True,1,19999,'测试公司',False,1,[[groups['34'],None]]]
            proof=hashlib.sha256(json.dumps(p,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
            query=dict(PAYLOAD,compare=False,limit=1,cents=19999,customer='测试公司',proof=proof)
            result=excel.read((ADMIN,None),query)
            self.assertEqual(_preview_xlsx(base64.b64decode(result['content']))[1][8:10],['5.00%','0.00%'])
            self.days[TODAY]=[entry(TODAY,'11',6000),entry(TODAY,'15',10000)]
            self.flush()
            self.error(409,query)
