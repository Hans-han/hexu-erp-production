"""Local administrator's bounded, read-only sales and cash summaries."""
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date
from functools import lru_cache
import json
from threading import Lock
from collections import OrderedDict
import os
from pathlib import Path
import sqlite3

import full_runtime
import order_snapshot as snap
import ads
import sales_adjustments
import sales_desk
from qa import jky_month, local_match, local_qc_reports, local_sales_attribution, local_wms, local_owner_review

DIMS = ('client', 'brand', 'owner', 'platform')
SAFE = 2**53-1
HISTORY_FILES = frozenset(('orders-partial.sqlite3','orders-six.sqlite3'))


def _day(value):
    if not value:
        return ''
    if date.fromisoformat(value).isoformat()!=value:
        raise ValueError('日期无效')
    return value


@contextmanager
def _ledger():
    name=os.getenv('ERP_DB')
    if not name or not Path(name).is_file():
        yield None
        return
    path=Path(name).absolute()
    local_match._file(path)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        yield db


def _with_source(src,columns,items):
    from itertools import islice
    items=iter(items)
    while True:
        batch=dict(islice(items,400))
        if not batch:return
        marks=','.join('?' for _ in batch)
        for row in src.execute('SELECT '+columns+' FROM main.lines WHERE line_id IN ('+marks+')',tuple(batch)):
            key=row['line_id']
            yield key,batch[key],dict(row)


def _booked(src, ledger, columns):
    if ledger is None:
        return {}
    matches={}
    records=ledger.execute('SELECT line_id,payload FROM ('+sales_adjustments.effective_sql()+')')
    for key,payload,row in _with_source(src,columns,records):
        record=json.loads(payload)
        if snap.source_matches(record['source'],row):
            matches[key]=(record,sales_desk._totals(record)['net'])
    return matches


def _group():
    return dict(orders=set(), qty=0, lines=0, gift=0, sale=0, missing=0, net=0, priced=0)


def _finish(group):
    result=dict(group,orders=len(group['orders']))
    for key in ('sale','net','qty','gift'):
        if abs(result[key])>SAFE:
            raise ValueError('超出可核算范围')
    if result['missing']==result['lines']:
        result['sale']=None
    if not result['priced']:
        result['net']=None
    return result


@lru_cache(maxsize=2)
def _source_rows(identity, columns, observed_day):
    """Cache immutable order tuples only. The mutable financial ledger is never cached."""
    cancelled=set()
    rows=tuple(_iter_source(identity,columns,observed_day,cancelled,True))
    return rows,len(cancelled)


