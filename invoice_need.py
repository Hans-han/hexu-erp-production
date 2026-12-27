"""Per-sale outgoing intent, independent of supplier invoices and issuance.

An unpriced snapshot is never inserted into sd_lines just to record a choice.
At initial pricing, copy the choice into the normal ledger payload. Invoice kind
continues to be the single source of truth for ordinary and special invoices.
"""
import hashlib
import json
import os
from contextvars import ContextVar
from contextlib import contextmanager
from functools import wraps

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


_agreement_scope = ContextVar('agreement_scope', default=None)
CHANGED = '分销关系或订单已变化，请刷新后重新核价'
CHECK = '分销资料待核，请先核对客户、商品及协议价格'


def _local():
    return os.getenv('ERP_LOCAL_CONTEXT') == 'acceptance' and os.getenv('ERP_FULL_SUITE') != '1'


@contextmanager
def distribution_context(db, method='GET', selected=None):
    """A request-local lazy index. Never reuse a previous request's agreement or ledger."""
    if not _local():
        yield
        return
    started = method == 'POST' and not db.in_transaction
    if started:
        db.execute('BEGIN IMMEDIATE')
    reset = _agreement_scope.set((db, {}, method, selected))
    try:
        yield
    except Exception:
        if started:
            db.rollback()
        raise
    finally:
        _agreement_scope.reset(reset)


def distribution_scope(handle):
    @wraps(handle)
    def wrapped(db, who, method, data):
        key = data.get('line_id')
        single = (data.get('view') == 'line' if method == 'GET' else
                  data.get('action') in ('line','invoice_need','incoming_draft','incoming_draft_clear','distribution_rebind'))
        selected = [key] if single and isinstance(key, str) else None
        with distribution_context(db, method, selected):
            return handle(db, who, method, data)
    return wrapped


def _read_only(check):
    # Keep the source readable even if a sidecar is unavailable. The sentinel
    # cannot be used for a write, which always rechecks live data or raises.
    def get(row):
        if check:
            try:
                return check(row)
            except ValueError:
                pass
        return dict(token='unavailable', linked=False)
    return get


def agreements(db):
    if not _local():
        return None
    from qa import distribution
    scope = _agreement_scope.get()
    if scope and scope[0] is db:
        cache = scope[1]
        if 'check' not in cache:
            if scope[2] == 'GET':
                try:
                    check = distribution.guards(db, selected=scope[3])
                    cache['check'] = _read_only(check) if check else None
                except ValueError:
                    cache['check'] = _read_only(None)
            else:
                cache['check'] = distribution.guards(db, selected=scope[3])
        return cache['check']
    return distribution.guards(db)


def agreement(db, row):
    if not row or not _local():
        return None
    if _agreement_scope.get() is None:
        from qa import distribution
        return distribution.guard(db, row)
    check = agreements(db)
    return check(row) if check else None


def signed(digest, terms):
    if not terms:
        return digest
    return hashlib.sha256((digest + '|distribution|' + terms['token']).encode()).hexdigest()


def agreement_block(terms, line=None):
    """Never include the agreement's customer, counterparty or price in an error."""
    if terms and terms['token'] == 'unavailable':
        return '分销来源不可用，请刷新资料后再核对'
    if line is not None:
        recorded = (line.get('distribution_review') or {}).get('token')
        if recorded != (terms or {}).get('token'):
            return CHANGED
    if terms:
        if (not terms['linked'] or not terms['consistent'] or terms['conflict']
                or not terms['price_cents']):
            return CHECK
        if line is not None and (terms['client'], terms['sku'], terms['price_cents'], terms['qty']) != (
                line.get('client'), line.get('sku'), line.get('sale'), line['source'].get('qty')):
            return CHECK
    return ''


def require_current(db, line):
    error = agreement_block(agreement(db, line['source']), line)
    if error:
        raise ValueError(error)


def agreement_issues(db, lines):
    """Check the entire group, including lines outside the open detail's shop."""
    if not lines:
        return {}
    # A single-line request may hold a shop-scoped index. Invoice totals and
    # collection lists span shops, so never reuse that narrower lookup here.
    with distribution_context(db, selected={x['source']['line_id'] for x in lines}):
        lookup = agreements(db)
        blocked = {}
        for line in lines:
            row = line['source']
            reason = agreement_block(lookup(row) if lookup else None, line)
            if reason:
                blocked[row['line_id']] = reason
        return blocked


def check_pricing(db, row, data, client, sku, sale, note, manual_allowed):
    terms = agreement(db, row)
    if data.get('distribution_token') != (terms or {}).get('token'):
        raise ValueError(CHANGED)
    if not terms:
        return None
    if (not terms['linked'] or (client, sku, row['qty']) != (terms['client'], terms['sku'], terms['qty'])
            or (agreement_block(terms) and not terms.get('manual_review'))):
        raise ValueError(CHECK)
    manual = not (terms.get('source_ok', terms['consistent']) and sale == terms['price_cents'])
    if manual and (not manual_allowed or not note or data.get('confirm_distribution') is not True):
        raise ValueError('分销价待核，请单独核价、说明原因并勾选人工复核')
    return dict(token=terms['token'], revision=terms['revision'], manual=manual)


