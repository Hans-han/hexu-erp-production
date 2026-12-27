"""Private, read-only Jackyun after-sales evidence for the full ERP and local acceptance."""
from collections import defaultdict
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
import json
import os
import re
import sqlite3
import stat

import full_runtime
import order_snapshot as snap

FILE='platform-after-sales.json'
FORMAT='jackyun.platform-aftersales.v1'
METHOD='omsapi-business.refund.listRefund'
IDENTITY=('source_shop_key','order_no','web_order_no','web_sub_order_no')
STATES={'pending':'平台售后处理中','closed_without_refund':'平台售后关闭（无退款）',
        'refund_reported':'平台报告退款（待财务核对）','unknown':'平台状态待核对'}


def _uniq(pairs):
    output={}
    for key,value in pairs:
        if key in output:
            raise ValueError('平台售后字段重复')
        output[key]=value
    return output


def _id(value):
    if type(value) is not str or not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}',value):
        raise ValueError('售后单号或原单标识无效')
    return value


def _refs(obj):
    result=tuple(_id(obj[k]) for k in IDENTITY)
    if not re.fullmatch(r'JKY-[a-f0-9]{64}',result[0]):
        raise ValueError('售后店铺缺少已核实的稳定标识')
    return result


@lru_cache(maxsize=3)
def _decode(path, fingerprint):
    with open(path,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW|os.O_NONBLOCK)) as f:
        before=os.fstat(f.fileno())
        actual=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_uid!=os.geteuid() or
            before.st_mode&0o077 or not 0<before.st_size<=16*1024*1024 or actual(before)!=fingerprint):
            raise ValueError('平台售后档案不可读或不够私有')
        raw=f.read(16*1024*1024+1)
        if len(raw)!=before.st_size or actual(os.fstat(f.fileno()))!=fingerprint:
            raise ValueError('平台售后档案读取时发生变更')
    doc=json.loads(raw,object_pairs_hook=_uniq)
    if (type(doc) is not dict or set(doc)!={'format','method','observed_at','rows','verified_orders'} or
        doc['format']!=FORMAT or doc['method']!=METHOD or type(doc['rows']) is not list or len(doc['rows'])>50000):
        raise ValueError('不支持的平台售后来源格式')
    stamp=snap.date_time(doc['observed_at'])
    if stamp.year<2000 or stamp>snap._now():
        raise ValueError('平台售后时间无效')
    checked=doc['verified_orders']
    if type(checked) is not list or len(checked)>50000:
        raise ValueError('平台售后整单核验范围无效')
    verified=set()
    for order in checked:
        if type(order) is not dict or set(order)!=set(IDENTITY[:3]):
            raise ValueError('平台售后整单核验标识缺失')
        refs=_refs(dict(order,web_sub_order_no='scope'))[:3]
        if refs in verified:
            raise ValueError('平台售后整单核验重复')
        verified.add(refs)
    cases=defaultdict(list)
    orders=defaultdict(dict)
    seen=set()
    for obj in doc['rows']:
        if type(obj) is not dict or set(obj)!=set(IDENTITY)|{'case_id','state','observed_day','refund_cents'}:
            raise ValueError('平台售后档案不是最小字段集')
        refs=_refs(obj)
        case_id=_id(obj['case_id'])
        state=obj['state']
        day=obj['observed_day']
        try:
            day_dt=snap.date_time(day+' 00:00:00')
        except (TypeError,ValueError):
            raise ValueError('售后日期无效') from None
        cents=obj['refund_cents']
        key=(refs[0],case_id)
        if (key in seen or state not in STATES or day_dt.year<2000 or day_dt>stamp
                or cents is not None and (type(cents) is not int or not 0<=cents<=999999999999)
                or state=='closed_without_refund' and cents not in (0,None)):
            raise ValueError('平台售后重复、状态或金额无效')
        seen.add(key)
        cases[refs].append(dict(case_id=case_id,status=STATES[state],state=state,day=day,refund=cents))
        orders[(refs[0],refs[2])][refs]=cases[refs]
    return doc['observed_at'],dict(cases),frozenset(verified),dict(orders)


def read(root):
    # The collector can keep evidence outside the suite mirror. Never fall back
    # to a different archive if the explicitly configured feed disappears.
    configured=os.getenv('ERP_JKY_PLATFORM_AFTER_FILE') if full_runtime.enabled() else None
    path=Path(configured) if configured is not None else Path(root)/FILE
    if configured is not None and not path.is_absolute():
        raise ValueError('平台售后档案路径必须是绝对路径')
    try:
        st=path.lstat()
    except FileNotFoundError:
        return None,{},frozenset(),{}
    return _decode(path,(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns))


