"""On-demand, local administrator counters for in-transit price checks.

Equal numbers are not a tax confirmation or a price approval. A confirmed
invoice, order, quote, customer or inventory mutation is never produced here.
"""
from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock

import order_snapshot as snap
from qa import customer_price_book as book, invoice_source_review as source
from qa import local_stats, local_wms, order_actions, real_finance_evidence as evidence, sales_clients

_LOCK = Lock()
_TRANSIT = '6000'
_REASONS = {
    'difference':'订单单价与有效报价不一致，请核对价格和含税口径',
    'identity':'双单号、商品行、订单状态或独立来源未核齐',
    'product_or_order':'商品档案、规格、单位或原单金额待核对',
    'channel':'销售渠道与有效报价不一致',
    'variant_or_overlap':'规格、条码、单位未对齐或有效报价不唯一',
    'tax_or_currency':'含税口径或币种不一致',
    'invalid_price':'报价缺失、为零或精度异常',
    'cross_check':'客户、渠道或同日价格记录存在冲突',
}


def _period(db):
    meta, = db.execute('SELECT * FROM snapshot LIMIT 2')
    coverage = snap.coverage_info(db, meta)
    first = snap.date_time(meta['start'])
    last = snap.date_time(coverage['coverage_end'])
    evidence.require(first <= last <= snap.date_time(meta['observed_at']) <= snap._now()
                     and 0 <= meta['size'] <= 600000, 'invalid period')
    start = max(first.date(), last.date()-timedelta(days=29))
    if coverage['coverage_state'] != 'window':
        days = snap.history_coverage(db, first, snap.date_time(meta['end']), include_days=True)
        evidence.require(sum(str(start)<=d<=str(last.date()) for d in days['collected_dates']) ==
                         (last.date()-start).days+1, 'missing sales dates')
    return str(start), str(last.date()), coverage


def _active(offers):
    """Only dated effective rows can enter this comparison. End times are exclusive."""
    result = defaultdict(list)
    sheets = {}
    for key, options in offers.items():
        for q in options:
            if q['状态'] != '已生效' or q['作废时间'] or q['货品状态'] != '未修改':
                continue
            evidence.require(book._id(q['客户报价单号']) and all(map(book._id,key)), 'quote identity')
            start, end = q['有效时间（起）'], q['有效时间（止）']
            header = key[0], start, end, q['销售渠道']
            evidence.require(sheets.setdefault(q['客户报价单号'],header)==header,'conflicting quotation')
            if not start:
                continue
            if end:
                evidence.require(snap.date_time(start)<snap.date_time(end), 'quote interval')
            else:
                snap.date_time(start)
            result[key].append(q)
    return result, len(sheets)


def _orders(path, refs, active):
    """Count every eligible line. Load details only for orders with a quoted customer."""
    customers = {client for client, _ in active}
    numbers = {r['订单编号'] for group in refs.lines.values() for r in group if r['客户编号'] in customers}
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        start, end, coverage = _period(db)
        predicate = 'l.status=? AND l.gift=0 AND l.ordered_at>=? AND l.ordered_at<=?'
        params = (_TRANSIT,start,coverage['coverage_end'])
        eligible = db.execute('SELECT count(*) FROM lines l WHERE '+predicate,params).fetchone()[0]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='crm'").fetchone():
            numbers.update(r[0] for r in db.execute(
                'SELECT l.order_no FROM lines l JOIN crm c USING(line_id) WHERE '+predicate+
                ' AND c.code IN (SELECT value FROM json_each(?))', (*params,json.dumps(sorted(customers)))))
    _, rows = book._read(path,'l.order_no IN (SELECT value FROM json_each(?))',
                          (json.dumps(sorted(numbers)),)) if numbers else (None,[])
    return start,end,coverage,eligible,rows


def _unpaired(rows, refs):
    # Compare the entire non-gift multiset for each internal order. A missing
    # sibling or split order must not be "fixed" by a different web-order line.
    originals = defaultdict(Counter)
    exports = defaultdict(Counter)
    headers = defaultdict(set)
    for r in rows:
        no = r['order_no']
        headers[no].add((r['web_order_no'],r['ordered_at'],r['status']))
        if r['gift'] != 1:
            originals[no][source._key(r)] += 1
    for key, rows in refs.lines.items():
        if key[0] in originals:
            exports[key[0]][key] += len(rows)
    return {no for no, lines in originals.items() if lines != exports[no] or len(headers[no])!=1
            or any(n!=1 for n in lines.values())}


