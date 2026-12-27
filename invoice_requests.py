"""Sales' invoice requests are not finalized applications or issued invoices."""
import json
import secrets

import invoice_corrections
import invoice_export
import invoice_batch
import invoice_need
import sales_adjustments
import trade

ACTIONS = {
    'invoice_request': {'entries'},
    'invoice_return': {'entries'},
    'invoice_ack': {'entries'},
}
STATES = ('all', 'pending', 'returned', 'ready', 'handoff', 'issued', 'blocked')
LIMIT = 50


def pending(line):
    return (line.get('invoice_request') or {}).get('status') == 'pending'


def problem(line, totals):
    """Before approving an intent, also compare its original quantity and net."""
    import sales_desk as desk
    if line['source']['status'] != '9090':
        return '订单完成后才能申请开票'
    if not line['source']['goods_name']:
        return '原单缺少商品名'
    hold=invoice_need.platform_hold(line)
    if hold:
        return hold
    if totals['pending']:
        return '请先处理未完成售后'
    qty = desk._invoice_qty(line, totals)
    if totals['net'] <= 0 or qty <= 0:
        return '售后净额或件数不足，不能申请开票'
    if pending(line):
        request = line['invoice_request']
        if request['amount'] != totals['net'] or request['qty'] != qty:
            return '申请后净额或数量发生变化，请退回后重提'
    return ''


def status(line):
    import sales_desk as desk
    inv = line.get('invoice')
    if inv:
        if line.get('hold') or desk._invoice_flags(line, desk._totals(line)):
            return 'blocked'
        if inv.get('issued'):
            return 'issued'
        if line.get('closed'):
            return 'blocked'
        return 'handoff' if inv.get('handoff') else 'ready'
    if pending(line):
        if line.get('hold') or line.get('closed') or problem(line, desk._totals(line)):
            return 'blocked'
        return 'pending'
    return 'returned' if line.get('invoice_request') else 'none'


def approve(line, checked, totals):
    """Called by single and batch finance paths after three-way verification."""
    request = line.get('invoice_request')
    if request is None:
        return
    if pending(line):
        issue = problem(line, totals)
        if issue:
            raise ValueError(issue)
        if (request['title_id'] != checked['title']['id'] or request['title'] != checked['title']['title']
                or request['kind'] != checked['kind']):
            raise ValueError('抬头或票种与销售申请不符，请退回后重提')
        checked['request'] = dict(request, status='approved')
        checked['note'] = checked['note'] or request['note']
    line.pop('invoice_request')


def _transition(db, entry, line, actor, today, returning):
    import sales_desk as desk
    if line.get('invoice'):
        raise ValueError('已进入财务开票流程，请勿重复提交')
    if returning:
        if not pending(line):
            raise ValueError('仅可退回待审核的销售申请')
        reason = desk._text(entry, 'reason', '退回原因', size=200)
        request = line['invoice_request']
        # A finance return reopens the request, not the independently confirmed
        # invoice preference. For legacy requests with no provenance, retain
        # the current valid choice; an authorized explicit change remains available.
        prior_kind = request.get('preselected_kind', line.get('invoice_kind') or request.get('kind'))
        request.update(status='returned', reason=reason, returned_by=actor, returned_day=today)
        if prior_kind in desk.INVOICE_KINDS:
            line['invoice_kind'] = prior_kind
        else:
            line.pop('invoice_kind', None)
        return
    invoice_need.guard(line, 'invoice_request')
    invoice_need.require_current(db, line)
    if pending(line):
        raise ValueError('已提交财务审核，请勿重复申请')
    totals = desk._totals(line)
    issue = problem(line, totals)
    if issue:
        raise ValueError(issue)
    kind = entry.get('kind')
    if kind not in desk.INVOICE_KINDS:
        raise ValueError('请选择普票或专票')
    prior_kind = line.get('invoice_kind') or None
    if prior_kind and prior_kind != kind:
        raise ValueError('与已确认票种不符，请先核对开票需求')
    title_id = desk._num(entry, 'title_id', '发票抬头', 1)
    title = db.execute('SELECT title,tax FROM sd_titles WHERE client=? AND id=?',
                       (line['client'], title_id)).fetchone()
    if not title or not title['title']:
        raise ValueError('请选择该客户的抬头')
    if kind == '专票' and not title['tax']:
        raise ValueError('专票需使用有税号的抬头')
    line['invoice_kind'] = kind
    line.pop('reselect_title', None)
    line['invoice_request'] = dict(status='pending', kind=kind, preselected_kind=prior_kind,
                                   title_id=title_id, title=title['title'],
                                   actor=actor, day=today, reason='', amount=totals['net'],
                                   qty=desk._invoice_qty(line, totals),
                                   note=desk._text(entry, 'note', '开票备注', False, 200))


