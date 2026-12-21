"""Local staff rehearsal. The Python and browser halves have no production config."""
import json
import os
import subprocess
import threading
from wsgiref.simple_server import make_server

from invoice_e2e import Desks, HERE, Quiet, local_app, seed
import ads


def run():
    env = {k: os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG','TZ','CI',
           'HX_TEST_SCREENSHOTS','PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH') if k in os.environ}
    f=Desks()
    f.setUp()
    try:
        seed(f)
        with f.db:
            f.db.execute("INSERT INTO ad_clients(client) VALUES('验收客户')")
        with make_server('127.0.0.1',0,local_app,handler_class=Quiet) as srv:
            os.environ['ERP_EMPLOYEE_FEISHU_ORIGIN']='https://127.0.0.1:'+str(srv.server_port)
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            payload=dict(url='http://127.0.0.1:'+str(srv.server_port),pwd=f.password,day=ads.today().isoformat())
            try:
                subprocess.run(['node',str(HERE/'funds.mjs')],input=json.dumps(payload),
                               env=env,text=True,check=True,timeout=95)
            finally:
                srv.shutdown()
        db=f.db
        assert db.execute("SELECT count(*) FROM fin_requests WHERE state='approved' AND maker!=checker").fetchone()[0]==5
        assert db.execute("SELECT count(*) FROM fin_requests WHERE state='pending'").fetchone()[0]==0
        assert tuple(db.execute("SELECT amount,account_id FROM ad_advances WHERE ref='D008'").fetchone())==(10000,None)
        assert db.execute("SELECT sum(amount) FROM ad_repayments WHERE advance_ref='D008'").fetchone()[0]==10000
        assert db.execute("SELECT amount FROM deposit_uses WHERE ref='P001'").fetchone()[0]==6800
        assert db.execute("SELECT count(*) FROM tr_payments").fetchone()[0]==0
        f.cli.assert_not_called()
        f.rpc.assert_not_called()
        print('PASS 5 笔均为独立复核。授信、垫款、直接回款、预存、抵扣的持久化记录与页面一致。')
    finally:
        f.doCleanups()


if __name__=='__main__':
    run()
