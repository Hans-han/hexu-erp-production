"""Short-lived Feishu app registration. Runs exclusively in the private relay.

Wire format follows larksuite/oapi-sdk-python, lark_oapi/scene/registration.
Split the device flow into requests so a stopped browser cannot install an app.
"""
import base64
from contextlib import closing
import gzip
import http.client
import json
import math
import re
import secrets
import threading
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit


SEND = 'im:message:send_as_bot'
SCOPES = ['tenant:tenant:readonly', SEND, 'application:application:self_manage']
ENDPOINT = '/oauth/v1/app/registration'
PAGE = 'https://open.feishu.cn/page/cli'


def _post(action, **fields):
    # Never follow a redirect with a device code. OAuth pending can be HTTP 400.
    with closing(http.client.HTTPSConnection('accounts.feishu.cn', timeout=5)) as conn:
        conn.request('POST', ENDPOINT, body=urlencode(dict(action=action, **fields)).encode(),
                     headers={'Content-Type': 'application/x-www-form-urlencoded'})
        response = conn.getresponse()
        if response.status not in (200, 400):
            raise ValueError
        raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict) or (response.status != 200 and not data.get('error')):
            raise ValueError
        return data


def _page(reply, device):
    # Reconstruct the official landing page from its public code only.
    code = reply.get('user_code')
    uri = reply.get('verification_uri_complete')
    if uri:
        parsed = urlsplit(uri)
        if (parsed.scheme, parsed.netloc, parsed.fragment) != ('https', 'open.feishu.cn', ''):
            raise ValueError
        codes = parse_qs(parsed.query, max_num_fields=12).get('user_code', [])
        if len(codes) != 1 or (code and codes[0] != code):
            raise ValueError
        code = codes[0]
    if not isinstance(code, str) or not re.fullmatch('[A-Za-z0-9_-]{4,128}', code) or code == device:
        raise ValueError
    addons = json.dumps(dict(preset=False, scopes=dict(tenant=SCOPES)), separators=(',', ':'))
    encoded = base64.urlsafe_b64encode(gzip.compress(addons.encode(), mtime=0)).decode().rstrip('=')
    return PAGE + '?' + urlencode({'user_code': code, 'from': 'sdk', 'tp': 'sdk',
        'source': 'python-sdk/erp', 'name': 'ERP 消息提醒', 'createOnly': 'true', 'addons': encoded})


def _begin():
    methods = _post('init').get('supported_auth_methods')
    if not isinstance(methods, list) or 'client_secret' not in methods:
        raise ValueError
    reply = _post('begin', archetype='PersonalAgent', auth_method='client_secret',
                  request_user_info='open_id')
    device = reply.get('device_code')
    ttl = reply.get('expires_in', reply.get('expire_in', 600))
    interval = reply.get('interval', 5)
    if (not isinstance(device, str) or not re.fullmatch('[!-~]{1,2048}', device)
            or type(ttl) is not int or ttl < 1 or type(interval) is not int or interval < 1):
        raise ValueError
    return device, _page(reply, device), min(600, ttl), interval


