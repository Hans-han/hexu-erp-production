"""Two sales identities in a disposable copy of the real local acceptance ledger."""
import contextlib
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from qa import local_jky_erp as local
from qa.p0_wsgi import TestClient
import server

def main(web):
    if not sys.stdout.isatty():
        raise SystemExit('请在终端启动')
    os.umask(0o077)
    local.ORDER_FILE=os.getenv('HEXU_TEST_SALES_SOURCE','orders-export.sqlite3')
    if local.ORDER_FILE not in ('orders-export.sqlite3','orders-partial.sqlite3','orders-six.sqlite3'):
        raise ValueError('请使用本地销售验收快照')
    source=local.private_orders()
    ledger=source.parent/'orders-export-assistant-acceptance'/'local.sqlite3'
    proxy=os.getenv('HTTPS_PROXY','')
    with tempfile.TemporaryDirectory(prefix='hexu-sales-check-') as tmp,contextlib.ExitStack() as stack:
        folder=Path(tmp)
        with contextlib.closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True)) as src,contextlib.closing(sqlite3.connect(folder/'local.sqlite3')) as db:
            if src.execute("SELECT value FROM erp_settings WHERE key='local_jky_ledger'").fetchone()!=('acceptance-v1',):
                raise ValueError('账套不符')
            src.backup(db)
            db.execute('DELETE FROM erp_sessions')
            db.commit()
        with contextlib.closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as db:
            owners=db.execute("SELECT source_salesperson,count(distinct order_no),count(*) FROM lines WHERE trim(source_salesperson)<>'' GROUP BY 1 ORDER BY 2 DESC").fetchall()
            sample=[db.execute("SELECT order_no,sku FROM lines WHERE source_salesperson=? AND sku<>'' ORDER BY ordered_at DESC LIMIT 1",(owner,)).fetchone() for owner,_,_ in owners[:3]]
            unknown=db.execute("SELECT order_no FROM lines GROUP BY order_no HAVING max(source_salesperson)='' ORDER BY max(ordered_at) DESC LIMIT 1").fetchone()[0]
        stack.enter_context(patch.object(local,'ledger_folder',return_value=contextlib.nullcontext(folder)))
        password=stack.enter_context(local.workspace(keep=True,full=True))
        stack.enter_context(patch.object(server,'UI_PREVIEW_WEB',Path(web).resolve()))
        os.environ.update(ERP_LOCAL_DEEPSEEK='1',ERP_LOCAL_MODEL_PROXY=proxy)
        with patch.object(server,'application',local.local_app(10180,full=True)):
            admin=TestClient()
            admin.call('/api/login',dict(username=local.FULL_USER,password=password))
            for i in (range(min(3,len(owners))) if local.ORDER_FILE!='orders-export.sqlite3' else (0,1)):
                user='sales-check-'+str(i+1)
                pwd=secrets.token_urlsafe(18)
                admin.call('/api/staff/credentials',dict(operation='create',username=user,role='sales',password=pwd))
                member=next(x for x in admin.call('/api/staff')['rows'] if x['name']==user)
                admin.call('/api/staff/modules',dict(username=user,version=member['version'],sales_scope=dict(owner=owners[i][0],platforms=[])))
                sales=TestClient()
                sales.call('/api/login',dict(username=user,password=pwd))
                assert sales.call('/api/session')['real_agent']
                data=sales.call('/api/sales-desk?view=source&until=2026-12-25')['snapshot']
                if local.ORDER_FILE!='orders-export.sqlite3':
                    for view in ('my_clients','my_quotes','repurchase'):
                        report=sales.call('/api/sales-desk?view='+view)
                        products=[p for c in report['customers'] for p in c['products']]
                        print(view,len(report['customers']),len(products),'offers',sum(bool(p.get('offer')) for p in products),'cycles',sum('due' in p for p in products),'due',sum(p.get('due','9999')<=report['today'] for p in products),flush=True)
                print(user, data['order_count'],data['total'],sample[i],flush=True)
                if i==0 or i==2:print('销售验收',pwd,flush=True)
                sales.call('/api/agent/chat',dict(message='查商品成本价'),403)
                sales.call('/api/logout',{})
            admin.call('/api/logout',{})
        if len(sys.argv)>3:
            from threading import Thread
            Thread(target=local.serve,args=(password,False),kwargs=dict(full=True,port=int(sys.argv[3])),daemon=True).start()
        local.serve(password,False,full=True,port=int(sys.argv[2]) if len(sys.argv)>2 else 51993)

if __name__=='__main__':
    main(sys.argv[1])
