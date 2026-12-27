"""Read-only metadata for the local administrator's system map.

No external calls, absolute paths, account identifiers, API secrets or raw rows.
Cache only immutable source summaries, never the freshness decision.
"""
from contextlib import closing
from datetime import date
from functools import lru_cache
import json
import os
import sqlite3
import threading
from pathlib import Path

import order_snapshot as snapshot
import staff_modules
from qa import local_wms, invoice_web_screen

# lru_cache alone allows duplicate scans on a concurrent cold miss. Only the
# immutable metadata scan is shared, never a ledger or a user response.
_scan = threading.Lock()


def _count(value):
    if type(value) is not int or value<0:
        raise ValueError
    return value


def _date(value):
    return date.fromisoformat(value).isoformat()


def _time(value):
    return snapshot.date_time(value).strftime('%Y-%m-%d %H:%M:%S')


@lru_cache(maxsize=3)
def _orders(stamp):
    path=stamp[0]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        meta,=db.execute('SELECT start,end,observed_at,size FROM snapshot LIMIT 2')
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        values={field:_time(meta[field]) for field in ('start','end','observed_at')}
        values.update(snapshot.coverage_info(db,meta))
        count,total=db.execute("SELECT COUNT(DISTINCT NULLIF(order_no,'')),COUNT(*) FROM lines").fetchone()
        if total!=_count(meta['size']):
            raise ValueError('订单行数与快照不符')
        values.update(orders=count,lines=total)
        for code,key in (('1010','pending_orders'),('1020','reviewing_orders')):
            values[key]=db.execute("SELECT COUNT(DISTINCT NULLIF(order_no,'')) FROM lines WHERE status=?",(code,)).fetchone()[0]
        for table in ('delivery','import_issues','imported_days'):
            if table in tables:
                values[table]=db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]
        if 'coverage' in tables and values['coverage_state']!='invalid':
            row=db.execute('SELECT days,expected FROM coverage').fetchone()
            if row:
                values.update(days=_count(row[0]),expected=_count(row[1]))
    return values


@lru_cache(maxsize=20)
def _index(kind,stamp,bound=None):
    path=stamp[0]
    if stamp[3]>32_000_000:
        raise ValueError
    with open(path,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as f:
        if os.fstat(f.fileno()).st_ino!=stamp[2]:
            raise ValueError
        obj=json.load(f)
    if kind=='stock' and isinstance(obj['rows'],list):
        return dict(end=_time(obj['end']),lines=len(obj['rows']))
    if kind=='ads' and isinstance(obj['days'],dict) and obj['days']:
        days=sorted(_date(d) for d in obj['days'])
        return dict(start=days[0],end=days[-1],days=len(days))
    if kind=='finance-history' and obj.get('format')=='jackyun.finance.month.v1':
        out={}
        for key in ('sales','payable','customer_balance','supplier_balance'):
            if key not in obj['sources']:continue
            item=obj['sources'][key]
            if not isinstance(item['rows'],list):raise ValueError
            out[key]=dict(end=_time(item['end']),observed_at=_time(item['observed_at']),lines=len(item['rows']))
        return out
    if kind=='invoice-web-screen' and obj['version']==1:
        if bound is None or obj['bound']!=[list(row) for row in bound]:
            raise ValueError
        return {k:_count(obj[k]) for k in ('cases','active','active_rows','pending_quotes')}
    raise ValueError


def _optional(folder,kind):
    path=folder/(kind+'.json')
    try:
        stamp=local_wms._private_file(path)
    except FileNotFoundError:
        return dict(state='missing')
    except (OSError,ValueError):
        return dict(state='invalid')
    try:
        bound=None
        if kind=='invoice-web-screen':
            # Validate binding before and after reading the cached aggregate.
            source=Path(os.environ['ERP_JKY_ORDERS_FILE'])
            bound=tuple(map(tuple,invoice_web_screen._bound(source)))
            if stamp[3]>16_000_000:raise ValueError
        with _scan:
            data=_index(kind,stamp,bound)
        if bound is not None and tuple(map(tuple,invoice_web_screen._bound(source)))!=bound:raise ValueError
        if local_wms._private_file(path)!=stamp:raise ValueError
        return dict(state='snapshot',**data)
    except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
        return dict(state='invalid')


def report(root,source,args):
    if (args or os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or os.getenv('ERP_FULL_SUITE')=='1'
            or Path(source).absolute()!=Path(os.environ.get('ERP_JKY_ORDERS_FILE','')).absolute()
            or root!=source.parent):
        raise ValueError
    identity=local_wms._identity(source)
    with _scan:
        orders=dict(_orders(identity))
    orders['stale']=snapshot.is_stale(orders)
    data={k:_optional(root,k) for k in ('stock','finance-history','ads','invoice-web-screen')}
    if local_wms._identity(source)!=identity:raise ValueError
    return dict(orders=orders,sources=data,rehearsal=os.getenv('ERP_FINANCE_REHEARSAL')=='1',
                sales_modules=staff_modules.available(dict(role='sales',ad_scoped=False)))
