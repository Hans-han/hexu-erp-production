"""Check the actual loopback launcher with a disposable Mac home. No real documents."""
import base64
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import unittest


@contextmanager
def launch(home, enabled=True):
    cmd = [sys.executable, '-B', '-u', 'qa/full_erp.py', '--p0']
    if enabled:
        cmd.append('--materials')
    with subprocess.Popen(cmd, cwd=Path(__file__).resolve().parent,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          env=dict(os.environ, HOME=str(home))) as p:
        try:
            log, port = [], None
            for line in p.stdout:
                if '本次临时密码' in line and '登录时' not in line:
                    password = line.split()[-1]
                    break
                log.append(line)
                match = re.search(r'http://127\.0\.0\.1:(\d+)/', line)
                if match:
                    port = int(match[1])
                    if enabled:
                        assert '#materials' in line
            else:
                raise AssertionError(''.join(log[-12:]))
            assert port and password
            def request(path, body=None, *, status=200, **headers):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
                try:
                    h = {'Origin': 'http://127.0.0.1:%d' % port, 'Content-Type':'application/json', **headers}
                    conn.request('GET' if body is None else 'POST', path,
                                 None if body is None else json.dumps(body).encode(), h)
                    response = conn.getresponse()
                    raw = response.read()
                    if response.status != status:
                        raise AssertionError((path, status, response.status, raw[:160]))
                    cookie = response.getheader('Set-Cookie', '').split(';')[0]
                    return (json.loads(raw) if path.startswith('/api/') else raw), cookie
                finally:
                    conn.close()
            yield request, password
        finally:
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
                try:
                    p.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    p.kill()


class PrivateArchiveLaunch(unittest.TestCase):
    def login(self, request, password, enabled):
        page, _ = request('/')
        self.assertIn(b'compact-login.js', page)
        result, cookie = request('/api/login', {'username':'localfinance', 'password':password})
        self.assertTrue(cookie)
        user, _ = request('/api/session', Cookie=cookie)
        self.assertEqual(user.get('local_archive'), 'private' if enabled else None)
        self.assertEqual(user['local_context'], 'sample')
        return {'Cookie':cookie, 'X-CSRF-Token':result['csrf']}

    def test_private_restart(self):
        endpoint = '/api/local-archive'
        data = base64.b64encode('本机模拟资料'.encode()).decode()
        with tempfile.TemporaryDirectory() as home:
            with launch(home) as (request, password):
                request(endpoint, {'action':'list'}, status=401)
                h = self.login(request, password, True)
                request(endpoint, {'action':'list'}, status=403, Cookie=h['Cookie'])
                for bad in ({'Origin':'https://example.org'}, {'Host':'example.org'}, {'Host':'127.0.0.1:1','Origin':'http://127.0.0.1:1'},
                            {'Sec-Fetch-Site':'cross-site'}, {'X-Forwarded-For':'127.0.0.1'}):
                    request(endpoint, {'action':'list'}, status=404, **h, **bad)
                before, _ = request(endpoint, {'action':'list'}, **h)
                self.assertEqual(before['items'], [])
                saved, _ = request(endpoint, dict(action='save', title='测试合同', kind='合同',
                    orders=['SIM-0003'], file=dict(name='例子.txt',content=data)), **h)
                key = saved['item']['id']
            self.assertTrue((Path(home)/'Library/Application Support/HexuERP/local-archive/archive.sqlite3').is_file())
            with launch(home) as (request, new):
                self.assertNotEqual(password, new)
                request(endpoint, {'action':'list'}, status=401, **h)
                h = self.login(request, new, True)
                found, _ = request(endpoint, dict(action='list', q='SIM-0003'), **h)
                self.assertEqual(found['items'], [saved['item']])
                copy, _ = request(endpoint, dict(action='read', id=key, version=1, purpose='download'), **h)
                self.assertEqual(copy['content'], data)

    def test_regular_launcher_never_mounts_storage(self):
        with tempfile.TemporaryDirectory() as home, launch(home, False) as (request, password):
            h = self.login(request, password, False)
            request('/api/local-archive', dict(action='list'), status=404, **h)
            self.assertFalse((Path(home)/'Library/Application Support/HexuERP').exists())
