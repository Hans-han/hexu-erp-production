"""Read-only fulfillment evidence from the same private acceptance workspace."""
from collections import Counter, defaultdict
from contextlib import closing
import sqlite3

import order_snapshot as snap
from qa import jky_month as month

HISTORY_FILE='orders-export.sqlite3'

def _headers(db,schema,orders=None):
    # Compare source business lines, not the differently generated technical
    # line IDs or a tracking number (which can appear on several orders).
    rows=defaultdict(lambda:(set(),set(),Counter(),set(),set()))
    where=''
    if orders is not None and any(
            not idx['partial'] and idx['name']=='by_number' for idx in db.execute('PRAGMA main.index_list(lines)')):
        # Read just the order numbers for which the archive has evidence.
        # The membership guard below still requires exact string equality.
        db.execute('CREATE TEMP TABLE archive_numbers(number TEXT PRIMARY KEY) WITHOUT ROWID')
        db.executemany('INSERT INTO archive_numbers VALUES(?)',((n,) for n in orders if n is not None))
        where=' WHERE order_no IN (SELECT number FROM temp.archive_numbers)'
    for order,when,status,web,sku,spec,qty,gift,client,warehouse in db.execute(f"""
            SELECT order_no,ordered_at,status,web_order_no,sku,spec,qty,gift,source_client,warehouse_code
            FROM {schema}.lines{where}"""):
        if orders is not None and order not in orders:
            continue
        days,states,goods,clients,warehouses=rows[order]
        days.add(when);states.add(status)
        goods[web,sku,spec,qty,gift]+=1
        if client:clients.add(client)
        if warehouse:warehouses.add(warehouse)
    if where:db.execute("DROP TABLE temp.archive_numbers")
    return rows

def _matches(new,old):
    days,states,goods,clients,warehouses=new
    previous_days,previous_states,previous_goods,previous_clients,previous_warehouses=old
    if (len(days)!=1 or days!=previous_days or len(states)!=1 or len(previous_states)!=1
            or not goods or goods!=previous_goods or any(not key[0] for key in goods)):
        return False
    if ((clients and previous_clients and clients!=previous_clients)
            or (warehouses and previous_warehouses and warehouses!=previous_warehouses)):
        return False
    # Never use a historical fulfillment status to contradict a newer
    # pre-shipping, cancellation or reopened order.
    now,then=next(iter(states)),next(iter(previous_states))
    return now==then or (then,now) in {('4130','6000'),('4130','9090'),('6000','9090')}

def _sanitize(raw,when,observed,columns):
    clean=[]
    for key in columns:
        v=raw.get(key,'')
        v=v.strip() if isinstance(v,str) else ''
        if not v or v=='0' or not v.isprintable():
            clean.append('')
        elif key.endswith('_at'):
            try:
                normalized=str(snap.date_time(v))
                clean.append(v if normalized==v and when<=v<=observed else '')
            except (ValueError,TypeError):
                clean.append('')
        else:
            clean.append(v)
    return clean

def restore(db,legacy,primary,columns):
    """Materialize only presentation evidence into the connection's memory."""
    if not legacy or primary['format']!=snap.FORMAT:
        return False
    path=legacy[0]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as archive:
        archive.row_factory=sqlite3.Row
        archive.execute('PRAGMA trusted_schema=OFF')
        meta,=archive.execute('SELECT format,start,end,observed_at,size,excluded FROM snapshot').fetchall()
        month.month_window(meta['start'],meta['end'],meta['observed_at'])
        if (meta['format']!=snap.FORMAT or meta['observed_at']>primary['observed_at']
                or not 0<=meta['size']<=month.MAX_LINES or not 0<=meta['excluded']<=month.MAX_ORDERS
                or archive.execute('SELECT count(*) FROM main.lines').fetchone()[0]!=meta['size']):
            return False
        if not archive.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='delivery'").fetchone():
            return False
        old=_headers(archive,'main')
        new=_headers(db,'main',{r[0] for r in archive.execute('SELECT order_no FROM main.delivery')})
        safe=('order_no',)+tuple(k for k in columns if k in {
            row['name'] for row in archive.execute('PRAGMA main.table_info(delivery)')})
        rows=[]
        seen=set()
        for d in archive.execute('SELECT '+','.join(safe)+' FROM main.delivery'):
            order=d['order_no']
            if order not in new:continue
            if order in seen:return False
            seen.add(order)
            if order not in old or not _matches(new[order],old[order]):
                rows.append((order,'identity_mismatch','',*('' for _ in columns)))
                continue
            when=next(iter(new[order][0]))
            if not isinstance(when,str) or not meta['start']<=when<=meta['end'] or not primary['start']<=when<=primary['end']:
                rows.append((order,'identity_mismatch','',*('' for _ in columns)))
                continue
            clean=_sanitize(dict(d),when,meta['observed_at'],columns)
            rows.append((order,'historical',meta['observed_at'],*clean))
    db.execute("CREATE TEMP TABLE recovered(order_no TEXT PRIMARY KEY,evidence TEXT,observed_at TEXT,"
                +','.join(k+' TEXT' for k in columns)+')')
    marks=','.join('?' for _ in range(len(columns)+3))
    db.executemany('INSERT INTO temp.recovered VALUES('+marks+')',rows)
    return True