def _iter_source(identity,columns,observed_day,cancelled,search):
    dates={}
    with closing(sqlite3.connect(identity[0].as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
        src.execute('PRAGMA trusted_schema=OFF')
        for row in src.execute(f"""SELECT line_id,order_no,substr(ordered_at,1,10),status,
            qty,sale_cents,gift,sku,goods_name,spec,source_client,source_brand,
            source_salesperson,source_platform,warehouse_name,platform_code,status_name
            FROM (SELECT {columns} FROM main.lines)"""):
            key,order,raw_day,status,qty,sale,gift,sku,name,spec,client,brand,owner,platform,warehouse,code,status_name=row
            if status in (*sales_desk.VOID,'4121') or status_name in ('已取消','取消中'):
                cancelled.add(order)
                continue
            if type(qty) is not int or qty<=0 or (sale is not None and type(sale) is not int):
                raise ValueError('销售快照数量或金额异常')
            if raw_day not in dates:
                try:
                    day=_day(raw_day)
                    dates[raw_day]=day if '2000-01-01'<=day<=observed_day else ''
                except (TypeError,ValueError):
                    dates[raw_day]=''
            state=(snap.STATUS_NAMES.get(status) if status in ('1010','1020') else status_name) or snap.STATUS_NAMES.get(status,status)
            yield (key,order,dates[raw_day],qty,sale,bool(gift),sku,name,spec,client,brand,owner,
                         platform or code,warehouse,state,' '.join((sku or '',name or '',spec or '')).casefold() if search else '')
    if local_wms._identity(identity[0])!=identity:
        raise ValueError('快照已更新，请重试')



# Store small serialized aggregates, never the underlying half-year row set.
# Authorization, snapshot and effective ledger validation run before each hit.
_aggregates=OrderedDict()
_aggregate_lock=Lock()


def _sales(db,meta,ledger,query,start,end,identity):
    by=query.get('by','client')
    if by not in (*DIMS,'sku','day','warehouse','status'):
        raise ValueError('维度无效')
    columns=snap.line_columns(meta['format'])
    approved=_booked(db,ledger,columns)
    verified_review={}
    for key,saved,row in _with_source(db,columns,local_owner_review.latest(ledger).items()):
        owner,state=local_owner_review.effective(row,approved.get(key,({},None))[0],saved,local_sales_attribution._label)
        if state=='reviewed': verified_review[key]=owner
    whole=os.getenv('ERP_LOCAL_EXPORT')=='1' and not start and not end
    if meta['size']<=60_000 or approved or verified_review:
        return _aggregate(meta,query,start,end,identity,by,columns,approved,verified_review,whole)
    key=(identity,tuple(sorted(query.items())),whole,columns)
    return _cached_result(key,identity,lambda:_aggregate(
        meta,query,start,end,identity,by,columns,approved,verified_review,whole))


def _cached_result(key,identity,build):
    with _aggregate_lock:
        cached=_aggregates.get(key)
    if cached is not None:
        return json.loads(cached)
    result=build()
    if len(result['rows'])<=5000:
        encoded=json.dumps(result,ensure_ascii=False,separators=(',',':')).encode()
        if len(encoded)<=1024*1024 and local_wms._identity(identity[0])==identity:
            with _aggregate_lock:
                _aggregates[key]=encoded
                while len(_aggregates)>4:
                    _aggregates.popitem(last=False)
    return result


def _aggregate(meta,query,start,end,identity,by,columns,approved,verified_review,whole):
    customer=lru_cache(maxsize=2048)(snap.customer_display_name)
    options={d:set() for d in DIMS}
    selected=tuple((k,v) for k,v in query.items() if k in DIMS and v)
    daily,groups=defaultdict(_group),defaultdict(_group)
    total,undated=_group(),_group()
    # Dated exports can include rows with unknown day. Keep them out of the daily trend.
    low=high=''
    text=query.get('q','').casefold().strip()
    if meta['size']<=60_000:
        source_rows,cancelled=_source_rows(identity,columns,meta['observed_at'][:10])
    else:
        cancelled=set()
        source_rows=_iter_source(identity,columns,meta['observed_at'][:10],cancelled,bool(text))
    @lru_cache(maxsize=4096)
    def dimensions(client,brand,owner,platform):
        labels=dict(client=customer(client) or '客户待核',brand=brand or '品牌待核',
                    owner=local_sales_attribution._label(owner,'未分配'),platform=platform or '平台待核')
        for dim in DIMS:options[dim].add(labels[dim])
        return labels
    for (key,order,day,qty,sale,gift,sku,name,spec,client,brand,owner,platform,
         warehouse,order_status,keyword) in source_rows:
        if key not in approved and key not in verified_review:
            labels=dimensions(client,brand,owner,platform)
            net=None
        else:
            record,net=approved.get(key,({},None))
            labels=dict(client=customer(record.get('client')) or customer(client) or '客户待核',brand=record.get('brand') or brand or '品牌待核',
                        owner=local_sales_attribution._label((record.get('attribution') or {}).get('owner'),owner,verified_review.get(key),'未分配'),
                        platform=record.get('platform') or platform or '平台待核')
            for dim in DIMS:
                options[dim].add(labels[dim])
        if day:
            if not low or day<low: low=day
            if day>high: high=day
        if selected and any(labels[k]!=v for k,v in selected):
            continue
        if text and text not in keyword:
            continue
        sinks=[undated] if not day else []
        if day and ((start and day<start) or (end and day>end)):
            continue
        if day or whole:
            if by=='sku':
                index=(name or '未提供品名',sku or '',spec or '')
            else:
                label=labels.get(by)
                if by=='day':label=day or '日期未提供'
                elif by=='status':label=order_status
                elif by=='warehouse':label=warehouse or '仓库待核'
                index=(label,'','')
            sinks.extend([groups[index],total])
            if day:sinks.append(daily[day])
        for bucket in sinks:
            bucket['orders'].add(order)
            bucket['qty']+=qty
            bucket['lines']+=1
            bucket['gift']+=qty if gift else 0
            bucket['sale']+=sale or 0
            bucket['missing']+=int(sale is None)
            bucket['net']+=net or 0
            bucket['priced']+=int(net is not None)
    if isinstance(cancelled,set):cancelled=len(cancelled)
    return dict(by=by,source=meta['observed_at'],whole_export=whole,
                first=meta['start'][:10] if whole else low,last=meta['end'][:10] if whole else high,
                excluded=meta['excluded'],cancelled=cancelled,undated=_finish(undated),
                options={k:sorted(v) for k,v in options.items()},total=_finish(total),
                days=[dict(day=k,**_finish(v)) for k,v in sorted(daily.items())],
                rows=[dict(label=k[0],sku=k[1],spec=k[2],**_finish(v)) for k,v in groups.items()])


def _cash(root,ledger,start,end):
    # Deposits used to settle a balance are internal transfers. The source
    # documents and cash ledger are independent and must never be summed.
    sources,_,_=local_match._evidence(root)
    result=[]
    if ledger is not None:
        rows=ledger.execute("""WITH postings(ref) AS (
             SELECT posting_ref FROM deposit_uses UNION SELECT posting_ref FROM deposit_adjustments
           ), movements(day,kind,cents) AS (
            SELECT paid_on,CASE WHEN r.ref IS NULL THEN '应收回款' ELSE '回款退回' END,
                   CASE WHEN r.ref IS NULL THEN amount ELSE -amount END
              FROM cd_proofs p LEFT JOIN cd_returns r ON r.ref=p.ref WHERE p.item<>'split'
            UNION ALL SELECT paid_on,CASE WHEN side='ar' THEN '分销收款' ELSE '分销付款' END,
                     CASE WHEN side='ar' THEN amount ELSE -amount END FROM tr_vouchers v
              WHERE NOT EXISTS (SELECT 1 FROM postings WHERE postings.ref=v.ref)
                AND NOT EXISTS (SELECT 1 FROM cd_proofs WHERE cd_proofs.ref=v.ref)
            UNION ALL SELECT received_on,'客户预收',amount FROM customer_deposits
            UNION ALL SELECT day,'退回预收',amount FROM deposit_adjustments WHERE use_ref IS NULL AND amount<0
            UNION ALL SELECT date,'广告垫付',-amount FROM ad_advances
            UNION ALL SELECT date,'垫付归还',amount FROM ad_repayments a
              WHERE NOT EXISTS (SELECT 1 FROM postings WHERE postings.ref=a.ref)
           ) SELECT day,kind,count(*),sum(max(cents,0)),sum(max(-cents,0))
             FROM movements WHERE day BETWEEN ? AND ? GROUP BY day,kind ORDER BY day DESC,kind""",
             (start or '0001-01-01',end or '9999-12-31'))
        result=[dict(day=_day(day),label=label,count=count,income=inc,expense=out) for day,label,count,inc,out in rows]
    if sum(r['income']+r['expense'] for r in result)>SAFE:
        raise ValueError('流水超出范围')
    # An advertising report shows consumption, never proof of bank payment.
    spend=[]
    spend_state='not_imported'
    try:
        files = ('ads.json','daily.json') if full_runtime.readable('ads.json') else ()
        for fname in files:
            if (root/fname).is_file():
                raw=local_qc_reports._private(root/fname,32*1024*1024)
                # Align with the active, read-only daily source, not the
                # cutoff of the early December sample workbook.
                feed=local_qc_reports._feed(raw,'2000-01-01',ads.today().isoformat())
                spend_state='ready'
                for day,rows in sorted(feed['days'].items()):
                    if (start and day<start) or (end and day>end):
                        continue
                    missing=sum(r['cost_cents'] is None for r in rows)
                    spend.append(dict(day=day,accounts=len(rows),
                        spend=None if missing else sum(r['cost_cents'] for r in rows),
                        missing=missing,review=sum(r['mismatch'] for r in rows)))
                break
    except (OSError,ValueError,KeyError,TypeError):
        spend=[]
        spend_state='error'
    return dict(ledger=ledger is not None,rows=result,sources=sources,spend=spend,spend_state=spend_state)



def _cash_order_coverage(identity):
    # Only this local half-year export carries a collected-day ledger. Null
    # means no verified coverage metadata; the cash report remains independent.
    if identity[0].name not in HISTORY_FILES:
        return None
    try:
        with closing(sqlite3.connect(identity[0].as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA query_only=ON')
            db.row_factory=sqlite3.Row
            meta,=db.execute('SELECT start,end,observed_at FROM snapshot').fetchall()
            coverage=local_wms._history_coverage(db,meta)
        if local_wms._identity(identity[0])!=identity:
            return None
        return dict(coverage,start=meta['start'],end=meta['end'],observed_at=meta['observed_at'])
    except (ValueError,TypeError,sqlite3.Error,OSError):
        return None


def _invoice_delivery(path, ledger, start, end, eligible, window):
    """Never combine another snapshot's ledger with the local admin preflight."""
    from qa import sendable_review
    if (ledger is None or Path(os.getenv('ERP_JKY_ORDERS_FILE','')).absolute()!=path
            or window['state'] in ('outside','uncollected')):
        return None
    try:
        marker=ledger.execute("SELECT value FROM erp_settings WHERE key='local_jky_ledger'").fetchone()
        if marker and marker[0]!='acceptance-v1':
            return None
        # A persisted local ledger lives next to its own snapshot. Temporary
        # acceptance ledgers are isolated by the workspace, outside this folder.
        folder=Path(os.environ['ERP_DB']).absolute().parent
        if folder.parent==path.parent and path.name in ('orders-partial.sqlite3','orders-export.sqlite3',
                                                        'orders-month.sqlite3','orders-recent.sqlite3'):
            if folder.name not in (path.stem+'-acceptance',path.stem+'-assistant-acceptance'):
                return None
        result=sendable_review.read(path,ledger,start,end)
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,OverflowError):
        # Keep immutable source checks available without claiming zero blockers.
        return None
    if result['total']!=eligible:
        raise ValueError('开票预检范围与原单不一致，请重新核对')
    return result


def report(root,orders,query):
    """Called by the authenticated local GET handler only."""
    if (not isinstance(query,dict) or set(query)-{'view','from','to','by','q','summary',*DIMS}
            or any(not isinstance(v,str) or not v.isprintable() or len(v)>240 for v in query.values())):
        raise ValueError('统计条件无效')
    identity=local_wms._identity(orders)
    if identity[0].parent!=Path(root).absolute():
        raise ValueError('账套范围不符')
    start,end=_day(query.get('from','')),_day(query.get('to',''))
    if start and end and end<start:
        raise ValueError('日期范围有误')
    with _ledger() as ledger:
        if query.get('view')=='cash':
            if set(query)-{'view','from','to'}:
                raise ValueError('资金筛选无效')
            return dict(_cash(Path(root),ledger,start,end), order_coverage=_cash_order_coverage(identity))
        view=query.get('view','sales')
        if view in ('cockpit','invoice_review') and (not start or not end or set(query)-{'view','from','to'} or os.getenv('ERP_LOCAL_CONTEXT')!='acceptance'):
            raise ValueError('仅本机经营看板可用')
        if view not in ('sales','attribution','cockpit','invoice_review') or (view=='attribution' and 'by' in query):
            raise ValueError('报表无效')
        compact=query.get('summary','')
        if 'summary' in query and (compact!='profit' or view!='attribution' or not start or not end
                or set(query)-{'view','summary','from','to'}):
            raise ValueError('毛利概览条件无效')
        with closing(sqlite3.connect(identity[0].as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA query_only=ON')
            meta,=db.execute('SELECT * FROM snapshot LIMIT 2').fetchall()
            coverage=None
            max_lines,max_orders=jky_month.MAX_LINES,jky_month.MAX_ORDERS
            if identity[0].name in HISTORY_FILES:
                coverage=local_wms._history_coverage(db,meta,include_days=True)
                max_lines,max_orders=600000,400000
            else:
                jky_month.month_window(meta['start'],meta['end'],meta['observed_at'])
            if (not 0<=meta['excluded']<=max_orders or not 0<=meta['size']<=max_lines
                    or db.execute('SELECT count(*) FROM lines').fetchone()[0]!=meta['size']):
                raise ValueError('销售快照行数不符')
            if view=='invoice_review':
                from qa import invoice_source_review, local_platform_after
                result=invoice_source_review.read(identity[0],start,end)
                window=local_sales_attribution.coverage_window(meta,start,end,coverage)
                delivery=_invoice_delivery(identity[0],ledger,start,end,result['eligible'],window)
                try:
                    refund_at=local_platform_after.read(identity[0].parent)[0]
                except (OSError,ValueError,TypeError,KeyError):
                    refund_at=None
                result.update(start=start,end=end,observed_at=meta['observed_at'],delivery=delivery,
                              platform_at=refund_at,checked=delivery['priced'] if delivery else None,
                              receipts=delivery['incoming']['registered'] if delivery else None)
            elif view=='cockpit':
                from qa.owner_cockpit import dashboard
                columns=snap.line_columns(meta['format'])
                result=dashboard(identity[0],db,meta,columns,start,end,coverage,
                                 _booked(db,ledger,columns),local_owner_review.latest(ledger))
            elif view=='attribution':
                columns=snap.line_columns(meta['format'])
                approved=_booked(db,ledger,columns)
                if compact:
                    result=local_sales_attribution.profit_summary(db,columns,meta,approved,start,end,coverage)
                else:
                    whole=os.getenv('ERP_LOCAL_EXPORT')=='1' and not start and not end
                    reviews=local_owner_review.latest(ledger)
                    choices=local_owner_review.choices(ledger)
                    evidence=local_sales_attribution.source_calibration.report_rows()
                    def summarize():
                        return local_sales_attribution.summarize(
                            db,columns,meta,approved,query,start,end,coverage,whole,
                            reviews,choices,evidence=evidence)
                    if approved or reviews or meta['size']<=60000:
                        result=summarize()
                    else:
                        # Cost proof and available owners can change independently
                        # of the order snapshot. Never reuse a different set.
                        key=(identity,tuple(sorted(query.items())),whole,columns,
                             tuple(choices),json.dumps(evidence,sort_keys=True))
                        result=_cached_result(key,identity,summarize)
            else:
                result=_sales(db,meta,ledger,query,start,end,identity)
                result['coverage_window']=local_sales_attribution.coverage_window(meta,start,end,coverage)
                result['coverage']=({k:v for k,v in coverage.items() if k!='collected_dates'} if coverage else None)
            if local_wms._identity(orders)!=identity:
                raise ValueError('快照已更新，请重试')
            return result
