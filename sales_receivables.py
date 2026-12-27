"""Finance-confirmed balances for sales lines. Do not infer a debt from a price or invoice."""
import json
import unicodedata

import sales_adjustments
import order_snapshot

import finance_control
import trade
import prepayments


RETURN_FIELDS = {'line_id','confirmed','original','ref','paid_on','amount','evidence','received'}
FIELDS = {'line_id','bill','company','amount','issued','days','confirmed','evidence','received'}


def norm(value):
    return ''.join(unicodedata.normalize('NFKC', value).casefold().split())


def _item(line):
    return 'S' + line['source']['line_id']


def _receipts(db, item):
    return db.execute("""SELECT COALESCE(SUM(CASE WHEN item=? THEN amount ELSE -amount END),0)
                         FROM cd_proofs WHERE item IN (?,?)""", (item,item,'refund:'+item)).fetchone()[0]


def _cash_totals(db):
    """Read both directions once even on a large worklist."""
    paid = dict(db.execute("SELECT item,SUM(amount) FROM cd_proofs WHERE item LIKE 'S%' GROUP BY item"))
    returned = dict(db.execute("SELECT substr(item,8),SUM(amount) FROM cd_proofs WHERE item GLOB 'refund:S*' GROUP BY item"))
    return paid, returned


def received_preview(db, item):
    # Standalone sales workspaces may not have the collections module installed.
    # Limit this fallback to the initial form, never to a payment or posting check.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cd_proofs'").fetchone():
        return 0
    return _receipts(db, item)


def return_history(db, item):
    return trade.rows(db, """SELECT p.ref,r.original,p.paid_on,p.amount,p.evidence,p.actor
                              FROM cd_proofs p JOIN cd_returns r ON r.ref=p.ref
                              WHERE p.item=? ORDER BY p.paid_on DESC,p.ref""", ('refund:'+item,))


def receipts(db, item):
    return trade.rows(db, """SELECT p.ref,p.payer,p.payee,p.paid_on,p.amount,
                      p.amount-COALESCE((SELECT SUM(a.amount) FROM cd_returns r JOIN cd_proofs a
                          ON r.ref=a.ref WHERE r.original=p.ref),0) AS available
                      FROM cd_proofs p WHERE p.item=? ORDER BY p.paid_on DESC,p.ref""", (item,))


def return_receipt(db, line, totals, data, who, today, *, adjusted=False):
    """Record actual outward cash against a receipt. Do not revise the original or send funds."""
    import collection_desk
    import sales_desk
    if not collection_desk._access(who)['finance']:
        raise PermissionError('需要财务岗位')
    if finance_control.approval_needed(db):
        raise ValueError('已启用双人审批，不能单人登记退回凭证')
    old = line.get('receivable')
    if not old or line['source']['status']!='9090' or totals['pending']:
        raise ValueError('请先确认应收和售后处理结果')
    if line.get('invoice') and sales_desk._invoice_flags(line, totals):
        raise ValueError('开票明细有差异，请先复核')
    if not adjusted:
        finance_control.ensure_open_day(db,old['issued'])
    item = _item(line)
    paid = _receipts(db,item)
    if sales_desk._num(data,'received','当前净收')!=paid:
        raise ValueError('收款已更新，请重新核对')
    original = prepayments.bank_ref(collection_desk._text(data,'original','原收款流水号',80))
    payment = next((p for p in receipts(db,item) if p['ref']==original), None)
    if not payment or payment['payee']!=old['company']:
        raise ValueError('请选择本单的原收款凭证')
    if not adjusted:
        finance_control.ensure_open_day(db,payment['paid_on'])
    proof = collection_desk._proof(db, dict(data, payer=payment['payee'], payee=payment['payer']),
                                   'refund:'+item,who,today)
    value, day = proof['amount'], proof['paid_on']
    if value>payment['available'] or value>paid-totals['net']:
        raise ValueError('退回金额不能超过原流水剩余金额和当前超收金额')
    if day<payment['paid_on']:
        raise ValueError('退回日期不能早于原到账日')
    # Check each cutoff, including subsequent returns if a voucher is backdated.
    changes = [(t['day'], t['refund']) for t in line['tickets'] if t['state']=='已确认']
    changes += [(r['paid_on'],-r['amount']) for r in return_history(db,item)]
    changes.append((day,-value))
    remaining = 0
    for _, delta in sorted(changes, key=lambda p:(p[0],-p[1])):
        remaining += delta
        if remaining<0:
            raise ValueError('该日已确认的售后退款不足以覆盖退回金额')
    collection_desk._record(db,proof)
    db.execute('INSERT INTO cd_returns(ref,original) VALUES(?,?)',(proof['ref'],original))
    db.execute("""INSERT INTO cd_events(item,kind,actor,employee_id,day,note)
                  VALUES(?,?,?,?,?,?)""", (item,'sales_return',who['name'],who['id'],today,
                  f"原流水 {original} · 退回流水 {proof['ref']} · {value} 分"))


