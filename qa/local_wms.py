import full_runtime
"""Read-only, order-level logistics projection for the isolated loopback workspace."""
from contextlib import contextmanager
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading

import order_snapshot as snap
from qa import jky_month as month, local_wms_history as history_source


# Exported text describes processing progress, not proof of audit or delivery.
_SOURCE = ('source_audit','source_logistics','source_dispatch')
_COLUMNS = ('carrier','tracking_no','stockout_no','shipped_at','picked_at','signed_at','audited_at') + _SOURCE
_LOCK = threading.RLock()
_active = None


def _identity(path):
    target = Path(path).absolute()
    known = os.getenv('ERP_JKY_ORDERS_FILE')
    if not full_runtime.available() or (known and target != Path(known).absolute() and target != full_runtime.history()):
        raise PermissionError('只限本地验收账套')
    return _private_file(target)


def _private_file(target):
    folder = target.parent.lstat()
    if not stat.S_ISDIR(folder.st_mode) or folder.st_uid!=os.geteuid() or folder.st_mode & 0o077:
        raise ValueError('物流快照目录必须私有')
    file = target.lstat()
    if (not stat.S_ISREG(file.st_mode) or file.st_nlink!=1 or file.st_uid!=os.geteuid()
            or file.st_mode & 0o077 or file.st_size<=0):
        raise ValueError('物流快照必须是独立私有文件')
    return target, file.st_dev, file.st_ino, file.st_size, file.st_mtime_ns, file.st_ctime_ns


def _legacy_identity(target):
    if target.name not in ('orders-partial.sqlite3','orders-six.sqlite3'):
        return None
    try:
        return _private_file(target.with_name(history_source.HISTORY_FILE))
    except (OSError,ValueError):
        # A missing or unsafe supplemental file never blocks the primary order snapshot.
        return None


def _filters(params):
    if not isinstance(params,dict) or set(params)-{'offset','limit','query','audit','logistics','warehouse','evidence'}:
        raise ValueError('物流筛选项无效')
    if any(not isinstance(v,str) or not v.isprintable() or len(v)>120 for v in params.values()):
        raise ValueError('物流筛选值无效')
    offset,limit=params.get('offset','0'),params.get('limit','50')
    if (not re.fullmatch('[0-9]{1,6}',offset) or int(offset)>month.MAX_ORDERS
            or not re.fullmatch('[0-9]{1,3}',limit) or not 1<=int(limit)<=100):
        raise ValueError('物流页码无效')
    terms,values=[],[]
    # Column names are fixed. Search text is literal, including percent and underscore.
    for name,key in (('audit','audit_status'),('logistics','logistics_status'),('warehouse','warehouse')):
        if params.get(name):
            terms.append(key+'=?')
            values.append(params[name])
    evidence=params.get('evidence','')
    if evidence not in ('','tracking'):
        raise ValueError('物流凭据筛选值无效')
    if evidence:
        terms.append("tracking_no<>''")
    q=params.get('query','').strip()
    if q:
        terms.append('instr(search_text,lower(?))>0')
        values.append(q)
    return int(offset),int(limit),snap._where(terms),values


# A completed sale, a tracking number, and an actual signature are distinct facts.
# Previous sales-only snapshots have no delivery table. Never infer an audit passed
# from an advanced order state, or a signature from shipment/completion.
_AUDIT = """CASE
    WHEN status='1010' THEN '待审核' WHEN status='1020' THEN '审核中'
    WHEN status='1050' THEN '待复核'
    WHEN audited_at<>'' THEN '已审核'
    WHEN status IN ('5010','5020','5030') THEN '已取消'
    ELSE '未提供' END"""
_LOGISTICS = """CASE
    WHEN status='4130' THEN '部分发货'
    WHEN signed_at<>'' THEN '已签收'
    WHEN status='6000' THEN '发货在途'
    WHEN picked_at<>'' THEN '已揽收'
    WHEN status='3010' THEN '虚拟发货'
    WHEN shipped_at<>'' THEN '已发货'
    WHEN status IN ('5010','5020','5030','4122') THEN '已取消'
    WHEN status='4121' THEN '取消中'
    WHEN status='4123' THEN '取消失败'
    WHEN status='4113' THEN '递交失败'
    WHEN status IN ('4040','4041','4110','4111','4112') THEN '待发货'
    WHEN tracking_no<>'' THEN '已有运单'
    WHEN stockout_no<>'' THEN '已有出库单'
    ELSE '未提供' END"""


