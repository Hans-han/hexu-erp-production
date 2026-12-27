"""Build a separate private sales snapshot, never replace the one-month ledger."""
from contextlib import contextmanager,closing
from unittest.mock import patch
import datetime as dt, json, os, sqlite3, tempfile
from qa.half_sales import window,CACHE,ROOT,snap

NAME='orders-six.sqlite3'
def valid(start,end,observed):
    lo,hi,at=map(snap.date_time,(start,end,observed))
    if not lo<=hi<=at<=snap._now() or (hi-lo).days>184:
        raise ValueError('本地半年快照范围无效')
    return lo,hi

@contextmanager
def scope():
    with patch.multiple(snap,_window=valid,MAX_LINES=600000,MAX_ORDERS=400000):
        yield

def publish(partial=False,period=None):
    first,last=period or window(snap._now().date())
    days=[first+dt.timedelta(days=i) for i in range((last-first).days+1)]
    paths=[CACHE/(str(d)+'-1.json') for d in days]
    api_paths=paths
    paths=[p if p.is_file() else CACHE/(str(d)+'-web.json') for d,p in zip(days,api_paths)]
    missing=[str(d) for d,p in zip(days,paths) if not p.is_file()]
    if len(missing)==len(paths) or (missing and not partial):raise ValueError('仍缺 %s 天'%len(missing))
    # A gap invalidates interval estimates across it. Restrict predictions to the latest uninterrupted run.
    since=last+dt.timedelta(days=1)
    for d,p in reversed(list(zip(days,paths))):
        if not p.is_file():break
        since=d
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp,scope():
        work=os.path.join(tmp,NAME)
        report=dict(start=str(first)+' 00:00:00',end=str(last)+' 23:59:59',observed_at=str(snap._now()),rows=[])
        snap.publish(work,report)
        count=0
        with closing(sqlite3.connect(work)) as db,db:
            db.execute('CREATE TABLE crm(line_id TEXT PRIMARY KEY,code TEXT,channel TEXT)')
            db.execute('CREATE TABLE coverage(days INTEGER,expected INTEGER,since TEXT,missing TEXT,archive INTEGER,quotes TEXT)')
            db.execute('CREATE TABLE imported_days(day TEXT PRIMARY KEY, observed TEXT, digest TEXT)')
            db.execute('CREATE TABLE delivery(order_no TEXT PRIMARY KEY, carrier TEXT, tracking_no TEXT, stockout_no TEXT, shipped_at TEXT, picked_at TEXT, signed_at TEXT, audited_at TEXT, company TEXT, due_cents INTEGER, source_audit TEXT, source_logistics TEXT, source_dispatch TEXT, evidence_at TEXT)')
            db.execute('CREATE TABLE import_issues(order_no TEXT,web_order_no TEXT,ordered_at TEXT,status TEXT,sku TEXT,goods_name TEXT,qty TEXT,amount TEXT,due TEXT)')
            seen_orders=set()
            for d,p in zip(days,paths):
                if not p.is_file():continue
                if p.is_symlink() or p.stat().st_mode&0o077:raise ValueError('快照权限错误')
                part=json.loads(p.read_text())
                rows=part['rows']
                if part['start']!=str(d)+' 00:00:00' or part['end']!=str(d)+' 23:59:59' or part['mode']!=1 or any(r['ordered_at'][:10]!=str(d) for r in rows):raise ValueError('日期不符')
                ids={r['order_no'] for r in rows}
                if ids & seen_orders:raise ValueError('跨日期重复订单，停止替换快照')
                seen_orders.update(ids)
                web=p.name.endswith('-web.json')
                if web:
                    db.execute('INSERT INTO imported_days VALUES(?,?,?)',(str(d),part['observed'],part['digest']))
                    issues=part.get('issues',[])
                    bad={r['order_no'] for r in issues}
                    if bad & seen_orders or any(r['ordered_at'][:10]!=str(d) for r in issues):
                        raise ValueError('异常单跨期或重复')
                    seen_orders.update(bad)
                    db.executemany('INSERT INTO import_issues VALUES(:order_no,:web_order_no,:ordered_at,:status,:sku,:goods_name,:qty,:amount,:due)',issues)
                    for r in rows:r.update(customer_code='',channel_id='')
                if 'deliveries' in part:
                    if {i['order_no'] for i in part['deliveries']}!=ids:raise ValueError('订单与表头不符')
                    for i in part['deliveries']:
                        header=dict(source_audit='',source_logistics='',source_dispatch='',evidence_at=part.get('observed',''))
                        header.update(i)
                        db.execute('INSERT INTO delivery VALUES(:order_no,:carrier,:tracking_no,:stockout_no,:shipped_at,:picked_at,:signed_at,:audited_at,:company,:due_cents,:source_audit,:source_logistics,:source_dispatch,:evidence_at)',header)
                db.executemany('INSERT INTO crm VALUES(?,?,?)',[(r['line_id'],r.pop('customer_code'),r.pop('channel_id')) for r in rows])
                db.executemany('INSERT INTO lines VALUES ('+','.join('?' for k in (*snap.COLUMNS,'words'))+')',snap._values(rows))
                count+=len(rows)
            archive=CACHE/'archive.api'
            checks=json.loads(archive.read_text())['checks'] if archive.is_file() else []
            complete=bool(checks and checks[0][0][:10]==str(first) and checks[-1][1][:10]==str(last))
            if complete:
                for start,end,present in checks:
                    if not present:continue
                    for d in days:
                        if not start[:10]<=str(d)<=end[:10]:continue
                        archive_file=CACHE/(str(d)+'-2.json')
                        if archive_file.is_symlink() or archive_file.stat().st_mode&0o077:raise ValueError('归档权限错误')
                        part=json.loads(archive_file.read_text())
                        if part['mode']!=2 or part['start'][:10]!=str(d):raise ValueError('归档日期不符')
                        for r in part['rows']:
                            if not report['start']<=r['ordered_at']<=report['end']:continue
                            if db.execute('SELECT 1 FROM crm WHERE line_id=?',(r['line_id'],)).fetchone():continue
                            db.execute('INSERT INTO crm VALUES(?,?,?)',(r['line_id'],r.pop('customer_code'),r.pop('channel_id')))
                            db.executemany('INSERT INTO lines VALUES ('+','.join('?' for k in (*snap.COLUMNS,'words'))+')',snap._values([r]))
                            count+=1
            if count>snap.MAX_LINES:raise ValueError('超出明细上限')
            db.execute('CREATE INDEX by_owner ON lines(source_salesperson,ordered_at DESC,line_id)')
            db.execute('CREATE INDEX by_number ON lines(order_no)')
            db.execute('UPDATE snapshot SET size=?',(count,))
            q=CACHE/'quotes.api'
            doc=json.loads(q.read_text()) if q.is_file() and not q.is_symlink() else {}
            db.execute('CREATE TABLE offers(payload TEXT)')
            if doc:db.execute('INSERT INTO offers VALUES(?)',(json.dumps(doc['rows']),))
            db.execute('INSERT INTO coverage VALUES(?,?,?,?,?,?)',(len(days)-len(missing),len(days),str(since),json.dumps(missing),complete,doc.get('observed','')))
            print('days',len(days)-len(missing),'since',since,'orders,lines,assigned',db.execute("select count(distinct order_no),count(*),sum(source_salesperson!='') from lines").fetchone(),flush=True)
        # Acceptance can keep reading the same path as more complete days arrive.
        os.replace(work,ROOT/'orders-partial.sqlite3')
        return not missing
if __name__=='__main__':
    publish(True)
