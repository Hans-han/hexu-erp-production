"""Per-sale outgoing intent, independent of supplier invoices and issuance.

An unpriced snapshot is never inserted into sd_lines just to record a choice.
At initial pricing, copy the choice into the normal ledger payload. Invoice kind
continues to be the single source of truth for ordinary and special invoices.
"""
import hashlib
import json

import finance_control
import order_snapshot
import sales_adjustments


KINDS = {'normal': '普票', 'special': '专票'}
NEEDS = {kind: need for need, kind in KINDS.items()}
NO_INVOICE = '本行无需开票，请先调整开票需求'


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sd_invoice_needs (
        line_id TEXT PRIMARY KEY, identity TEXT NOT NULL,
        need TEXT NOT NULL CHECK(need IN ('none','normal','special','pending')),
        actor TEXT NOT NULL, day TEXT NOT NULL)""")


def value(line):
    if line.get('invoice_need') == 'none':
        return 'none'
    kind = (line.get('invoice') or {}).get('kind') or line.get('invoice_kind')
    req = line.get('invoice_request') or {}
    if req.get('status') == 'pending':
        kind = req.get('kind')
    return NEEDS.get(kind, 'pending')


def platform_hold(line):
    from qa import local_platform_after
    return local_platform_after.invoice_hold(line.get('source') or {})


def guard(line, action):
    if action in ('invoice', 'invoice_request', 'invoice_handoff'):
        issue=platform_hold(line)
        if issue:
            raise ValueError(issue)
    if action in ('invoice', 'invoice_kind', 'invoice_request') and value(line) == 'none':
        raise ValueError(NO_INVOICE)


def _identity(row):
    # Preserve v1 only for snapshots with no extended identifiers. A newly
    # populated identifier cannot safely establish ownership of a v1 draft.
    identity = [row[k] for k in ('order_no','ordered_at','sku','goods_name')]
    qualifiers = [row.get(k) or '' for k in
                  ('web_order_no','source_client','barcode','spec','source_shop_key')]
    if any(qualifiers):
        identity.extend(qualifiers)
    # A suborder or component can change under the same sales-line ID.
    # Preserve the legacy key when all new identifiers are absent.
    detail = [row.get(k) or '' for k in order_snapshot.DETAIL_IDENTITY]
    if any(detail):
        identity.append(detail)
    return json.dumps(identity, ensure_ascii=False)


def invoice_token(row):
    # A snapshot refresh does not advance the ledger version. Bind the UI
    # action to the customer's source row, independently of amounts/status.
    return hashlib.sha256((row['line_id'] + _identity(row)).encode()).hexdigest()


def check_token(data, row):
    # Retain the original request contract for older clients.
    if 'invoice_token' in data and (not row or data['invoice_token'] != invoice_token(row)):
        raise ValueError('原单客户、单号或商品已变化，请刷新后重新核对')


def _apply(line, need):
    if need == 'none':
        line['invoice_need'] = need
    else:
        line.pop('invoice_need', None)
    if need in KINDS:
        line['invoice_kind'] = KINDS[need]
    else:
        line.pop('invoice_kind', None)


def matches_unpriced(line, row):
    # A manual reassignment during first pricing must not promote another
    # customer's choice. Missing legacy source identifiers stay unknown.
    original = line['source']
    return (original['line_id'] == row['line_id'] and _identity(original) == _identity(row)
            and (not row.get('source_client') or row['source_client'] == line['client'])
            and (not row.get('sku') or row['sku'] == line['sku']))


def bind(db, line):
    """Called only when a new ledger row is priced, including batch imports."""
    row = line['source']
    if not matches_unpriced(line, row):
        return
    result = db.execute('SELECT need FROM sd_invoice_needs WHERE line_id=? AND identity=?',
                        (row['line_id'], _identity(row))).fetchone()
    if result:
        _apply(line, result[0])


def lock_reason(line, state, adjusted=False):
    if adjusted or state['closed']:
        return '已关账或有跨期调整，不能变更开票需求'
    if line.get('invoice') or (line.get('invoice_request') or {}).get('status') == 'pending':
        return '已进入开票流程，变更需求请先联系财务'
    return state['hold']


def _source_lock(live, cutoff, subject='开票需求'):
    import sales_desk as desk
    if not live:
        return '请先刷新销售原单'
    row = live['row']
    if not cutoff or row['ordered_at'][:10] <= cutoff[0]:
        return '已关账，不能变更' + subject
    if row['status'] in desk.VOID:
        return '原单已取消'
    return desk._hold(dict(source=row), live)


def unpriced(db, keys, drafts=()):
    """Project only the page's actual source rows. Do not leak old choices via arbitrary IDs."""
    import sales_desk as desk
    if not keys:
        return []
    live = desk._sources(keys)
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    marks = ','.join('?' for _ in keys)
    choices = {r[0]:r for r in db.execute(
        f'SELECT line_id,identity,need FROM sd_invoice_needs WHERE line_id IN ({marks})', keys)}
    rows = []
    for key in keys:
        current = live.get(key)
        if not current:
            continue
        choice = choices.get(key)
        need = choice[2] if choice and choice[1] == _identity(current['row']) else 'pending'
        drafted = (key, _identity(current['row'])) in drafts
        rows.append(dict(line_id=key, status='unpriced', invoice_need=need, invoice_token=invoice_token(current['row']),
                         invoice_kind=KINDS.get(need,''), need_lock=_source_lock(current, cutoff),
                         incoming_status='进项草稿' if drafted else '待核价', name_status='待核价', incoming_name=''))
    return rows


