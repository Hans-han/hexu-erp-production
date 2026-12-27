"""Replay a closed sales snapshot offline with disposable accounting evidence.

Run python3 -B -m qa.suite_ledger_flow in a dedicated process. Capture time
is used only for the replay, after the normal freshness check is displayed.
This checks application transitions, never actual approval eligibility.
"""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
from unittest.mock import patch

import full_runtime
import order_snapshot
import server
from qa.full_ledger_flow import SALES, CheckFailed, TestClient, require, workflow
from qa.local_wms import _private_file


def run(source):
    source = source.absolute()
    require('suite_server' not in sys.modules, 'use a fresh process')
    require(not any(os.path.lexists(str(source)+s) for s in ('-journal','-shm','-wal')),
            'provide a closed snapshot')
    identity = _private_file(source)
    require(identity[3] <= 512*1024**2, 'snapshot too large')
    with tempfile.TemporaryDirectory(prefix='hx-suite-biz-') as tmp:
        root = Path(tmp).resolve()
        copy = root / 'input.sqlite3'
        with open(source, 'rb', opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as stream:
            require(os.fstat(stream.fileno()).st_ino == identity[2], 'snapshot changed')
            content = stream.read(identity[3]+1)
        require(len(content)==identity[3] and _private_file(source)==identity, 'snapshot changed')
        copy.touch(mode=0o600)
        copy.write_bytes(content)
        checksum = hashlib.sha256(content).digest()
        del content
        with closing(sqlite3.connect(copy.as_uri()+'?mode=ro', uri=True)) as db:
            captured = order_snapshot.date_time(db.execute('SELECT observed_at FROM snapshot').fetchone()[0])
        password = secrets.token_urlsafe(28)
        env = dict(ERP_DB=str(root/'ledger.db'), ERP_FULL_SUITE='1', ERP_DEMO='0',
                   ERP_COMPACT_ONLY='1', ERP_UNIFIED_ADMIN='0', ERP_JKY_ORDERS_FILE=str(copy),
                   ERP_REPORT_AUTOMATION='0', ERP_PREPARE_REPORTS='0', ERP_ADMIN_USER='qaadmin',
                   ERP_ADMIN_PASSWORD=password, HOME=tmp, PATH=os.environ['PATH'])
        with patch.dict(os.environ, env, clear=True), \
                patch('socket.socket.connect', side_effect=AssertionError('network disabled')) as conn, \
                patch('socket.getaddrinfo', side_effect=AssertionError('DNS disabled')) as dns:
            require(server.dbpath()==root/'ledger.db' and full_runtime.enabled(), 'wrong profile')
            server.initialize()
            import suite_server
            require(Path(os.environ['ERP_JKY_ORDERS_FILE']).resolve()==root/'suite'/'orders.sqlite3',
                    'missing temporary mirror')
            with patch.object(server, 'application', suite_server.application):
                client = TestClient()

                def call(path, body=None, expected=200):
                    try:
                        return client.call(path, body, expected=expected)
                    except ValueError as exc:
                        status=exc.args[0][1] if exc.args and isinstance(exc.args[0],tuple) else '?'
                        action=body.get('action') if body else path.partition('?')[0]
                        raise CheckFailed(f'{action} HTTP {status} expected {expected}') from None

                me = call('/api/login', dict(username='qaadmin', password=password))
                require(me.get('full_suite') and me['role']=='admin' and not me.get('local_context'),
                        'wrong session')
                view = SALES+'?view=source&until='+me['today']
                print('原始快照', captured, '当前状态', call(view)['snapshot']['state'], flush=True)
                with patch.object(order_snapshot, '_now', lambda:captured):
                    workflow(call, me['today'])
                require(not conn.called and not dns.called, 'unexpected external connection')
                require(hashlib.sha256(copy.read_bytes()).digest()==checksum, 'input changed')
    require(not root.exists() and _private_file(source)==identity and
            hashlib.sha256(source.read_bytes()).digest()==checksum, 'cleanup or source mutation')
    print('PASS 正式配置离线历史回放，财务凭证全部模拟，临时账套已清除')


if __name__=='__main__':
    try:
        path = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[1]/'data'/'jky-private'/'orders.sqlite3'
        run(path)
    except CheckFailed as exc:
        raise SystemExit('FAIL '+str(exc)) from None
    except Exception as exc:
        import traceback
        line = traceback.extract_tb(exc.__traceback__)[-1]
        raise SystemExit(f'FAIL {type(exc).__name__} in {Path(line.filename).name}:{line.lineno}') from None