def _history_coverage(db,meta,*,include_days=False):
    from qa import sales_period
    start,end=sales_period.valid(meta['start'],meta['end'],meta['observed_at'])
    recorded,expected,since,raw,archive=db.execute('SELECT days,expected,since,missing,archive FROM coverage').fetchone()
    all_days={str(start.date()+timedelta(days=i)) for i in range((end.date()-start.date()).days+1)}
    missing=json.loads(raw)
    if (type(missing)is not list or any(type(day)is not str or day not in all_days for day in missing)
        or len(missing)!=len(set(missing)) or expected!=len(all_days) or recorded!=expected-len(missing)
        or archive not in (0,1) or date.fromisoformat(since).isoformat()!=since):
        raise ValueError('历史快照采集范围无效')
    tail=end.date()+timedelta(days=1)
    for day in sorted(all_days,reverse=True):
        if day in missing:break
        tail=date.fromisoformat(day)
    if since!=str(tail):
        raise ValueError('连续订单日期无效')
    result=dict(days=recorded,expected=expected,since=since,archive=bool(archive))
    if include_days:result['collected_dates']=sorted(all_days-set(missing))
    return result


def _projection(db,*,history=False,legacy=None):
    meta,=db.execute('SELECT format,start,end,observed_at,size,excluded FROM main.snapshot').fetchall()
    if history:
        coverage=_history_coverage(db,meta)
        max_orders,max_lines=400000,600000
    else:
        month.month_window(meta['start'],meta['end'],meta['observed_at'])
        coverage=None
        max_orders,max_lines=month.MAX_ORDERS,month.MAX_LINES
    if (not 0<=meta['excluded']<=max_orders or not 0<=meta['size']<=max_lines
            or db.execute('SELECT count(*) FROM main.lines').fetchone()[0]!=meta['size']):
        raise ValueError('销售快照行数不符')
    columns=snap.line_columns(meta['format'])
    delivery=db.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='delivery'").fetchone()
    join=' LEFT JOIN main.delivery d ON d.order_no=g.order_no' if delivery else ''
    available={r['name'] for r in db.execute("PRAGMA main.table_info(delivery)")} if delivery else set()
    try:
        restored=history_source.restore(db,legacy,meta,_COLUMNS) if history and legacy else False
    except (ValueError,TypeError,sqlite3.Error):
        restored=False
    recovered_join=' LEFT JOIN temp.recovered r ON r.order_no=g.order_no' if restored else ''
    main_exists='d.order_no IS NOT NULL' if delivery else '0'
    provenance=("CASE WHEN "+main_exists+" THEN 'current'"+
        (" WHEN r.order_no IS NOT NULL THEN r.evidence" if restored else "")+" ELSE 'not_collected' END")
    stamp=("CASE WHEN "+main_exists+" THEN m.observed_at"+
        (" ELSE coalesce(r.observed_at,'')" if restored else " ELSE ''")+" END")
    fields=[]
    for key in _COLUMNS:
        value="''"
        if key in available:
            if key in _SOURCE:
                value=f"coalesce(d.{key},'')"
            elif key.endswith('_at'):
                value=f"""CASE WHEN d.{key}>='2000-01-01 00:00:00' AND d.{key}<=m.observed_at
                   AND datetime(d.{key},'+0 seconds')=d.{key} THEN d.{key} ELSE '' END"""
            else:
                value=f"coalesce(nullif(d.{key},'0'),'')"
        if restored:
            value=f"CASE WHEN {main_exists} THEN {value} ELSE coalesce(r.{key},'') END"
        fields.append(value+' AS '+key)
    # Project only the header and shipping fields once per immutable file. No
    # billing or recipient columns are copied. A multi-line order counts once.
    db.execute(f"""CREATE TEMP TABLE tasks AS
      WITH g AS (
        SELECT order_no,min(ordered_at) ordered_at,min(status) status,
          min(status_name) status_label,
          coalesce(group_concat(DISTINCT nullif(web_order_no,'')),'') web_order_no,
          coalesce(group_concat(DISTINCT nullif(source_client,'')),'') client,
          coalesce(nullif(min(warehouse_name),''),min(warehouse_code),'') warehouse,
          (min(ordered_at)<>max(ordered_at) OR min(status)<>max(status)) conflict
        FROM (SELECT {columns} FROM main.lines)
        GROUP BY order_no),
      h AS (SELECT g.*,{','.join(fields)},{provenance} logistics_evidence,{stamp} logistics_observed_at
        FROM g CROSS JOIN main.snapshot m {join}{recovered_join})
      SELECT h.*, {_AUDIT} audit_status, {_LOGISTICS} logistics_status,
        lower(order_no||char(10)||web_order_no||char(10)||client||char(10)||
              carrier||char(10)||tracking_no||char(10)||stockout_no) search_text FROM h""")
    db.execute('CREATE UNIQUE INDEX temp.task_id ON tasks(order_no)')
    db.execute('CREATE INDEX temp.task_sort ON tasks(ordered_at DESC,order_no)')
    total,conflict=db.execute('SELECT count(*),max(conflict) FROM tasks').fetchone()
    if total>max_orders or conflict:
        raise ValueError('销售订单范围或状态不一致')
    db.execute('PRAGMA query_only=ON')
    audits={'待审核':0,'审核中':0}
    audits.update(db.execute('SELECT audit_status,count(*) FROM tasks GROUP BY audit_status'))
    return dict(observed_at=meta['observed_at'],start=meta['start'],end=meta['end'],coverage=coverage,
                audit_counts=audits,
                tracking_known=db.execute("SELECT count(*) FROM tasks WHERE tracking_no<>''").fetchone()[0],
                tracking_unavailable=db.execute(
                    "SELECT count(*) FROM tasks WHERE trim(source_logistics)='未开通物流轨迹'").fetchone()[0],
                logistics_evidence_counts=dict(db.execute('SELECT logistics_evidence,count(*) FROM tasks GROUP BY logistics_evidence')),
                restored_tracking=db.execute("SELECT count(*) FROM tasks WHERE logistics_evidence='historical' AND tracking_no<>''").fetchone()[0],
                logistics_counts=dict(db.execute('SELECT logistics_status,count(*) FROM tasks GROUP BY logistics_status')),
                warehouses=[r[0] for r in db.execute("SELECT DISTINCT warehouse FROM tasks WHERE warehouse<>'' ORDER BY 1")]), columns, total


