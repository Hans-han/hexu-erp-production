"""Read-only completed-order attribution; sales and cost remain separate evidence."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta
import re
import heapq
from functools import lru_cache

import order_snapshot as snap
import sales_evidence
import source_calibration
from qa import local_owner_review

DIMENSIONS = ('client', 'brand', 'owner', 'platform')
EMPTY = ('客户待核', '品牌待核', '未分配', '平台待核')
UNKNOWN = {'', '-', '—', 'unknown', 'none', 'null', '未分配', '销售待核', '负责人待核', snap.UNASSIGNED}
SAFE = 2**53 - 1
COST_DECIMAL = re.compile(r'\d{1,12}(?:\.\d{1,12})?')


def _label(*values):
    fallback = values[-1]
    for value in values[:-1]:
        if isinstance(value, str):
            value = value.strip()
            if value.casefold() not in UNKNOWN and value.isprintable():
                return value
    return fallback


def _bucket():
    return dict(orders=set(), lines=0, sale_cents=0, sale_missing=0,
                profit_cents=0, profit_lines=0)


def _add(bucket, order, sale, profit):
    bucket['orders'].add(order)
    bucket['lines'] += 1
    bucket['sale_missing'] += sale is None
    bucket['sale_cents'] += sale or 0
    bucket['profit_lines'] += profit is not None
    bucket['profit_cents'] += profit or 0


def _finish(bucket, denominator):
    result = dict(bucket, orders=len(bucket['orders']))
    result['profit_missing'] = result['lines'] - result['profit_lines']
    for key in ('sale_cents','profit_cents'):
        if abs(result[key]) > SAFE:
            raise ValueError('超出销售贡献可核算范围')
    if result['sale_missing'] == result['lines']:
        result['sale_cents'] = None
    if not result['profit_lines']:
        result['profit_cents'] = None
    sale_base = denominator['sale_cents']
    profit_base = (denominator['profit_cents']
                   if denominator['lines'] == denominator['profit_lines'] else 0)
    for base,key in ((sale_base,'sale'),(profit_base,'profit')):
        value=result[key+'_cents']
        result[key+'_share']=value/base if value is not None and base else None
    return result


def _profit(record, row, sale, observed):
    # Original-goods sales basis, not net-of-returns margin. The reference
    # quote, raw item cost field, and warehouse inventory cost can't prove COGS.
    if sale is None or not observed or row['gift'] or row['combo_role'] or row['combo_sku']:
        return None
    if row['goods_type'].startswith('组合装') or (row['trade_unit'] and row['trade_unit'] != row['unit']):
        return None
    if any(t.get('state') != '已取消' for t in record.get('tickets', [])):
        return None
    if record.get('sku') and record['sku'] != row['sku']:
        return None
    # Existing CLI snapshots do not reconcile cuPrice's tax treatment with
    # product revenue. Only a separately verified like-for-like basis qualifies.
    basis=observed.get('cost_basis')
    if basis not in ('CNY_tax_inclusive','CNY_tax_exclusive') or observed.get('sale_basis')!=basis:
        return None
    raw=observed.get('cost')
    if not isinstance(raw,str) or not COST_DECIMAL.fullmatch(raw) or not source_calibration._matched(row, observed):
        return None
    unit_cost=Decimal(raw)
    if unit_cost<=0:
        return None
    # Posted outbound line uses a more precise unit value than a rounded cent.
    cost=int((unit_cost*row['qty']*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    return sale-cost


def coverage_window(meta,start,end,history):
    source_first,source_last=meta['start'][:10],meta['end'][:10]
    first,last=start or source_first,end or source_last
    expected=max(0,(date.fromisoformat(last)-date.fromisoformat(first)).days+1)
    known=history.get('collected_dates',[]) if history else []
    dates=[day for day in known if first<=day<=last]
    last_run=[]
    for day in sorted(set(known),reverse=True):
        if last_run and (date.fromisoformat(last_run[-1])-date.fromisoformat(day)).days!=1:
            break
        last_run.append(day)
        if len(last_run)==30:
            break
    state=('outside' if last<source_first or first>source_last else
           'unknown' if not history else 'uncollected' if not dates else
           'partial' if len(dates)<expected else 'covered')
    return dict(from_day=first,to_day=last,source_start=source_first,source_end=source_last,
                days=len(dates) if history else None,expected=expected,
                archive=bool(history and history['archive']),state=state,
                collected_dates=dates, recent_from=last_run[-1] if last_run else None,
                recent_to=last_run[0] if last_run else None)


def _next_day(day):
    return (date.fromisoformat(day)+timedelta(days=1)).isoformat() if day<'9999-12-31' else day+'\U0010ffff'


def _completed_rows(db, columns, observed, start, end, projection="*"):
    """Use date ranges on the source index without dropping undated rows."""
    observed_end=_next_day(observed)
    lower=max(start or '2000-01-01','2000-01-01')
    upper=min(_next_day(end) if end else observed_end,observed_end)
    # For broad windows a sequential read is cheaper than random index lookups.
    bounded=(start and end and (date.fromisoformat(end)-date.fromisoformat(start)).days<45)
    sql=f"SELECT {projection} FROM (SELECT {columns} FROM main.lines) WHERE status=?"
    status=sales_evidence.COMPLETED_STATUS
    if not bounded:
        yield from db.execute(sql,(status,))
        return
    if lower<upper:
        yield from db.execute(sql+' AND ordered_at>=? AND ordered_at<?',(status,lower,upper))
    yield from db.execute(sql+' AND ordered_at<?',(status,'2000-01-01'))
    yield from db.execute(sql+' AND ordered_at>=?',(status,observed_end))
    yield from db.execute(sql+' AND ordered_at IS NULL',(status,))


def _order_day(raw, observed, start, end):
    day=raw[:10]
    if day and (day<'2000-01-01' or day>observed):
        return ''
    if day and ((start and day<start) or (end and day>end)):
        return None
    return day


def _sale_value(record, row):
    qty=row['qty']
    if type(qty) is not int or qty<=0:
        raise ValueError('销售快照数量异常')
    unit=record.get('sale')
    sale=unit*qty if type(unit) is int and unit>=0 else row['sale_cents']
    if sale is not None and (type(sale) is not int or abs(sale)>SAFE):
        raise ValueError('销售明细金额异常')
    return sale


def profit_summary(db, columns, meta, approved, start, end, coverage):
    """Same attributable sales/cost basis, no rankings or row details on the landing page."""
    total,undated=_bucket(),_bucket()
    observed=meta['observed_at'][:10]
    evidence=source_calibration.report_rows()
    projection="line_id,order_no,ordered_at,qty,sale_cents,status"
    # sale_cents is a compatibility projection on old snapshots.
    for row in _completed_rows(db,columns,observed,start,end,projection):
        day=_order_day(row['ordered_at'],observed,start,end)
        if day is None:
            continue
        key=row['line_id']
        record,_=approved.get(key,({},None))
        sale=_sale_value(record,row)
        if not day:
            _add(undated,row['order_no'],sale,None)
            continue
        proof=evidence.get(key)
        profit=None
        if proof and sale is not None:
            detail=db.execute(f"SELECT {columns} FROM main.lines WHERE line_id=?",(key,)).fetchone()
            if detail is not None:
                profit=_profit(record,dict(detail),sale,proof)
        _add(total,row['order_no'],sale,profit)
    return dict(total=_finish(total,total),undated=_finish(undated,_bucket()),
                coverage_window=coverage_window(meta,start,end,coverage))

def summarize(db, columns, meta, approved, query, start, end, coverage, whole, owner_reviews=None, owner_choices=None, *, evidence=None):
    denominator, undated = _bucket(), _bucket()
    owners, brands, days = defaultdict(_bucket), defaultdict(lambda: defaultdict(_bucket)), defaultdict(_bucket)
    options = {d:set() for d in DIMENSIONS}
    filters=tuple((k,query[k]) for k in DIMENSIONS if k!='owner' and query.get(k))
    selected=query.get('owner','')
    text=query.get('q','').strip().casefold()
    if evidence is None:
        evidence=source_calibration.report_rows()
    owner_reviews=owner_reviews or {}
    pending=[]
    pending_count=0
    observed=meta['observed_at'][:10]
    customer=lru_cache(maxsize=2048)(snap.customer_display_name)
    # Resolve full evidence for reviewed lines, cost proofs and the 25
    # actionable rows only. The aggregates need a much narrower projection.
    fields='line_id,order_no,ordered_at,sku,goods_name,spec,qty,sale_cents,source_client,source_salesperson,source_platform,platform_code,source_brand'
    narrow=len(evidence)+len(owner_reviews)<500
    details={}
    if narrow and (evidence or owner_reviews):
        keys=tuple(set(evidence)|set(owner_reviews))
        marks=','.join('?' for _ in keys)
        details={r['line_id']:dict(r) for r in db.execute('SELECT '+columns+' FROM main.lines WHERE line_id IN ('+marks+')',keys)}
    @lru_cache(maxsize=4096)
    def source_labels(client,brand,person,platform,code):
        owner=_label(person,'')
        return dict(zip(DIMENSIONS,(customer(client) or EMPTY[0],_label(brand,EMPTY[1]),
            owner or EMPTY[2],_label(platform,code,EMPTY[3])))), 'confirmed' if owner else 'pending'
    for current in _completed_rows(db,columns,observed,start,end,fields if narrow else '*'):
        day=_order_day(current['ordered_at'],observed,start,end)
        if day is None:
            continue
        if text and text not in ' '.join(current[k] or '' for k in ('sku','goods_name','spec')).casefold():
            continue
        row=details.get(current['line_id']) or dict(current)
        record,_=approved.get(row['line_id'],({},None))
        sale=_sale_value(record,row)
        reviewed=owner_reviews.get(row['line_id'])
        if not record and not reviewed:
            labels,state=source_labels(row['source_client'],row['source_brand'],row['source_salesperson'],
                                       row['source_platform'],row['platform_code'])
        else:
            owner,state=local_owner_review.effective(row,record,reviewed,_label)
            labels = dict(zip(DIMENSIONS,(
                customer(record.get('client')) or customer(row['source_client']) or EMPTY[0],
                _label(record.get('brand'),row['source_brand'],EMPTY[1]),
                owner or EMPTY[2],
                _label(record.get('platform'),row['source_platform'],row['platform_code'],EMPTY[3]),
            )))
        owner=labels['owner']
        matching=not filters or all(labels[k]==v for k,v in filters)
        if matching and state in ('pending','stale') and selected in ('',EMPTY[2]) and (day or whole):
            pending_count+=1
            candidate=((state=='stale',abs(sale or 0),day,row['line_id']),day,row,sale,state,reviewed)
            if len(pending)<25:
                heapq.heappush(pending,candidate)
            elif candidate[0]>pending[0][0]:
                heapq.heapreplace(pending,candidate)
        if not day:
            if all(labels[k]==v for k,v in filters) and (not selected or owner==selected):
                _add(undated,row['order_no'],sale,None)
            if not whole:
                continue
        for k,v in labels.items():
            options[k].add(v)
        if not matching:
            continue
        profit=_profit(record,row,sale,evidence.get(row['line_id']))
        _add(denominator,row['order_no'],sale,profit)
        if not selected or owner==selected:
            _add(owners[owner],row['order_no'],sale,profit)
            _add(brands[owner][labels['brand']],row['order_no'],sale,profit)
            if day:
                _add(days[day],row['order_no'],sale,profit)
    selected_coverage=coverage_window(meta,start,end,coverage)
    # A fully collected active day plus checked archive can prove there were
    # zero completed orders under the filters. No receipt can prove the same
    # for a missing day, or when the archive's completeness is unverified.
    collected=set(selected_coverage['collected_dates'])
    if selected_coverage['archive']:
        for day in collected:
            days.setdefault(day,_bucket())
    def day_row(day,bucket):
        row=_finish(bucket,denominator)
        if not bucket['lines']:
            row.update(sale_cents=0,profit_cents=None,sale_share=None,coverage_state='covered_zero')
        else:
            row['coverage_state']=('recorded' if selected_coverage['archive'] and day in collected else 'recorded_unverified')
        return dict(day=day,**row)
    def ranked(groups):
        return sorted(groups.items(),key=lambda pair:(-pair[1]['sale_cents'],pair[0]))
    pending.sort(reverse=True)
    if narrow and pending:
        marks=','.join('?' for _ in pending)
        full={r['line_id']:dict(r) for r in db.execute('SELECT '+columns+' FROM main.lines WHERE line_id IN ('+marks+')',
                                                       tuple(r['line_id'] for _,_,r,*_ in pending))}
        pending=[(rank,day,full[r['line_id']],sale,state,old) for rank,day,r,sale,state,old in pending]
    queue=[dict(line_id=r['line_id'],order_no=r['order_no'],day=day,goods_name=r['goods_name'],sku=r['sku'],
                amount=sale,stale=state=='stale',revision=old['revision'] if old else 0,
                prior=old['owner'] if old else '',prior_actor=old['actor'] if old else '',
                token=snap.prefill_signature(r)) for _,day,r,sale,state,old in pending]
    return dict(owner_review=dict(count=pending_count,rows=queue,owners=owner_choices or []),source=meta['observed_at'], first=max(meta['start'][:10],start),
                last=min(meta['end'][:10],end) if end else meta['end'][:10],
                coverage=({k:v for k,v in coverage.items() if k!='collected_dates'} if coverage else None),
                coverage_window=selected_coverage, whole_export=whole, total=_finish(denominator,denominator),
                sale_share_scope='known_sales' if denominator['sale_missing'] else 'company',
                profit_share_scope='company' if (denominator['lines']==denominator['profit_lines']
                                                 and denominator['profit_cents']) else 'unavailable',
                undated=_finish(undated,_bucket()), excluded=meta['excluded'],
                options={k:sorted(v) for k,v in options.items()},
                days=[day_row(day,bucket) for day,bucket in sorted(days.items())],
                rows=[dict(owner=owner,**_finish(bucket,denominator),
                           brands=[dict(brand=brand,**_finish(brand_bucket,denominator))
                                   for brand,brand_bucket in ranked(brands[owner])])
                      for owner,bucket in ranked(owners)])
