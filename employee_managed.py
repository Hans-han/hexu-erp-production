"""Single-tenant Feishu bot. Only the systemd socket worker can read saved credentials."""
import base64
from contextlib import closing
from datetime import date
import http.client
import io
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib

import employee_bridge as bridge
import employee_delivery as delivery
import employee_feishu as links
import employee_registration as registration
import feishu_sso as sso

STATE = Path('/var/lib/hx-employee-bot/app.json')
JSON_HEADER = {'Content-Type': 'application/json; charset=utf-8'}
REGISTRATION = registration.Registration()
_XLSX_PARTS = {'[Content_Types].xml', '_rels/.rels', 'xl/workbook.xml', 'xl/_rels/workbook.xml.rels',
               'xl/styles.xml', 'xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml'}
_SML = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
_FORMULA = re.compile(r'(?:(?:COUNT|IF|SUM|ROUND)(?=\()|\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6}(?![0-9])'
                      r'|[0-9 .,+*/=():<>-]|"[\u4e00-\u9fff —-]*")+')


def _headers(cfg, timeout=6):
    payload = delivery._bytes(dict(app_id=cfg['app_id'], app_secret=cfg['app_secret']))
    reply = sso._request('POST', '/open-apis/auth/v3/tenant_access_token/internal',
                         JSON_HEADER, payload, timeout=timeout)
    token = reply.get('tenant_access_token')
    if not isinstance(token, str) or not re.fullmatch('[!-~]{1,8192}', token):
        raise ValueError
    return dict(JSON_HEADER, Authorization='Bearer ' + token)


def _checks(cfg, headers=None):
    """Inspect only this app. Missing read permission is not proof of denial."""
    checks = dict(send=None, redirect=None, upload=None)
    try:
        info = sso._request('GET', '/open-apis/application/v6/applications/me?lang=zh_cn',
                            headers or _headers(cfg), timeout=4)
        app = info['data']['app']
        if app['app_id'] != cfg['app_id']:
            return checks
        scopes, urls = app.get('scopes'), app.get('redirect_urls')
        if isinstance(scopes, list) and all(isinstance(s, dict) for s in scopes):
            for flag, names in (('send', (registration.SEND, 'im:message', 'im:message:send')),
                                ('upload', ('im:resource',))):
                candidates = [s.get('token_types') for s in scopes if s.get('scope') in names]
                if all(isinstance(types, list) for types in candidates):
                    checks[flag] = any('tenant' in types for types in candidates)
        if isinstance(urls, list):
            origin = os.environ['ERP_EMPLOYEE_FEISHU_ORIGIN'].rstrip('/')
            checks['redirect'] = origin + links.CALLBACK in urls
    except (sso.Denied, ValueError, KeyError, TypeError):
        pass
    return checks


def _verify(data, *, scan=True):
    if STATE.exists():
        return dict(error='exists')
    if (set(data) != {'action', 'app_id', 'app_secret'}
            or not all(isinstance(v, str) for v in data.values())
            or not re.fullmatch('cli_[A-Za-z0-9_-]{1,128}', data['app_id'])
            or not re.fullmatch('[!-~]{8,256}', data['app_secret'])):
        return dict(error='fields')
    if data['app_id'] == os.getenv('ERP_EMPLOYEE_EXCLUDED_APP'):
        return dict(error='company')
    try:
        # Four provider calls must fit inside the 20 second local RPC.
        timeout = 4 if scan else 6
        headers = _headers(data, timeout)
    except (sso.Denied, ValueError):
        return dict(error='app')
    try:
        info = sso._request('GET', '/open-apis/tenant/v2/tenant/query', headers, timeout=timeout)
        tenant = info['data']['tenant']
        key = tenant['tenant_key']
        if not isinstance(key, str) or not re.fullmatch('[a-zA-Z0-9_-]{1,128}', key):
            return dict(error='tenant')
        pinned_key = os.getenv('ERP_EMPLOYEE_FEISHU_TENANT_KEY', '').strip()
        if pinned_key and key != pinned_key:
            return dict(error='company')
        # Personal and team applications both use Feishu's stable tenant key.
        # The provider's optional display name is never an identity check.
        name = tenant.get('name')
        name = name.strip()[:128] if isinstance(name, str) else ''
    except (sso.Denied, KeyError, TypeError):
        return dict(error='tenant')
    try:
        reply = sso._request('GET', '/open-apis/bot/v3/info', headers, timeout=timeout)
        bot = reply.get('bot') or reply.get('data', {}).get('bot') or {}
        if bot.get('activate_status') != 2 or not links._OPEN_ID.fullmatch(bot.get('open_id', '')):
            return dict(error='bot')
    except (sso.Denied, TypeError, AttributeError):
        return dict(error='bot')
    cfg = dict(app_id=data['app_id'], app_secret=data['app_secret'], tenant_key=key, company=name)
    checks = _checks(cfg, headers) if scan else {}
    if scan and checks['send'] is not True:
        return dict(error='send' if checks['send'] is False else 'scopes')
    return dict(cfg=cfg, checks=checks)