class _Index:
    def __init__(self,identity,legacy):
        self.identity=(identity,legacy)
        path=identity[0]
        db=sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True,check_same_thread=False)
        self.db=db
        try:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA temp_store=MEMORY')
            self.summary,self.columns,self.total=_projection(db,history=path.name in ('orders-partial.sqlite3','orders-six.sqlite3'),legacy=legacy)
            if _identity(path)!=identity or _legacy_identity(path)!=legacy:
                raise ValueError('销售快照已变更，请重试')
        except BaseException:
            db.close()
            raise


@contextmanager
def _open(path):
    # One bounded private projection. Always check authorization and file
    # identity before reusing it, including after an atomic snapshot replace.
    global _active
    with _LOCK:
        identity=_identity(path)
        legacy=_legacy_identity(identity[0])
        if _active is None or _active.identity!=(identity,legacy):
            if _active is not None:
                _active.db.close()
                _active=None
            _active=_Index(identity,legacy)
        yield _active


def read(path,params):
    """Call from an authenticated local administrator GET only."""
    offset,limit,clause,args=_filters(params)
    with _open(path) as index:
        db=index.db
        total=index.total if not clause else db.execute('SELECT count(*) FROM tasks'+clause,args).fetchone()[0]
        selected=db.execute('SELECT order_no,web_order_no,client,ordered_at,status,status_label,warehouse,'
            'audit_status,logistics_status,logistics_evidence,logistics_observed_at,'+','.join(_COLUMNS)+' FROM tasks'+clause+
            ' ORDER BY ordered_at DESC,order_no LIMIT ? OFFSET ?',(*args,limit,offset))
        orders={r['order_no']:dict(r,items=[]) for r in selected}
        if orders:
            marks=','.join('?' for _ in orders)
            rows=db.execute(f'SELECT {index.columns} FROM main.lines WHERE order_no IN ({marks}) ORDER BY order_no,line_id',
                            tuple(orders))
            for raw in rows:
                row=snap._checked_row(dict(raw))
                item={k:row[k] for k in ('line_id','sku','goods_name','spec','qty','unit','web_order_no')}
                orders[row['order_no']]['items'].append(item)
        for order in orders.values():
            order['status_label']=order['status_label'] or snap.STATUS_NAMES.get(order['status'],'')
            # The read source contains order headers and ordered quantities.
            # There is no verified bridge to the allocation ledger source ID.
            order['fulfillment']=dict(source='order_header_only',
                state='partial' if order['status']=='4130' else 'unverified',
                shipped_qty=None,pending_qty=None,restocked_qty=None)
        summary=index.summary
        return dict(state='stale' if snap._now()-snap.date_time(summary['end'])>snap.STALE_AFTER else 'ready',
                    observed_at=summary['observed_at'],start=summary['start'],end=summary['end'],
                    rows=list(orders.values()),total=total,offset=offset,limit=limit,
                    coverage=summary.get('coverage'),tracking_known=summary['tracking_known'],tracking_unavailable=summary['tracking_unavailable'],
                    audit_counts=dict(summary['audit_counts']),logistics_counts=dict(summary['logistics_counts']),
                    warehouses=list(summary['warehouses']),
                    logistics_evidence_counts=dict(summary['logistics_evidence_counts']),
                    restored_tracking=summary['restored_tracking'])


