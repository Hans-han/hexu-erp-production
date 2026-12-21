"""Finance-only invoice evidence. This module never issues a tax invoice or transfers funds."""
import json
import sales_adjustments

_BASE = {'line_id', 'confirmed', 'evidence'}
ACTIONS = {
    'invoice_correct': _BASE | {'out_no', 'credit_no', 'amount', 'qty', 'mode'},
    'invoice_review': _BASE,
    'invoice_withdraw': _BASE,
    'invoice_handoff': _BASE | {'reference'},
}


def effective(inv):
    issued = inv['issued']
    credits = inv.get('credits', [])
    return dict(amount=issued['amount'] - sum(c['amount'] for c in credits),
                qty=issued['qty'] - sum(c['qty'] for c in credits))


def reversed_in_full(inv):
    return bool(inv and inv.get('issued') and inv.get('credits') and effective(inv)['amount'] == 0)


def records(line):
    # Reserve a supplier number even if the retail customer needs no sales invoice.
    if line.get('incoming_invoice') and not line.get('invoice'):
        yield line['incoming_invoice']
    for inv in [*line.get('invoice_history', []), line.get('invoice')]:
        if inv:
            yield inv


def issued_records(line):
    for inv in records(line):
        if inv.get('issued'):
            yield inv


def matching(db, number):
    """Filter JSON candidates, then compare exact number fields (case insensitive)."""
    quoted = json.dumps(number.upper()).replace('_', '!_')
    for row in db.execute(f"SELECT payload FROM ({sales_adjustments.effective_sql()}) WHERE UPPER(payload) LIKE ? ESCAPE '!'",
                          ('%' + quoted + '%',)):
        yield json.loads(row[0])


def check_incoming(db, number):
    # An original or credit number stays reserved even after reversal and reissue.
    # An incoming document may still cover multiple sale lines.
    key = number.upper()
    for prior in matching(db, key):
        for inv in issued_records(prior):
            if inv['issued']['out_no'].upper() == key:
                raise ValueError('进票号码已用作销项票，请核对原票')
            if any(c['credit_no'].upper() == key for c in inv.get('credits', [])):
                raise ValueError('进票号码已用作红字票，请核对原票')


def _check_credit_number(db, line, number, original):
    """One credit note may span several lines of the same original invoice."""
    for prior in matching(db, number):
        for inv in records(prior):
            issued = inv.get('issued') or {}
            if number in (inv.get('in_no', '').upper(), issued.get('out_no', '').upper()):
                raise ValueError('红字号码与已登记的进项票或销项票重复')
            for note in inv.get('credits', []):
                if note['credit_no'].upper() != number:
                    continue
                if prior['source']['line_id'] == line['source']['line_id']:
                    raise ValueError('本行已登记该红字票，不可重复冲减')
                if issued['out_no'].upper() != original:
                    raise ValueError('红字票已关联另一张销项票')


def verify_net(line, inv, totals):
    """Validate the original snapshot separately from amounts after credits."""
    import sales_desk as desk
    issued = inv['issued']
    amount, qty = issued['amount'], issued['qty']
    seen = set()
    for note in inv['credits']:
        number = desk._invoice_number(note, 'credit_no', '红字票号').upper()
        if number in seen or number == issued['out_no'].upper():
            raise ValueError('红字票号重复')
        seen.add(number)
        amount -= desk._num(note, 'amount', '红字金额', 1, amount)
        qty -= desk._num(note, 'qty', '冲减件数', 0, qty)
        desk._text(note, 'evidence', '红字凭据', size=180)
        desk._text(note, 'actor', '更正登记人')
        desk._day(note['day'])
    if amount == 0 and qty == 0:
        if totals['net']:
            raise ValueError('原销票已全额冲销，请按当前净额重新申请')
    elif amount != totals['net'] or qty != desk._invoice_qty(line, totals):
        raise ValueError('冲减后销项金额或数量与售后台账不符')


def _correct(db, line, data, record, totals):
    import sales_desk as desk
    inv = line['invoice']
    if not inv.get('issued') or reversed_in_full(inv):
        raise ValueError('请先核对尚未冲销的原销项票')
    original = desk._invoice_number(data, 'out_no', '原销项票号').upper()
    if original != inv['issued']['out_no'].upper():
        raise ValueError('原销项票号不符')
    number = desk._invoice_number(data, 'credit_no', '红字票号').upper()
    _check_credit_number(db, line, number, original)
    balance = effective(inv)
    mode = data.get('mode')
    if mode == 'difference':
        if not totals['net']:
            raise ValueError('净额已为零，请登记全额冲销')
        amount = balance['amount'] - totals['net']
        qty = balance['qty'] - desk._invoice_qty(line, totals)
    elif mode == 'full':
        amount, qty = balance['amount'], balance['qty']
    else:
        raise ValueError('请确认冲减方式')
    if (desk._num(data, 'amount', '红字金额', 1) != amount or
            desk._num(data, 'qty', '冲减件数', 0, 999999999) != qty):
        raise ValueError('本行红字金额或件数与应冲减差额不符')
    inv.setdefault('credits', []).append(dict(record, credit_no=number, mode=mode, amount=amount, qty=qty))
    inv['review'] = False
    # Full reversal is a valid intermediate step when a replacement is required.
    if mode == 'difference' or not totals['net']:
        problems = desk._invoice_flags(line, totals)
        if problems:
            raise ValueError(problems[0])


def transition(db, action, line, data, actor, today):
    import sales_desk as desk
    inv = line.get('invoice')
    if not inv:
        raise ValueError('没有待处理的开票申请')
    if data.get('confirmed') is not True:
        raise ValueError('请先核对外部凭据并确认')
    record = dict(actor=actor, day=today, evidence=desk._text(data, 'evidence', '核对依据', size=180))
    totals = desk._totals(line)
    if totals['pending']:
        raise ValueError('请先处理未完成的售后工单')
    if action == 'invoice_correct':
        _correct(db, line, data, record, totals)
    elif action == 'invoice_review':
        if not inv.get('review'):
            raise ValueError('没有待复核的变动')
        inv['review'] = False
        problems = desk._invoice_flags(line, totals)
        if problems:
            raise ValueError(problems[0])
        inv.setdefault('reviews', []).append(record)
    elif action == 'invoice_withdraw':
        if inv.get('issued'):
            raise ValueError('已登记销项票不能撤回，请核实红字凭据')
        line.setdefault('invoice_history', []).append(dict(inv, withdrawn=record))
        line['invoice'] = None
    elif action == 'invoice_handoff':
        if inv.get('issued') or inv.get('handoff') or desk._invoice_flags(line, totals):
            raise ValueError('需要有效、未交接且未开票的申请')
        reference = desk._invoice_number(data, 'reference', '交接流水号').upper()
        for prior in matching(db, reference):
            for past in [*prior.get('invoice_history', []), prior.get('invoice')]:
                if (past or {}).get('handoff', {}).get('reference') == reference:
                    raise ValueError('交接流水号已登记，请用本行唯一流水号')
        inv['handoff'] = dict(record, reference=reference)
    else:
        raise ValueError('未知更正操作')
