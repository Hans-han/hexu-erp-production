"""Administrator drill-down. No write, allocation, or monetary inference from missing data."""
from collections import Counter, defaultdict
from datetime import date, timedelta
import sales_evidence
import stock_alert_rules
from qa import jky_full_stock, local_match, local_owner_review, local_qc_reports
from qa import local_sales_attribution as attribution


def _sum(values):
    known = [n for n in values if n is not None]
    if not known:
        return None
    if any(type(n) is not int for n in known) or sum(map(abs,known))>attribution.SAFE:
        raise ValueError('经营金额超出范围')
    return sum(known)


def _stock(root):
    try:
        raw = jky_full_stock._read(root/'stock.json')
        stock = jky_full_stock._stock(raw)
        stats = stock_alert_rules.evaluate(stock)['stats']
        return dict(as_of=stock['observed_at'], negative=stats['negative'],
                    unknown=stats['unknown'],total=stats['total'])
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None


def _campaign(data, brands, collected):
    # Same day + exact brand is a screening clue only. Do not infer profit,
    # join by similar names, or fill missing days with zero.
    unmatched = Counter()
    matched = 0
    skipped = 0
    for row in data.get('rows',[]):
        name=attribution._label(row['brand'],'')
        for day,cents in zip(data['days'],row['cents']):
            if cents is None or cents<=0:
                continue
            if not name or name=='品牌待核' or day not in collected:
                skipped+=1
            elif name in brands[day]:
                matched+=1
            else:
                unmatched[name]+=cents
    daily=data.get('account_daily',{})
    spend=_sum(r.get('account_cents') for r in daily.values())
    orphan=_sum(r.get('unassigned_cents') for r in daily.values())
    return dict(state=data.get('account_source',{}).get('state'),days=len(daily),
                spend=spend,unmapped=orphan,
                unknown=sum(r.get('unknown',0) for r in daily.values()),
                conflict=sum(r.get('mismatches',0)+r.get('outside_term',0) for r in daily.values()),
                matched=matched,skipped=skipped,no_sale=len(unmatched),
                no_sale_amount=_sum(unmatched.values()),examples=unmatched.most_common(5))


def _settlement(rows, historic, sources, docs, linked):
    counts=Counter()
    reasons=Counter()
    examples=[]
    recovered=0
    for item in rows:
        no=item['order_no']
        statements=docs.get(no,())
        bills=[b for d in statements for b in linked.get(d['settle_no'],())]
        row=dict(item)
        restored=no in historic and row['due_cents'] is None
        if restored:
            row['due_cents']=historic[no]
            recovered+=1
        status, reason=local_match._judge(row,row['status'],statements,bills,sources)
        if restored and status=='matched':
            status,reason='review','历史应收金额需复核'
        elif no in historic and historic[no]!=row['due_cents']:
            status,reason='review','历史应收与当前金额不一致'
        counts[status]+=1
        if status!='matched':
            reasons[reason]+=1
            if status=='difference' and len(examples)<5:
                examples.append(dict(order=no,reason=reason,
                    delta=row.get('difference_cents') or row.get('settlement_difference_cents')))
    return dict(counts=counts,recovered=recovered,reasons=reasons.most_common(8),examples=examples,
                state=sources['sales']['state'],settlements=sources['settlement']['state'],
                payables=sources['payable']['total'],payable_state=sources['payable']['state'],
                payable_date=sources['payable']['observed_at'])


