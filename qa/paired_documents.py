"""Read-only, local checks for the pending-purchase / sales amount overlap.

Receipt remainders never supply a cost or an invoice. A receipt number can
only be attached by explicitly reading the same two, hash-bound originals.
"""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from qa import pending_receipts as pending, real_finance_evidence as ev

FILE='paired-documents.json'
FORMAT='jackyun.paired-documents.v1'
_REF=re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._/-]{0,79}')
_hash=pending._hash
_check=pending._check


def _key(row):
    return _hash(row['order_no'],row['web_order_no'],row['sku'],row['spec'],row['qty'])


def _paired(path,rows):
    """Recheck even the target order's *other* lines before associating a receipt."""
    _,_,_,_,snapshot,after=ev._order_window(path,trial=True)
    _check(all(row==snapshot.get(k) and k==row['line_id'] for k,row in rows.items()))
    refs=ev.book._refs(ev.book._signature(path))
    decisions={}
    status=pending.read(path.parent,rows,refs,decisions=decisions)
    matched={k for k,(result,_) in decisions.items() if result=='matched'}
    groups=ev._groups(path,rows)
    verified=set()
    result=ev.order_finance_hints.compare(path.parent,rows,groups,matched,confirmed=verified)
    _check(status['state']=='ready' and result['export_state']=='ready' and verified==rows.keys())
    return refs,decisions,after


def _scope(path):
    path=Path(path).absolute()
    if (os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or os.getenv('ERP_FULL_SUITE')=='1'
        or path.parent!=Path(ev.calibration.ROOT).absolute() or path.resolve()!=path
        or path!=Path(os.environ.get('ERP_JKY_ORDERS_FILE','')).absolute()):
        raise ValueError('仅供本机验收副本核对')
    return path


def _source(path):
    data=ev._json(path.with_name(pending.FILE))
    pending.validate(data)
    return data


def _extract(path,rows,header,detail):
    data=_source(path)
    hraw,draw=(ev.supplier_catalog._read(Path(f)) for f in (header,detail))
    _check(sha256(hraw).hexdigest()==data['header_sha256'] and sha256(draw).hexdigest()==data['detail_sha256'])
    targets={_key(r):r for r in rows.values()}
    pairs={(r['order_no'],r['web_order_no']) for r in rows.values()}
    _check(rows and len(targets)==len(rows))
    heads={}
    for head in pending._table(hraw,pending.HEADERS):
        if tuple(head[5:7]) in pairs:
            _check(head[0] not in heads and _REF.fullmatch(head[0]))
            heads[head[0]]=head
    records={}
    for line in pending._table(draw,pending.DETAILS):
        if tuple(line[5:7]) not in pairs:
            continue
        head=heads.get(line[0])
        _check(head and line[:12]==head[:12])
        qty,settled,remaining=map(pending._number,line[25:28])
        key=_hash(line[5],line[6],line[19],line[21],qty)
        _check(key in targets and key not in records and qty==settled+remaining)
        records[key]=dict(receipt_no=line[0],party_hash=_hash(line[10],line[11]),
            supplier_hash=_hash(line[10]),received=line[2],qty=qty,settled=settled,
            paired_cents=pending._number(line[28],100),has_po=bool(line[23]),
            pending_cost=head[12]=='未成本核算',waiting=head[14]=='结算等待',unchanged=head[13]=='否')
    _check(targets.keys()==records.keys() and heads.keys()=={v['receipt_no'] for v in records.values()})
    return dict(format=FORMAT,header=data['header_sha256'],detail=data['detail_sha256'],records=records)


def publish(path,rows,header,detail):
    """One-time private projection; never update/replace an existing file or the ledger."""
    path=_scope(path)
    before=ev._inventory(path)
    _paired(path,rows)
    doc=_extract(path,rows,header,detail)
    doc['digest']=_hash(doc)
    buf=json.dumps(doc,separators=(',',':')).encode()
    _check(len(buf)<=8_000_000 and ev._inventory(path)==before)
    with open(path.with_name(FILE),'xb',opener=lambda p,flags:os.open(p,flags|os.O_NOFOLLOW,0o600)) as out:
        out.write(buf)
    return len(doc['records'])