def report_rows(db, lines, who):
    import collection_desk
    if not any(line.get('receivable') for line in lines):
        return
    pool,_ = collection_desk._lines(db,collection_desk._access(who))
    for line in lines:
        if not line.get('receivable'):
            continue
        r = pool.get(_item(line))
        if not r:
            continue
        values = {k:r[k] for k in ('status','owner','due','gross_received','returned','received','excess','issue')}
        values['balance'] = None if r['issue'] else max(0,r['balance'])
        line['collection'] = values


def adjustment(line, totals, received):
    """Refund reduces unpaid first as a proposal only. Finance confirms actual allocation."""
    old = line['receivable']
    reduction = old['net'] - totals['net']
    before = old['principal'] - received
    return dict(reduction=reduction, prior_balance=before,
                suggested=max(0, before-reduction), excess=max(0, received-totals['net']),
                maximum=max(0, min(old['principal'], totals['net'])-received))


def _stored(db):
    # Only sales lines explicitly admitted by finance have a corresponding event.
    if not db.execute("SELECT 1 FROM cd_events WHERE kind='sales_ar' LIMIT 1").fetchone():
        return []
    return [json.loads(row[0]) for row in db.execute(f"""
        SELECT l.payload FROM ({sales_adjustments.effective_sql()}) l JOIN
        (SELECT DISTINCT substr(item,2) AS line_id FROM cd_events WHERE kind='sales_ar') a
        ON a.line_id=l.line_id""")]


def _external_keys(rows):
    return {norm(r['bill'].split(' / ')[0] if r['origin']=='ERP' else r['bill'])
            for r in rows.values() if r['origin']!='销售对账'}


