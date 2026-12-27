"""Verify a local, append-only history copy. No data source or credentials are changed."""
from contextlib import closing
from datetime import date,timedelta
import json
import sqlite3

import order_snapshot as snap
from qa import invoice_web_screen as screen,real_finance_evidence as evidence
from jky_local_catalog import store


def totals(db,start,end):
    """Header-level amounts appear once per order. Never substitute them for product sales."""
    result=dict(db.execute("""WITH orders AS (
      SELECT order_no,count(*) n,count(sale_cents) known,sum(sale_cents) amount,
             sum(CASE WHEN status='9090' AND gift=0 THEN 1 ELSE 0 END) completed_goods,
             sum(CASE WHEN status='9090' AND gift=0 THEN sale_cents END) completed_cents
      FROM lines WHERE ordered_at>=? AND ordered_at<? GROUP BY order_no)
      SELECT count(*) orders,coalesce(sum(n),0) lines,coalesce(sum(n-known),0) missing_sales,
           sum(amount) known_sales_cents,sum(d.due_cents) known_due_cents,
           count(*)-count(d.due_cents) missing_due,coalesce(sum(completed_goods),0) completed_goods,
           sum(completed_cents) known_completed_cents
      FROM orders LEFT JOIN delivery d USING(order_no)""",(str(start),str(end+timedelta(days=1)))).fetchone())
    result['start'],result['end']=str(start),str(end)
    return result


def windows(base,target,day):
    """Check both slices and the day entering / leaving the rolling 30-day comparison."""
    first=day-timedelta(days=30)
    last=day-timedelta(days=1)
    with closing(sqlite3.connect(base.as_uri()+'?mode=ro&immutable=1',uri=True)) as src, \
         closing(sqlite3.connect(target.as_uri()+'?mode=ro&immutable=1',uri=True)) as dst:
        for db in (src,dst):
            db.execute('PRAGMA trusted_schema=OFF')
            db.row_factory=sqlite3.Row
        old=totals(src,first,last)
        if old!=totals(dst,first,last):
            raise ValueError('既有账期的订单或金额发生变化')
        moved=totals(dst,first+timedelta(days=1),day)
        added=totals(dst,day,day)
        removed=totals(src,first,first)
        start,end=dst.execute('SELECT start,end FROM snapshot').fetchone()
        dates=set(snap.history_coverage(dst,snap.date_time(start),snap.date_time(end),include_days=True)['collected_dates'])
        for period in (old,moved,added,removed):
            period['covered_days']=sum(period['start']<=d<=period['end'] for d in dates)
        for key in ('orders','lines','missing_sales','known_sales_cents','missing_due','known_due_cents',
                    'completed_goods','known_completed_cents'):
            if (moved[key] or 0)!=(old[key] or 0)+(added[key] or 0)-(removed[key] or 0):
                raise ValueError('滚动账期核对不符，暂存中止')
        return dict(previous=old,rolling=moved,added=added,removed=removed)


def carry_screen(base,target,day,part):
    """Only old, positively matched refund warnings are portable, never a proof of absence.

    The XLSX parser can identify new cases only through a sale in quote-web.json. Its
    uniqueness test additionally considers lines sharing a previous web order. If
    either set overlaps the increment, require fresh original exports instead.
    """
    file=target.with_name(screen.FILE)
    if not file.exists():
        return 'missing'
    try:
        doc=evidence._json(file)
        if doc['version']!=1 or doc['bound']!=screen._bound(base) or len(doc['matches'])>50000:
            return 'invalid'
        quote=target.with_name('quote-web.json')
        if quote.stat().st_size>=64000000:
            return 'invalid'
        codes={r['order_no'] for r in (*part['rows'],*part['issues'])}
        if any(row['订单编号'] in codes for row in json.loads(quote.read_bytes())['orders']):
            return 'overlap'
        keys={k for case in doc['matches'] for k in case['lines']}
        with closing(sqlite3.connect(base.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            rows=db.execute("""SELECT line_id,order_no,web_order_no,goods_name,ordered_at FROM lines
                                WHERE line_id IN (SELECT value FROM json_each(?))""",(json.dumps(sorted(keys)),)).fetchall()
        if len(rows)!=len(keys):
            return 'invalid'
        screen._project(doc,rows)
        previous={r['web_order_no'] for r in rows}
        if any(not web for web in previous) or any(r['web_order_no'] in previous for r in (*part['rows'],*part['issues'])):
            return 'overlap'
        cutoff=date.fromisoformat(doc.get('order_through',str(day-timedelta(days=1))))
        if cutoff>=day or any(r['ordered_at'][:10]>str(cutoff) for r in rows):
            return 'invalid'
        doc.update(bound=screen._bound(target),order_through=str(cutoff))
    except (ValueError,KeyError,OSError,TypeError,RecursionError,OverflowError):
        return 'invalid'
    store(target.parent,screen.FILE,doc)
    return 'previous_only'