class Registration:
    """A single tenant has at most one pending installation, owned by one ERP session."""

    def __init__(self):
        self.lock = threading.Lock()
        self.job = None
        self.timer = None

    def _clear(self):
        if self.timer:
            self.timer.cancel()
        self.timer = self.job = None

    def _expire(self, job_id, deadline=None):
        with self.lock:
            if (self.job and self.job['id'] == job_id
                    and (deadline is None or self.job['end'] == deadline)):
                self._clear()

    def _schedule(self, job, seconds):
        if self.timer:
            self.timer.cancel()
        job['end'] = monotonic() + seconds
        self.timer = threading.Timer(seconds, self._expire, args=(job['id'], job['end']))
        self.timer.daemon = True
        self.timer.start()

    def _current(self, job):
        if self.job and self.job['end'] <= monotonic():
            self._clear()
        return job is not None and self.job is job

    @staticmethod
    def _status(job, start=False):
        result = dict(id=job['id'], stage=job['stage'], reason=job.get('reason', ''),
                      expires_in=max(0, math.ceil(job['end'] - monotonic())),
                      interval=max(1, math.ceil(job['next'] - monotonic())),
                      scanned='app' in job)
        if start and job.get('url'):
            result['url'] = job['url']
        return result

    def _start(self, owner):
        with self.lock:
            if self._current(self.job):
                job = self.job
                if job['owner'] == owner and not job['busy']:
                    state = self._status(job, start=True)
                    if state['stage'] == 'ready':
                        state['stage'] = 'waiting'
                    return state
                return dict(error='busy')
            job = self.job = dict(owner=owner, busy=True,
                                  id=secrets.token_urlsafe(32), stage='waiting')
            self._schedule(job, 20)
        try:
            device, url, ttl, interval = _begin()
        except (KeyError, TypeError, ValueError, OSError, http.client.HTTPException, RecursionError):
            self._expire(job['id'])
            return dict(error='service')
        with self.lock:
            if not self._current(job):
                return dict(stage='expired')
            job.update(device=device, url=url, interval=interval, busy=False, next=monotonic()+interval)
            self._schedule(job, ttl)
            return self._status(job, start=True)

    def handle(self, data, verify, publish):
        action, owner = data['action'], data['owner']
        if not re.fullmatch('[0-9a-f]{64}', owner):
            raise ValueError
        if action == 'setup_start':
            return self._start(owner)
        with self.lock:
            job = self.job
            if (not self._current(job) or job['owner'] != owner or job['id'] != data['id']):
                return dict(stage='expired')
            if action == 'setup_cancel':
                self._clear()
                return dict(stage='cancelled')
            if action == 'setup_commit':
                if job['stage'] != 'ready':
                    return dict(stage='expired')
                result = publish(job['cfg'])
                self._clear()
                return (dict(stage='complete', checks=job['checks'])
                        if result.get('saved') else result)
            if action != 'setup_poll':
                raise ValueError
            if job['busy'] or job['stage'] == 'ready' or monotonic() < job['next']:
                return self._status(job)
            job['busy'] = True
        # No worker lock or ERP transaction held over the network. Discard late
        # replies if cancelled, expired, or replaced during I/O.
        try:
            result = (verify(job['app']) if 'app' in job else
                      _post('poll', device_code=job['device']))
        except (KeyError, TypeError, ValueError, OSError, http.client.HTTPException, RecursionError):
            result = dict(error='retry')
        with self.lock:
            if not self._current(job):
                return dict(stage='expired')
            job['busy'] = False
            error = result.get('error')
            info = result.get('user_info') or {}
            if not isinstance(info, dict) or info.get('tenant_brand', 'feishu') != 'feishu':
                error = 'company'
            if error in ('company', 'fields', 'access_denied'):
                self._clear()
                return dict(stage='failed', reason=error)
            if 'app' in job:
                if 'cfg' in result:
                    job.update(stage='ready', cfg=result['cfg'], checks=result['checks'])
                else:
                    job.update(stage='blocked', reason=error, next=monotonic()+3)
            elif error in ('expired_token', 'invalid_grant'):
                self._clear()
                return dict(stage='expired')
            elif error in ('authorization_pending', 'slow_down', 'retry'):
                if error != 'authorization_pending':
                    job['interval'] += 5
                job.update(next=monotonic()+job['interval'], reason=error)
            elif not error and result.get('client_id') and result.get('client_secret'):
                del job['device'], job['url']
                job.update(app=dict(action='setup', app_id=result['client_id'],
                                    app_secret=result['client_secret']),
                           reason='checking', next=monotonic()+1)
                # The QR has been consumed. Allow time for admin review and a
                # recheck without minting a second app. Never persist on timeout.
                self._schedule(job, 900)
            else:
                self._clear()
                return dict(stage='failed')
            return self._status(job)
