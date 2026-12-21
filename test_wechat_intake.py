"""Exercise the real local ERP session, sales snapshot, SKU review and workbook."""
import base64
import io
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import zipfile

from qa.accept_http import HTTP
from qa.full_erp import populate
import server
import wechat_intake as intake
import wechat_text as wx

PATH='/api/sales-desk'
SAMPLE='客户：有间好物\n订单号：SIM-0003\n氨基酸洁面乳 120g AA-120 3支 单价26元\n收件人：陈女士\n地址：杭州市西湖区示例路18号'
PIC='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aZ9sAAAAASUVORK5CYII='


class Intake(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.password=secrets.token_urlsafe(20)
        env=patch.dict(os.environ,dict(ERP_LOCAL_CONTEXT='sample',ERP_DB=str(root/'local.sqlite'),
            ERP_ADMIN_USER='localfinance',ERP_ADMIN_PASSWORD=self.password,ERP_DEMO='0',ERP_SECURE_COOKIE='0',
            ERP_SAMPLE_FULL_STAFF='1',ERP_AGENT_FILE=str(root/'ads.json'),ERP_JKY_INVENTORY_FILE=str(root/'stock.json'),
            ERP_JKY_ORDERS_FILE=str(root/'sales.sqlite'),ERP_REBATE_AGENT_ID='90'),clear=True)
        env.start()
        self.addCleanup(env.stop)
        with patch.object(server,'HASH_ROUNDS',100):
            server.initialize()
            populate(root)
            self.db=server.connect()
            self.addCleanup(self.db.close)
            server.maintain_user(self.db,'ops',self.password,'editor')
            server.maintain_user(self.db,'reader',self.password,'viewer')
        self.client=self.login('localfinance')

    def login(self,name):
        c=HTTP('pair')
        self.addCleanup(c.close)
        c.call('/api/login',dict(username=name,password=self.password))
        return c

    def preview(self,text=SAMPLE):
        return self.client.call(PATH,dict(action='wechat_parse',source='local',text=text))

    def decision(self,result):
        return dict(action='wechat_save',source=result['source'],revision=result['revision'],confirm=True,
                    rows=[item['row'] for item in result['lines']])

    def test_review_and_export(self):
        before=list(self.db.execute('SELECT * FROM sd_lines'))
        data=self.client.call(PATH+'?view=wechat')
        self.assertEqual(data['providers'],dict(openai=False,deepseek=False))
        self.assertEqual(data['entries'],[])
        preview=self.preview()
        self.assertEqual(len(preview['lines']),1)
        item=preview['lines'][0]
        self.assertEqual(item['product']['code'],'AA-120')
        self.assertEqual(item['row']['qty'],'3')
        self.assertFalse(item['errors'])
        body=self.decision(preview)
        self.client.call(PATH,dict(body,confirm=False),expected=400)
        self.client.call(PATH,dict(body,rows=[dict(body['rows'][0],qty='9')]),expected=400)
        self.assertFalse(self.client.call(PATH+'?view=wechat')['entries'])
        self.assertEqual(self.client.call(PATH,body)['saved'],1)
        self.client.call(PATH,body,expected=400)
        self.assertTrue(self.preview()['lines'][0]['errors'])
        entry=self.client.call(PATH+'?view=wechat')['entries'][0]
        self.assertEqual(entry['row']['order_no'],'SIM-0003')
        self.assertFalse(self.login('ops').call(PATH+'?view=wechat')['entries'])
        book=self.client.call(PATH,dict(action='wechat_export'))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(book['content']))) as data:
            sheet=data.read('xl/worksheets/sheet1.xml').decode()
            for value in ('SIM-0003','有间好物','氨基酸洁面乳','AA-120','JKY:'):
                self.assertIn(value,sheet)
            self.assertNotIn('<f>',sheet)
        self.assertEqual(before,list(self.db.execute('SELECT * FROM sd_lines')))

    def test_multiple_parties_changes_duplicates_and_missing(self):
        out=self.preview(SAMPLE+'\n\n供应商：素植研社\n山茶花保湿精华液 30ml 8瓶 单价18元\n\n客户：山野研究所\n山茶护手霜 50g 2盒，先不发')
        self.assertEqual([i['row']['kind'] for i in out['lines']],['下游订货','上游供货','变更取消'])
        self.assertEqual(out['lines'][1]['row']['address'],'')
        self.assertEqual(out['lines'][1]['choices'][0]['spec'],'30ml')
        rows=self.decision(out)['rows']
        rows[-1]['kind']='下游订货'
        reviewed=self.client.call(PATH,dict(action='wechat_check',rows=rows,source='local'))
        self.assertTrue(reviewed['lines'][-1]['errors'])
        for sample in ('买2箱',SAMPLE+'\n\n'+SAMPLE,'客户：张三\n护手霜 0支'):
            result=self.preview(sample)
            self.assertTrue(result['lines'][0]['errors'])
            self.client.call(PATH,self.decision(result),expected=400)

    def test_followup_cancellation_and_unknown_provider(self):
        out=self.preview('客户：青禾优选\n山茶护手霜 50g 3支\n取消，换成2支')
        self.assertTrue(any('变更或取消' in s for s in out['lines'][0]['errors']))
        self.client.call(PATH,self.decision(out),expected=400)
        self.client.call(PATH,dict(action='wechat_parse',source='other',text=SAMPLE,consent=True),expected=400)
        with patch.dict(os.environ,ERP_LLM_SOCKET='/unused'):
            self.assertEqual(self.client.call(PATH+'?view=wechat')['providers'],{})
        self.assertTrue(any('同号销售单' in s for s in self.preview()['lines'][0]['issues']))

    def test_manual_sku_choice_ambiguous_and_order_classification(self):
        res=self.preview('老张：山茶花保湿精华液 2瓶')
        row=res['lines'][0]
        self.assertGreaterEqual(len(row['choices']),2)
        self.assertFalse(row['row']['selected'])
        row['row']['selected']=row['choices'][-1]['sku']
        body=self.decision(res)
        self.client.call(PATH,body,expected=400)
        res=self.client.call(PATH,dict(action='wechat_check',source='local',rows=body['rows']))
        self.assertEqual(res['lines'][0]['product']['sku'],row['row']['selected'])
        self.assertEqual(self.client.call(PATH,self.decision(res))['saved'],1)
        split=wx.parse('王总：来两箱AA-120, 3箱CH-050')
        self.assertEqual([r['sku'] for r in split],['AA-120','CH-050'])

    def test_only_local_personal_authorized_sales(self):
        self.login('reader').call(PATH+'?view=wechat',expected=403)
        self.client.call(PATH+'?view=wechat',use_csrf=False,expected=403)
        self.client.call(PATH,dict(action='wechat_parse',text='sample'),use_csrf=False,expected=403)
        with patch.dict(os.environ,ERP_LOCAL_CONTEXT=''):
            self.client.call(PATH+'?view=wechat',expected=403)
        with self.db:
            self.db.execute("""INSERT INTO staff_module_settings VALUES(2,'["sales"]',1)""")
        self.assertEqual(self.login('ops').call(PATH+'?view=wechat')['providers'],{})

    def test_providers_images_consent_and_no_audit_leak(self):
        for provider,host in [('deepseek','api.deepseek.com'),('openai','api.openai.com')]:
            key='fixture-not-a-secret-'+provider
            body=dict(action='wechat_parse',source=provider,api_key=key,images=[PIC],text='不写日志的收货信息')
            with patch('llm_provider.http.client.HTTPSConnection') as tcp:
                self.client.call(PATH,body,expected=400)
                self.client.call(PATH,dict(body,consent=True,images=['https://example.org/test.png']),expected=400)
                tcp.assert_not_called()
                response=MagicMock(status=200)
                response.read.return_value=json.dumps(dict(choices=[dict(finish_reason='stop',
                    message=dict(content=json.dumps(dict(rows=wx.parse(SAMPLE)))))] )).encode()
                tcp.return_value.getresponse.return_value.__enter__.return_value=response
                result=self.client.call(PATH,dict(body,consent=True))
                self.assertEqual(result['lines'][0]['row']['order_no'],'SIM-0003')
                self.assertEqual(tcp.call_args.args[0],host)
                request=tcp.return_value.request.call_args
                payload=json.loads(request.kwargs['body'])
                self.assertEqual(payload['messages'][1]['content'][1]['image_url']['url'],PIC)
                self.assertEqual(payload['response_format']['type'],'json_object')
                self.assertNotIn(key,str(payload))
                self.assertEqual(request.kwargs['headers']['Authorization'],'Bearer '+key)
                response.read.return_value=b'{"choices":[{"finish_reason":"length"}]}'
                self.client.call(PATH,dict(body,consent=True),expected=400)
                self.assertEqual(tcp.call_count,2)
            dump='\n'.join(self.db.iterdump())
            for fragment in (key,PIC,'不写日志的收货信息'):
                self.assertNotIn(fragment,dump)

    def test_no_auto_upload_on_ocr_error(self):
        with patch.object(intake.llm_provider,'extract_order') as api:
            self.client.call(PATH,dict(action='wechat_parse',source='local',images=[PIC]),expected=400)
            with patch.object(intake,'_ocr',return_value=SAMPLE):
                output=self.client.call(PATH,dict(action='wechat_parse',source='local',images=[PIC]))
                self.assertEqual(output['lines'][0]['product']['code'],'AA-120')
            api.assert_not_called()

    def test_chinese_quantities_and_contacts(self):
        rows=wx.parse('老王：来山茶护手霜50g三盒，洁面乳120g 2支\n赵女士 13800000000 杭州市西湖区18号')
        self.assertEqual([r['qty'] for r in rows],['3','2'])
        self.assertTrue(all(r['phone']=='13800000000' and r['party']=='老王' for r in rows))
        self.assertEqual(wx.parse('客户：小王\n精华液多少钱')[0]['kind'],'询价')

    def test_sign_decimal_amount_and_order_boundary(self):
        for sign in ('-', '−', '负'):
            data=self.preview('客户：老李\n护手霜 '+sign+'2支')
            self.assertTrue(data['lines'][0]['errors'])
            self.client.call(PATH,self.decision(data),expected=400)
        self.assertEqual(wx.parse('客户：小周\n0.5公斤面粉')[0]['qty'],'0.5')
        lines=self.preview(SAMPLE+'\n订单号：SIM-0005\nCH-050 3支')['lines']
        self.assertEqual([x['row']['order_no'] for x in lines],['SIM-0003','SIM-0005'])
        self.assertTrue(lines[0]['row']['address'])
        self.assertFalse(lines[1]['row']['address'] or lines[1]['row']['recipient'])
        self.assertEqual(lines[1]['row']['party'],'有间好物')
        self.assertFalse(any('金额不一致' in issue for issue in lines[0]['issues']))
        mismatch=self.preview(SAMPLE.replace('26元','25元'))['lines'][0]
        self.assertTrue(any('金额不一致' in issue for issue in mismatch['issues']))

    def test_ocr_field_lines_packing_and_totals(self):
        text=('客户：有间好物\n商品名称：氨基酸洁面乳\n规格：120g\n货号：AA-120\n'
              '订货数量：3\n单位：支\n单价：26元/支\n合计：3件\n总价：78元\n'
              '收件人：张女士\n联系电话：138 1234 5678\n地址：杭州市测试路1号')
        lines=self.preview(text)['lines']
        self.assertEqual(len(lines),1)
        line=lines[0]
        self.assertEqual(line['errors'],[])
        self.assertEqual(line['product']['code'],'AA-120')
        row=line['row']
        self.assertEqual([row[k] for k in ('qty','unit','price','recipient','phone')],
                         ['3','支','26','张女士','13812345678'])
        self.assertIn('78元',row['note'])
        one,two=wx.parse('甲：山茶霜2箱（12支/箱）单价150元/箱\n洁面乳120g×3支')
        self.assertEqual((one['qty'],one['unit'],one['name'],one['price']),('2','箱','山茶霜','150'))
        self.assertIn('12支/箱',one['note'])
        self.assertEqual((two['name'],two['spec'],two['qty']),('洁面乳','120g','3'))
        combined=wx.parse('小王：3箱洁面乳 13812341234 杭州市测试路8号')[0]
        self.assertEqual((combined['party'],combined['qty'],combined['address']),('小王','3','杭州市测试路8号'))

    def test_same_order_multiple_recipients_do_not_overwrite(self):
        a='收件人：甲女士\n电话：138-0000-0001\n地址：测试路1号'
        b='收件人：乙女士\n手机：13800000002\n地址：测试路2号'
        for blocks in [('洁面乳3支',a,'护手霜5支',b),(a,'洁面乳3支',b,'护手霜5支')]:
            result=self.preview('客户：甲店\n订单号：SH-1\n'+'\n'.join(blocks))
            self.assertEqual([(row['name'],row['recipient'],row['phone'],row['address'],row['order_no'])
                              for row in self.decision(result)['rows']],[
                ('洁面乳','甲女士','13800000001','测试路1号','SH-1'),
                ('护手霜','乙女士','13800000002','测试路2号','SH-1')])
        with self.assertRaisesRegex(ValueError,'收件信息'):
            wx.parse('客户：甲店\n洁面乳3支\n'+a+'\n'+b)

    def test_inline_totals_and_amendments_do_not_become_new_orders(self):
        rows=wx.parse('客户：甲店\n洁面乳2箱，每箱12支，合计￥288元')
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['qty'],rows[0]['unit'],rows[0].get('price')),('2','箱',None))
        self.assertIn('每箱12支',rows[0]['note'])
        self.assertIn('288元',rows[0]['note'])
        out=self.preview('客户：甲店\n洁面乳3支，单价￥26元，精华2瓶，送货地址：测试路2号\n备注：取消\n备注：不开发票')
        self.assertEqual(len(out['lines']),2)
        rows=self.decision(out)['rows']
        self.assertEqual(rows[0]['price'],'26')
        self.assertTrue(all(row['address']=='测试路2号' and row['kind']=='变更取消' for row in rows))
        rows[0]['kind']='下游订货'
        reviewed=self.client.call(PATH,dict(action='wechat_check',source='local',rows=rows))
        self.assertTrue(reviewed['lines'][0]['errors'])
        self.client.call(PATH,self.decision(reviewed),expected=400)

    def test_unselecting_an_exact_match_does_not_duplicate_ledger(self):
        reviewed=self.preview()
        row=self.decision(reviewed)['rows'][0]
        self.assertTrue(row['selected'])
        detached=dict(row,selected='',qty='3.00')
        both=self.client.call(PATH,dict(action='wechat_check',source='local',rows=[row,detached]))
        self.assertTrue(all('本批疑似重复' in ''.join(i['errors']) for i in both['lines']))
        self.client.call(PATH,self.decision(reviewed))
        retry=self.client.call(PATH,dict(action='wechat_check',source='manual',rows=[detached]))
        self.assertIn('相同记录',''.join(retry['lines'][0]['errors']))
        self.client.call(PATH,self.decision(retry),expected=400)
        self.assertEqual(self.client.call(PATH+'?view=wechat')['total'],1)

    def test_search_paging_and_export_preserve_employee_snapshot(self):
        self.client.call(PATH,self.decision(self.preview()))
        template=self.db.execute('SELECT user_id,actor,payload FROM wx_intake').fetchone()
        with self.db:
            self.db.executemany("""INSERT INTO wx_intake(user_id,actor,source,batch,fingerprint,payload)
                VALUES(?,?,'manual','demo',?,?)""",(
                (template['user_id'],template['actor'],str(i),template['payload'].replace('SIM-0003',f'SALE_{i:04}'))
                for i in range(5000)))
        first=self.client.call(PATH+'?view=wechat')
        self.assertEqual((first['total'],first['pages'],first['parts'],len(first['entries'])),(5001,51,2,100))
        self.client.call(PATH,self.decision(self.preview(SAMPLE.replace('SIM-0003','NEW-99'))))
        params=dict(action='wechat_history',snapshot=first['snapshot'])
        last=self.client.call(PATH,dict(params,page=51))
        self.assertEqual([item['row']['order_no'] for item in last['entries']],['SIM-0003'])
        self.assertEqual(self.client.call(PATH,dict(params,q='sim-0003'))['total'],1)
        self.assertEqual(self.client.call(PATH,dict(params,q='NEW-99'))['total'],0)
        self.assertEqual(self.client.call(PATH,dict(params,q='%'))['total'],0)
        self.assertEqual(self.login('ops').call(PATH,params)['total'],0)
        for invalid in (dict(page=True),dict(page=0),dict(snapshot=-1),dict(page=52),dict(q=123)):
            self.client.call(PATH,dict(params,**invalid),expected=400)
        export=dict(params,action='wechat_export')
        self.client.call(PATH,export,expected=400)
        for opts in (dict(part=2),dict(q='SIM-0003')):
            book=self.client.call(PATH,dict(export,**opts))
            self.assertEqual(book['count'],1)
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(book['content']))) as data:
                sheet=data.read('xl/worksheets/sheet1.xml').decode()
                self.assertIn('SIM-0003',sheet)
                self.assertNotIn('SALE_',sheet)
                self.assertNotIn('NEW-99',sheet)
