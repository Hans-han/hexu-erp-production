"""Local-only, unaffiliated with upstream services. Report API timings, never sales rows."""
import argparse
import json
from time import perf_counter
from unittest.mock import patch
from urllib.parse import urlencode

import server
from qa import local_jky_erp, sales_catalog
from qa.p0_wsgi import TestClient


def run(label):
    with patch.object(local_jky_erp,'ORDER_FILE','orders-partial.sqlite3'), \
         patch.object(sales_catalog,'_ADMIN_WARM',None), local_jky_erp.workspace(full=True) as password, \
         patch.object(server,'application',local_jky_erp.local_app(10180,full=True)):
        client=TestClient()
        client.call('/api/login',dict(username=local_jky_erp.FULL_USER,password=password))
        for filters in ({'filter':'待处理'},{'filter':'可确认'},{'filter':'全部','offset':30}):
            start=perf_counter()
            response=client.request(path='/api/sales-desk?'+urlencode(dict(view='crosscheck',**filters)))
            if response['status']!=200:
                raise SystemExit(f"benchmark failed: HTTP {response['status']}")
            result=json.loads(response['body'])
            assert len(result['rows'])<=30
            print(f"{label} {filters} {perf_counter()-start:.3f}s; covered={result['counts']['全部']}; selected={result['total']}")


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--compare',action='store_true',help='also measure old full projection without cache')
    if parser.parse_args().compare:
        with patch.object(sales_catalog,'_MAX_WARM_ROWS',600000),patch.object(sales_catalog,'warm_put'):
            run('full projection')
    run('compact index')
