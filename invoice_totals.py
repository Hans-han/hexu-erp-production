"""Reconcile an actual face total across every saved line, including other periods."""
import hashlib
import json
import sales_adjustments
import invoice_corrections

FIELDS = {'side','number','fingerprint','amount','confirmed'}


def _parts(line):
    inv=line.get('invoice') or {}
    if inv.get('in_no'):
        detail={k:inv.get(k) for k in ('in_no','incoming','in_qty','in_amount','in_diff_reason')}
        yield ('in',inv['in_no'].upper()), inv['in_amount'], detail
    for request in invoice_corrections.issued_records(line):
        issued=request['issued']
        credits=request.get('credits', [])
        if issued.get('out_no'):
            # Recheck the face total after a correction. Never replace the original with its net.
            detail=dict(issued,credits=credits) if credits else issued
            yield ('out',issued['out_no'].upper()), issued['amount'], detail
            for credit in credits:
                yield ('credit',credit['credit_no'].upper()), credit['amount'], dict(credit,out_no=issued['out_no'])


def summary(db, selected, rights):
    if not rights['finance']:
        return []
    keys={k for line in selected for k,_,_ in _parts(line)}
    return _groups(db,keys,rights) if keys else []


def _groups(db,keys,rights):
    import sales_desk as desk
    items={}
    related=[]
    for record in db.execute(f"""SELECT payload FROM ({sales_adjustments.effective_sql()}) WHERE payload LIKE '%"in_no"%' OR payload LIKE '%"out_no"%' ORDER BY line_id"""):
        line=json.loads(record[0])
        matching=[(k,n,d) for k,n,d in _parts(line) if k in keys]
        if not matching:
            continue
        related.append(line)
        for k,n,detail in matching:
            items.setdefault(k,[]).append((line,n,detail))
    if not related:
        return []
    states,_,_=desk._statuses(db,related,rights)
    saved={}
    for row in db.execute("SELECT payload,actor FROM sd_changes WHERE action='invoice_total' ORDER BY id"):
        value=json.loads(row[0])
        saved[(value['side'],value['number'])]=(value,row[1])
    result=[]
    for key,parts in items.items():
        side,no=key
        amount=sum(n for _,n,_ in parts)
        valid=0<=amount<=2**53-1
        issue='' if valid else '合计金额超限'
        evidence=[]
        for line,n,detail in parts:
            source=line['source']
            state=states[source['line_id']]
            if state['hold'] or not line.get('invoice') or desk._invoice_flags(line,desk._totals(line)):
                issue='关联行需复核，暂停整票确认'
            evidence.append([source['line_id'],detail,n])
        fingerprint=hashlib.sha256(desk._json(evidence).encode()).hexdigest()
        prior,actor=saved.get(key,({},''))
        verified=not issue and prior.get('fingerprint')==fingerprint and prior.get('amount')==amount
        result.append(dict(side=side,number=no,count=len(parts),amount=amount if valid else None,
                           fingerprint=fingerprint,issue=issue,verified=verified,
                           actor=actor if verified else '',changed=bool(prior and not verified),
                           orders=list(dict.fromkeys(l['source']['order_no'] for l,_,_ in parts))))
    return sorted(result,key=lambda r:(r['verified'],r['side'],r['number']))


def verify(db,data,rights):
    import sales_desk as desk
    if not rights['finance']:
        raise PermissionError('需要财务岗位')
    side=data.get('side')
    no=desk._invoice_number(data,'number','票号')
    if side not in ('in','out','credit') or data['number']!=no.upper() or data.get('confirmed') is not True:
        raise ValueError('请核对发票方向、号码和整票总额')
    group=_groups(db,{(side,no)},rights)
    if not group or group[0]['fingerprint']!=data.get('fingerprint'):
        raise ValueError('票面明细有变，请刷新后再核对')
    current=group[0]
    if current['issue']:
        raise ValueError(current['issue'])
    if current['verified']:
        raise ValueError('整票已经核对')
    if desk._num(data,'amount','票面总额',0,2**53-1)!=current['amount']:
        raise ValueError('票面总额与全部关联行合计不符')
