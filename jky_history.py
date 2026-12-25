"""Optional read-only sales history, independent of the rolling sales snapshot.

Archive only complete modification windows. Keep the latest known version of each
trade (including tombstones) for exact-order lookup. No accounting or price writes.
"""
from contextlib import closing, contextmanager
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

import jackyun_api as api
import order_snapshot as snap

FORMAT = 'jackyun.sales.history.v1'
SECOND = dt.timedelta(seconds=1)
SEGMENT = 6 * 3600
MAX_CALLS = 20
PAGE = 25
ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, sqlite3.Error)


def _check(ok):
    if not ok:
        raise ValueError('吉客云销售历史范围或记录无效')


def _stamp(t):
    return t.strftime(snap.TIME_FORMAT)


@contextmanager
def _open(path, application=None):
    """A read transaction sees matching metadata and items. No immutable flag on a mutable database."""
    file = Path(path)
    _check(not file.is_symlink() and str(path).strip())
    writing = application is not None
    if writing:
        _check(type(application) is str and application.strip())
        if not file.exists():
            fd = os.open(file, os.O_RDWR|os.O_CREAT|os.O_EXCL, 0o640)
            try:
                os.fchmod(fd,0o640)
            finally:
                os.close(fd)
        _check(file.stat().st_mode & 0o037 == 0)
    _check(file.is_file())
    uri = file.absolute().as_uri() + ('?mode=rw' if writing else '?mode=ro')
    with closing(sqlite3.connect(uri,uri=True,timeout=3)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
        if writing:
            scope = hashlib.sha256(application.encode()).hexdigest()
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                db.execute('CREATE TABLE history_meta (format TEXT, scope TEXT)')
                db.execute('INSERT INTO history_meta VALUES (?,?)',(FORMAT,scope))
                db.execute('CREATE TABLE spans (start TEXT PRIMARY KEY, end TEXT NOT NULL, observed TEXT NOT NULL)')
                db.execute('CREATE TABLE trades (key TEXT PRIMARY KEY, number TEXT, modified TEXT, size INTEGER, digest TEXT)')
                db.execute('CREATE INDEX sales_number ON trades(number)')
                db.execute('CREATE TABLE items (line_id TEXT PRIMARY KEY, key TEXT NOT NULL, body TEXT NOT NULL)')
                db.execute('CREATE INDEX lines_of_trade ON items(key,line_id)')
                db.execute('CREATE TABLE backfill (start TEXT, end TEXT, width INTEGER)')
        meta = db.execute('SELECT format,scope FROM history_meta LIMIT 2').fetchall()
        _check(len(meta)==1 and meta[0]['format']==FORMAT and (not writing or meta[0]['scope']==scope))
        yield db


def _ranges(db):
    spans = []
    for r in db.execute('SELECT start,end,observed FROM spans ORDER BY start'):
        start,end,stamp = map(snap.date_time,r)
        _check(start<=end<=stamp<=snap._now())
        if spans:
            _check(spans[-1][1]+SECOND < start)
        spans.append((start,end,stamp))
    return spans


def _gaps(spans, start, end):
    uncovered = []
    for left,right,_ in spans:
        if left > end:
            break
        if left > start:
            uncovered.append((start,left-SECOND))
        start=max(start,right+SECOND)
    if start<=end:
        uncovered.append((start,end))
    return uncovered


def _add_span(db,start,end,observed):
    overlapping=db.execute('SELECT * FROM spans WHERE start<=? AND end>=?',
                           (_stamp(end+SECOND),_stamp(start-SECOND))).fetchall()
    for span in overlapping:
        start=min(start,snap.date_time(span['start']))
        end=max(end,snap.date_time(span['end']))
        observed=max(observed,span['observed'])
        db.execute('DELETE FROM spans WHERE start=?',(span['start'],))
    db.execute('INSERT INTO spans VALUES (?,?,?)',(_stamp(start),_stamp(end),observed))


def _digest(number, values):
    return hashlib.sha256(json.dumps([number,sorted(values)],ensure_ascii=False).encode()).hexdigest()


def _metadata_upgrade(db, key, number, digest, items):
    # A new reader can enrich a v2/v3/v4 trade even when Jackyun did not edit it.
    # Retain the same-instant conflict check for every previously stored value.
    old = [tuple(r) for r in db.execute('SELECT line_id,key,body FROM items WHERE key=?',(key,))]
    if not old or len(old)!=len(items) or _digest(number, old)!=digest:
        return False
    by_id = {item['line_id']:item for item in items}
    for line_id,_,body in old:
        prior = json.loads(body)
        current = by_id.get(line_id)
        if (not isinstance(prior,dict)
                or set(prior) not in (set(snap.BASE_COLUMNS),set(snap.V3_COLUMNS),set(snap.V4_COLUMNS))
                or not current or not set(prior) < set(current)
                or any(prior[k] != current[k] for k in prior)):
            return False
    return True


def record(path, application, segment, versions):
    """Replace a whole trade, including removed lines. Older reads never revive a deleted trade."""
    start,end=snap._window(segment['start'],segment['end'],segment['observed_at'])
    _check(len(versions)<=snap.MAX_ORDERS and
           sum(not rows for _,_,rows in versions.values())==segment['excluded_orders'])
    _check(len(segment['rows'])==sum(len(rows) for _,_,rows in versions.values())<=snap.MAX_LINES)
    with _open(path,application) as db:
        for key,(modified,number,items) in versions.items():
            _check(re.fullmatch(r'JKY-[0-9a-f]{64}',key) and start<=snap.date_time(modified)<=end)
            _check(number is None or snap._text(number)==number)
            old=db.execute('SELECT modified,digest FROM trades WHERE key=?',(key,)).fetchone()
            if old and old['modified']>modified:
                continue
            values=[]
            for item in items:
                _check(snap._checked_row(item)['order_no']==number)
                values.append((item['line_id'],key,json.dumps(item,ensure_ascii=False,separators=(',',':'),sort_keys=True)))
            signature=_digest(number, values)
            if old and old['modified']==modified:
                if old['digest']==signature:
                    continue
                _check(_metadata_upgrade(db, key, number, old['digest'], items))
            db.execute('DELETE FROM items WHERE key=?',(key,))
            db.execute('INSERT OR REPLACE INTO trades VALUES(?,?,?,?,?)',(key,number,modified,len(items),signature))
            db.executemany('INSERT INTO items VALUES(?,?,?)',values)
        _add_span(db,start,end,segment['observed_at'])


def read(path,query):
    _check(type(query) is dict and not set(query)-{'source','view','order_no','offset'})
    _check(query.get('source','jackyun')=='jackyun' and query.get('view','history')=='history')
    number=query.get('order_no')
    _check(type(number) is str and number==snap._text(number))
    offset=query.get('offset',0)
    _check(type(offset) in (str,int) and re.fullmatch('[0-9]{1,6}',str(offset)) and int(offset)<=snap.MAX_LINES)
    offset=int(offset)
    empty=dict(source='jackyun',view='history',state='unconfigured',order_no=number,offset=offset,
               start=None,end=None,observed_at=None,modified_at=None,gap_count=None,gaps=[],
               pending=False,match=None,total=None,limit=PAGE,next_offset=None,rows=[])
    if not path:
        return empty
    try:
        _check(not Path(path).is_symlink())
        if not Path(path).exists():
            return empty
        with _open(path) as db:
            spans=_ranges(db)
            job=db.execute('SELECT start,end FROM backfill').fetchone()
            if not spans and not job:
                return empty
            begin,end=(spans[0][0],spans[-1][1]) if spans else tuple(map(snap.date_time,job))
            pending=False
            if job:
                first,last=map(snap.date_time,job)
                _check(first<=last<=snap._now())
                pending=bool(_gaps(spans,first,last))
                begin,end=min(begin,first),max(end,last)
            gaps=_gaps(spans,begin,end)
            output=dict(empty,state='ready' if spans and snap._now()-spans[-1][1]<=snap.STALE_AFTER else 'stale',
                        start=_stamp(begin),end=_stamp(end),gap_count=len(gaps),pending=pending,
                        observed_at=_stamp(max(s[2] for s in spans)) if spans else None,
                        gaps=[dict(start=_stamp(a),end=_stamp(b)) for a,b in gaps[-8:]])
            hits=db.execute('SELECT key,modified,size FROM trades WHERE number=? LIMIT 2',(number,)).fetchall()
            if len(hits)!=1:
                return dict(output,match='ambiguous' if hits else 'missing')
            record=hits[0]
            _check(any(first<=snap.date_time(record['modified'])<=last for first,last,_ in spans))
            total=record['size']
            _check(type(total) is int and 0<=total<=snap.MAX_LINES)
            key=record['key']
            _check(db.execute('SELECT count(*) FROM items WHERE key=?',(key,)).fetchone()[0]==total)
            output['modified_at']=record['modified']
            if total==0:
                return dict(output,match='excluded')
            rows=[]
            for line_id,body in db.execute('SELECT line_id,body FROM items WHERE key=? ORDER BY line_id LIMIT ? OFFSET ?',
                                           (key,PAGE,offset)):
                row=snap._checked_row(json.loads(body))
                _check(row['line_id']==line_id and row['order_no']==number)
                rows.append(row)
            return dict(output,match='found',rows=rows,total=total,next_offset=offset+PAGE if offset+PAGE<total else None)
    except ERRORS:
        return dict(empty,state='error')


class _Oversize(Exception):
    pass


def backfill(path, application, fetch, start, end, max_calls):
    """Resume holes, newest first. Never hold a SQLite write lock during a network call."""
    first,last=map(snap.date_time,(start,end))
    _check(first<=last<=snap._now() and last-first<dt.timedelta(days=180))
    _check(type(max_calls) is int and 1<=max_calls<=MAX_CALLS)
    with _open(path,application) as db:
        previous=db.execute('SELECT start,end,width FROM backfill').fetchone()
        width=previous['width'] if previous and (previous['start'],previous['end'])==(start,end) else SEGMENT
        _check(type(width) is int and 1<=width<=SEGMENT)
        db.execute('DELETE FROM backfill')
        db.execute('INSERT INTO backfill VALUES (?,?,?)',(start,end,width))
    calls=0
    def limited(params):
        nonlocal calls
        if calls>=max_calls:
            raise _Oversize
        calls+=1
        payload=fetch(params)
        if params['pageIndex']==0 and type(payload) is dict and str(payload.get('code'))=='200':
            result=payload.get('result')
            data=result.get('data') if type(result) is dict else None
            if type(data) is dict and 'totalResults' in data and snap.whole(data['totalResults'])>200*max_calls:
                raise _Oversize
        return payload
    while True:
        with _open(path) as db:
            gaps=_gaps(_ranges(db),first,last)
        if not gaps or calls>=max_calls:
            return dict(state='pending' if gaps else 'complete',calls=calls,gaps=len(gaps))
        left,upper=gaps[-1]
        lower=max(left,upper-dt.timedelta(seconds=width-1))
        versions={}
        before=calls
        try:
            part=snap.collect(_stamp(lower),_stamp(upper),limited,page_size=200,archive=versions)
        except _Oversize:
            if calls<max_calls or not before:
                _check(upper>lower)
                width=max(1,int((upper-lower+SECOND).total_seconds())//2)
                with _open(path,application) as db:
                    db.execute('UPDATE backfill SET width=? WHERE start=? AND end=?',(width,start,end))
            continue
        record(path,application,part,versions)
        if calls-before<=max_calls//4:
            width=min(SEGMENT,width*2)


def run(args):
    expiry=snap.date_time(args.until)
    _check(snap._now()<=expiry)
    app=json.loads((Path(os.environ['CREDENTIALS_DIRECTORY'])/'app.json').read_text(encoding='utf-8'))
    def fetch(params):
        _check(snap._now()<=expiry)
        return api.call(snap.METHOD,params,app,timeout=45)
    print('history',backfill(args.history,app['app_key'],fetch,args.start,args.end,args.max_calls))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for arg in ('history','start','end','until'):
        parser.add_argument('--'+arg,required=True)
    parser.add_argument('--max-calls',required=True,type=int,choices=range(1,MAX_CALLS+1))
    try:
        run(parser.parse_args())
    except ERRORS:
        parser.exit(1,'历史采集未完成，保留已验证的区间，请核对范围和剩余额度。\n')