def _tax(row, quote):
    """The usual projection omits both tax flags, so only compare nominal amounts."""
    confirmed = True
    for doc in (row, quote):
        if any(doc[k] not in ('CNY','人民币') for k in ('币种','currencyCode') if doc.get(k)):
            return 'conflict'
        flags = [doc[k] for k in ('是否含税','含税','tax_included') if doc.get(k) not in (None,'')]
        if any(flag is not True and flag not in ('是','含税') for flag in flags):
            return 'conflict'
        confirmed = confirmed and bool(flags)
    return 'verified' if confirmed else 'pending'


def _compare(row, options, refs, valid, repeats, unpaired):
    linked = refs.lines.get(source._key(row),())
    if (row['order_no'] in unpaired or len(linked)!=1 or linked[0].get('same_source')
            or linked[0]['订单状态']!=snap.STATUS_NAMES[_TRANSIT]):
        return 'identity',None
    # Run the price book's original, unit and variant checks before identifying
    # price differences. Do not let a price disagreement hide a product error.
    problem,item = book._item(row,refs,repeats)
    if problem or not item or item['warning']:
        return 'product_or_order',None
    scoped = [q for q in options if not q['销售渠道'] or q['销售渠道']==item['channel']]
    if not scoped:
        return 'channel',None
    matching = [q for q in scoped if q['规格']==item['spec'] and q['单位'].strip()==item['unit']
                and (not q['货品条码'] or q['货品条码']==item['barcode'])]
    if len(matching)!=1:
        return 'variant_or_overlap',None
    tax = _tax(linked[0],matching[0])
    if tax=='conflict':
        return 'tax_or_currency',None
    offer,_ = sales_clients.offer_decision(matching,item,item['channel'],row['ordered_at'])
    if not offer or offer['cents']<=0:
        return 'invalid_price',None
    if offer['cents']!=item['sale']:
        return 'difference',offer['cents']
    # Include vetoes from other orders and independent API records.
    trusted = valid.get(row['line_id'])
    if not trusted or any(trusted.get(k)!=v for k,v in item.items()):
        return 'cross_check',None
    return tax,item['restored']


@lru_cache(maxsize=1)
def _summary(path,stamp):
    refs = book._refs(stamp)
    evidence.require(not stamp[2] or refs.catalog,'invalid product catalog')
    active,all_sheets = _active(refs.quotes)
    start,end,coverage,eligible,rows = _orders(path,refs,active)
    unpaired = _unpaired(rows,refs)
    repeats = Counter(source._key(r) for r in rows if r['gift']!=1)
    checks = refs._replace(quotes={},api={},archive={})
    valid = None
    counts = Counter()
    exceptions = []
    orders,skus,matched_skus,sheets = set(),set(),set(),set()
    restored = 0
    variance_cents = 0
    for row in rows:
        if (row['gift']!=0 or row['status']!=_TRANSIT or
                not start<=row['ordered_at']<=coverage['coverage_end']):
            continue
        linked = refs.lines.get(source._key(row),())
        codes = {e['客户编号'] for e in linked} | {row['api_code']}
        options = [q for code in codes for q in active.get((code,row['sku']),())
                   if q['有效时间（起）']<=row['ordered_at'] and
                   (not q['有效时间（止）'] or q['有效时间（止）']>row['ordered_at'])]
        if not options:
            continue
        orders.add(row['order_no'])
        skus.add(row['sku'])
        sheets.update(q['客户报价单号'] for q in options)
        if valid is None:
            valid = book._inspect(stamp,start,end)[2]
        outcome,detail = _compare(row,options,checks,valid,repeats,unpaired)
        counts[outcome]+=1
        if outcome=='difference':
            variance_cents+=(row['source_sale_unit_cents']-detail)*row['qty']
        if outcome in _REASONS:
            # Retain just the internal key and decision. Names, order numbers,
            # and customer data are never copied into this exception index.
            exceptions.append((row['line_id'],outcome,detail))
        else:
            restored+=int(detail)
            matched_skus.add(row['sku'])
    candidates = sum(counts.values())
    evidence.require(candidates<=eligible,'inconsistent totals')
    verified,pending = counts.pop('verified',0),counts.pop('pending',0)
    differences = counts.pop('difference',0)
    info = dict(state='ready',start=start,end=end,**coverage,eligible=eligible,candidates=candidates,
                matched=verified+pending,differences=differences,conflicts=sum(counts.values()),
                reasons=dict(counts),restored=restored,sheets=len(sheets),active_sheets=all_sheets,
                skus=len(skus),matched_skus=len(matched_skus),orders=len(orders),
                tax_verified=verified,tax_pending=pending,variance_cents=variance_cents)
    evidence.require(len(exceptions)==differences+sum(counts.values()),'exception counts disagree')
    return info,tuple(exceptions)


