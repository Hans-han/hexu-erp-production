"""Read-only admin navigation acceptance on a disposable, loopback-only ledger."""
import contextlib
import json
from pathlib import Path
from socketserver import ThreadingMixIn
import subprocess
import sys
from threading import Thread
from unittest.mock import patch
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server

from qa import local_jky_erp as local
import server

class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True

class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass

def main(web, focus=False):
    with patch.object(local, 'ORDER_FILE', 'orders-partial.sqlite3'), local.workspace(full=True) as password:
        with make_server('127.0.0.1',0,lambda e,s:[],server_class=Server,handler_class=Quiet) as http:
            port=http.server_port
            http.set_app(local.local_app(port,full=True))
            runner=Thread(target=http.serve_forever,daemon=True)
            runner.start()
            bundle=dict(origin=f'http://127.0.0.1:{port}',admin=dict(username=local.FULL_USER,password=password),focus=focus)
            try:
                with patch.object(server,'UI_PREVIEW_WEB',Path(web).resolve()):
                    subprocess.run(['node',str(local.ROOT/'ui-preview/tests/adminVisibleLocal.mjs')],
                                   input=json.dumps(bundle),text=True,timeout=170,check=True,cwd=local.ROOT)
            finally:
                http.shutdown()
                runner.join()

if __name__=='__main__':
    main(sys.argv[1], '--focus' in sys.argv[2:])
