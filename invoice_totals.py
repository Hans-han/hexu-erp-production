"""Reconcile an actual face total across every saved line, including other periods."""
import hashlib
import json
import sales_adjustments
import invoice_corrections
import incoming_invoice
import invoice_need

FIELDS = {'side','number','fingerprint','amount','confirmed'}


def _parts(line):
    # One supplier allocation per sales line. A later sales application copies
    # its inputs and must never change the fingerprint or double the amount.
    inv=line.get('incoming_invoice') or line.get('invoice') or {}
    if inv.get('in_no'):
        detail={k:inv.get(k) for k in ('in_no','incoming','in_qty','in_amount','in_diff_reason')}
        detail.update({k:inv[k] for k in ('receipt_qty','receipt_ref','in_face') if k in inv})
        if line.get('incoming_invoice'):
            detail.update({k:inv.get(k) for k in ('supplier','reason','actor','day','correction_reason')})
            detail['revision'] = 1 + len(inv.get('history', []))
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
    holds=invoice_need.agreement_issues(db,related)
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
            standalone = side == 'in' and line.get('incoming_invoice')
            if standalone:
                # This receipt is independent of any later handoff or refund.
                try:
                    incoming_invoice.checked_receipt(standalone, line, desk._totals(line))
                    desk._text(standalone, 'actor', '进项登记人')
                    desk._day(standalone.get('day'))
                    problem = False
                except (ValueError, TypeError, KeyError):
                    problem = True
            else:
                problem = not line.get('invoice') or desk._invoice_flags(line,desk._totals(line))
            if source['line_id'] in holds:
                issue='关联行分销关系待复核，暂停整票确认'
            elif state['hold'] or problem:
                issue='关联行需复核，暂停整票确认'
            evidence.append([source['line_id'],detail,n])
        fingerprint=hashlib.sha256(desk._json(evidence).encode()).hexdigest()
        prior,actor=saved.get(key,({},''))
        verified=not issue and prior.get('fingerprint')==fingerprint and prior.get('amount')==amount
        if side=='in' and any(d.get('in_face') for _,_,d in parts):
            # A single approval records the face evidence for the whole batch.
            # Verify membership and allocation again across all periods and filters.
            face=parts[0][2].get('in_face')
            if (not isinstance(face,dict) or any(d.get('in_face')!=face for _,_,d in parts)
                    or face.get('amount')!=amount or face.get('count')!=len(parts)
                    or face.get('allocation')!=_allocation([line for line,_,_ in parts])
                    or sum(desk._totals(line)['supply_total'] for line,_,_ in parts)!=amount):
                issue='进项整票明细有变，需重新核对整票'
            elif any(not face_supplier_matches(line, face) for line, _, _ in parts):
                issue='整票抵差缺少同一供应商的确认依据，需重新核对'
            verified=not issue
            actor=face.get('actor','') if verified else ''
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


FACE_FIELDS = {'in_face_amount', 'in_face_confirmed', 'in_face_reason'}


def _allocation(lines):
    """Bind approved amounts to immutable ledger keys, independent of sort order."""
    import sales_desk as desk
    values = sorted([line['source']['line_id'], desk._totals(line)['supply_total'],
                     line['invoice']['in_amount']] for line in lines)
    return hashlib.sha256(desk._json(values).encode()).hexdigest()