def _candidates(index, cases):
    owners=defaultdict(list)
    try:
        db=index.db
        order_nos=sorted({ident[1] for ident in cases})
        for offset in range(0,len(order_nos),200):
            batch=order_nos[offset:offset+200]
            marks=','.join('?' for _ in batch)
            for r in db.execute('SELECT line_id, sku, goods_name,'+','.join(IDENTITY)+
                    f' FROM (SELECT {index.columns} FROM main.lines) WHERE order_no IN ({marks})',batch):
                row=dict(r)
                refs=tuple(row.get(k,'') for k in IDENTITY)
                if refs in cases:
                    owners[refs].append(row)
    except AttributeError:
        raise ValueError('缺少可验证的销售快照') from None
    return {refs:rows[0] for refs,rows in owners.items() if len(rows)==1}


def projects(root,index):
    stamp,cases,verified,_=read(root)
    if not cases:
        return stamp,[],{},verified
    owners=_candidates(index,cases)
    tickets=[]
    matched={}
    for refs,rows in cases.items():
        sale=owners.get(refs)
        if sale:
            matched[sale['line_id']]=rows
        for case in rows:
            tickets.append(dict(case, source='jackyun_platform', warehouses=[],
                key='platform:'+refs[0]+':'+case['case_id'],
                match='已关联' if sale else '关联待核对',
                order_no=refs[1],web_order_no=refs[2],web_sub_order_no=refs[3],
                sku=sale['sku'] if sale else '',goods_name=sale['goods_name'] if sale else '',
                kind='平台售后',qty=None,line_id=sale['line_id'] if sale else None))
    return stamp,tickets,matched,verified


def order_evidence(row, root, index):
    """Share the same scoped lookup, identity and effective state with the invoice guard."""
    refs=tuple(row.get(k,'') for k in IDENTITY)
    if not any(refs[i] for i in (0,2,3)):
        return None,''
    try:
        stamp,_,verified,by_shop_order=read(root)
        if not stamp:
            return dict(state='not_connected',observed_at=None,cases=[]),(
                '平台售后未同步，不能用未确认的净额申请或交接开票')
        possible=by_shop_order.get((refs[0],refs[2]),{})
        # Restrict the indexed archive read to this shop and platform main order,
        # then batch-check exact source identities (including split ERP orders).
        owners=_candidates(index,{**possible,refs:None}) if possible or all(refs) else {}
        known=refs in owners and owners[refs]['line_id']==row.get('line_id')
        linked=list(possible.get(refs,())) if known else []
        issues=sum(k not in owners or any(c['state']!='closed_without_refund' for c in v)
                   for k,v in possible.items())
        if issues or all(refs) and not known:
            state='needs_review'
            hold='平台售后退款状态或原单关联待核，不能申请或交接开票'
        elif not all(refs) or refs[:3] not in verified or snap._now()-snap.date_time(stamp)>timedelta(hours=6):
            state='not_verified'
            hold='平台售后整单范围未确认或已过期，不能申请或交接开票'
        else:
            state='closed_without_refund' if linked else 'checked'
            hold=''
        return dict(state=state,observed_at=stamp,cases=linked,related_issue_lines=issues),hold
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        return dict(state='not_verified',observed_at=None,cases=[]),'平台售后档案无法验证，请先核实净额'


def invoice_hold(row):
    """Require the same evidence on reads and writes for platform orders."""
    if not full_runtime.available():
        return ''
    keys=('source_shop_key','web_order_no','web_sub_order_no')
    if not row.get('line_id') and not any(row.get(k) for k in keys):
        return ''
    orders=os.environ.get('ERP_JKY_ORDERS_FILE')
    from qa import local_wms as wms
    try:
        if not orders:
            return '平台售后未同步，不能用未确认的净额申请或交接开票'
        root=Path(orders).absolute().parent
        complete=all(row.get(k) for k in keys)
        if complete and not read(root)[0]:
            return '平台售后未同步，不能用未确认的净额申请或交接开票'
        with wms._open(orders) as index:
            if not complete:
                # Older ledger rows can predate platform IDs. Only enrich an
                # unchanged source line, never transfer evidence across orders.
                live=index.db.execute(f'SELECT {index.columns} FROM main.lines WHERE line_id=?',
                                      (row.get('line_id'),)).fetchone()
                if live is None or not snap.source_matches(row,dict(live)):
                    return '原单关联待核，不能申请或交接开票'
                row=dict(live)
            return order_evidence(row,root,index)[1]
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        return '平台售后档案无法验证，请先核实净额'