def dashboard(path,db,meta,columns,start,end,coverage,approved,reviews):
    root=path.parent
    expected=(date.fromisoformat(end)-date.fromisoformat(start)).days+1
    if not 1<=expected<=30 or end>meta['end'][:10]:
        raise ValueError('经营驾驶舱一次最多查询快照内的 30 天')
    window=attribution.coverage_window(meta,start,end,coverage)
    collected=set(window['collected_dates'])
    dates=[(date.fromisoformat(start)+timedelta(days=i)).isoformat() for i in range(expected)]
    until=attribution._next_day(end)
    complete=sales_evidence.COMPLETED_STATUS
    period=(complete,start,until)
    line_sql=f"""SELECT * FROM (SELECT {columns} FROM lines)
                 WHERE status=? AND ordered_at>=? AND ordered_at<?"""
    brands=defaultdict(set)
    daily=defaultdict(list)
    owners=defaultdict(list)
    proofs=attribution.source_calibration.report_rows()
    margins=[]
    approved_net=[]
    order_ids=set()
    missing_brand=0
    unpriced=0
    negative=0
    for item in db.execute(line_sql,period):
        row=dict(item)
        day=row['ordered_at'][:10]
        if day not in dates:
            continue
        order_ids.add(row['order_no'])
        key=row['line_id']
        record,net=approved.get(key,({},None))
        owner,_=local_owner_review.effective(row,record,reviews.get(key),attribution._label)
        sale=attribution._sale_value(record,row)
        margin=attribution._profit(record,row,sale,proofs.get(key))
        if margin is not None:
            margins.append(margin)
        daily[day].append(sale)
        owners[owner or '未分配'].append(sale)
        if net is not None:
            approved_net.append(net)
            negative+=int(net<0)
        elif not row['gift']:
            unpriced+=1
        brand=attribution._label(record.get('brand'),row['source_brand'],'')
        if brand and brand!='品牌待核':
            brands[day].add(brand)
        else:
            missing_brand+=1
    # Only compare original order headers. A header with inconsistent customer
    # or status cannot support a single-order match.
    has_due={'company','due_cents'}<={r[1] for r in db.execute('PRAGMA table_info(delivery)')}
    header='d.company,d.due_cents' if has_due else "'' AS company,NULL AS due_cents"
    join='LEFT JOIN delivery d USING(order_no)' if has_due else ''
    rows=db.execute(f"""WITH heads AS (
      SELECT order_no,max(source_client) customer,
        CASE WHEN min(source_client)=max(source_client) AND min(status)=max(status)
          AND min(ordered_at)=max(ordered_at) THEN min(status) END AS status
      FROM (SELECT {columns} FROM lines) WHERE order_no IN (SELECT order_no FROM lines
        WHERE status=? AND ordered_at>=? AND ordered_at<?)
      GROUP BY order_no)
      SELECT heads.*, {header} FROM heads {join}""",period)
    historic=local_match._historic_due(db,path,order_ids)
    finance=_settlement(rows,historic,*local_match._evidence(root))
    if sum(finance['counts'].values())!=len(order_ids):
        raise ValueError('订单头未能唯一对应')
    ad=local_qc_reports.brand_spend(root,start,end)
    daily_ads=ad.get('account_daily',{})
    trend=[dict(day=d,sale=_sum(daily[d]),lines=len(daily[d]),
                missing=daily[d].count(None),collected=d in collected,
                spend=daily_ads.get(d,{}).get('account_cents')) for d in dates]
    leaders=[dict(name=name,lines=len(values),sale=_sum(values),missing=values.count(None))
             for name,values in owners.items() if name!='未分配']
    leaders.sort(key=lambda v:(v['sale'] is not None,v['sale'] or 0),reverse=True)
    return dict(start=start,end=end,observed=meta['observed_at'],days=window['days'],expected=expected,
                orders=len(order_ids),lines=sum(r['lines'] for r in trend),
                sale=_sum(r['sale'] for r in trend),missing=sum(r['missing'] for r in trend),
                profit=_sum(margins),profit_lines=len(margins),
                approved_net=_sum(approved_net),priced=len(approved_net),unpriced=unpriced,negative=negative,
                missing_brand=missing_brand,unassigned=len(owners['未分配']),leaders=leaders[:5],
                stock=_stock(root),finance=finance,ads=_campaign(ad,brands,collected),trend=trend)
