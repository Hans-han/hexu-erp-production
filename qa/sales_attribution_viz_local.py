"""Local authenticated Chrome acceptance with real snapshot and isolated fixture responses."""
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread
from unittest.mock import patch
from wsgiref.simple_server import make_server
from qa import local_jky_erp as local
from qa.admin_visible_local import Quiet, Server
import server

def main(web):
    with patch.object(local,'ORDER_FILE','orders-partial.sqlite3'), local.workspace(full=True) as password:
        with make_server('127.0.0.1',0,lambda e,s:[],server_class=Server,handler_class=Quiet) as http:
            port=http.server_port
            http.set_app(local.local_app(port,full=True))
            thread=Thread(target=http.serve_forever,daemon=True)
            thread.start()
            try:
                with patch.object(server,'UI_PREVIEW_WEB',Path(web).resolve()):
                    subprocess.run(['node',str(local.ROOT/'ui-preview/tests/salesAttributionVizBrowser.mjs')],
                                   input=json.dumps({'origin':f'http://127.0.0.1:{port}',
                                       'admin':{'username':local.FULL_USER,'password':password}}),
                                   text=True,timeout=125,check=True,cwd=local.ROOT)
            finally:
                http.shutdown()
                thread.join()

if __name__=='__main__':
    main(sys.argv[1])
