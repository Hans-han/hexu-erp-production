"""Run three browser roles against a clean acceptance ledger and local snapshots only."""
import contextlib
import json
import os
from pathlib import Path
import secrets
from socketserver import ThreadingMixIn
import sqlite3
import subprocess
import sys
from threading import Thread
from unittest.mock import patch
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server

from qa import local_jky_erp as local
from qa import local_scoped_ads
import server

class Server(ThreadingMixIn, WSGIServer):
    daemon_threads=True

class Quiet(WSGIRequestHandler):
    def log_message(self,*args):
        pass

def main(web, agent=False):
    source='orders-partial.sqlite3'
    with patch.object(local,'ORDER_FILE',source), local.workspace(full=True) as password:
        if agent:
            os.environ.update(ERP_LOCAL_DEEPSEEK='1',ERP_LOCAL_MODEL_PROXY=os.getenv('HTTPS_PROXY',''))
        with sqlite3.connect(local.private_orders().as_uri()+'?mode=ro',uri=True) as db:
            owners=[o for o, in db.execute("SELECT source_salesperson FROM lines WHERE source_salesperson<>'' GROUP BY 1 ORDER BY count(*) DESC LIMIT 2")]
        roster,days=local_scoped_ads._source()
        day=max(days,default='')
        account=next((key for key in days.get(day,{}) if key in roster),None)
        if len(owners)<2 or not account:
            raise RuntimeError('验收缺少两位销售或可用的广告样本')
        with make_server('127.0.0.1',0,lambda e,s:[],server_class=Server,handler_class=Quiet) as http:
            port=http.server_port
            http.set_app(local.local_app(port,full=True))
            runner=Thread(target=http.serve_forever,daemon=True)
            runner.start()
            bundle=dict(origin=f'http://127.0.0.1:{port}',admin={'username':local.FULL_USER,'password':password},
                        sales=dict(username='qa-sales',password=secrets.token_urlsafe(18)),
                        ads=dict(username='qa-ads',password=secrets.token_urlsafe(18)),
                        owner=owners[0],adsAccount=account,adsClient=roster[account][0],adsDay=day,agent=agent)
            try:
                with patch.object(server,'UI_PREVIEW_WEB',Path(web).resolve()):
                    subprocess.run(['node',str(local.ROOT/'ui-preview/tests/threeRolesLocal.mjs')],input=json.dumps(bundle),
                                   text=True,timeout=240,check=True,cwd=local.ROOT)
            finally:
                http.shutdown()
                runner.join()

if __name__=='__main__':
    main(sys.argv[1], agent='--live-agent' in sys.argv[2:])
