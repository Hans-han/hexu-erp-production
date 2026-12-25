"""No network or production data. Exercise personal XLSX delivery over the private socket."""
import base64
from datetime import date
from email import policy
from email.parser import BytesParser
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import uuid
import zipfile

import employee_delivery as delivery
import employee_managed as managed
import qc_daily_excel as excel


def fixture(*, formula='IF(COUNT(G2:I2)=3,ROUND(SUM(G2:I2)/3,2),"待核")', replace=None,
            stored=False, padding=0):
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    sheet = (f'<worksheet xmlns="{ns}"><sheetData><row r="2"><c r="A2">'
             f'<f>{formula}</f><v>1</v></c></row></sheetData></worksheet>')
    parts = {
        '[Content_Types].xml': '<Types><Override PartName="/xl/workbook.xml" '
                               f'ContentType="{managed._XLSX_MIME}.main+xml"/></Types>',
        '_rels/.rels': '<Relationships><Relationship Target="xl/workbook.xml"/></Relationships>',
        'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Target="styles.xml"/>'
                                     '<Relationship Target="worksheets/sheet1.xml"/>'
                                     '<Relationship Target="worksheets/sheet2.xml"/></Relationships>',
        'xl/workbook.xml': f'<workbook xmlns="{ns}"><sheets><sheet name="千川12月消耗"/>'
                           '<sheet name="账户明细"/></sheets></workbook>',
        'xl/styles.xml': f'<styleSheet xmlns="{ns}"/>',
        'xl/worksheets/sheet1.xml': sheet,
        'xl/worksheets/sheet2.xml': sheet + ' ' * padding,
    }
    parts.update(replace or {})
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED) as book:
        for name, value in parts.items():
            book.writestr(name, value)
    return base64.b64encode(stream.getvalue()).decode()


def response(payload, status=200):
    return Mock(status=status, read=Mock(return_value=delivery._bytes(payload)))


