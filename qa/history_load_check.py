"""Six simultaneous first reads via real loopback HTTP, using a disposable ledger."""
from datetime import timedelta
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, Thread
from unittest.mock import patch
from urllib.parse import quote
from http.client import HTTPConnection
import server
from qa import local_jky_erp as erp
from qa.three_roles_local import Server, Quiet, make_server


def measure():
    started=time.perf_counter()
    with patch.object(erp,'ORDER_FILE','orders-partial.sqlite3'),erp.workspace(full=True) as password, \
            make_server('127.0.0.1',0,None,server_class=Server,handler_class=Quiet) as http:
        http.set_app(erp.local_app(http.server_port,full=True))
        print('Workspace ready (seconds)',round(time.perf_counter()-started,3),flush=True)
        users=['readcheck'+str(i) for i in range(6)]
        with closing(server.connect()) as db,db:
            for name in users:
                server.maintain_user(db,name,password,'admin')
        Thread(target=http.serve_forever,daemon=True).start()
        try:
            def request(path,body=None,cookie=''):
                headers={'Cookie':cookie,'Content-Type':'application/json','Origin':f'http://127.0.0.1:{http.server_port}'}
                with closing(HTTPConnection('127.0.0.1',http.server_port,timeout=40)) as conn:
                    conn.request('GET' if body is None else 'POST','/api/'+path,body,headers)
                    reply=conn.getresponse()
                    raw=reply.read()
                    if reply.status!=200:raise ValueError((path.split('?')[0],reply.status))
                    return json.loads(raw),reply.getheader('Set-Cookie','').split(';')[0]
            cookies=[request('login',json.dumps(dict(username=n,password=password)))[1] for n in users]
            assert len(set(cookies))==6
            import order_snapshot
            day=(order_snapshot._now().date()-timedelta(days=1)).isoformat()
            source='sales-desk?view=source&until='+day
            check='sales-desk?view=crosscheck'
            routes=[source,source+'&pricing=review','local-stats?view=attribution','local-match','local-wms',check,
                    check+'&q=202610181325121814530000','local-stats?by=client',check+'&q=202606013',
                    'sales-desk?view=my_products',check+'&q='+quote('乎刻'),check+'&offset=30']
            gate=Barrier(6,timeout=20)
            def read(i):
                gate.wait()
                t=time.perf_counter()
                data,_=request(routes[i],cookie=cookies[i%6])
                digest=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()[:14]
                return routes[i],round(time.perf_counter()-t,3),digest
            with ThreadPoolExecutor(6) as pool:
                for _ in range(3):
                    for first in (0,6):
                        tasks=[pool.submit(read,i) for i in range(first,first+6)]
                        for f in tasks:print(*f.result(),flush=True)
        finally:
            http.shutdown()


if __name__=='__main__':
    measure()