def receipt_links(path,rows):
    """Internal index only. Never send the party hashes to the browser."""
    path=_scope(path)
    target=path.with_name(FILE)
    if not os.path.lexists(target):
        return {}
    data=_source(path)
    doc=ev._json(target)
    _check(doc.pop('digest')==_hash(doc) and doc['format']==FORMAT
           and doc['header']==data['header_sha256'] and doc['detail']==data['detail_sha256'])
    amounts={}
    for pair,product,_,received,cents,po in data['links']:
        key=pair,product
        amounts[key]=None if key in amounts else (received,cents,po)
    linked={}
    for line_id,r in rows.items():
        item=doc['records'].get(_key(r))
        if item is None:
            continue
        pair,product=_hash(r['order_no'],r['web_order_no']),_hash(r['sku'],r['spec'],r['qty'])
        _check(_REF.fullmatch(item['receipt_no']) and item['qty']==r['qty'] and
               all(type(item[k]) is int for k in ('qty','paired_cents','settled')) and
               all(type(item[k]) is bool for k in ('waiting','unchanged','has_po','pending_cost')) and
               all(pending.DIGEST.fullmatch(item[k]) for k in ('party_hash','supplier_hash')) and
               0<=item['settled']<=r['qty'] and item['paired_cents']>0 and
               amounts.get((pair,product))==(item['received'],item['paired_cents'],item['has_po']))
        linked[line_id]=item
    return linked


def _settlement(row,source,records,bills):
    if source['origin']!='local' or source['sync_error']:
        return '销售结算来源缺失或校验失败'
    if not records:
        if source['total']==0:
            return '销售结算快照为空（截至'+source['end'][:10]+'）'
        return '未找到对应销售结算单'
    if len(records)!=1 or records[0]['order_nos']!=[row['order_no']]:
        return '合并或多笔销售结算，需复核分摊'
    if records[0]['status']!='已审核':
        return '销售结算单未通过审核'
    if not bills.get(records[0]['settle_no']):
        return '销售结算单已审核，待查财务流水'
    return '已关联销售结算与流水，核销另核'


def _invoices(path,rows):
    originals=ev._originals(path.parent)
    pending_msg='未取得进项票原件'
    output=dict.fromkeys(rows,pending_msg)
    if not originals.keys() & rows.keys():
        return output
    start,end,coverage=ev._order_window(path)[:3]
    valid=ev.book._inspect(ev.book._signature(path),start,end)[2]
    audits=ev.auto_purchases.report_rows(path.parent,sample_time=coverage['observed_at'],snapshot_path=path)
    counts=Counter(tuple(r['purchase_link'][k] for k in ev.flow.PURCHASE)
                   for r in audits.values() if r.get('purchase_link'))
    for key,row in rows.items():
        doc=originals.get(key)
        if not doc or not doc['incoming']:
            continue
        link=ev._purchase(row,audits,counts)
        _,invoice=ev._documents(path.parent,row,valid.get(key),doc,link)
        output[key]='进项票与采购行已核对' if invoice else '进项票与采购行未完成核对'
    return output


def _after(rows,refs,states):
    labels={'verified':'平台售后已核验','expired':'售后核验已过期',
            'conflict':'售后关联冲突','missing':'未取得逐单售后核验',
            'not_applicable':'缺少平台订单标识'}
    return {key:'平台售后提醒待复核' if key in refs.refunds else labels[states[key]] for key in rows}


def inspect_documents(path,rows):
    """Return evidence labels only, never alter price, payment, or eligibility."""
    if not rows:
        return {}
    path=_scope(path)
    before=ev._inventory(path)
    refs,decisions,after=_paired(path,rows)
    links=receipt_links(path,rows)
    observed,samples={},{}
    if ev.receipt_observations is not None:
        observed,samples=ev.receipt_observations.lookup(path.parent,rows,refs,decisions=decisions)
    invoices=_invoices(path,rows)
    refunds=_after(rows,refs,after)
    sources,settled,bills=ev.local_match._evidence(path.parent)
    out={}
    for key,row in rows.items():
        item=links.get(key)
        note=['采购入库已关联']
        result=dict(settlement_reason=_settlement(row,sources['settlement'],settled.get(row['order_no']),bills),
                    invoice_reason=invoices[key],refund_reason=refunds[key])
        if item:
            result.update(receipt_no=item['receipt_no'],paired_cents=item['paired_cents'])
            if item['pending_cost']:
                note=['未成本核算']
            if not item['has_po']:
                note.append('采购单号为空')
            if item['waiting']:
                note.append('结算等待')
            note.append('已结数量 '+str(item['settled'])+'/'+str(item['qty']))
            if observed.get('api_checked_at') and samples.get(key,{}).get('amount')==item['paired_cents']:
                result['api_checked_at']=observed['api_checked_at']
        else:
            note.append('待核对原始入库单号')
        result['receipt_reason']=' · '.join(note)
        out[key]=result
    _check(before==ev._inventory(path))
    return out
