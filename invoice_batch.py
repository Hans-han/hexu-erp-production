"""Submit internal applications or record external invoices in one atomic sales ledger revision."""
import json
import trade
import finance_control
import sales_adjustments
import invoice_totals
import incoming_invoice

FIELDS = {'line_id', 'title_id', 'in_no', 'incoming', 'in_qty', 'in_amount',
          'in_diff_reason', 'in_diff_confirmed', 'receipt_qty', 'receipt_ref', 'note'} | invoice_totals.FACE_FIELDS
REUSE_FIELDS = {'line_id', 'reuse_incoming', 'review_confirmed'}


def _reuse(entry, line):
    """Re-read both sides from the locked ledger. A draft is never evidence."""
    import sales_desk as desk
    if entry.get('reuse_incoming') is not True or entry.get('review_confirmed') is not True:
        raise ValueError('请先核实已登记进项，再确认审核本批申请')
    request = line.get('invoice_request') or {}
    saved = line.get('incoming_invoice')
    if request.get('status') != 'pending' or not saved:
        raise ValueError('仅待审核申请可沿用本行已登记的进项')
    receipt = incoming_invoice.checked_receipt(saved, line, desk._totals(line))
    desk._text(saved, 'actor', '进项登记人')
    desk._day(saved.get('day'))
    mapped = line.get('name_map')
    if mapped and mapped.get('supplier') != receipt['supplier']:
        raise ValueError('已登记进项与品名映射的供应商不符')
    return dict(entry, title_id=request['title_id'], note=request.get('note', ''),
                **{k: v for k, v in receipt.items() if k in incoming_invoice.DETAIL_FIELDS})


def mark_duplicates(db, lines):
    """The pasted order/SKU pair must identify a single outstanding handoff globally."""
    wanted = {(line['source']['order_no'], line['sku']): 0 for line in lines
              if (line.get('invoice') or {}).get('handoff') and not line['invoice'].get('issued')}
    if not wanted:
        return
    sql = f"""SELECT payload FROM ({sales_adjustments.effective_sql()}) WHERE payload LIKE '%"handoff"%'"""
    for row in db.execute(sql):
        other = json.loads(row[0])
        inv = other.get('invoice') or {}
        if inv.get('handoff') and not inv.get('issued') and not inv.get('withdrawn'):
            pair = other['source']['order_no'], other['sku']
            if pair in wanted:
                wanted[pair] += 1
    for line in lines:
        if wanted.get((line['source']['order_no'], line['sku']), 0) > 1:
            line['duplicate_handoff'] = True


