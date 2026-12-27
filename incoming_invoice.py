"""Supplier invoices on sales lines. Saving evidence never creates a sales invoice."""
import json

import invoice_need
import invoice_aliases
import invoice_corrections
import invoice_match

DETAIL_FIELDS = {'in_no', 'incoming', 'in_qty', 'in_amount', 'receipt_qty', 'receipt_ref',
                 'in_diff_confirmed', 'in_diff_reason'}
FIELDS = DETAIL_FIELDS | {'line_id', 'supplier', 'reason', 'confirmed', 'correction_reason'}


DRAFT_KEY = {'line_id', 'signature', 'invoice_token'}
DRAFT_FIELDS = (DETAIL_FIELDS - {'in_diff_confirmed'}) | DRAFT_KEY | {'supplier', 'reason'}


def init(db):
    # A supplier's partial transcription must not count as a ledger row or an invoice.
    db.execute("""CREATE TABLE IF NOT EXISTS sd_incoming_drafts (
        line_id TEXT NOT NULL, identity TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(line_id,identity))""")


def _draft_key(row, db=None):
    terms = invoice_need.agreement(db, row) if db is not None else None
    return row['line_id'], invoice_need._choice_identity(row, terms)


def draft_status(db, keys):
    marks = ','.join('?' for _ in keys)
    return {tuple(r) for r in db.execute(
        f'SELECT line_id,identity FROM sd_incoming_drafts WHERE line_id IN ({marks})', keys)}


def read_draft(db, live, line):
    if not live or (line and (line.get('incoming_invoice') or line.get('invoice'))):
        return {}
    row = live['row']
    if line and not invoice_need.matches_unpriced(line, row):
        return {}
    saved = db.execute('SELECT payload FROM sd_incoming_drafts WHERE line_id=? AND identity=?',
                       _draft_key(row, db)).fetchone()
    if line and not saved:
        return {}
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    lock = invoice_need._source_lock(live, cutoff, '进项草稿')
    return dict(draft_lock=lock, incoming_draft=json.loads(saved[0]) if saved else None)


def remove_draft(db, row):
    return db.execute('DELETE FROM sd_incoming_drafts WHERE line_id=? AND identity=?', _draft_key(row, db))


def _transcribe(data):
    from sales_desk import _invoice_number, _num, _text
    entry = dict(supplier=_text(data, 'supplier', '供方名称'),
                 in_no=_invoice_number(data, 'in_no', '进票号码'),
                 incoming=_text(data, 'incoming', '进项票面品名'),
                 reason=_text(data, 'reason', '品名核对依据', False, 200),
                 in_diff_reason=_text(data, 'in_diff_reason', '数量差异说明', False, 200))
    if 'in_qty' in data:
        entry['in_qty'] = _num(data, 'in_qty', '票面数量', 1, 999999999)
    if 'in_amount' in data:
        entry['in_amount'] = _num(data, 'in_amount', '票面金额')
    if 'receipt_qty' in data or 'receipt_ref' in data:
        entry.update(receipt_qty=_num(data, 'receipt_qty', '实际收货数量', 0, 999999999),
                     receipt_ref=_text(data, 'receipt_ref', '收货凭证'))
    return entry


def write_draft(db, who, data, today):
    import sales_desk as desk
    key = desk._id(data)
    live = desk._source(key)
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    lock = invoice_need._source_lock(live, cutoff, '进项草稿')
    if lock:
        raise ValueError(lock)
    if data.get('signature') != live['signature']:
        raise ValueError('原单已变化，请刷新后重新核对')
    row = live['row']
    invoice_need.check_token(data, row, invoice_need.agreement(db, row))
    line = desk._load(db, key)
    clear = data['action'] == 'incoming_draft_clear'
    if line and (not clear or not invoice_need.matches_unpriced(line, row)
                 or not desk.snapshot.source_matches(line['source'], row)
                 or line.get('invoice') or line.get('incoming_invoice')):
        raise ValueError('商品行已变化，请刷新后核对正式进项')
    entry = None if clear else dict(_transcribe(data), actor=who['name'], day=today)
    db.execute('SAVEPOINT incoming_draft')
    try:
        journal = dict(line_id=key, day=today, version=data['version'])
        change = db.execute("""INSERT INTO sd_changes(actor,action,payload)
            SELECT ?,?,? WHERE ?=(SELECT COALESCE(MAX(id),0) FROM sd_changes)""",
            (who['name'], data['action'], desk._json(journal), data['version']))
        if change.rowcount != 1:
            raise ValueError('版本已变化，请刷新后重新核对')
        if clear:
            if remove_draft(db, row).rowcount != 1:
                raise ValueError('没有可清除的进项草稿')
        else:
            db.execute("""INSERT INTO sd_incoming_drafts(line_id,identity,payload) VALUES(?,?,?)
                ON CONFLICT(line_id,identity) DO UPDATE SET payload=excluded.payload""",
                (*_draft_key(row, db), desk._json(entry)))
    except Exception:
        db.execute('ROLLBACK TO incoming_draft')
        raise
    finally:
        db.execute('RELEASE incoming_draft')
    return dict(ok=True, version=change.lastrowid)


