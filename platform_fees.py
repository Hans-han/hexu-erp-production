"""Reconcile platform statement lines against sales pricing without posting to AR."""
import hashlib
import json
import re

import prepayments
import sales_adjustments
import sales_desk as desk
import staff_modules
import trade

PAGE = 50
BATCH = 100


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sd_platform_fees (
        id INTEGER PRIMARY KEY, line_id TEXT NOT NULL REFERENCES sd_lines(line_id),
        revision INTEGER NOT NULL, ref_key TEXT NOT NULL, payload TEXT NOT NULL,
        actor TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(line_id,revision));
    CREATE INDEX IF NOT EXISTS sd_fee_ref ON sd_platform_fees(ref_key);
    """)


def _rows(db, start, end):
    # Corrected lines keep their original pricing snapshot until finance approves the change.
    query = f"""SELECT s.payload,f.id,f.payload,f.actor,f.created,f.revision
        FROM ({sales_adjustments.effective_sql()}) s
        LEFT JOIN sd_platform_fees f ON f.id=(
            SELECT id FROM sd_platform_fees WHERE line_id=s.line_id ORDER BY revision DESC LIMIT 1)
        WHERE s.day BETWEEN ? AND ? ORDER BY s.day DESC,s.line_id LIMIT ?"""
    for i, (payload, fid, saved, actor, created, rev) in enumerate(db.execute(
            query, (start, end, desk.REPORT_MAX + 1))):
        if i == desk.REPORT_MAX:
            raise ValueError('期间商品行过多，请缩小下单日期范围')
        line = json.loads(payload)
        source, totals = line['source'], desk._totals(line)
        basis = dict(order_no=source['order_no'], sku=line['sku'], platform=line['platform'],
                     gross=totals['gross'], bps=line['bps'], expected=totals['fee'])
        fee = dict(json.loads(saved), id=fid, actor=actor, created=created, revision=rev) if fid else None
        drift = bool(fee and fee['basis'] != basis)
        hold = ''
        if source['status'] != '9090':
            hold = '仅核对已完成订单'
        elif totals['pending']:
            hold = '售后处理中'
        elif totals['fee'] is None:
            hold = '未保存费率，请先核实销售定价'
        row = dict(**basis, line_id=source['line_id'], day=source['ordered_at'][:10],
                   goods=source['goods_name'], client=line['client'], brand=line['brand'],
                   qty=source['qty'], hold=hold, fee=fee, drift=drift,
                   difference=fee['actual'] - totals['fee'] if fee and not drift else None)
        yield row, line


def _check_states(db, pairs, rights):
    if not pairs:
        return
    states = desk._statuses(db, [line for row, line in pairs], rights)[0]
    for row, _ in pairs:
        state = states[row['line_id']]
        row['hold'] = (state['hold'] or ('会计期间已关闭' if state['closed'] else '')
                       or row['hold'] or ('售后调整待审批' if sales_adjustments.pending(db, row['line_id']) else ''))


def _summary(rows):
    # Difference uses only comparable lines. Missing rates and missing bills are not zero fees.
    matched = [r for r in rows if r['difference'] is not None]
    summary = dict(count=len(rows), matched=len(matched),
                   pending=sum(not r['fee'] for r in rows),
                   drift=sum(r['drift'] for r in rows),
                   unknown=sum(r['bps'] is None for r in rows),
                   different=sum(r['difference'] != 0 for r in matched),
                   expected=sum(r['expected'] for r in matched),
                   actual=sum(r['fee']['actual'] for r in matched),
                   difference=sum(r['difference'] for r in matched))
    if max(summary.values()) > 2**53-1:
        raise ValueError('汇总金额过大，请缩小下单日期范围')
    return summary


def _read(db, data, rights, today, version):
    start, end = data.get('start', today[:8]+'01'), data.get('end', today)
    desk._period(start, end)
    q = desk._text(data, 'q', '搜索词', required=False).casefold()
    status = data.get('status', '')
    if status not in ('', 'pending', 'diff', 'match', 'drift'):
        raise ValueError('核对状态无效')
    offset = data.get('offset', '0')
    if not isinstance(offset, str) or not re.fullmatch(r'[0-9]{1,5}', offset):
        raise ValueError('页码无效')
    rows, pairs = [], []
    for row, line in _rows(db, start, end):
        state = ('drift' if row['drift'] else 'pending' if not row['fee'] else
                 'diff' if row['difference'] else 'match')
        if status and state != status:
            continue
        if q and not any(q in v.casefold() for v in (
                row['order_no'], row['platform'], row['goods'], row['sku'], row['client'],
                row['brand'], (row['fee'] or {}).get('ref', ''))):
            continue
        if int(offset) <= len(rows) < int(offset) + PAGE:
            pairs.append((row, line))
        rows.append(row)
    _check_states(db, pairs, rights)
    return dict(rows=[r for r, _ in pairs], start=start, end=end, today=today,
                summary=_summary(rows), limit=PAGE, version=version, batch_limit=BATCH)


def _locate(db, entries, start, end, rights):
    wanted = {}
    for e in entries:
        if type(e) is not dict or e.keys() - {
                'line_id', 'order_no', 'sku', 'platform', 'actual', 'fee_day', 'ref',
                'evidence', 'prior_id', 'reason'}:
            raise ValueError('请检查账单列名')
        key = tuple(desk._text(e, k, label, size=180) for k, label in (
            ('order_no', '订单号'), ('sku', 'SKU'), ('platform', '销售平台')))
        wanted.setdefault(key, [])
    for row, line in _rows(db, start, end):
        key = row['order_no'], row['sku'], row['platform']
        if key in wanted:
            wanted[key].append((row, line))
    pairs, seen = [], set()
    for i, e in enumerate(entries, 1):
        choices = wanted[(e['order_no'].strip(), e['sku'].strip(), e['platform'].strip())]
        if 'line_id' in e:
            line_id = desk._id(e)
            choices = [p for p in choices if p[0]['line_id'] == line_id]
        if not choices:
            raise ValueError(f'第 {i} 行未匹配，请核对下单日期范围、订单号、SKU 和平台')
        if len(choices) != 1:
            raise ValueError(f'第 {i} 行匹配多条商品，请从列表逐行登记')
        key = choices[0][0]['line_id']
        if key in seen:
            raise ValueError(f'第 {i} 行商品重复')
        seen.add(key)
        pairs.append(choices[0])
    _check_states(db, pairs, rights)
    return [r for r, _ in pairs]


def _validate(db, e, row, today, refs):
    if row['hold']:
        raise ValueError(row['hold'])
    fee = row['fee']
    if fee:
        if ('line_id' not in e or type(e.get('prior_id')) is not int or e['prior_id'] != fee['id']):
            raise ValueError('该商品已有实扣记录，请逐行更正')
        reason = desk._text(e, 'reason', '更正原因', size=240)
    elif 'prior_id' in e or 'reason' in e:
        raise ValueError('实扣记录已变化，请刷新后重试')
    else:
        reason = ''
    ref = desk._text(e, 'ref', '账单行流水号', size=80)
    key = desk._json([prepayments.bank_ref(row['platform']), prepayments.bank_ref(ref)])
    if not all(not c.isspace() for c in ref) or not any(c.isalnum() for c in ref):
        raise ValueError('账单行流水号格式不符')
    if key in refs or db.execute("""SELECT 1 FROM sd_platform_fees f WHERE ref_key=? AND line_id<>?
            AND NOT EXISTS (SELECT 1 FROM sd_platform_fees n WHERE n.line_id=f.line_id AND n.revision>f.revision)""",
                                 (key, row['line_id'])).fetchone():
        raise ValueError('同一平台账单行流水号重复，明细请使用独立流水号')
    refs.add(key)
    day = desk._day(e.get('fee_day'))
    if not row['day'] <= day <= today:
        raise ValueError('扣费日不能早于下单日或晚于今天')
    actual = desk._num(e, 'actual', '实扣金额', upper=row['gross'])
    evidence = desk._text(e, 'evidence', '账单凭证', size=240)
    basis = {k: row[k] for k in ('order_no', 'sku', 'platform', 'gross', 'bps', 'expected')}
    record = dict(basis=basis, fee_day=day, ref=ref, actual=actual, evidence=evidence, reason=reason)
    if fee and all(record[k] == fee[k] for k in record if k != 'reason'):
        raise ValueError('与已保存记录相同，请勿重复登记')
    record['revision'] = fee['revision'] + 1 if fee else 1
    row.update(fee=record, difference=actual-row['expected'], drift=False)
    return key


def handle(db, who, method, data):
    rights = desk._rights(who)
    selected = staff_modules.selection(db, who)
    if not rights['finance'] or (selected is not None and not {'sales', 'finance'} <= set(selected)):
        desk._denied()
    today = trade.today().isoformat()
    version = db.execute('SELECT COALESCE(MAX(id),0) FROM sd_changes').fetchone()[0]
    if method == 'GET':
        return _read(db, data, rights, today, version)
    mode = data.get('mode')
    if method != 'POST' or mode not in ('preview', 'save') or data.get('action') != 'platform_fees':
        raise ValueError('核对操作无效')
    if type(data.get('version')) is not int or data['version'] != version:
        raise ValueError('销售数据已变化，请刷新后重新预览')
    start, end, entries = data.get('start'), data.get('end'), data.get('entries')
    desk._period(start, end)
    if not isinstance(entries, list) or not 1 <= len(entries) <= BATCH:
        raise ValueError(f'每批请提交 1 至 {BATCH} 行')
    rows = _locate(db, entries, start, end, rights)
    refs, keys = set(), []
    for i, (e, row) in enumerate(zip(entries, rows), 1):
        try:
            keys.append(_validate(db, e, row, today, refs))
        except ValueError as exc:
            raise ValueError(f'第 {i} 行，{exc}') from None
    digest = hashlib.sha256(desk._json([version, rows]).encode()).hexdigest()
    summary = _summary(rows)
    if mode == 'preview':
        return dict(rows=rows, summary=summary, fingerprint=digest)
    if data.get('confirmed') is not True or data.get('fingerprint') != digest:
        raise ValueError('请重新预览并确认本批明细')
    db.execute('SAVEPOINT platform_fees')
    try:
        for key, row in zip(keys, rows):
            fee = row['fee']
            db.execute('''INSERT INTO sd_platform_fees(line_id,revision,ref_key,payload,actor)
                          VALUES (?,?,?,?,?)''', (row['line_id'], fee['revision'], key,
                                                  desk._json(fee), who['name']))
        audit = dict(lines=[r['line_id'] for r in rows], summary=summary)
        version = db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES (?,?,?)',
                             (who['name'], 'platform_fees', desk._json(audit))).lastrowid
    except Exception:
        db.execute('ROLLBACK TO platform_fees')
        raise
    finally:
        db.execute('RELEASE platform_fees')
    return dict(saved=len(rows), version=version, summary=summary)
