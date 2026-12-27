import full_runtime
"""Personal follow-ups for the local acceptance ledger. Never dispatch notifications."""
from contextlib import closing
from datetime import date
from pathlib import Path
import hashlib
import json
import os
import sqlite3

import invoice_meta
import invoice_need
import order_snapshot
import sales_desk
import sales_scope
import staff_modules
from qa import catalog_prices


def signature(row):
    return hashlib.sha256(invoice_need._identity(row).encode()).hexdigest()


def handle(db, who, method, data):
    from qa import sales_clients, sales_exceptions
    view=data.get('view') if method=='GET' else 'sales_follow'
    modules = staff_modules.selection(db,who) or []
    if (not full_runtime.available() or who['role'] != 'sales'
            or who.get('ad_scoped') or view not in modules):
        raise PermissionError
    scope = sales_scope.for_user(db,who,orders=True)
    if scope is None:
        raise PermissionError
    db.execute("""CREATE TABLE IF NOT EXISTS local_sales_follow(
        actor INTEGER, line TEXT, signature TEXT, revision INTEGER,
        due TEXT NOT NULL, note TEXT NOT NULL, done INTEGER NOT NULL,
        changed TEXT DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(actor,line,signature,revision))""")
    if method == 'POST':
        if not sales_desk._rights(who)['edit']:
            raise PermissionError
        key = sales_desk._id(data)
        with sales_scope.checked_lines(db,scope,method,data):
            row = sales_desk._sources([key])[key]['row']
            token = signature(row)
            if token != data.get('signature'):
                raise ValueError('原单已变化，请重新打开')
            due, note, done = data.get('due'), data.get('note'), data.get('done')
            if (not isinstance(due,str) or len(due)!=10 or not isinstance(note,str)
                    or not 1<=len(note.strip())<=180 or not note.isprintable() or type(done)!=bool):
                raise ValueError('请填写跟进日期和不超过 180 字的跟进事项')
            try:
                due = date.fromisoformat(due).isoformat()
            except ValueError:
                raise ValueError('请填写正确的跟进日期') from None
            args = (who['id'],key,token)
            revision = data.get('revision')
            if type(revision)!=int or revision<0 or (done and not revision):
                raise ValueError('请先保存跟进计划')
            saved = db.execute("""INSERT INTO local_sales_follow(actor,line,signature,revision,due,note,done)
                SELECT ?,?,?,?, ?,?,? WHERE ?=(SELECT coalesce(max(revision),0)
                FROM local_sales_follow WHERE actor=? AND line=? AND signature=?)""",
                (*args,revision+1,due,note.strip(),done,revision,*args))
            if saved.rowcount!=1:
                raise ValueError('跟进记录已更新，请重新打开')
            return dict(ok=True)
    if method!='GET':
        raise PermissionError
    stamp=sales_scope._stamp()
    path=Path(os.environ['ERP_JKY_ORDERS_FILE']).absolute()
    if data.get('history')=='1':
        if view not in sales_clients.VIEWS or not scope.pooled:raise PermissionError
        path=full_runtime.history()
        if not path:raise ValueError('历史快照未就绪')
    if path.is_symlink() or not path.is_file():
        raise ValueError('订单快照不可用')
    tasks={(k,t):dict(revision=v,due=d,note=n,done=bool(f)) for k,t,v,d,n,f in db.execute(
        'SELECT line,signature,revision,due,note,done FROM local_sales_follow WHERE actor=? ORDER BY revision',
        (who['id'],))}
    history=path.name in ('orders-partial.sqlite3','orders-six.sqlite3')
    refs=catalog_prices.read(path).get('lines',{}) if 'crosscheck' in modules and not history else {}
    period=None
    quote_rows=[]
    result=[]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
        src.row_factory=sqlite3.Row
        meta=src.execute('SELECT * FROM snapshot').fetchone()
        cols=order_snapshot.line_columns(meta['format'])
        if history:
            period=dict(src.execute('SELECT * FROM coverage').fetchone())
            period.update(start=meta['start'][:10],end=meta['end'][:10])
            period.pop('missing')
            # Excel lacks verified customer/channel IDs. Don't infer a purchase interval across it.
            if src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='imported_days'").fetchone():
                last_web=src.execute("SELECT date(max(day),'+1 day') FROM imported_days").fetchone()[0]
                if last_web:period['since']=max(period['since'],last_web)
            if period['quotes']:quote_rows=json.loads(src.execute('SELECT payload FROM offers').fetchone()[0])
            # Include locally reassigned lines even where the original seller differs.
            where=''
            params=()
            if not scope.pooled:
                where=' WHERE source_salesperson=?'
                params=(scope.owner,)
                if not scope.source_owner_only(db):
                    src.execute('CREATE TEMP TABLE assigned(id TEXT PRIMARY KEY)')
                    src.executemany('INSERT OR IGNORE INTO assigned VALUES(?)', db.execute('SELECT line_id FROM sd_lines'))
                    where+=' OR line_id IN (SELECT id FROM assigned)'
            cursor=src.execute('SELECT '+cols+',code,channel FROM lines JOIN crm USING(line_id)'+where+
                               ' ORDER BY ordered_at DESC,line_id',params)
        else:
            cursor=src.execute('SELECT '+cols+' FROM lines ORDER BY ordered_at DESC,line_id')
        while True:
            rows=[dict(r) for r in cursor.fetchmany(400)]
            if not rows:break
            allowed=set(scope.visible(db,rows))
            for row in rows:
                k=row['line_id']
                if k not in allowed:continue
                code=row.pop('code','')
                channel=row.pop('channel','')
                token=signature(row)
                item={field:row[field] for field in ('line_id','order_no','web_order_no','ordered_at','goods_name',
                     'spec','sku','qty','status','status_name','source_client','source_brand','gift')}
                item.update(signature=token,task=tasks.get((k,token)),variance=refs.get(k,{}).get('quoteState')=='价差',
                            void=row['status'] in sales_desk.VOID or row['status']=='4121')
                if view in sales_clients.VIEWS or (view == 'sales_follow' and 'crosscheck' in modules):
                    if history:item.update(api_code=code if code!='0' else '',api_channel=channel if channel!='0' else '')
                    item.update({field:row[field] for field in ('unit','barcode','source_sale_unit_cents')})
                result.append(item)
    if view=='sales_follow' and 'crosscheck' in modules:
        # Exact source-order evidence, and only after the sales visibility filter.
        # An unavailable quote feed is not a confirmed missing price.
        web_orders,web_quotes = sales_clients.source(path,result) if history and not quote_rows else (None,None)
        api_index=sales_clients.api_prices(quote_rows) if history and quote_rows else None
        for row in result:
            state=None if row['void'] else sales_exceptions.quote_state(row,refs,web_orders,web_quotes,api_index)
            row.update(quote_state=state,variance=state=='价差')
            for field in ('api_code','api_channel','unit','barcode','source_sale_unit_cents'):
                row.pop(field,None)
    version=db.execute('SELECT coalesce(max(id),0) FROM sd_changes').fetchone()[0]
    if history and view in sales_clients.VIEWS:
        assigned={k for k, in db.execute('SELECT line_id FROM sd_lines')}
        for row in result:
            row.update(client=row['source_client'],titles=[])
        # Historical rows are read-only. Never attach today's invoice data by line ID alone.
        pending=[] if full_runtime.enabled() else [r for r in result if r['line_id'] in assigned]
    else:pending=result
    for start in range(0,len(pending),50):
        batch=pending[start:start+50]
        items=invoice_meta.read(db,who,sales_desk._rights(who),dict(ids=json.dumps([r['line_id'] for r in batch])))
        index={x['line_id']:x for x in items['items']+items['unpriced']}
        for row in batch:
            x=index.get(row['line_id'],{})
            row.update(client=x.get('client') or row.get('source_client') or '',need=x.get('invoice_need','pending'),
                       stage=x.get('status','blocked'),invoice_token=x.get('invoice_token'),
                       editable=bool(x.get('invoice_token') and not x.get('need_lock') and not row['void'] and not row['gift']))
            if view in sales_clients.VIEWS:
                row['titles']=[t['title'] for t in x.get('titles',[]) if t.get('title')]
            else:row.pop('source_client',None)
    if view in sales_clients.VIEWS:
        report=sales_clients.project(db,who,view,path,result,modules,meta['observed_at'],period,quote_rows)
        if history and full_runtime.enabled():
            for customer in report['customers']:
                for item in customer['products']:item.pop('signature',None)
        if stamp!=sales_scope._stamp():raise ValueError('订单已更新，请重新打开')
        return report
    if stamp!=sales_scope._stamp():raise ValueError('订单已更新，请重新打开')
    return dict(rows=result,observed=meta['observed_at'],version=version)
