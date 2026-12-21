"""Review local sales and collections mutations through the existing finance journal.

Only the explicit allow-list below may be simulated under a SQLite savepoint.
These handlers have no external side effects. Never dispatch connector writes here.
"""
from access import can_finance
from contextvars import ContextVar
import hashlib
import json

from business_desks import SALES, COLLECTION, allowed
import employee_feishu
import finance_control
import prepayments
import trade

ACTIONS = {SALES: ('receivable', 'receipt_return'),
           COLLECTION: ('verify', 'recheck', 'collect', 'split')}
PROOF = {'ref', 'paid_on', 'payer', 'payee', 'evidence'}
FIELDS = {'verify': {'brand', 'days', 'note'}, 'recheck': {'note'},
          'collect': PROOF, 'split': PROOF | {'controller', 'instruction', 'lines'}}
_posting = ContextVar('desk_posting', default=None)


def executing(db):
    """The permit is local to a single call and connection, never a request field."""
    return _posting.get() is db


def employee(db, uid, path=COLLECTION, *, split=False, writing=True):
    import server
    member = employee_feishu._employee(db, uid, business=True)
    if (not member or not can_finance(member['role'])
            or (server.reserved_staff(member['name']) and not server.is_unified(member))
            or not allowed(member, path, writing)):
        return None
    if split:
        import collection_desk
        if not collection_desk._access(member)['split']:
            return None
    return dict(member)


def has_checker(db, who, *, split=False):
    return any(employee(db, uid, split=split)
               for uid, name in db.execute('SELECT id,name FROM erp_users WHERE id!=?', (who['id'],))
               if name.casefold() != who['name'].casefold())


def _context(db, path, who, data):
    """Freeze the identity of the bill for the checker, not just its opaque key."""
    if path == SALES:
        import sales_desk
        line = sales_desk._load(db, sales_desk._id(data))
        if not line:
            raise ValueError('请先保存销售原单')
        item = 'S'+line['source']['line_id']
        # A collection can change without a sales change row. Include related
        # sibling receipts, refund links and journal versions even at equal net.
        journal = []
        order = line['source']['order_no']
        keys = {item}
        for key, payload in db.execute('SELECT line_id,payload FROM sd_lines WHERE instr(payload,?)',
                                       (sales_desk._json(order),)):
            if json.loads(payload)['source']['order_no'] == order:
                keys.add('S'+key)
        for key in sorted(keys):
            latest = db.execute('SELECT MAX(id) FROM cd_events WHERE item=?', (key,)).fetchone()[0]
            proofs = [tuple(r) for r in db.execute('''SELECT p.*, r.original FROM cd_proofs p
                      LEFT JOIN cd_returns r ON r.ref=p.ref WHERE p.item IN (?,?) ORDER BY p.ref''',
                      (key,'refund:'+key))]
            journal.append((key,latest,proofs))
        context = dict(order_no=line['source']['order_no'], sku=line['sku'], client=line['client'],
                       brand=line['brand'], net=sales_desk._totals(line)['net'],
                       bill=(line.get('receivable') or {}).get('bill'), company=(line.get('receivable') or {}).get('company'),
                       _source_version=hashlib.sha256(sales_desk._json([line,journal]).encode()).hexdigest())
        if data['action'] == 'receipt_return':
            import sales_receivables
            original = prepayments.bank_ref(sales_desk._text(data, 'original', '原收款流水', size=80))
            for record in sales_receivables.receipts(db,item):
                if record['ref'] == original:
                    context.update(payer=record['payee'],payee=record['payer'],available=record['available'])
                    break
        return context
    import collection_desk
    action = data['action']
    common = {'_actor', 'action', 'amount', 'confirmed'}
    if action != 'split':
        common.update(('item', 'version'))
    if data.keys() - common - FIELDS[action]:
        raise ValueError('送审表单含额外字段，请刷新后重试')
    if action == 'split':
        lines = data.get('lines')
        if not isinstance(lines, list) or any(type(line) != dict or line.keys() !=
                {'account', 'client', 'company_id', 'amount'} for line in lines):
            raise ValueError('请核对分账明细')
        return {}
    rows, _ = collection_desk._lines(db, collection_desk._access(who))
    row = rows.get(collection_desk._text(data, 'item', '应收单'))
    if not row or row['version'] != data.get('version'):
        raise ValueError('应收版本已变化，请刷新核对账单和负责人')
    fields = ('bill', 'origin', 'client', 'brand', 'company', 'issued', 'balance', 'received')
    context = {key: row[key] for key in fields}
    if action == 'recheck':
        context['review_day'] = trade.today().isoformat()
    return context


def _conflict(db, data):
    ref = prepayments.bank_ref(data['ref']) if data.get('ref') else None
    item = 'S' + data['line_id'] if 'line_id' in data else data.get('item')
    for rid, payload in db.execute("""SELECT id,payload FROM fin_requests
            WHERE state='pending' AND path IN (?,?)""", (SALES, COLLECTION)):
        other = json.loads(payload)
        other_item = 'S' + other['line_id'] if 'line_id' in other else other.get('item')
        if (item and item == other_item) or (ref and other.get('ref') and prepayments.bank_ref(other['ref']) == ref):
            raise ValueError(f'该单据或流水已有待审批申请 #{rid}，请先处理')