def write(db, who, rights, data, today):
    import sales_desk as desk
    returning = data['action'] == 'invoice_return'
    receiving = data['action'] == 'invoice_ack'
    if not rights['edit'] or ((returning or receiving) and not rights['finance']):
        desk._denied()
    entries = data.get('entries')
    if not isinstance(entries, list) or not 1 <= len(entries) <= LIMIT:
        raise ValueError('每次请选择 1 至 50 行商品')
    fields = {'line_id', 'reason'} if returning else {'line_id', 'kind', 'title_id', 'note'}
    if receiving:
        fields = {'line_id'}
    batch = None if receiving or returning else 'KP-' + secrets.token_hex(8).upper()
    lines = {}
    for index, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or entry.keys() - fields:
            raise ValueError(f'第 {index} 行表单格式不正确')
        key = desk._id(entry)
        if key in lines:
            raise ValueError(f'第 {index} 行商品重复')
        line = desk._load(db, key)
        if line is None or line['source']['line_id'] != key:
            raise ValueError(f'第 {index} 行请先核价登记')
        lines[key] = line
    states, _, _ = desk._statuses(db, list(lines.values()), rights)
    for index, (entry, (key, line)) in enumerate(zip(entries, lines.items()), 1):
        state = states[key]
        if state['closed'] or sales_adjustments.pending(db,key) or sales_adjustments.latest(db,key):
            raise ValueError(f'第 {index} 行已关账或有跨期调整')
        # An obsolete snapshot blocks new requests but must not trap a stale intent.
        if state['hold'] and not returning:
            raise ValueError(f"第 {index} 行：{state['hold']}")
        try:
            if receiving:
                if not pending(line) or line.get('invoice'):
                    raise ValueError('仅能签收待审核申请')
                request = line['invoice_request']
                issue = problem(line, desk._totals(line))
                if issue:
                    raise ValueError(issue)
                title = db.execute('SELECT title,tax FROM sd_titles WHERE id=? AND client=?',
                                   (request['title_id'],line['client'])).fetchone()
                if not title or title['title'] != request['title'] or (request['kind']=='专票' and not title['tax']):
                    raise ValueError('申请抬头已变化，请退回后重提')
                invoice_need.require_current(db, line)
                if request.get('received'):
                    raise ValueError('该行已由财务签收，请刷新查看')
                # Acknowledging receipt is optional. It neither approves a sale
                # nor locks another authorized reviewer out of handling it.
                request['received'] = dict(actor=who['name'], day=today)
            else:
                _transition(db, entry, line, who['name'], today, returning)
                if batch:
                    line['invoice_request']['batch'] = batch
        except ValueError as exc:
            raise ValueError(f'第 {index} 行：{exc}') from None

    db.execute('SAVEPOINT sd_request')
    try:
        if data['version'] != db.execute('SELECT COALESCE(MAX(id),0) FROM sd_changes').fetchone()[0]:
            raise ValueError('版本已变化，请刷新后重新核对')
        db.executemany('UPDATE sd_lines SET payload=? WHERE line_id=?',
                       [(desk._json(line), key) for key, line in lines.items()])
        journal = dict(version=data['version'], day=today, entries=entries)
        if batch:
            journal['batch'] = batch
        change = db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)',
                            (who['name'], data['action'], desk._json(journal)))
    except Exception:
        db.execute('ROLLBACK TO sd_request')
        raise
    finally:
        db.execute('RELEASE sd_request')
    result = dict(ok=True, count=len(lines), version=change.lastrowid)
    if batch:
        result['batch'] = batch
    return result


def _record_month(groups, line, month, today):
    """Gross blue invoice amounts by ERP entry date, including prior originals.
    Red notes stay in their own ledger and do not rewrite historical face amounts.
    When several rows share a number, show the last matched entry day.
    """
    import sales_desk as desk
    for invoice in invoice_corrections.issued_records(line):
        issued = invoice['issued']
        day = issued.get('day')
        if not isinstance(day, str) or not day.startswith(month + '-') or day > today:
            continue
        desk._day(day)
        number = desk._invoice_number(issued, 'out_no', '销项票号').upper()
        group = groups.setdefault(number, dict(out_no=number, client=line['client'], day=day,
                                                total=0, lines=0))
        if group['client'] != line['client']:
            raise ValueError('同一销项票号对应多个客户，请核对票面记录')
        group['day'] = max(group['day'], day)
        group['total'] += desk._num(issued, 'amount', '票面行金额', 1)
        group['lines'] += 1