def candidates(db, data, who, access):
    """An unposted worklist. No admission, collection action or balance is implied."""
    import collection_desk
    import sales_desk
    import invoice_need
    import staff_modules
    from business_desks import SALES

    modules = staff_modules.selection(db, who)
    if (not access['finance'] or not access['source'] or
            modules is not None and not {'finance', 'sales', 'collection'}.issubset(modules)):
        raise PermissionError
    offset = trade.integer(data.get('offset', 0), '起始位置', 0, 1_000_000)
    term = order_snapshot.search_query(data.get('q',''),120)
    query = norm(term) if isinstance(term,str) else ''
    client = sales_desk._text(data, 'client', '客户', False)
    brand = sales_desk._text(data, 'brand', '品牌', False)

    # Keep external duplicates and fully written-off bills in the exclusion set.
    # Native receipts are keyed by order, not sales SKU. Do not apportion them.
    external = set()
    _, info = collection_desk._source(access, external)
    result = dict(rows=[], total=0, offset=offset, source=info, warning='')
    if info['state'] in ('error', 'stale'):
        return dict(result, warning='吉客云财务同步异常或已过期，请同步后再核对。')
    external.update(norm(r[0]) for r in db.execute(
        'SELECT order_no FROM tr_lines WHERE ar_cents!=0 OR received_cents!=0'))
    external.update(norm(r[0]) for r in db.execute('SELECT bill FROM cd_verified'))
    excluded = {row[0] for row in db.execute("SELECT substr(item,2) FROM cd_events WHERE kind='sales_ar'")}
    excluded.update(row[0] for row in db.execute("SELECT line_id FROM sd_adjustments WHERE state='pending'"))
    excluded.update(row[0] for row in db.execute("SELECT line_id FROM sd_return_evidence WHERE state='pending'"))
    collected, returned = _cash_totals(db)
    for r in db.execute("SELECT payload FROM fin_requests WHERE state='pending' AND path=?", (SALES,)):
        excluded.add(json.loads(r[0]).get('line_id'))

    lines = []
    today = trade.today().isoformat()
    for key, payload in db.execute(f"""
            SELECT line_id,payload FROM ({sales_adjustments.effective_sql()})
            WHERE day>(SELECT closed_through FROM fin_control WHERE id=1) AND day<=?
            ORDER BY day,line_id""", (today,)):
        if key in excluded:
            continue
        line = json.loads(payload)
        src, price = line['source'], line.get('price_check') or {}
        if (src['line_id'] != key or src['status'] != '9090' or src.get('gift') or
                not src['order_no'] or norm(src['order_no']) in external or line.get('receivable') or
                not line.get('sale') or not line.get('supply') or
                price.get('issues') and not price.get('confirmed') or
                client and client != line['client'] or brand and brand != line['brand']):
            continue
        if isinstance(term,tuple) and not order_snapshot.matches_pair(src,term):
            continue
        if query and not any(query in norm(v or '') for v in (
                src['order_no'], src.get('web_order_no'), src.get('goods_name'), line['sku'], line['client'], line['brand'])):
            continue
        totals = sales_desk._totals(line)
        if totals['net'] <= 0 or totals['pending'] or sales_desk._invoice_qty(line, totals) <= 0 or (
                line.get('invoice') and sales_desk._invoice_flags(line, totals)):
            continue
        item = _item(line)
        paid = collected.get(item, 0) - returned.get(item, 0)
        if paid < 0 or paid >= totals['net']:
            continue
        # Retain only the fields needed for one consistent snapshot check and display.
        lines.append(dict(source=src, observed_at=line['observed_at'], client=line['client'],
                          sale=line['sale'], distribution_review=line.get('distribution_review'),
                          brand=line['brand'], sku=line['sku'], net=totals['net'],
                          refund=totals['refund'], received=paid or None))

    states, _, window = sales_desk._statuses(db, lines, {'finance': True})
    if lines and (not window or window['stale']):
        return dict(result, warning='销售快照缺失、异常或已过期，请同步后再核对。')
    blocked = invoice_need.agreement_issues(db, lines)
    for row in lines:
        src = row.pop('source')
        state = states[src['line_id']]
        if state['closed'] or state['hold'] or src['line_id'] in blocked:
            continue
        if offset <= result['total'] < offset + 25:
            row.pop('sale')
            row.pop('distribution_review')
            row.pop('observed_at')
            row.update(line_id=src['line_id'], order_no=src['order_no'], goods_name=src.get('goods_name'),
                       ordered_on=src['ordered_at'][:10], status='已部分核销，余款待核' if row['received'] else '回款待核')
            if src.get('web_order_no'):
                row['web_order_no'] = src['web_order_no']
            result['rows'].append(row)
        result['total'] += 1
    return result


