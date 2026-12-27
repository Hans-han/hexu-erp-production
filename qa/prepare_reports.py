"""Prepare bounded, in-memory indexes once per local history workspace.

No response bodies, sessions or credentials are persisted. Each live route
still checks its own current permissions and underlying revision keys.
"""
from contextlib import closing
from datetime import timedelta
import os
import sqlite3
import time
import sys


def prepare_production():
    import full_runtime
    if not full_runtime.enabled() or os.getenv('ERP_PREPARE_REPORTS')!='1':
        return
    source=full_runtime.history()
    if source is not None:
        _prepare(source,None)


def prepare(source, username):
    if os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or source.name not in ('orders-partial.sqlite3','orders-six.sqlite3'):
        return
    _prepare(source,username)


def _prepare(source,username):
    import server
    import order_snapshot as snap
    from qa import local_match, local_stats, local_wms, sales_catalog
    stamp=local_wms._identity(source)
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
        src.execute('PRAGMA trusted_schema=OFF')
        size,=src.execute('SELECT size FROM snapshot').fetchone()
        if not (60000 if username is not None else 0)<size<=600000:
            return
    started=time.monotonic()
    with closing(server.connect()) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        who=db.execute("""SELECT id,name,role,0 AS ad_scoped FROM erp_users u
            WHERE (? IS NULL OR name=?) AND role='admin'
            AND NOT EXISTS (SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)
            AND NOT EXISTS (SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1)
            AND NOT EXISTS (SELECT 1 FROM portal_users WHERE user_id=u.id) ORDER BY u.id LIMIT 1""",(username,username)).fetchone()
        if not who:
            return
        today=snap._now().date()
        def orders():
            for day in (today,today-timedelta(days=1)):
                for pricing in ('','review'):
                    snap.page(source,until=day.isoformat(),ledger=db,pricing=pricing)
        work=[
            ('订单',orders),
            ('物流',lambda:local_wms.read(source,{})),
            ('校对',lambda:sales_catalog.handle(db,dict(who),'GET',dict(view='crosscheck'))),
            ('商品',lambda:sales_catalog.handle(db,dict(who),'GET',dict(view='my_products'))),
            ('财务核对',lambda:local_match.read(source,{})),
            ('归属',lambda:local_stats.report(source.parent,source,{'view':'attribution'})),
            ('客户',lambda:local_stats.report(source.parent,source,{'by':'client'})),
        ]
        if username is not None:
            # Shared by the five local finance views, keyed to the full source revision.
            work.append(('往来原单',lambda:local_match.read(source,{'scope':'receiving','limit':'10'})))
        for name,build in work:
            if local_wms._identity(source)!=stamp:
                break
            try:
                build()
            except (ValueError,sqlite3.Error,OSError) as exc:
                print(f'{name}索引未就绪，将按需读取 ({type(exc).__name__})',file=sys.stderr)
    print(f'历史报表准备耗时 {time.monotonic()-started:.2f} 秒',file=sys.stderr,flush=True)