def write(db, who, rights, data, today):
    import sales_desk as desk
    if not rights['edit']:
        desk._denied()
    key = desk._id(data)
    need = data.get('invoice_need')
    if need not in ('pending', 'none', 'normal', 'special'):
        raise ValueError('请选择待确认、无需开票、普票或专票')
    line = desk._load(db, key)
    if line:
        if line['source']['line_id'] != key:
            raise ValueError('商品行已变化，请刷新')
        states, sources, _ = desk._statuses(db, [line], rights)
        check_token(data, (sources.get(key) or {}).get('row'))
        reason = lock_reason(line, states[key], sales_adjustments.pending(db,key) or sales_adjustments.latest(db,key))
        row = line['source']
    else:
        live = desk._source(key)
        cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
        reason = _source_lock(live, cutoff)
        row = live['row'] if live else None
        check_token(data, row)
    if reason:
        raise ValueError(reason)
    finance_control.ensure_open_day(db, row['ordered_at'][:10])
    journal = dict(line_id=key, invoice_need=need, day=today, version=data['version'])
    db.execute('SAVEPOINT sd_invoice_need')
    try:
        # Compare and append as one statement before touching either representation.
        change = db.execute("""INSERT INTO sd_changes(actor,action,payload)
            SELECT ?, 'invoice_need', ? WHERE ?=(SELECT COALESCE(MAX(id),0) FROM sd_changes)""",
            (who['name'], desk._json(journal), data['version']))
        if change.rowcount != 1:
            raise ValueError('版本已变化，请刷新后重新核对')
        if line:
            _apply(line, need)
            db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?', (desk._json(line), key))
        else:
            db.execute("""INSERT INTO sd_invoice_needs(line_id,identity,need,actor,day) VALUES(?,?,?,?,?)
                ON CONFLICT(line_id) DO UPDATE SET identity=excluded.identity, need=excluded.need,
                actor=excluded.actor, day=excluded.day""",
                (key, _identity(row), need, who['name'], today))
    except Exception:
        db.execute('ROLLBACK TO sd_invoice_need')
        raise
    finally:
        db.execute('RELEASE sd_invoice_need')
    return dict(ok=True, version=change.lastrowid, invoice_need=need)
