"""Sales list projection. No tax IDs, upstream invoices or allocation evidence."""
import json
import sales_adjustments
import invoice_requests
import invoice_export
import invoice_need
import incoming_invoice
import sales_receivables
import staff_modules


def _name_status(line, finance):
    """No invoice numbers, supplier notes, amounts or evidence on the sales list."""
    invoice = line.get('invoice') or {}
    receipt = line.get('incoming_invoice') or invoice
    mapping = invoice.get('name_map') or line.get('name_map') or {}
    original = line['source']['goods_name']
    incoming = receipt.get('incoming') or mapping.get('incoming', '')
    actual = bool(receipt.get('in_no'))
    status = '待核对'
    if incoming:
        if mapping and (incoming != mapping.get('incoming') or
                        (invoice.get('name') and invoice['name'] != mapping.get('outgoing'))):
            status = '品名不一致'
        elif mapping:
            names = [original, incoming, mapping['product']['name'], mapping['ledger'], mapping['outgoing']]
            status = '品名一致' if len(set(names)) == 1 else '异名已审核'
        elif original == incoming and invoice.get('name', original) == original:
            status = '品名一致'
        elif (receipt.get('confirmed') and receipt.get('reason') and
              invoice.get('name', original) == original and invoice.get('incoming', incoming) == incoming):
            status = '异名已审核'
        else:
            status = '品名不一致'
    return dict(name_status=status, incoming_name=incoming if finance else '',
                incoming_status='已收票' if actual else '待收票')


