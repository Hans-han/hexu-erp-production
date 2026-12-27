"""Local acceptance only. Corroboration explains an amount, never approves it."""
from datetime import datetime, timedelta
import json
import os

import sales_adjustments
import order_snapshot as snap
from qa import distribution_sources as ds, paired_documents, paired_prices, real_finance_evidence as ev

FILE='paired-checks.json'
INPUTS=(paired_documents.FILE,ds.FILE,'quote-web.json','supplier-catalog.json',
        'supplier-quotes.json','pending-receipts.json')


def binding(path,rows):
    # Tie a recheck to both the backing files and the exact order lines.
    files={}
    for name in INPUTS:
        target=path.with_name(name)
        ds._fingerprint(target)
        files[name]=ds._sha(target)
    return ds._digest([files,sorted((k,paired_documents._key(r),r['ordered_at'],r['sale_cents'])
                                    for k,r in rows.items())])


def _date(value):
    d=datetime.strptime(value,'%Y-%m-%d %H:%M:%S')
    if str(d)!=value:
        raise ValueError('invalid timestamp')
    return d


def _summary(doc,rows,items):
    # Only show a successful, contiguous empty-page observation. Empty pages
    # without explicit totals do NOT imply a count of all business documents.
    periods=doc['invoices']
    settlement=doc['settlement']
    vendor=doc['vendor']
    codes={r['barcode'] for r in items}
    if (not codes or not all(codes) or vendor!={'codes':len(codes),'candidates':len(codes),
        'same':len(codes),'unique':len(codes),'same_rows':len(rows)}
        or any(type(v) is not int for v in vendor.values())):
        return None
    first=min(_date(r['ordered_at']) for r in rows.values())
    last=max(_date(r['ordered_at']) for r in rows.values())
    if not periods or _date(periods[0]['start'])>first or _date(periods[-1]['end'])<last:
        return None
    prev=None
    for p in periods:
        begin,end=_date(p['start']),_date(p['end'])
        if (begin>end or (prev and begin!=prev+timedelta(seconds=1))
                or any(type(p[k]) is not int or p[k]!=0 for k in ('details','headers'))):
            return None
        prev=end
    if (any(type(settlement[k]) is not int or settlement[k]!=0 for k in ('total','matched'))
            or _date(settlement['start'])>first or _date(settlement['end'])<last):
        return None
    return dict(invoice_from=periods[0]['start'],invoice_to=periods[-1]['end'],
                settlement_from=settlement['start'],settlement_to=settlement['end'],
                reference_at=str(_date(doc['reference_at'])),barcodes=len(codes))


def _observation(path,rows,items):
    target=path.with_name(FILE)
    if not os.path.lexists(target):
        return None
    try:
        doc=ev._json(target)
        if doc['format']=='paired.recheck.v1' and doc['binding']==binding(path,rows):
            return _summary(doc,rows,items)
    except (ValueError,TypeError,KeyError,OSError,IndexError,OverflowError):
        pass
    return None


def inspect(path,groups):
    items=[r for _,lines in groups for r in lines]
    originals=ev._order_window(path)[4]
    rows={r['line_id']:originals[r['line_id']] for r in items}
    ev.require(len(items)==len(rows),'duplicate line')
    if not rows:
        return {},{},None
    prices=paired_prices.inspect_prices(path,rows)
    documents=paired_documents.inspect_documents(path,rows)
    info={k:dict(**prices[k],**documents[k],sale_cents=r['sale_cents'],qty=r['qty'])
          for k,r in rows.items()}
    observation=_observation(path,rows,items)
    return rows,info,observation


def _states(db,rows):
    # Read the same effective lines as sendable_review, never cache ledger data.
    keys=list(rows)
    states=dict.fromkeys(keys,'未核价')
    for offset in range(0,len(keys),400):
        batch=keys[offset:offset+400]
        marks=','.join('?' for _ in batch)
        sql=f'SELECT line_id,payload FROM ({sales_adjustments.effective_sql()}) WHERE line_id IN ({marks})'
        for key,raw in db.execute(sql,batch):
            states[key]='已核价' if snap.source_matches(json.loads(raw)['source'],rows[key]) else '原单已变更'
    return states


def decorate(db,groups,check):
    rows,info,observed=check
    if not rows:
        return groups,None
    states=_states(db,rows)
    result=[]
    for gid,lines in groups:
        detailed=[]
        for row in lines:
            k=row['line_id']
            item=dict(info[k],price_state=states[k])
            term=row['_term']+'\n'+ev._fold(item.get('receipt_no',''))
            detailed.append(dict(row,diagnosis=item,_term=term))
        result.append((gid,detailed))
    def total(field):
        amounts=[d.get(field) for d in info.values()]
        return sum(amounts) if all(type(v) is int for v in amounts) else None
    return result,dict(lines=len(rows),qty=total('qty'),sales=total('sale_cents'),purchase=total('paired_cents'),
        missing_codes=sum(not r['client_code'] for _,lines in groups for r in lines),
        customer_quotes=sum('customer_cents' in d for d in info.values()),
        matches=sum(d['supplier_match'] is True for d in info.values()),
        sheets=sum(d['supplier_sheet'] for d in info.values()),
        warnings=sum(bool(d['product_warning']) for d in info.values()),
        unpriced=sum(v=='未核价' for v in states.values()),observed=observed)
