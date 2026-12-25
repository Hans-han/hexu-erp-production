"""Read-only completed-order attribution; sales and cost remain separate evidence."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from datetime import date
import re
import heapq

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
    state=('outside' if last<source_first or first>source_last else
           'unknown' if not history else 'uncollected' if not dates else
           'partial' if len(dates)<expected else 'covered')
    return dict(from_day=first,to_day=last,source_start=source_first,source_end=source_last,
                days=len(dates) if history else None,expected=expected,
                archive=bool(history and history['archive']),state=state,
                collected_dates=dates)


def summarize(db, columns, meta, approved, query, start, end, coverage, whole, owner_reviews=None, owner_choices=None):
    denominator, undated = _bucket(), _bucket()
    owners, brands, days = defaultdict(_bucket), defaultdict(lambda: defaultdict(_bucket)), defaultdict(_bucket)
    options = {d:set() for d in DIMENSIONS}
    filters=tuple((k,query[k]) for k in DIMENSIONS if k!='owner' and query.get(k))
    selected=query.get('owner','')
    text=query.get('q','').strip().casefold()
    evidence=source_calibration.report_rows()
    owner_reviews=owner_reviews or {}
    pending=[]
    pending_count=0
    for current in db.execute(f"""SELECT * FROM (SELECT {columns} FROM main.lines)
            WHERE status=?""", (sales_evidence.COMPLETED_STATUS,)):
        row=dict(current)
        day=row['ordered_at'][:10]
        if day and (day<'2000-01-01' or day>meta['observed_at'][:10]):
            day=''
        if day and ((start and day<start) or (end and day>end)):
            continue
        if text and text not in ' '.join(row[k] or '' for k in ('sku','goods_name','spec')).casefold():
            continue
        row_qty=row['qty']
        if type(row_qty) is not int or row_qty<=0:
            raise ValueError('销售快照数量异常')
        record,_=approved.get(row['line_id'],({},None))
        reviewed=owner_reviews.get(row['line_id'])
        owner,state=local_owner_review.effective(row,record,reviewed,_label)
        labels = dict(zip(DIMENSIONS,(
            snap.customer_display_name(record.get('client')) or snap.customer_display_name(row['source_client']) or EMPTY[0],
            _label(record.get('brand'),row['source_brand'],EMPTY[1]),
            owner or EMPTY[2],
            _label(record.get('platform'),row['source_platform'],row['platform_code'],EMPTY[3]),
        )))
        unit=record.get('sale')
        sale=unit*row_qty if type(unit) is int and unit>=0 else row['sale_cents']
        if sale is not None and (type(sale) is not int or abs(sale)>SAFE):
            raise ValueError('销售明细金额异常')
        owner=labels['owner']
        matching=all(labels[k]==v for k,v in filters)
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
        if any(labels[k]!=v for k,v in filters):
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