def submit(db, who, data, version):
    import sales_desk as desk

    rights = desk._rights(who)
    if not rights['finance']:
        desk._denied()
    action = data.get('action', 'invoice_batch')
    if action not in ('invoice_batch', 'invoice_handoff_batch', 'invoice_issued_batch'):
        raise ValueError('未知批量开票操作')
    recording = action == 'invoice_issued_batch'
    handing_off = action == 'invoice_handoff_batch'
    transition = 'invoice_handoff' if handing_off else 'invoice_issued' if recording else 'invoice'
    fields = FIELDS if transition == 'invoice' else desk._ALLOWED[transition]
    entries = data.get('entries')
    if not isinstance(entries, list) or not 1 <= len(entries) <= 50:
        raise ValueError('每批请选择 1 至 50 行开票申请')
    today = trade.today().isoformat()
    db.execute('SAVEPOINT sd_invoice_batch')
    try:
        current = db.execute('SELECT COALESCE(MAX(id),0) FROM sd_changes').fetchone()[0]
        if version != current or desk._num(data, 'version', '记录版本') != current:
            raise ValueError('版本已变化，请刷新后重新核对')
        finance_control.ensure_open_day(db, today)
        lines = {}
        resolved = []
        for index, entry in enumerate(entries, 1):
            reuse = (transition == 'invoice' and isinstance(entry, dict)
                     and ('reuse_incoming' in entry or 'review_confirmed' in entry))
            if not isinstance(entry, dict) or entry.keys() - (REUSE_FIELDS if reuse else fields):
                raise ValueError(f'第 {index} 行申请格式不正确，请重新核对')
            key = desk._id(entry)
            if key in lines:
                raise ValueError(f'第 {index} 行商品重复，请勿重复申请')
            line = desk._load(db, key)
            if not line or line['source']['line_id'] != key:
                raise ValueError(f'第 {index} 行需先核价并保存订单行')
            if recording or handing_off:
                inv = line.get('invoice') or {}
                if handing_off and (not inv or inv.get('handoff') or inv.get('issued') or inv.get('withdrawn')):
                    raise ValueError(f'第 {index} 行须为未交接的待开票申请')
                if recording and (not inv.get('handoff') or inv.get('issued') or inv.get('withdrawn')):
                    raise ValueError(f'第 {index} 行须已交接且未回录实票')
            elif line.get('invoice') is not None:
                raise ValueError(f'第 {index} 行已有开票申请，请单独复核')
            elif line.get('invoice_kind') not in desk.INVOICE_KINDS:
                raise ValueError(f'第 {index} 行请先选定票种')
            lines[key] = line
            try:
                resolved.append(_reuse(entry, line) if reuse else entry)
            except ValueError as error:
                raise ValueError(f'第 {index} 行：{error}') from None
        entries = resolved

        # Use one order snapshot for every line. Original periods remain immutable.
        states, verified_sources, _ = desk._statuses(db, list(lines.values()), rights)
        inventory = None
        if transition == 'invoice' and any(line.get('name_map') for line in lines.values()):
            import invoice_aliases
            import invoice_names
            inventory = invoice_aliases.Inventory(invoice_names._products())
        if recording or handing_off:
            import invoice_export
            if recording:
                mark_duplicates(db, lines.values())
                for index, line in enumerate(lines.values(), 1):
                    if line.get('duplicate_handoff'):
                        raise ValueError(f'第 {index} 行订单号和 SKU 对应多条待回录申请，请逐行核对')
            titles = {row['id']: dict(row) for row in db.execute('SELECT * FROM sd_titles')}
            issues, _ = invoice_export.review_candidates(db, list(lines.values()), rights, states, titles, check_platform=not recording)
        faces = (invoice_totals.prepare_faces(entries, lines, who['name'], today)
                 if transition == 'invoice' else {})
        applications = []
        for index, (entry, (key, line)) in enumerate(zip(entries, lines.items()), 1):
            state = states[key]
            if state['closed'] or sales_adjustments.pending(db, key) or sales_adjustments.latest(db, key):
                raise ValueError(f'第 {index} 行已关账或有跨期调整，请单独复核')
            if state['hold']:
                raise ValueError(f"第 {index} 行：{state['hold']}")
            if recording or handing_off:
                if key in issues:
                    raise ValueError(f'第 {index} 行：{issues[key]}，请先复核')
                application = entry
            else:
                totals = desk._totals(line)
                application = dict(entry, kind=line['invoice_kind'], name=(line.get('name_map') or {}).get('outgoing',line['source']['goods_name']),
                                   amount=totals['net'], out_qty=desk._invoice_qty(line, totals))
            try:
                desk._invoice(db, transition, application, line, who['name'], today, face=faces.get(key),
                              live=verified_sources.get(key), inventory=inventory)
                if recording or handing_off:
                    # Make earlier rows visible to invoice and handoff reference checks.
                    # A later conflict rolls back every row and the journal together.
                    db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?', (desk._json(line), key))
            except ValueError as error:
                raise ValueError(f'第 {index} 行：{error}') from None
            applications.append(application)

        if transition == 'invoice':
            db.executemany('UPDATE sd_lines SET payload=? WHERE line_id=?',
                           [(desk._json(line), key) for key, line in lines.items()])
        payload = dict(action=action, version=current, entries=applications)
        record = db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)',
                            (who['name'], action, desk._json(payload)))
        result = dict(ok=True, version=record.lastrowid, count=len(lines))
    except Exception:
        db.execute('ROLLBACK TO sd_invoice_batch')
        raise
    finally:
        db.execute('RELEASE sd_invoice_batch')
    return result