def admit(db, line, totals, data, who, today, *, adjusted=False):
    import collection_desk
    import sales_desk
    if finance_control.approval_needed(db):
        raise ValueError('已启用双人审批，不能由单人确认应收')
    if data.get('confirmed') is not True:
        raise ValueError('请先核实未收凭据，并排除重复应收')
    source = line['source']
    if source['status']!='9090' or totals['pending']:
        raise ValueError('请在订单完成、售后处理结束后核定')
    if line.get('invoice') and sales_desk._invoice_flags(line, totals):
        raise ValueError('开票明细有差异，请先复核')
    item = _item(line)
    old = line.get('receivable')
    if old and old['net']==totals['net']:
        raise ValueError('该商品行已入应收池，不能重复登记')
    if not old and db.execute("SELECT 1 FROM sd_return_evidence WHERE line_id=? AND state='pending'",
                              (source['line_id'],)).fetchone():
        raise ValueError('退货回库凭据尚在审核，请先完成复核')
    bill = sales_desk._text(data,'bill','应收明细号',size=80)
    company = sales_desk._text(data,'company','我方收款主体')
    issued = trade.date_value(data.get('issued'),'起算日')
    if not source['ordered_at'][:10] <= issued <= today:
        raise ValueError('起算日应在下单日至今天之间')
    if not adjusted or not old:
        finance_control.ensure_open_day(db, issued)
    paid = _receipts(db,item)
    if sales_desk._num(data,'received','已核销金额')!=paid:
        raise ValueError('收款已更新，请重新核对余额')
    if not old and paid and db.execute("SELECT 1 FROM cd_proofs WHERE item=? AND payee!=?",
                                       (item, company)).fetchone():
        raise ValueError('收款主体与已有核销凭据不一致')
    if old and (bill,company,issued)!=(old['bill'],old['company'],old['issued']):
        raise ValueError('复核不能改变原应收编号、收款主体和起算日')
    amount = sales_desk._num(data,'amount','确认未收',0 if old else 1)
    if old and amount+paid>old['principal']:
        raise ValueError('退款复核不能调增原应收或恢复已核销的余额')
    if old and amount+paid < old['principal'] - (old['net']-totals['net']):
        raise ValueError('应收本金调减不能超过已确认的退款差额')
    if amount+paid>totals['net']:
        raise ValueError('未收与已核销之和不能超过退款后销售净额')
    note = sales_desk._text(data,'evidence','核对依据',size=180)
    days = sales_desk._num(data,'days','账期天数',0,3650)
    if adjusted:
        term = db.execute("SELECT days FROM cd_events WHERE item=? AND days IS NOT NULL ORDER BY id DESC LIMIT 1",(item,)).fetchone()
        if not term or term[0]!=days:
            raise ValueError('跨期调整不能改动原账期')
    access = collection_desk._access(who)
    if not access['finance'] or not access['source']:
        raise PermissionError('需要财务岗位')
    keys = set()
    rows, info = collection_desk._lines(db,access,keys)
    if info['state'] in ('stale','error'):
        raise ValueError('吉客云财务同步异常，无法排查重复应收，请同步后重试')
    if ({norm(bill),norm(source['order_no'])} & (_external_keys(rows) | keys)
            or any(k!=item and norm(r['bill'])==norm(bill) for k,r in rows.items())):
        raise ValueError('已存在同号应收，请核对原单，避免重复催收')
    line['receivable']=dict(bill=bill,company=company,issued=issued,principal=amount+paid,
                            net=totals['net'],actor=who['name'],registered=today)
    db.execute("""INSERT INTO cd_events(item,kind,actor,employee_id,day,note,days)
                  VALUES(?,?,?,?,?,?,?)""", (item,'sales_ar',who['name'],who['id'],today,
                  f'核定未收 {amount} 分 · '+note,days))


def add_rows(db, rows, access, bill_keys):
    import invoice_need
    import sales_desk
    if not (access['sales'] or access['source']):
        return
    lines = _stored(db)
    if not lines:
        return
    states,_,_=sales_desk._statuses(db,lines,{'finance': True})
    paid, returned = _cash_totals(db)
    waiting = {r[0] for r in db.execute("SELECT line_id FROM sd_adjustments WHERE state='pending'")}
    others = _external_keys(rows) | bill_keys
    claimed = {norm(name) for line in lines for name in (line['receivable']['bill'],line['source']['order_no'])}
    blocked = invoice_need.agreement_issues(db, lines)
    for row in rows.values():
        if row['origin']=='吉客云' and norm(row['bill']) in claimed and row['principal'] is None:
            row['issue']='销售对账中已有同号应收，请先排除重复'
    for line in lines:
        r,source,item=line['receivable'],line['source'],_item(line)
        state=states[source['line_id']]
        totals=sales_desk._totals(line)
        # A debt already evidenced by finance outlives the rolling order window.
        # Keep it visible for follow-up, but require a fresh source check before applying a receipt.
        issue = '' if state['reviewable'] else state['hold']
        if source['line_id'] in blocked:
            issue='分销关系待复核，暂停催收和核销'
        elif source['line_id'] in waiting:
            issue='跨期售后待财务核准，暂停催收'
        elif totals['pending'] or totals['net']!=r['net']:
            issue='售后有变化，请在销售对账单复核应收'
        elif line.get('invoice') and sales_desk._invoice_flags(line,totals):
            issue='开票与售后不一致，暂停催收并复核发票'
        elif {norm(r['bill']),norm(source['order_no'])} & others:
            issue='发现同号原单，暂停催收并核对是否重复'
        gross, refunded = paid.get(item,0), returned.get(item,0)
        rows[item]=dict(item=item,bill=r['bill'],company=r['company'],client=line['client'],
            brand=line['brand'],issued=r['issued'],principal=r['principal'],received=gross-refunded,
            gross_received=gross,returned=refunded,excess=max(0,gross-refunded-totals['net']),
            origin='销售对账',issue=issue,order_no=source['order_no'],sku=line['sku'],
            needs_source_review=state['reviewable'], verified_by=r['actor'])
        if source.get('web_order_no'):
            rows[item]['web_order_no'] = source['web_order_no']