def read(db, who, rights, data):
    import sales_desk as desk
    if not rights['edit']:
        desk._denied()
    raw = data.get('ids')
    if not isinstance(raw, str) or len(raw) > 4096:
        raise ValueError('请选择本页的销售明细')
    try:
        keys = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError('无法识别销售明细') from None
    if not isinstance(keys, list) or not 1 <= len(keys) <= 50:
        raise ValueError('一次可查看 1 至 50 行')
    keys = list(dict.fromkeys(desk._id({'line_id': key}) for key in keys))
    marks = ','.join('?' for key in keys)
    statement = f'SELECT payload FROM ({sales_adjustments.effective_sql()}) WHERE line_id IN ({marks})'
    lines = [json.loads(row[0]) for row in db.execute(statement, keys)]
    priced = {line['source']['line_id'] for line in lines}
    drafts = incoming_invoice.draft_status(db, keys) if rights['finance'] else set()
    unpriced = invoice_need.unpriced(db, [key for key in keys if key not in priced], drafts)
    if not lines:
        return dict(items=[], unpriced=unpriced)
    states, sources, _ = desk._statuses(db, lines, rights)
    modules = staff_modules.selection(db, who)
    show_cash = rights['finance'] and (modules is None or {'finance', 'collection'} <= set(modules))
    if show_cash:
        sales_receivables.report_rows(db, lines, who)
    titles = {}
    clients = list({line['client'] for line in lines})
    where = ','.join('?' for _ in clients)
    full_titles = {}
    for t in db.execute(f'SELECT * FROM sd_titles WHERE client IN ({where}) ORDER BY id', clients):
        full_titles[t['id']] = dict(t)
        titles.setdefault(t['client'], []).append(dict(id=t['id'], title=t['title'], has_tax=bool(t['tax'])))
    adjusted = {r[0] for r in db.execute(
        f"SELECT DISTINCT line_id FROM sd_adjustments WHERE line_id IN ({marks}) AND state!='rejected'", keys)}
    candidates = [line for line in lines if line.get('invoice') and not line['invoice'].get('issued')
                  and not line['invoice'].get('withdrawn')
                  and line['source']['line_id'] not in adjusted]
    # Only the stage is returned, without exposing other lines in the same invoice.
    issues, _ = invoice_export.review_candidates(db, candidates, dict(rights, finance=True), states, full_titles)
    items = []
    lookup = invoice_need.agreements(db)
    for line in lines:
        row = line['source']
        key = row['line_id']
        client = line['client']
        options = titles.get(client, [])
        totals = desk._totals(line)
        qty = desk._invoice_qty(line, totals)
        state = states[key]
        hold = (state['hold'] or ('原月已关账' if state['closed'] else '')
                or ('订单未完成' if row['status'] != '9090' else '')
                or ('售后处理中' if totals['pending'] else '')
                or ('无可开票数量或金额' if qty <= 0 or totals['net'] <= 0 else '')
                or ('原单缺少品名' if not row['goods_name'] else '')
                or ('请联系财务补充客户抬头' if not options else ''))
        terms = lookup(sources[key]['row'] if key in sources else row) if lookup else None
        distribution_hold = invoice_need.agreement_block(terms, line)
        if distribution_hold and invoice_requests.pending(line):
            issues[key] = distribution_hold
        hold = hold or distribution_hold
        need = invoice_need.value(line)
        need_lock = invoice_need.lock_reason(line, state, key in adjusted)
        if need == 'none':
            hold = invoice_need.NO_INVOICE
        payment = {}
        if show_cash:
            ar = line.get('receivable')
            cash = line.get('collection') or {}
            payment['payment'] = (dict(bill=ar['bill'], balance=cash.get('balance'),
                                       issue=cash.get('issue') or ('待复核' if not cash else ''),
                                       status=cash.get('status', ''), owner=cash.get('owner', ''),
                                       excess=cash.get('excess', 0))
                                  if ar else dict(can_confirm=not distribution_hold and not state['hold'] and not state['closed']
                                      and not totals['pending'] and totals['net'] > 0 and row['status']=='9090'))
        allocation = line.get('attribution') or {}
        request = line.get('invoice_request') or (line.get('invoice') or {}).get('request')
        summary = {k: request.get(k) for k in ('actor','day','kind','title','title_id','note','reason','status','batch')} if request else None
        invoice = line.get('invoice') or {}
        steps = [('销售提交', request)]
        if request and request.get('received'):
            steps.append(('财务签收', request['received']))
        if request and request.get('status') == 'returned':
            steps.append(('财务退回', dict(actor=request.get('returned_by'),day=request.get('returned_day'))))
        steps.extend([('财务审核' if request else '财务申请', invoice),
                      ('登记交接', invoice.get('handoff')), ('实票回录', invoice.get('issued'))])
        timeline = [dict(label=label, actor=event.get('actor'), day=event.get('day'))
                    for label,event in steps if event and event.get('day')]
        desk._project(line, state, dict(rights, finance=True))
        status = invoice_requests.classify(line, totals, full_titles, issues, adjusted)
        if status == 'blocked':
            hold = line['hold'] or hold
        elif status in ('none','returned') and not hold:
            # Apply the same preflight as the write side before the salesperson
            # selects any lines. Never use this hint as a substitute for rechecking.
            hold = ('存在跨期调整，请先复核' if key in adjusted else invoice_requests.problem(line, totals))
        items.append(dict(line_id=key, client=client, invoice_need=need, need_lock=need_lock,
                          invoice_token=invoice_need.invoice_token(sources[key]['row'], terms) if key in sources else None,
                          distribution_hold=distribution_hold, reselect_title=bool(line.get('reselect_title')),
                          **_name_status(line, rights['finance']), **payment,
                          **(dict(name_map={k:line['name_map'][k] for k in ('incoming','product','ledger','outgoing')})
                             if rights['finance'] and line.get('name_map') else {}), net=totals['net'], sale=line['sale'],
                          timeline=timeline, gross=totals['gross'], refund=totals['refund'],
                          owner=allocation.get('owner',''), spend=allocation.get('spend'),
                          invoice_kind=line.get("invoice_kind"), status=status, hold=hold, titles=options, invoice_request=summary,
                          qty=qty, name=row['goods_name'], order_no=row['order_no'], sku=line['sku']))
        if (drafts and key in sources and items[-1]['incoming_status'] == '待收票'
                and invoice_need.matches_unpriced(line, sources[key]['row'])
                and (key, invoice_need._choice_identity(row, terms)) in drafts):
            items[-1]['incoming_status'] = '进项草稿'
    return dict(items=items, unpriced=unpriced)