def review_key(db, who, line, live, terms):
    """Reconfirm a locked incoming receipt without granting any ability to edit its amounts."""
    if (not _local() or who.get('role') not in ('admin', 'finance') or who.get('ad_scoped')
            or who['name'].casefold() == 'preview' or not terms or agreement_block(terms)
            or not live or live.get('stale') or not line or not (line.get('incoming_invoice') or {}).get('confirmed')
            or line.get('invoice') or line.get('invoice_history') or line.get('receivable') or line.get('tickets')
            or (line.get('invoice_request') and line['invoice_request'].get('status') != 'returned')
            or (line.get('distribution_review') or {}).get('token') == terms['token']):
        return None
    if who['role'] == 'finance':
        import staff_modules
        modules = staff_modules.selection(db, who)
        if modules is not None and not {'sales','finance'}.issubset(modules):
            return None
    row = line['source']
    key = row['line_id']
    if (row['status'] != '9090' or row.get('gift') or platform_hold(line)
            or not order_snapshot.source_matches(row, live['row'])
            or (terms['client'], terms['sku'], terms['price_cents'], terms['qty']) !=
               (line['client'], line['sku'], line['sale'], row['qty'])
            or row.get('source_sale_unit_cents') != line['sale'] or line['sale'] * row['qty'] != row['sale_cents']
            or sales_adjustments.pending(db, key) or sales_adjustments.latest(db, key)):
        return None
    return signed(invoice_token(row, terms), line.get('distribution_review'))


def reconfirm(db, who, line, live, data, today):
    import sales_desk as desk
    if not _local() or who.get('role') not in ('admin', 'finance') or who['name'].casefold() == 'preview':
        desk._denied()
    terms = agreement(db, line['source'])
    token = review_key(db, who, line, live, terms)
    if not token or token != data.get('review_key') or data.get('confirmed') is not True:
        raise ValueError('请核对最新分销关系、原单及发票状态，确认原价一致后再复核')
    reason = desk._text(data, 'reason', '复核依据', size=200)
    # Include the previous (possibly returned) request only in the private
    # change journal. Nothing from it can become a new application's default.
    audit = dict(data, reason=reason, prior_review=line.get('distribution_review'),
                 prior_need=value(line), prior_request=line.pop('invoice_request', None),
                 revision=terms['revision'], day=today)
    _apply(line, 'pending')
    line['reselect_title'] = True
    line['distribution_review'] = dict(token=terms['token'], revision=terms['revision'], manual=False)
    return audit


def _choice_identity(row, terms):
    return signed(_identity(row), terms)


def invoice_token(row, terms=None):
    # A snapshot refresh does not advance the ledger version. Bind the UI
    # action to the customer's source row, independently of amounts/status.
    return signed(hashlib.sha256((row['line_id'] + _identity(row)).encode()).hexdigest(), terms)


def check_token(data, row, terms=None):
    # Older clients may omit a token only if no agreement applies.
    if (terms or 'invoice_token' in data) and (not row or data.get('invoice_token') != invoice_token(row, terms)):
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
                        (row['line_id'], _choice_identity(row, agreement(db, row)))).fetchone()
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
    lookup = agreements(db)
    for key in keys:
        current = live.get(key)
        if not current:
            continue
        choice = choices.get(key)
        terms = lookup(current['row']) if lookup else None
        need = choice[2] if choice and choice[1] == _choice_identity(current['row'], terms) else 'pending'
        drafted = bool(drafts) and (key, _choice_identity(current['row'], terms)) in drafts
        rows.append(dict(line_id=key, status='unpriced', invoice_need=need, invoice_token=invoice_token(current['row'], terms),
                         distribution_hold=agreement_block(terms),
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
        live_row = (sources.get(key) or {}).get('row')
        terms = agreement(db, live_row or line['source'])
        check_token(data, live_row, terms)
        reason = lock_reason(line, states[key], sales_adjustments.pending(db,key) or sales_adjustments.latest(db,key))
        row = line['source']
    else:
        live = desk._source(key)
        cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
        reason = _source_lock(live, cutoff)
        row = live['row'] if live else None
        terms = agreement(db, row)
        check_token(data, row, terms)
    if need in KINDS:
        reason = reason or agreement_block(terms, line)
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
                (key, _choice_identity(row, terms), need, who['name'], today))
    except Exception:
        db.execute('ROLLBACK TO sd_invoice_need')
        raise
    finally:
        db.execute('RELEASE sd_invoice_need')
    return dict(ok=True, version=change.lastrowid, invoice_need=need)