def _publish(cfg):
    # Publish once, atomically, including when two administrators submit in parallel.
    with tempfile.NamedTemporaryFile(dir=STATE.parent) as f:
        f.write(delivery._bytes(cfg))
        f.flush()
        os.fsync(f.fileno())
        try:
            os.link(f.name, STATE)
        except FileExistsError:
            return dict(error='exists')
    return dict(saved=True)


def _report_bytes(encoded, day):
    """Only accept the two-sheet, internal-link-only workbook produced by the ERP."""
    if (not isinstance(encoded, str) or len(encoded) > 4 * ((delivery.XLSX_LIMIT + 2) // 3)
            or not isinstance(day, str) or date.fromisoformat(day).isoformat() != day):
        raise ValueError
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) > delivery.XLSX_LIMIT or not raw.startswith(b'PK\x03\x04') or raw[-22:-18] != b'PK\x05\x06':
        raise ValueError
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        if (len(book.infolist()) != len(_XLSX_PARTS) or set(book.namelist()) != _XLSX_PARTS
                or sum(i.file_size for i in book.infolist()) > 32 * 1024 * 1024):
            raise ValueError
        for part in book.infolist():
            if (part.filename != part.orig_filename or part.flag_bits & 1
                    or part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError
            xml = book.read(part)
            if b'<!' in xml or b'\0' in xml:
                raise ValueError
            if part.filename.endswith('.rels'):
                expected = ({'xl/workbook.xml'} if part.filename == '_rels/.rels' else
                            {'styles.xml', 'worksheets/sheet1.xml', 'worksheets/sheet2.xml'})
                rels = ET.fromstring(xml)
                if (len(rels) != len(expected) or {r.get('Target') for r in rels} != expected
                        or any(r.get('TargetMode', 'Internal') != 'Internal' for r in rels)):
                    raise ValueError
            elif part.filename == '[Content_Types].xml':
                if _XLSX_MIME.encode() + b'.main+xml' not in xml or b'macroEnabled' in xml:
                    raise ValueError
                ET.fromstring(xml)
            elif part.filename == 'xl/workbook.xml':
                root = ET.fromstring(xml)
                names = [s.get('name') for s in root.iter(_SML + 'sheet')]
                month = day[5:7]
                if (root.tag != _SML + 'workbook' or len(names) != 2 or names[1] != '账户明细'
                        or names[0] not in {f'千川{month}月消耗', f'千川{int(month)}月消耗'}
                        or root.find('.//{*}definedName') is not None):
                    raise ValueError
            elif part.filename.startswith('xl/worksheets/'):
                # Bound peak memory while checking formulas, never evaluating them here.
                data = False
                for _, node in ET.iterparse(io.BytesIO(xml)):
                    tag = node.tag.split('}')[-1]
                    if tag in ('hyperlink', 'oleObject', 'formula', 'formula1', 'formula2'):
                        raise ValueError
                    if tag == 'f' and (len(node.text or '') > 1024 or not _FORMULA.fullmatch(node.text or '')):
                        raise ValueError
                    if node.tag == _SML + 'sheetData':
                        data = True
                    node.clear()
                if not data or node.tag != _SML + 'worksheet':
                    raise ValueError
            elif ET.fromstring(xml).tag != _SML + 'styleSheet':
                raise ValueError
    return raw


def _upload_report(headers, day, workbook):
    boundary = 'hexu' + uuid.uuid4().hex
    name = '千川日耗-' + day + '.xlsx'
    prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="file_type"\r\n\r\nxls\r\n'
              f'--{boundary}\r\nContent-Disposition: form-data; name="file_name"\r\n\r\n{name}\r\n'
              f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
              f'Content-Type: {_XLSX_MIME}\r\n\r\n')
    body = prefix.encode() + workbook + f'\r\n--{boundary}--\r\n'.encode()
    multipart = {**headers, 'Content-Type': 'multipart/form-data; boundary=' + boundary}
    result = sso._request('POST', '/open-apis/im/v1/files', multipart, body, timeout=8)
    key = result['data']['file_key']
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', key):
        raise ValueError
    return key


