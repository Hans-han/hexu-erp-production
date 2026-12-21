"""Single-tenant Feishu bot. Only the systemd socket worker can read saved credentials."""
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import tempfile
import uuid

import employee_bridge as bridge
import employee_delivery as delivery
import employee_feishu as links
import feishu_sso as sso

STATE = Path('/var/lib/hx-employee-bot/app.json')
JSON_HEADER = {'Content-Type': 'application/json; charset=utf-8'}


def _headers(cfg):
    payload = delivery._bytes(dict(app_id=cfg['app_id'], app_secret=cfg['app_secret']))
    reply = sso._request('POST', '/open-apis/auth/v3/tenant_access_token/internal', JSON_HEADER, payload)
    token = reply.get('tenant_access_token')
    if not isinstance(token, str) or not re.fullmatch('[!-~]{1,8192}', token):
        raise ValueError
    return dict(JSON_HEADER, Authorization='Bearer ' + token)


def _install(data):
    if STATE.exists():
        return dict(error='exists')
    if (set(data) != {'action', 'company', 'app_id', 'app_secret'}
            or not all(isinstance(v, str) for v in data.values())
            or not re.fullmatch('cli_[A-Za-z0-9_-]{1,128}', data['app_id'])
            or not re.fullmatch('[!-~]{8,256}', data['app_secret'])
            or not 1 <= len(data['company'].strip()) <= 128):
        return dict(error='fields')
    if data['app_id'] == os.getenv('ERP_EMPLOYEE_EXCLUDED_APP'):
        return dict(error='company')
    try:
        headers = _headers(data)
    except (sso.Denied, ValueError):
        return dict(error='app')
    try:
        info = sso._request('GET', '/open-apis/tenant/v2/tenant/query', headers)
        tenant = info['data']['tenant']
        name, key = tenant['name'], tenant['tenant_key']
        if (not isinstance(key, str) or not re.fullmatch('[a-zA-Z0-9_-]{1,128}', key)
                or name != data['company'].strip() or '涓流电子商务' in name):
            return dict(error='company')
    except (sso.Denied, KeyError, TypeError):
        return dict(error='tenant')
    try:
        reply = sso._request('GET', '/open-apis/bot/v3/info', headers)
        bot = reply.get('bot') or reply.get('data', {}).get('bot') or {}
        if bot.get('activate_status') != 2 or not links._OPEN_ID.fullmatch(bot.get('open_id', '')):
            return dict(error='bot')
    except (sso.Denied, TypeError, AttributeError):
        return dict(error='bot')
    # Publish once, atomically, including when two administrators submit in parallel.
    cfg = dict(app_id=data['app_id'], app_secret=data['app_secret'], tenant_key=key, company=name)
    with tempfile.NamedTemporaryFile(dir=STATE.parent) as f:
        f.write(delivery._bytes(cfg))
        f.flush()
        os.fsync(f.fileno())
        try:
            os.link(f.name, STATE)
        except FileExistsError:
            return dict(error='exists')
    return dict(saved=True)


def dispatch(data):
    if data.get('action') == 'setup':
        return _install(data)
    if not STATE.exists():
        return dict(ready=False)
    cfg = json.loads(STATE.read_bytes())
    if data == {'action': 'info'}:
        return {k: cfg[k] for k in ('app_id', 'tenant_key', 'company')}
    if any(data.get(k) != cfg[k] for k in ('app_id', 'tenant_key')):
        raise ValueError
    cfg['origin'] = os.environ['ERP_EMPLOYEE_FEISHU_ORIGIN'].rstrip('/')
    fields = data.keys() - {'action', 'app_id', 'tenant_key'}
    if data['action'] == 'exchange' and fields == {'code', 'verifier'}:
        return links._identity(cfg, data['code'], data['verifier'])
    if (os.getenv('ERP_EMPLOYEE_FEISHU_SEND') != '1' or data['action'] != 'send'
            or fields != {'card', 'event_id', 'open_id'} or not links._OPEN_ID.fullmatch(data['open_id'])
            or str(uuid.UUID(data['event_id'])) != data['event_id'] or not bridge._safe_card(data['card'])):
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
            raw = self.rfile.read(delivery.LIMIT + 1)
            if len(raw) > delivery.LIMIT:
                raise ValueError
            result = dispatch(json.loads(raw))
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