def decorate(path,rows,observed_at=None):
    """Decorate presentation copies only. Never add fields to the persisted source."""
    if not rows:
        return
    with _open(path) as index:
        if observed_at and index.summary['observed_at']!=observed_at:
            return
        historic=Path(path).name in ('orders-partial.sqlite3','orders-six.sqlite3')
        provenance=',logistics_evidence,logistics_observed_at' if historic else ''
        keys=('audit_status','logistics_status','carrier','tracking_no','shipped_at','signed_at')
        if historic:keys+=('logistics_evidence','logistics_observed_at')
        numbers=list({r['order_no'] for r in rows})
        lookup={}
        for start in range(0,len(numbers),400):
            batch=numbers[start:start+400]
            marks=','.join('?' for _ in batch)
            for row in index.db.execute('SELECT order_no,ordered_at,status,audit_status,logistics_status,carrier,tracking_no,shipped_at,signed_at'+provenance+' '
                    f'FROM tasks WHERE order_no IN ({marks})',batch):
                lookup[tuple(row[:3])]=row[3:]
        for row in rows:
            hit=lookup.get((row.get('order_no'),row.get('ordered_at'),row.get('status')))
            if hit:
                row.update(dict(zip(keys,hit)))



def export_outbound(path,start,end,keyword):
    """One row per observed order header; do not manufacture parcel or pick events."""
    _filters({'query':keyword} if keyword else {})
    terms=["(tracking_no<>'' OR stockout_no<>'' OR shipped_at<>'')"]
    values=[]
    if start:
        terms.append("substr(shipped_at,1,10)>=?")
        values.append(start)
    if end:
        terms.append("shipped_at<>'' AND substr(shipped_at,1,10)<=?")
        values.append(end)
    if keyword.strip():
        terms.append("instr(search_text,lower(?))>0")
        values.append(keyword.strip())
    with _open(path) as index:
        db=index.db
        rows=list(db.execute("SELECT order_no,web_order_no,stockout_no,warehouse,carrier,tracking_no,"
             "logistics_status,shipped_at,signed_at,CASE logistics_evidence WHEN 'historical' THEN '历史物流快照（身份核对）' WHEN 'current' THEN '当前订单快照' ELSE '未提供' END,logistics_observed_at FROM tasks WHERE " +' AND '.join(terms)+
            " ORDER BY shipped_at DESC,order_no LIMIT 20001",values))
        if len(rows)>20000:
            raise ValueError('出库与运单明细超过 20,000 单，请缩小发货日期范围')
        wanted={r[0]:[] for r in rows}
        if rows:
            for key,sku,qty in db.execute("SELECT order_no,sku,qty FROM main.lines ORDER BY order_no,line_id"):
                if key in wanted and len(wanted[key])<100:
                    wanted[key].append(f'{sku or "未提供"} × {qty}')
        return [(*r,'；'.join(wanted[r[0]])) for r in rows], index.summary['observed_at']
