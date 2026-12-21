"""Independent maker/checker browser exercise. Build into a fresh, temporary directory."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from unittest.mock import patch
from invoice_e2e import Desks, HERE, Quiet, local_app, make_server, seed, server


def run():
    env={k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG','TERM','LC_ALL','TZ','CI','PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH') if k in os.environ}
    with tempfile.TemporaryDirectory() as tmp, patch.object(server,'BASE',Path(tmp)):
        web=Path(tmp)/'ui-preview'/'web'
        subprocess.run(['npm','run','build','--','--outDir',str(web)],cwd=HERE.parent,
                       check=True,env=env,stdout=subprocess.DEVNULL)
        f=Desks()
        f.setUp()
        try:
            rows=seed(f)
            with make_server('127.0.0.1',0,local_app,handler_class=Quiet) as srv:
                base='127.0.0.1:'+str(srv.server_port)
                os.environ['ERP_EMPLOYEE_FEISHU_ORIGIN']='https://'+base
                threading.Thread(target=srv.serve_forever,daemon=True).start()
                try:
                    data=dict(url='http://'+base,pwd=f.password,order=rows[0]['order_no'])
                    subprocess.run(['node',str(HERE/'approval.mjs')],input=json.dumps(data),env=env,
                                   text=True,check=True,timeout=95)
                finally:
                    srv.shutdown()
            bill, = f.client.call('/api/collection-desk')['rows']
            assert bill['balance']==0 and bill['received']==5200, bill
            assert f.db.execute("SELECT COUNT(*) FROM fin_requests WHERE maker=4 AND checker=1 AND state='approved'").fetchone()[0]==2
            assert f.db.execute("SELECT closed_through FROM fin_control").fetchone()[0]
            assert f.db.execute("SELECT COUNT(*) FROM product_library").fetchone()[0]==1
            assert f.db.execute("SELECT COUNT(*) FROM product_sources").fetchone()[0]==2
            assert f.db.execute("SELECT COUNT(*) FROM product_drafts").fetchone()[0]==1
            f.cli.assert_not_called()
            f.rpc.assert_not_called()
            print('PASS 独立临时账套，销售应收与凭证均有两人审批，净收 52 元，已关账。')
        finally:
            f.doCleanups()


if __name__=='__main__':
    run()