def _execute(db, rid, path, data, maker):
    if not db.execute("SELECT 1 FROM fin_requests WHERE id=? AND path=? AND maker=? AND state='posting'",
                      (rid, path, maker['id'])).fetchone():
        raise ValueError('审批状态异常，请刷新')
    if path == SALES:
        import sales_desk as desk
    else:
        import collection_desk as desk
    token = _posting.set(db)
    try:
        desk.handle(db, maker, 'POST', data)
    finally:
        _posting.reset(token)


def submit(db, who, path, body):
    action = body.get('action')
    if (path not in ACTIONS or action not in ACTIONS[path] or body.get('submit_for_review') is not True
            or not db.in_transaction or not finance_control.approval_needed(db)):
        raise ValueError('当前操作不能送审，请重新读取审批设置')
    if '_desk_context' in body:
        raise ValueError('送审表单含额外字段')
    split = action == 'split'
    maker = employee(db, who['id'], path, split=split)
    if not maker or maker['name'] != who['name']:
        raise PermissionError('当前岗位不支持送审')
    if not has_checker(db, maker, split=split):
        raise ValueError('需先配置另一位有分账权限的管理员' if split else '需先配置另一位可复核的财务或管理员')
    data = dict(body, _actor=maker['name'])
    del data['submit_for_review']
    context = _context(db, path, maker, data)
    payload = json.dumps(dict(data, _desk_context=context), ensure_ascii=False, sort_keys=True, allow_nan=False)
    digest = hashlib.sha256((path + payload).encode()).hexdigest()
    row = db.execute("SELECT id FROM fin_requests WHERE digest=? AND maker=? AND state='pending'",
                     (digest, maker['id'])).fetchone()
    if row:
        return {'pending_approval': row[0], 'duplicate': True}

    # Exercise all original business validations and ledger triggers; keep zero
    # effects of the dry run, even if the caller catches the validation error.
    db.execute('SAVEPOINT desk_validation')
    try:
        temp = db.execute("""INSERT INTO fin_requests(path,payload,digest,maker,state)
                           VALUES(?,?,?,?,'posting')""", (path, payload, digest, maker['id'])).lastrowid
        _execute(db, temp, path, data, maker)
    finally:
        db.execute('ROLLBACK TO desk_validation')
        db.execute('RELEASE desk_validation')
    _conflict(db, data)
    rid = db.execute('INSERT INTO fin_requests(path,payload,digest,maker) VALUES(?,?,?,?)',
                     (path, payload, digest, maker['id'])).lastrowid
    finance_control.audit(db, maker, f'财务送审 #{rid} {path} {action}')
    return {'pending_approval': rid, 'duplicate': False}


def check(db, row, who, decision):
    path = row['path']
    data = json.loads(row['payload'])
    digest = hashlib.sha256((path + row['payload']).encode()).hexdigest()
    if (data.get('action') not in ACTIONS[path] or digest != row['digest']
            or decision.get('version') != digest):
        raise ValueError('审批版本已变化，请重新核对')
    checker = employee(db, who['id'], path, split=data['action'] == 'split')
    if not checker or checker['name'] != who['name']:
        raise ValueError('当前岗位没有该单的复核权限')
    if data['_actor'].casefold() == checker['name'].casefold():
        raise ValueError('不能自审')


def post(db, row):
    path = row['path']
    data = json.loads(row['payload'])
    maker = employee(db, row['maker'], path, split=data['action'] == 'split')
    if not maker or maker['name'] != data['_actor'] or not finance_control.approval_needed(db):
        raise ValueError('送审人权限或审批设置已变化，请驳回后重提')
    if data.pop('_desk_context') != _context(db, path, maker, data):
        raise ValueError('原单版本已变化，请驳回后重新核对')
    if path == SALES:
        # Independent requests may have been submitted at the same global
        # version. Only advance over reviewed receipts on unrelated orders.
        # The current line and its events must still match the frozen digest.
        import invoice_totals
        import sales_desk
        from sales_receivables import norm
        line = sales_desk._load(db, data['line_id'])
        order = norm(line['source']['order_no'])
        invoices = {key for key, _, _ in invoice_totals._parts(line)}
        for version, action, payload in db.execute(
                'SELECT id,action,payload FROM sd_changes WHERE id>? ORDER BY id', (data['version'],)):
            key = json.loads(payload).get('line_id') if action in ACTIONS[SALES] else None
            other = sales_desk._load(db, key) if isinstance(key, str) and key else None
            if (not other or key == data['line_id'] or norm(other['source']['order_no']) == order
                    or any(k in invoices for k, _, _ in invoice_totals._parts(other))):
                raise ValueError('销售版本已变化，请驳回后重新核对')
            data['version'] = version
    try:
        _execute(db, row['id'], path, data, maker)
    except PermissionError:
        raise ValueError('送审人已无权提交该单，请驳回后重提') from None
