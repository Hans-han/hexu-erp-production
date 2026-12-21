"""Local test transport for the compiled employee UI. Runs a temporary --p0 ledger only."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
from wsgiref.util import setup_testing_defaults
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from qa import full_erp


class TestClient:
    def __init__(self):
        self.cookie=''
        self.token=''

    def request(self,path,method='GET',body='',headers=None):
        import server
        if not path.startswith(('/api/', '/static/')) and path!='/':
            raise ValueError('unexpected path')
        env={}
        setup_testing_defaults(env)
        addr='127.0.0.1:10180'
        raw=body.encode()
        env.update(HTTP_HOST=addr,SERVER_NAME='127.0.0.1',SERVER_PORT='10180',REMOTE_ADDR='127.0.0.1',
                   REQUEST_METHOD=method,PATH_INFO=path.partition('?')[0],QUERY_STRING=path.partition('?')[2],
                   CONTENT_LENGTH=str(len(raw)),HTTP_COOKIE=self.cookie,HTTP_ORIGIN='http://'+addr)
        for key,value in (headers or {}).items():
            name=key.upper().replace('-','_')
            if name=='CONTENT_TYPE':
                env[name]=value
            elif name in ('ACCEPT','X_CSRF_TOKEN'):
                env['HTTP_'+name]=value
        env['wsgi.input']=io.BytesIO(raw)
        res={}
        reply=server.application(env,lambda status,h:res.update(status=int(status.split()[0]),headers=dict(h)))
        try:
            res['body']=b''.join(reply).decode()
        finally:
            if hasattr(reply,'close'):
                reply.close()
        h=res.pop('headers')
        if h.get('Set-Cookie'):
            self.cookie=h['Set-Cookie'].split(';')[0]
        res['type']=h['Content-Type']
        return res

    def call(self,path,payload=None,expected=200):
        res=self.request(path,'GET' if payload is None else 'POST',
                         '' if payload is None else json.dumps(payload),
                         {'Content-Type':'application/json','X-CSRF-Token':self.token})
        if res['status']!=expected:
            raise ValueError((path,res['status'],res['body'][:160]))
        data=json.loads(res['body'])
        if isinstance(data,dict) and data.get('csrf'):
            self.token=data['csrf']
        return data

    def login(self):
        res=self.call('/api/login',dict(username='localfinance',password=os.environ['ERP_ADMIN_PASSWORD']))
        if res.get('local_context')!='sample' or not res.get('trial_sheets'):
            raise RuntimeError('expected the isolated sample ledger')


def ui_session():
    client=TestClient()
    client.login()
    # Put a verified individual balance on the lowest-spend sample account.
    import ad_monitor
    now = ad_monitor._now()
    client.call('/api/ad-monitor', dict(action='balance', day=now.date().isoformat(),
        time=now.strftime('%H:%M'), account_id='190000000000987652', company_id='36',
        reference='演练余额凭据', balance='200000', version=0))
    # Stage one reviewed line in this disposable fixture for the pool preflight.
    path = '/api/sales-desk'
    pool = client.call(path+'?view=invoice_pool&start=2000-01-01&end=2099-12-31&status=pending')
    row = next(x['source'] for x in pool['rows'] if x['source']['order_no']=='SIM-0003')
    client.call(path, dict(action='invoice_batch', version=pool['version'], entries=[
        dict(line_id=row['line_id'], title_id=1, in_no='SIM-IN-003',
             incoming=row['goods_name'], in_qty=3, in_amount=4800)]))
    for req in sys.stdin:
        print(json.dumps(client.request(**json.loads(req))),file=sys.__stdout__,flush=True)


if __name__=='__main__':
    with contextlib.redirect_stdout(sys.stderr),patch.object(sys,'argv',['full_erp.py','--p0','--check']):
        full_erp.main(probe=ui_session)