def _month_summary(groups, month, offset, summary):
    total = sum(r['total'] for r in groups.values())
    if total > 2**53-1:
        raise ValueError('本月回录金额过大，请按关键词筛选')
    result = dict(month=month, total=total, count=len(groups),
                  lines=sum(r['lines'] for r in groups.values()))
    if not summary:
        ordered = sorted(groups.values(), key=lambda r: (r['day'], r['out_no']), reverse=True)
        if offset >= len(ordered):
            offset = max(0, (len(ordered)-1)//LIMIT * LIMIT)
        result.update(offset=offset, rows=ordered[offset:offset+LIMIT])
    return result


def read(db, data, rights, *, export=False):
    """Page after computing all matching status counts, across ledger batches."""
    import sales_desk as desk
    if not rights['finance']:
        desk._denied()
    today = trade.today().isoformat()
    month = today[:7]
    month_offset = trade.integer(data.get('month_offset', 0), '本月票号起始位置', 0, 1000000)
    summary = data.get('view') == 'invoice_summary'
    start, end = data.get('start'), data.get('end')
    if summary:
        start, end = start or '2000-01-01', end or today
    desk._period(start, end)
    q = desk.snapshot.search_query(data.get('q',''))
    selected = data.get('status', 'all')
    if selected not in STATES:
        raise ValueError('请选择有效的开票处理状态')
    offset = trade.integer(data.get('offset', 0), '起始位置', 0, 1000000)
    counts = {s: dict(count=0, total=0) for s in STATES}
    lines, candidates = [], []
    adjusted = {r[0] for r in db.execute("SELECT DISTINCT line_id FROM sd_adjustments WHERE state!='rejected'")}
    groups = {}
    # Include older sales with invoice registrations this month. The SQL string
    # search only narrows candidates; the recorded date is checked on each invoice.
    sql = f'''SELECT payload, day FROM ({sales_adjustments.effective_sql()})
              WHERE day BETWEEN ? AND ? OR (payload LIKE '%"out_no"%' AND payload LIKE ?)
              ORDER BY day DESC,line_id'''
    for rec in db.execute(sql, (start, end, '%'+month+'-%')):
        line = json.loads(rec[0])
        req = line.get('invoice_request') or (line.get('invoice') or {}).get('request') or {}
        batch_match = q and req.get('batch', '').casefold() == q
        if not batch_match and not desk._report_matches(line, q):
            continue
        _record_month(groups, line, month, today)
        inv = line.get('invoice')
        if not inv and invoice_need.value(line) == 'none':
            continue
        if not start <= rec[1] <= end or not (inv or line.get('invoice_request')):
            continue
        if len(lines) >= 20000:
            raise ValueError('开票池超过 20,000 行，请缩小日期范围或提供关键词')
        lines.append(line)
        if (inv and not inv.get('issued') and not inv.get('withdrawn')
                and line['source']['line_id'] not in adjusted):
            candidates.append(line)

    states, _, _ = desk._statuses(db, lines, rights)
    titles = {row['id']: dict(row) for row in db.execute('SELECT * FROM sd_titles ORDER BY id')}
    issues, incoming = invoice_export.review_candidates(db, candidates, rights, states, titles)
    rows = []
    awaiting = 0
    lookup = invoice_need.agreements(db) if lines else None
    for line in lines:
        key = line['source']['line_id']
        if pending(line):
            hold = invoice_need.agreement_block(lookup(line['source']) if lookup else None, line)
            if hold:
                issues[key] = hold
        totals = desk._project(line, states[key], rights)
        line.pop('distribution_review', None)
        line.update(totals)
        stage = classify(line, totals, titles, issues, adjusted)
        if stage == 'pending' and not line['invoice_request'].get('received'):
            awaiting += 1
        for name in ('all', stage):
            counts[name]['count'] += 1
            counts[name]['total'] += line['net']
            if abs(counts[name]['total']) > 2**53-1:
                raise ValueError('金额合计过大，请缩小日期范围')
        if not summary and selected in ('all', stage):
            if stage == 'ready':
                line['tax_verified'] = bool(incoming.get(line['invoice']['in_no'].upper(), {}).get('verified'))
            rows.append(line)
    month_issued = _month_summary(groups, month, month_offset, summary)
    if summary:
        return dict(counts=counts, month_issued=month_issued, awaiting_receipt=awaiting)
    if offset >= len(rows):
        offset = max(0, (len(rows)-1)//LIMIT * LIMIT)
    page = rows if export else rows[offset:offset+LIMIT]
    invoice_batch.mark_duplicates(db, page)
    clients = {r['client'] for r in page}
    return dict(rows=page, counts=counts, awaiting_receipt=awaiting, month_issued=month_issued, total=len(rows), limit=LIMIT, offset=offset,
                invoice_titles=[t for t in titles.values() if t['client'] in clients])



def classify(line, totals, titles, issues, adjusted):
    """Use the same stage and exception reasons on the order and finance screens."""
    key = line['source']['line_id']
    request = line.get('invoice_request')
    inv = line.get('invoice')
    stage = status(line)
    if stage in ('ready', 'handoff') and (key in adjusted or key in issues or inv.get('withdrawn')):
        stage = 'blocked'
    if stage == 'pending' and key in issues:
        stage = 'blocked'
    if stage == 'pending':
        title = titles.get(request['title_id'])
        if (not title or title['client'] != line['client'] or title['title'] != request['title']
                or (request['kind'] == '专票' and not title['tax'])):
            line['hold'] = '申请抬头已变化，请退回后重提'
            stage = 'blocked'
    if stage == 'blocked' and not line['hold']:
        flags = (inv or {}).get('flags') or []
        line['hold'] = ('已关账' if line['closed'] else flags[0] if flags else
                        issues.get(key) or problem(line, totals) or '跨期调整或申请信息有变，请复核')
    line['status'] = stage
    return stage