def _daily_xlsx(cfg, data):
    """An uploaded file key alone is never a delivery receipt. Never retry an ambiguous POST."""
    try:
        workbook = _report_bytes(data['workbook'], data['day'])
        headers = _headers(cfg, timeout=4)
        key = _upload_report(headers, data['day'], workbook)
    except (sso.Denied, OSError, http.client.HTTPException, ValueError, TypeError,
            zipfile.BadZipFile, ET.ParseError, zlib.error, EOFError, RuntimeError, LookupError):
        return dict(status='failed')
    body = dict(receive_id=data['open_id'], uuid=data['event_id'], msg_type='file',
                content=delivery._bytes(dict(file_key=key)).decode())
    try:
        # The shared token helper conflates transport failures and provider rejections.
        with closing(http.client.HTTPSConnection('open.feishu.cn', timeout=5)) as conn:
            conn.request('POST', '/open-apis/im/v1/messages?receive_id_type=open_id',
                         headers=headers, body=delivery._bytes(body))
            response = conn.getresponse()
            raw = response.read(65537)
            if len(raw) > 65536 or not (response.status == 200 or 400 <= response.status < 500):
                return dict(status='unknown')
            reply = json.loads(raw)
            if type(reply['code']) is int:
                if reply['code'] != 0:
                    return dict(status='failed')
                mid = reply['data']['message_id']
                if response.status == 200 and isinstance(mid, str) and re.fullmatch('om_[a-zA-Z0-9_-]{1,128}', mid):
                    return dict(status='accepted', message_id=mid)
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, RecursionError):
        pass
    return dict(status='unknown')


def dispatch(data):
    if data.get('action') == 'setup':
        result = _verify(data, scan=False)
        return _publish(result['cfg']) if 'cfg' in result else result
    if data.get('action') in ('setup_start', 'setup_poll', 'setup_cancel', 'setup_commit'):
        if STATE.exists():
            return dict(error='exists')
        return REGISTRATION.handle(data, _verify, _publish)
    if not STATE.exists():
        return dict(ready=False)
    cfg = json.loads(STATE.read_bytes())
    if data == {'action': 'info'}:
        return dict(app_id=cfg['app_id'], tenant_key=cfg['tenant_key'], company=cfg.get('company', ''))
    if any(data.get(k) != cfg[k] for k in ('app_id', 'tenant_key')):
        raise ValueError
    if data['action'] == 'setup_check':
        return dict(checks=_checks(cfg))
    cfg['origin'] = os.environ['ERP_EMPLOYEE_FEISHU_ORIGIN'].rstrip('/')
    fields = data.keys() - {'action', 'app_id', 'tenant_key'}
    if data['action'] == 'exchange' and fields == {'code', 'verifier'}:
        try:
            return links._identity(cfg, data['code'], data['verifier'])
        except sso.Denied as exc:
            reason = {'飞书授权码兑换失败，请重新扫码授权': 'token',
                      '读取飞书身份失败，请检查应用可用范围和用户信息权限': 'profile',
                      '飞书未返回完整身份，请检查应用的用户信息权限': 'missing',
                      '请切换到接入应用所属的飞书账号或组织': 'tenant'}.get(exc.args[-1], 'invalid')
            return dict(pairing_error=reason)
    if (os.getenv('ERP_EMPLOYEE_FEISHU_SEND') != '1'
            or not isinstance(data.get('open_id'), str) or not links._OPEN_ID.fullmatch(data['open_id'])
            or not isinstance(data.get('event_id'), str) or str(uuid.UUID(data['event_id'])) != data['event_id']):
        raise ValueError
    if data['action'] == 'daily_xlsx' and fields == {'workbook', 'day', 'event_id', 'open_id'}:
        return _daily_xlsx(cfg, data)
    if (data['action'] != 'send' or fields != {'card', 'event_id', 'open_id'}
            or not bridge._safe_card(data['card'])):
        raise ValueError
    body = dict(receive_id=data['open_id'], uuid=data['event_id'], msg_type='interactive',
                content=delivery._bytes(data['card']).decode())
    response = sso._request('POST', '/open-apis/im/v1/messages?receive_id_type=open_id',
                            _headers(cfg), delivery._bytes(body))
    mid = response['data']['message_id']
    if not isinstance(mid, str) or not re.fullmatch('om_[a-zA-Z0-9_-]{1,128}', mid):
        raise ValueError
    return dict(status='accepted', message_id=mid)


class Request(socketserver.StreamRequestHandler):
    timeout = 20

    def handle(self):
        try:
            raw = self.rfile.read(delivery.XLSX_RPC_LIMIT + 1)
            if len(raw) > delivery.XLSX_RPC_LIMIT:
                raise ValueError
            data = json.loads(raw)
            if len(raw) > delivery.LIMIT and data.get('action') != 'daily_xlsx':
                raise ValueError
            result = dispatch(data)
        except Exception:
            # Never echo Feishu responses, OAuth codes or request contents.
            result = dict(status='unknown')
        self.wfile.write(delivery._bytes(result))


if __name__ == '__main__':
    if os.environ.get('LISTEN_PID') != str(os.getpid()) or os.environ.get('LISTEN_FDS') != '1':
        raise SystemExit('Requires one systemd socket')
    with socketserver.ThreadingUnixStreamServer('', Request, bind_and_activate=False) as service:
        service.socket.close()
        service.socket = socket.socket(fileno=3)
        service.serve_forever()
