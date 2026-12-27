"""Start local sales acceptance on a private Jackyun snapshot, with a persistent local ledger.

    python3 -B -m qa.distribution_preview --orders <path>/orders-partial.sqlite3

Only the private acceptance users get new session passwords. No production credentials.
"""
import argparse
from contextlib import closing
import os
from pathlib import Path
import secrets
import sys
from unittest.mock import patch

import jky_goods_brand
import server
import source_calibration
from qa import local_jky_erp as app, distribution_sources

USER='shopreview'


def run(source,port):
    if not sys.stdout.isatty():
        raise ValueError('请在本机终端启动验收')
    source=source.expanduser().absolute()
    folder=source.parent
    build=app.ROOT/'ui-preview'/'web-acceptance'
    if (not (build/'index.html').is_file() or source.name!='orders-partial.sqlite3'
            or folder.name!='jky-private' or folder.parent.name!='data'):
        raise ValueError('请确认订单来源及验收构建')
    class Quiet(server.RequestHandler):
        timeout=8
        def log_message(self,*args):
            pass
    with patch.object(app,'ROOT',source.parents[2]),patch.object(app,'ORDER_FILE',source.name), \
         patch.object(source_calibration,'ROOT',folder),patch.object(jky_goods_brand,'ROOT',folder), \
         patch.object(server,'UI_PREVIEW_WEB',build):
        if app.private_orders()!=source or not distribution_sources.load(source):
            raise ValueError('未找到对应分销原单')
        with app.workspace(keep=True,full=True),server.make_server('127.0.0.1',port,None,handler_class=Quiet) as http:
            password=secrets.token_urlsafe(20)
            with closing(server.connect()) as db, db:
                server.maintain_user(db,USER,password,'sales')
                db.execute('INSERT OR IGNORE INTO staff_order_pool SELECT id FROM erp_users WHERE name=?',(USER,))
            http.set_app(app.local_app(http.server_port,full=True))
            print(f'http://127.0.0.1:{http.server_port}/api/ui-preview/#distribution-customers',flush=True)
            print(USER,password,flush=True)
            http.serve_forever()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='分销关系本机验收')
    parser.add_argument('--orders',type=Path,required=True)
    parser.add_argument('--port',type=int,default=0)
    args=parser.parse_args()
    if args.port and not 1024<=args.port<=65535:
        parser.error('请指定本机可用端口')
    os.umask(0o077)
    try:
        run(args.orders,args.port)
    except KeyboardInterrupt:
        pass