def detail(data, line, totals, face=None):
    """Shared checks for a supplier entry and the incoming part of a sales request."""
    from sales_desk import _invoice_number, _num, _text, _day
    incoming = _text(data, 'incoming', '上游发票品名')
    in_no = _invoice_number(data, 'in_no', '进票号码')
    inbound = _num(data, 'in_amount', '进票金额')
    if not face and inbound != totals['supply_total']:
        raise ValueError('进票金额与供货额不符')
    units = _num(data, 'in_qty', '上游开票数量', 1, 999999999)
    receipt = {}
    if 'receipt_qty' in data or 'receipt_ref' in data:
        receipt = dict(receipt_qty=_num(data, 'receipt_qty', '实际收货数量', 0, 999999999),
                       receipt_ref=_text(data, 'receipt_ref', '收货凭证'))
    diff = units != line['source']['qty'] or units != receipt.get('receipt_qty', units)
    if face:
        _num(face, 'amount', '进项票面总额', 1, 2**53-1)
        _num(face, 'count', '整票明细数', 2, 50)
        _text(face, 'reason', '整票金额差异说明', size=200)
        _text(face, 'actor', '整票差异确认人')
        _day(face.get('day'))
        receipt['in_face'] = face
    reason = _text(data, 'in_diff_reason', '进票数量差异说明', False, 200)
    if diff and (data.get('in_diff_confirmed') is not True or not reason):
        raise ValueError('进票数量有差异，请财务确认总额一致并填写差异说明')
    if not diff and (data.get('in_diff_confirmed', False) is not False or reason):
        raise ValueError('进票数量一致，请清除差异确认及说明')
    return dict(in_no=in_no, in_qty=units, in_amount=inbound, incoming=incoming,
                in_diff_confirmed=diff, in_diff_reason=reason, **receipt)


def check_application(line, inbound):
    """Copied supplier evidence is a reference, never a second allocation."""
    saved = line.get('incoming_invoice')
    if not saved:
        return
    if (saved['in_no'].upper() != inbound['in_no'].upper() or inbound.get('in_face')
            or any(saved.get(k) != inbound.get(k) for k in DETAIL_FIELDS - {'in_no'})):
        raise ValueError('请沿用本行已登记的进项发票明细，变更请先更正进项')


def _check_product(line, incoming, supplier):
    mapped = line.get('name_map')
    if mapped and (mapped['supplier'] != supplier or mapped['incoming'] != incoming
                   or mapped['context'] != invoice_aliases.context(line)):
        raise ValueError('供应商或进项品名与四方映射不符，请先核对映射')
    # Require matching physical units where present. Without a stock feed, the
    # sale's own product name and the reviewed reference remain available.
    original = line['source']['goods_name'] + ' ' + line['source'].get('spec','')
    def measures(text):
        return {(n,u) for n,u in invoice_match._numbers(text) if u}
    listed = measures(original)
    stated = measures(incoming)
    if listed and stated and not stated.issubset(listed):
        raise ValueError('进项品名中的规格与原商品不符，请核对')
    if mapped or stated:
        try:
            products = invoice_match.catalog()
        except ValueError:
            if mapped:
                raise ValueError('库存资料不可用，请重新核对四方映射') from None
            return
        if mapped:
            if invoice_aliases._name_conflict(mapped['product'], incoming, mapped['ledger'], mapped['outgoing']):
                raise ValueError('四方映射中的规格或包装倍数不符，请重新核对')
            if mapped['product'] not in products:
                raise ValueError('库存规格已变化，请重新确认四方映射')
            candidates = [mapped['product']]
        else:
            def matches(sku):
                return [p for p in products if sku in
                        (p['code'], p['barcode'], p['sku'], p['sku'].split(':')[-1])]
            candidates = matches(line['sku']) or matches(line['source']['sku'])
        specs = [measures(p['name']+' '+p['spec']) for p in candidates]
        if stated and specs and all(spec and not stated.issubset(spec) for spec in specs):
            raise ValueError('进项品名中的规格与库存规格冲突，请先核对')


def checked_receipt(data, line, totals):
    from sales_desk import _text
    if data.get('confirmed') is not True:
        raise ValueError('请核对供应商、进项发票及对应商品后确认')
    entry = detail(data, line, totals)
    entry['supplier'] = _text(data, 'supplier', '供应商')
    different = entry['incoming'] != line['source']['goods_name']
    entry['reason'] = _text(data, 'reason', '品名核对依据', different, 200)
    return entry


def save(db, line, data, actor, today):
    """Called once inside the sales desk's authorized, versioned transaction."""
    import invoice_totals
    import sales_desk as desk
    if line.get('invoice') or any(invoice_corrections.issued_records(line)):
        raise ValueError('销项申请已审核，不能覆盖进项凭据')
    totals = desk._totals(line)
    if line['source']['status'] != '9090' or totals['pending']:
        raise ValueError('请先确认销售单已完成并处理未结售后')
    entry = checked_receipt(data, line, totals)
    _check_product(line, entry['incoming'], entry['supplier'])
    old = line.get('incoming_invoice')
    correction = desk._text(data, 'correction_reason', '进项更正原因', bool(old), 200)
    if old:
        if all(entry.get(k) == old.get(k) for k in DETAIL_FIELDS | {'supplier','reason'}):
            raise ValueError('进项明细没有变化，请勿重复登记')
        if any(group['side']=='in' and group['verified'] for group in
               invoice_totals.summary(db,[line],dict(finance=True, edit=True, source=True))):
            raise ValueError('进项整票已核对，不能覆盖进项凭据')
        entry['history'] = [*old.get('history', []), {k:v for k,v in old.items() if k!='history'}]
    elif correction:
        raise ValueError('首次登记无需更正原因')
    invoice_corrections.check_incoming(db, entry['in_no'])
    entry.update(actor=actor, day=today, confirmed=True, correction_reason=correction)
    invoice_totals.ensure_unsealed(db, entry['in_no'], None, line=dict(line, incoming_invoice=entry))
    line['incoming_invoice'] = entry
    remove_draft(db, line['source'])
