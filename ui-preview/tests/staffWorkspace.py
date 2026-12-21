"""Temporary compact ERP, local socket only, all upstream calls mocked by Desks."""
from pathlib import Path
import os
import signal
import sys
from wsgiref.simple_server import WSGIRequestHandler, make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import ads
import server
from test_business_desks import Desks
import trade


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def local(environ, respond):
    environ["wsgi.url_scheme"] = "https"
    return server.application(environ, respond)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    f=Desks()
    f.setUp()
    # Keep the browser observation date aligned with the fixed ad report clock.
    import test_ad_monitor as reports
    real_session_info=server.session_info
    server.session_info=lambda row, db=None: dict(real_session_info(row, db),today=reports.DAY)
    try:
        with f.db:
            trade.seed(f.db)
            for key,client in [('101','授权甲'),('102','授权甲'),('103','授权乙')]:
                ads.account(f.db,dict(client=client,account_id=key,wallet_id='shared',start_date='2026-12-12'))
                f.db.execute("INSERT INTO ad_spend VALUES(?,?,?,0)",(key,'2026-12-13',12345 if key=='101' else 60000))
        with make_server('127.0.0.1',0,local,handler_class=Quiet) as httpd:
            os.environ['ERP_EMPLOYEE_FEISHU_ORIGIN']='https://127.0.0.1:'+str(httpd.server_port)
            print(httpd.server_port, f.password, flush=True)
            httpd.serve_forever()
    finally:
        f.doCleanups()
