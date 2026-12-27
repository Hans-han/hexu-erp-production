"""Synthetic sales job for the standalone sales workspace. No sockets or external services."""
import contextlib
import json
import os
from pathlib import Path
import secrets
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from qa import full_erp, p0_wsgi
from qa.sales_sample import sales_snapshots


def serve():
    if os.environ.get("ERP_LOCAL_CONTEXT") != "sample":
        raise RuntimeError("only disposable sample ledgers are supported")
    admin=p0_wsgi.prepare_session()
    path='/api/sales-desk'
    username='salesdemo'
    password=secrets.token_urlsafe(24)
    admin.call('/api/staff/credentials',dict(operation='create',username=username,role='sales',password=password))
    original=admin.call(path+'?view=source')
    ids={r['order_no']:r['line_id'] for r in original['snapshot']['rows']}
    version=original['version']
    for order in ('SIM-0001','SIM-0004','SIM-0005'):
        result=admin.call(path,dict(action='attribution',line_id=ids[order],version=version,
                                    owner=username,spend=None,evidence=''))
        version=result['version']
    client=p0_wsgi.TestClient()
    session=client.call('/api/login',dict(username=username,password=password))
    if session.get('role')!='sales' or session.get('unified_admin'):
        raise RuntimeError('sales job unexpected privilege')
    for req in sys.stdin:
        print(json.dumps(client.request(**json.loads(req))),file=sys.__stdout__,flush=True)


if __name__=='__main__':
    with sales_snapshots(),contextlib.redirect_stdout(sys.stderr),patch.object(sys,'argv',['full_erp.py','--p0','--check']):
        full_erp.main(probe=serve)