def _task_refs(path,rows):
    """Optional order-level references. A task may use a different first line."""
    numbers=tuple({row['order_no'] for row in rows})
    marks=','.join('?' for _ in numbers)
    try:
        with local_wms._open(path) as idx:
            tasks=order_actions.project(idx,f' WHERE order_no IN ({marks})',numbers)
            if idx.identity!=(local_wms._identity(path),local_wms._legacy_identity(path)):
                return
    except (ValueError,OSError,sqlite3.Error,KeyError,TypeError,IndexError):
        return
    for row in rows:
        order=tasks.get(row['order_no'])
        if order and any(item['line_id']==row['line_id'] and item['web_order_no']==row['web_order_no']
                         for item in order['items']):
            row.update(key=order['key'],source_ref=order['source_ref'])


def _page(path,info,index,offset):
    fields=('goods_name','order_no','web_order_no','sku','spec','qty','line_id')
    result={k:info[k] for k in ('state','start','end','coverage_end')}
    result.update(offset=offset,total=len(index),rows=[])
    page=index[offset:offset+10]
    if not page:
        return result
    ids=tuple(key for key,_,_ in page)
    marks=','.join('?' for _ in ids)
    _,rows=book._read(path,f'l.line_id IN ({marks})',ids)
    by_id={r['line_id']:r for r in rows}
    evidence.require(len(rows)==len(ids)==len(by_id),'line lookup mismatch')
    for key,reason,offer in page:
        raw=by_id[key]
        evidence.require(re.fullmatch('JKY-[0-9a-f]{64}',key) and raw['gift']==0 and raw['status']==_TRANSIT
                         and info['start']<=raw['ordered_at']<=info['coverage_end'],'changed source')
        row={k:raw[k] for k in fields}
        row.update(kind='conflict',reason=_REASONS[reason])
        if reason=='difference':
            sale=raw['source_sale_unit_cents']
            evidence.require(type(sale) is int and type(offer) is int and sale>0 and offer>0 and sale!=offer
                             and sale*raw['qty']==raw['sale_cents'],'unverified difference')
            row.update(kind='difference',sale=sale,offer=offer)
        result['rows'].append(row)
    _task_refs(path,result['rows'])
    return result


def _read(root,source,offset):
    if (Path(root)!=Path(source).parent or os.getenv('ERP_LOCAL_CONTEXT')!='acceptance'
            or os.getenv('ERP_FULL_SUITE')=='1'):
        raise ValueError('仅限本机管理员核对在途报价')
    try:
        path=Path(source).absolute()
        bound=evidence._bound(path)
        with local_stats._ledger() as db:
            evidence.require(db is not None and db.execute('PRAGMA query_only').fetchone()==(1,)
                and db.execute('PRAGMA database_list').fetchone()[2]==str(bound[0][0])
                and db.execute("SELECT value FROM erp_settings WHERE key='local_jky_ledger'").fetchone()
                     ==('acceptance-v1',),'unbound ledger')
            version=db.execute('PRAGMA data_version').fetchone()
            # Only the binding marker is needed. Never hold a reader lock while
            # waiting for another report or constructing the logistics index.
            db.rollback()
            stamp=book._signature(path)
            with _LOCK:
                info,index=_summary(path,stamp)
            if offset is None:
                result=deepcopy(info)
                result['stale']=snap.is_stale(info)
            else:
                result=_page(path,info,index,offset)
            evidence.require(db.execute('PRAGMA data_version').fetchone()==version,'ledger changed')
        evidence.require(bound==evidence._bound(path) and stamp==book._signature(path),'sources changed')
        return result
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError,
            ArithmeticError,RecursionError,IndexError):
        return dict(state='unavailable')


def report(root,source,args):
    """Aggregate only. Never accept a query or expose customer/line identifiers."""
    evidence.require(args=={},'在途汇总不接受筛选参数')
    return _read(root,source,None)


def exceptions(root,source,args):
    """Only the local administrator GET can request a page of ten exceptions."""
    evidence.require(type(args) is dict and set(args)=={'offset'} and type(args['offset']) is str
                     and re.fullmatch(r'0|[1-9][0-9]{0,4}0',args['offset']) and int(args['offset'])<=600000,
                     '在途核对页码不正确')
    return _read(root,source,int(args['offset']))