def prepare_faces(entries, lines, actor, day):
    """Accept per-line allocation differences only inside one balanced invoice."""
    import sales_desk as desk
    grouped = {}
    for entry in entries:
        number = desk._invoice_number(entry, 'in_no', '进票号码').upper()
        line = lines[entry['line_id']]
        amount = desk._num(entry, 'in_amount', '进票金额')
        supply = desk._totals(line)['supply_total']
        grouped.setdefault(number, []).append((entry, line, amount, supply))

    faces = {}
    for number, rows in grouped.items():
        suppliers = {_supplier(line) for _, line, _, _ in rows}
        if len(suppliers - {None, ''}) > 1:
            raise ValueError('同一张进项发票不能跨供应商抵差')
        if all(amount == supply for _, _, amount, supply in rows):
            if any(FACE_FIELDS.intersection(entry) for entry, *_ in rows):
                raise ValueError('进项行金额一致，请清除整票差异说明及确认')
            continue
        if None in suppliers:
            raise ValueError('整票抵差要求每行先核对供应商，再一次提交')
        supplier = next(iter(suppliers))
        amount_sum = sum(amount for _, _, amount, _ in rows)
        if len(rows)<2 or amount_sum != sum(supply for _, _, _, supply in rows):
            raise ValueError(f'进项票 {number} 行金额与供货额不符，请按同一票号核对整票总额')
        reason = None
        allocation = []
        for entry, line, amount, _ in rows:
            total = desk._num(entry, 'in_face_amount', '进项票面总额', 1, 2**53 - 1)
            if total != amount_sum or entry.get('in_face_confirmed') is not True:
                raise ValueError('请核对并确认进项整票总额与供货额合计一致')
            note = desk._text(entry, 'in_face_reason', '进项整票金额差异说明', size=200)
            if reason is not None and note != reason:
                raise ValueError('同一进项票的整票金额差异说明应一致')
            reason = note
            allocation.append(dict(line, invoice=dict(in_amount=amount)))
        face = dict(amount=amount_sum, count=len(rows), reason=reason, actor=actor,
                    day=day, supplier=supplier, allocation=_allocation(allocation))
        for entry, *_ in rows:
            faces[entry['line_id']] = face
    return faces


def _supplier(line):
    value = (line.get('incoming_invoice') or (line.get('invoice') or {}).get('name_map')
             or line.get('name_map') or {}).get('supplier')
    return (value.strip() or None) if isinstance(value, str) else None


def face_supplier_matches(line, face):
    supplier = _supplier(line)
    return bool(supplier and isinstance(face, dict) and face.get('supplier') == supplier)


def ensure_unsealed(db, number, face, *, line=None):
    # Ordinary legacy applications still invalidate a prior total when a new
    # member arrives. New independent entries respect already confirmed groups.
    standalone = bool(line and line.get('incoming_invoice'))
    supplier = _supplier(line) if line else None
    peers = False
    same = False
    for other in invoice_corrections.matching(db, number):
        prior = other.get('incoming_invoice') or other.get('invoice') or {}
        if prior.get('in_no', '').upper() != number.upper():
            continue
        if face or prior.get('in_face'):
            raise ValueError('进项票号已有其他明细，整票差异必须一次提交，不能重复或追加')
        if line and line['source']['line_id'] == other['source']['line_id']:
            same = True
            continue
        peers = True
        standalone = standalone or bool(other.get('incoming_invoice'))
        if supplier and _supplier(other) and supplier != _supplier(other):
            raise ValueError('同一张进项发票不能跨供应商')
    if peers and standalone and not same:
        groups = _groups(db,{('in', number.upper())},dict(finance=True, edit=True, source=True))
        if any(g['verified'] for g in groups):
            raise ValueError('进项整票已核对，不允许追加明细')


def check_face_action(db, action, line):
    inv = line.get('invoice') or {}
    if not inv.get('in_face'):
        return
    number = inv['in_no'].upper()
    if action in ('invoice_handoff', 'invoice_issued'):
        groups = _groups(db, {('in', number)}, dict(finance=True, edit=True, source=True))
        if not groups or not groups[0]['verified']:
            raise ValueError('进项整票异常，请复核同票全部明细')
    if action == 'invoice_withdraw':
        for other in invoice_corrections.matching(db, number):
            peer = other.get('invoice') or {}
            if peer.get('in_no', '').upper() == number and peer.get('issued'):
                raise ValueError('同一进项整票已有销项实票，请保留原进项依据')