class FileRelay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = Path(tmp.name) / 'app.json'
        cfg = dict(app_id='cli_local', tenant_key='test', app_secret='only-for-test')
        state.write_bytes(delivery._bytes(cfg))
        for setting in [patch.object(managed, 'STATE', state),
                        patch.dict(os.environ, ERP_EMPLOYEE_FEISHU_ORIGIN='https://erp.example.org',
                                   ERP_EMPLOYEE_FEISHU_SEND='1')]:
            setting.start()
            self.addCleanup(setting.stop)
        mock_tls = patch('http.client.HTTPSConnection')
        self.tls = mock_tls.start()
        self.addCleanup(mock_tls.stop)
        self.body = dict(action='daily_xlsx', app_id='cli_local', tenant_key='test', open_id='ou_alice',
                         event_id=str(uuid.uuid4()), day='2026-12-23', workbook=fixture())
        self.token = response(dict(code=0, tenant_access_token='test-token'))
        self.upload = response(dict(code=0, data=dict(file_key='file_v3_test')))
        self.accept = response(dict(code=0, data=dict(message_id='om_123')))
        self.rejection = response(dict(code=99991672, msg='sensitive provider response'), 400)

    def relay(self, body):
        left, right = socket.socketpair()
        def server():
            with right:
                managed.Request(right, 'local', None)
        thread = threading.Thread(target=server, daemon=True)
        thread.start()
        with left:
            left.settimeout(5)
            left.sendall(delivery._bytes(body))
            left.shutdown(socket.SHUT_WR)
            with left.makefile('rb') as f:
                reply = json.load(f)
        thread.join(5)
        self.assertFalse(thread.is_alive())
        return reply

    def test_personal_file_binary_integrity_and_same_idempotency_key(self):
        self.tls.return_value.getresponse.side_effect = [self.token, self.upload, self.accept]
        self.body.update(workbook=fixture(stored=True, padding=delivery.LIMIT))
        self.assertGreater(len(delivery._bytes(self.body)), delivery.LIMIT)
        self.assertEqual(self.relay(self.body), dict(status='accepted', message_id='om_123'))
        self.assertEqual([c.args[0] for c in self.tls.call_args_list], ['open.feishu.cn'] * 3)
        auth, upload, send = self.tls.return_value.request.call_args_list
        self.assertEqual(auth.args, ('POST', '/open-apis/auth/v3/tenant_access_token/internal'))
        self.assertEqual(upload.args, ('POST', '/open-apis/im/v1/files'))
        for request in [upload, send]:
            self.assertEqual(request.kwargs['headers']['Authorization'], 'Bearer test-token')
        data = upload.kwargs['body']
        header = upload.kwargs['headers']['Content-Type']
        message = BytesParser(policy=policy.default).parsebytes(
            f'Content-Type: {header}\r\n\r\n'.encode() + data)
        fields = {p.get_param('name', header='content-disposition'): p.get_payload(decode=True)
                  for p in message.iter_parts()}
        self.assertEqual(fields, dict(file_type=b'xls', file_name='千川日耗-2026-12-23.xlsx'.encode(),
                                      file=base64.b64decode(self.body['workbook'])))
        self.assertEqual(send.args, ('POST', '/open-apis/im/v1/messages?receive_id_type=open_id'))
        self.assertEqual(json.loads(send.kwargs['body']), dict(receive_id='ou_alice', uuid=self.body['event_id'],
                         msg_type='file', content='{"file_key":"file_v3_test"}'))

    def test_erp_workbooks_pass_unchanged_including_month_boundaries(self):
        owner = ('甲', '乙')
        for end in (date(2026, 1, 1), date(2028, 2, 29), date(2026, 12, 31)):
            days = [end - i * excel.ONE for i in range(end.day)]
            dates = set(days + [end - excel.ONE])
            costs = {d: {owner: 12334} for d in dates}
            roster = {d: {owner: {('100', '7', False)}} for d in dates}
            monthly = excel._monthly(days, costs, roster, [owner])
            detail = excel._detail(str(end), [(*owner, '测试账户', '100', 12334, None, None, 12334, 0, 12334, 24668, 1000, 2000, 0, '')])
            workbook = excel._workbook(end, monthly, detail)
            self.assertEqual(managed._report_bytes(base64.b64encode(workbook).decode(), str(end)), workbook)

    def test_validation_precedes_credentials_and_upload(self):
        for changes in [dict(open_id='oc_group'), dict(event_id='bad'), dict(tenant_key='other'),
                        dict(app_id='cli_other'), dict(day='2026-11-30'), dict(day='2026-12-33'),
                        dict(file_name='custom.xlsx'), dict(file_key='file_preexisting'), dict(workbook='???'),
                        dict(workbook=base64.b64encode(b'not excel').decode()),
                        dict(workbook=fixture(replace={'xl/vbaProject.bin':'macro'})),
                        dict(workbook=fixture(replace={'_rels/.rels':'<Relationships><Relationship '
                                          'TargetMode="External" Target="xl/workbook.xml"/></Relationships>'})),
                        dict(workbook=fixture(formula='HYPERLINK("abc")')),
                        dict(workbook=fixture(formula='SUMIF(A1:A2,1)')),
                        dict(workbook=fixture(formula='[1]G4')),
                        dict(workbook=fixture(formula='SUM(Other!A1:A3)'))]:
            with self.subTest(change=next(iter(changes))):
                self.assertNotEqual(self.relay(dict(self.body, **changes))['status'], 'accepted')
        with patch.dict(os.environ, ERP_EMPLOYEE_FEISHU_SEND='0'):
            self.assertNotEqual(self.relay(self.body)['status'], 'accepted')
        expanded = base64.b64encode(b'x' * (4 * 1024 * 1024 + 1)).decode()
        self.assertEqual(managed.dispatch(dict(self.body, workbook=expanded)), dict(status='failed'))
        self.tls.assert_not_called()

    def test_upload_failures_never_build_a_message(self):
        for bad in [self.rejection, TimeoutError(), response(dict(code=0, data=dict(file_key=''))),
                    response(dict(code=0, data=dict(file_key='raw\nvalue')))]:
            self.tls.reset_mock()
            self.tls.return_value.getresponse.side_effect = [self.token, bad]
            self.assertEqual(self.relay(self.body), dict(status='failed'))
            self.assertEqual(self.tls.call_count, 2)

    def test_rejection_vs_ambiguous_no_second_send(self):
        for last, expected in [(self.rejection, 'failed'), (TimeoutError(), 'unknown'),
                               (response(dict(code=1, msg='sensitive'), 503), 'unknown'),
                               (response(dict(code=1, msg='sensitive')), 'failed'),
                               (response(dict(code=0, data=dict(message_id='bad'))), 'unknown')]:
            self.tls.reset_mock()
            self.tls.return_value.getresponse.side_effect = [self.token, self.upload, last]
            self.assertEqual(self.relay(self.body), dict(status=expected))
            self.assertEqual(self.tls.call_count, 3)

    def test_non_report_socket_limit_unchanged(self):
        body = dict(action='setup_check', tenant_key='test', app_id='cli_local', filler='x'*delivery.LIMIT)
        self.assertEqual(self.relay(body), dict(status='unknown'))
        self.tls.assert_not_called()


if __name__ == '__main__':
    unittest.main()
