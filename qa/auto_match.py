"""Read-only, in-process reconciliation for the local acceptance ledger.

The return value includes raw order lines for the authorization pass. Never
serialize it directly, send it to a model, or treat matched as consent to bill.
"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import sqlite3
from threading import Lock
from types import SimpleNamespace

import invoice_need
import invoice_requests
import order_snapshot as snap
from qa import auto_customers, auto_purchases
from qa import (customer_price_book as book, distribution_sources, invoice_source_review as source,
                local_platform_after, local_wms, order_finance_hints, pending_receipts,
                real_finance_evidence as evidence, sendable_review)

CHECKS = ('identity', 'amount', 'customer', 'quote', 'supply', 'after_sales', 'priced')
_LABELS = {
    'source': '原单或归属有变化', 'closed': '已关账或调整中', 'variance': '核价差异待确认',
    'after_sales': '售后待核实', 'net_amount': '可开票净额或数量不足',
    'missing_name': '商品名待补', 'need': '开票需求待确认', 'title_missing': '缺少可用抬头',
    'title_choose': '待指定唯一抬头', 'returned': '财务退回待处理', 'unpriced': '尚未核价',
}


def _stamp(path):
    files = (auto_purchases.FILE, 'order_audit.json', local_platform_after.FILE,
             distribution_sources.FILE, distribution_sources.PARTIES)
    return (book._signature(path), tuple(local_wms._private_file(path.with_name(f))
            for f in files if os.path.lexists(path.with_name(f))),
            source._stamp(path.with_name(pending_receipts.FILE)),
            source._stamp(path.with_name(order_finance_hints.FILE)))


def _window(path, ledger):
    """Bind source totals, evidence and ledger decisions to one eligible universe."""
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        meta, = db.execute('SELECT * FROM main.snapshot LIMIT 2')
        if (not 0 <= meta['size'] <= 600000
                or db.execute('SELECT COUNT(*) FROM main.lines').fetchone()[0] != meta['size']):
            raise ValueError('快照行数不符')
        coverage = snap.coverage_info(db, meta)
        if not coverage['coverage_end'] or snap.date_time(coverage['coverage_end']) > snap._now():
            raise ValueError('无法核实原单覆盖日期')
        day = date.fromisoformat(coverage['coverage_end'][:10])
        start = max(meta['start'][:10], str(day - timedelta(days=29)))
        end, until = str(day), str(day + timedelta(days=1))
        if start > end:
            raise ValueError('原单日期范围无效')
        index = SimpleNamespace(db=db, columns=snap.line_columns(meta['format']))
        orders, lines = db.execute("""SELECT count(DISTINCT order_no),count(*) FROM lines
            WHERE ordered_at>=? AND ordered_at<?""", (start, until)).fetchone()
        details = {}
        with invoice_need.distribution_context(ledger):
            sendable_review._report(index, ledger, path, start, end, details=details)
        codes = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='crm'").fetchone():
            keys = list(details['rows'])
            for offset in range(0, len(keys), 400):
                batch = keys[offset:offset+400]
                marks = ','.join('?' for _ in batch)
                for key, code in db.execute(f'SELECT line_id,code FROM crm WHERE line_id IN ({marks})', batch):
                    if key in codes:
                        raise ValueError('客户编号重复')
                    codes[key] = code if book._id(code) else ''
        return dict(start=start, end=end, observed_at=meta['observed_at'], coverage_end=coverage['coverage_end'],
                    stale=snap.is_stale(coverage), range_orders=orders, range_lines=lines), details, codes


def _quotes(stamp, db, meta):
    """Batch equivalent of price-book lookup, including revocation and conflict guards."""
    if not stamp[1]:
        if stamp[1] is False or stamp[3] is not None:
            raise ValueError('客户报价或售后筛查不可核实')
        return None, set()
    refs = book._refs(stamp)
    items = book._inspect(stamp, meta['start'], meta['end'])[2]
    records = defaultdict(list)
    for record in book._records(db):
        if not record['revoked_at']:
            records[book._key(record)[:-1]].append(record)
    rules, matched = book._rules(db), set()
    for key, item in items.items():
        day = item['day']
        if item['warning'] or book._conflict(rules, item, day, day):
            continue
        hits = [r for r in records.get(book._key(item)[:-1], ())
                if r['starts'] <= day <= r['ends'] and (r['channel'] == item['channel']
                    or item['api_channel'] and r['api_channel'] == item['api_channel'])]
        if not hits:
            if item['quote'] and item['channel']:
                matched.add(key)
        elif (len(hits) == 1 and (not item['channel'] or hits[0]['channel'] == item['channel'])
              and book._same(item, hits[0]) and book._compatible(stamp, item, hits[0])):
            matched.add(key)
    return refs, matched


def _facts(path, db, meta, details, codes, stamp):
    refs, quotes = _quotes(stamp, db, meta)
    # Never use the older/default workspace's calibration file for a dated copy.
    supplement = {}
    audits = auto_purchases.report_rows(path.parent, sample_time=meta['observed_at'],
                                        snapshot_path=path, summary=supplement)
    if supplement:
        meta['supplement'] = supplement
    purchases = Counter(tuple(r['purchase_link'][k] for k in evidence.flow.PURCHASE)
                        for r in audits.values() if r.get('purchase_link'))
    rows = details['rows']
    repeats = Counter(map(source._key, rows.values()))
    flags = refs.refunds if refs else set()
    checks, customer_ids, conflicts = {}, {}, set()
    for key, row in rows.items():
        number = row['order_no']
        api = codes.get(key, '')
        linked = refs.lines.get(source._key(row), ()) if refs else ()
        status, _, aligned = source._check(dict(row, api_code=api), linked, repeats)
        terms = details['terms'].get(key) or {}
        proven = terms.get('linked') and terms.get('entity') and terms.get('client')
        web = linked[0]['客户编号'] if aligned else ''
        assigned = terms.get('code') if proven else ''
        info = audits.get(key, {}).get('reconcile', {}) if supplement else {}
        if info.get('conflict'):
            conflicts.add(number)
        direct = auto_customers._code(info.get('customer_code'))
        ids = {v for v in (api, web, assigned, direct) if book._id(v)}
        known = refs.owners.get((number, row['web_order_no']), ()) if refs else ()
        if (len(ids) > 1 or len(known) > 1 or (ids and known and next(iter(known))[0] not in ids)
                or terms and not proven):
            conflicts.add(number)
        if len(ids) == 1:
            customer_ids[key] = ('code', next(iter(ids)))
        elif proven:
            customer_ids[key] = ('distribution', terms['entity'], terms['client'])
        eligible_quote = (not invoice_need.agreement_block(terms) if terms else key in quotes)
        purchase = evidence._purchase(row, audits, purchases)
        price = details['prices'].get(key)
        if price:
            # A manual exception can be reviewed separately, never auto-cleared.
            client = terms.get('client') if proven else row.get('source_client')
            if not client or price['client'] != client or price['sku'] != row['sku']:
                conflicts.add(number)
            if price['sale'] != row['source_sale_unit_cents']:
                eligible_quote = False
            if purchase and price['supply'] != evidence.calibration._cost(purchase['unit_price']):
                purchase = None
        checks[key] = dict(identity=number in details['groups'] and book._id(number) and book._id(row['web_order_no']),
                           amount=status == 'matched', customer=key in customer_ids,
                           quote=eligible_quote and key in customer_ids and key not in flags,
                           supply=bool(purchase),
                           after_sales=details['evidence'][key] == 'verified' and key not in flags,
                           priced=key in details['priced'])
        if info:
            details.setdefault('direct', {})[key] = info
    meta['customer_evidence'] = auto_customers.enrich(path, details, checks, customer_ids, conflicts)
    return checks, customer_ids, conflicts, flags


def _exceptions(keys, checks, details, stale, flags, conflict):
    issues = []
    if not checks['identity']:
        issues.append('整单不全或双单号待核')
    if conflict:
        issues.append('客户或结算归属冲突')
    elif not checks['customer']:
        issues.append('客户编号待补')
    if not checks['amount']:
        issues.append('原单金额待复核')
    if not checks['quote']:
        issues.append('客户报价待核')
    if not checks['supply']:
        issues.append('供货凭证待补')
    if stale:
        issues.append('订单快照已过期')
    if flags.intersection(keys):
        issues.append('平台退款待核')
    elif not checks['after_sales']:
        issues.append('售后待核实')
    decisions = {details['decisions'][key] for key in keys}
    issues.extend(text for code, text in _LABELS.items() if code in decisions)
    if 'in_progress' in decisions:
        issues.append('部分明细已送审')
    if len(details['ready'].get(details['rows'][keys[0]]['order_no'], ())) > invoice_requests.LIMIT:
        issues.append('整单超过送审行数上限')
    elif decisions <= {'sendable', 'exempt'} and not stale and not flags.intersection(keys) and all(checks.values()) and not conflict:
        issues.append('整单客户、票种或抬头不一致')
    return list(dict.fromkeys(issues))


def _assemble(meta, details, facts):
    checks, customers, conflicts, flags = facts
    groups = defaultdict(list)
    for key, line in details['rows'].items():
        groups[line['order_no']].append(key)
    out = []
    counts = Counter(dict.fromkeys((*CHECKS, 'matched', 'sendable'), 0))
    for number, keys in groups.items():
        keys.sort()
        lines = [details['rows'][k] for k in keys]
        observations = [details.get('direct', {}).get(k, {}) for k in keys]
        observed_seller = observations[0].get('seller', '')
        seller_changed = bool(observed_seller and any(o.get('seller')!=observed_seller or
                               r.get('source_salesperson')!=observed_seller for o,r in zip(observations,lines)))
        party = {customers[k] for k in keys if k in customers}
        conflict = number in conflicts or len(party) > 1
        for key in keys:
            if conflict:
                checks[key].update(customer=False, quote=False)
            counts.update(checks[key])
            counts['matched'] += int(not meta['stale'] and all(checks[key][k] for k in CHECKS if k != 'priced'))
        test = {k: all(checks[key][k] for key in keys) for k in CHECKS}
        whole = test['identity'] and not conflict
        matched = not meta['stale'] and all(test[k] for k in CHECKS if k != 'priced')
        statuses = {details['decisions'][key] for key in keys}
        ready = details['ready'].get(number, ())
        entries, reasons = [], []
        # Reassert the full-order conditions at the point entries are built.
        # A stale approval, an incomplete sibling, or even one refund warning
        # must not silently turn into a partial new request.
        active = {key for key in keys if details['decisions'][key] != 'exempt'}
        if (whole and matched and not seller_changed and test['priced'] and not flags.intersection(keys)
                and 0 < len(ready) <= invoice_requests.LIMIT and set(ready) == active
                and len(ready) == len(active) and statuses <= {'sendable', 'exempt'}
                and len({details['sendable'][key] for key in ready}) == 1):
            state = 'ready'
            for key in sorted(ready):
                _, need, title = details['sendable'][key]
                entries.append(dict(line_id=key, kind=invoice_need.KINDS[need], title_id=title))
            counts['sendable'] += len(entries)
        elif statuses == {'exempt'}:
            state = 'exempt'
        elif statuses <= {'exempt', 'in_progress'}:
            state = 'submitted'
        else:
            state = 'exception'
            reasons = _exceptions(keys, test, details, meta['stale'], flags, conflict)
        if state == 'exception' and not test['supply'] and all(o.get('receipt') for o in observations):
            reasons.append('入库有价待核采购单' if all(o.get('unit_price') for o in observations) else '入库缺价')
        if state == 'exception' and (seller_changed or any(o.get('hint') for o in observations)):
            reasons.append('销售线索待确认')
        first = lines[0]
        out.append(dict(order_no=number, web_order_no=first['web_order_no'], ordered_at=first['ordered_at'],
                        owner_hint=observed_seller if seller_changed else observations[0].get('hint', ''),
                        seller_changed=seller_changed, lines=lines, whole=whole,
                        receipts=[o['movement'] for o in observations if o.get('movement')], matched=matched, sendable=state == 'ready', state=state,
                        reasons=reasons, entries=entries, checks=test))
    out.sort(key=lambda r: (r['ordered_at'], r['order_no']), reverse=True)
    return dict(meta, rows=out, line_counts=dict(counts))


_RECEIPT_LOCK = Lock()
_RECEIPT_CACHE = {}


def _receipts(path, stamp, details):
    """Cache only line identifiers for this exact set of immutable inputs."""
    if not stamp[0][1] or not stamp[2]:
        return None, None
    with _RECEIPT_LOCK:
        if stamp in _RECEIPT_CACHE:
            return _RECEIPT_CACHE[stamp]
        decisions = {}
        projection = pending_receipts.read(path.parent, details['rows'], book._refs(stamp[0]),
                                           decisions=decisions)
        if projection['state'] != 'ready' or decisions.keys() != details['rows'].keys():
            return None, None
        matched = frozenset(k for k, (kind, _) in decisions.items() if kind == 'matched')
        hints = order_finance_hints.compare(path.parent, details['rows'], details['groups'], matched)
        if _stamp(path) != stamp:
            raise ValueError('采购资料有变化，请重新核对')
        _RECEIPT_CACHE.clear()
        _RECEIPT_CACHE[stamp] = matched, hints['corroborated_orders']
        return _RECEIPT_CACHE[stamp]


def build(path, db):
    """Return private order-level facts only to the application authorization layer."""
    path = Path(path).absolute()
    if (os.getenv('ERP_LOCAL_CONTEXT') != 'acceptance' or os.getenv('ERP_FULL_SUITE') == '1'
            or path != Path(os.environ.get('ERP_JKY_ORDERS_FILE', '')).absolute()
            or not os.getenv('ERP_DB')
            or db.execute('PRAGMA database_list').fetchone()[2] != str(Path(os.environ['ERP_DB']).resolve())):
        raise PermissionError('自动校对仅限当前本机验收账套')
    if any(os.path.lexists(str(path) + ext) for ext in ('-wal','-journal','-shm')):
        raise ValueError('原单快照未封存')
    stamp = _stamp(path)
    version = db.execute('PRAGMA data_version').fetchone()[0]
    meta, details, codes = _window(path, db)
    result = _assemble(meta, details, _facts(path, db, meta, details, codes, stamp[0]))
    # Pending receipts are leads, not an audited purchase price. Attach them
    # only AFTER matching and submission decisions are final.
    receipts, corroborated = _receipts(path, stamp, details)
    result.update(receipt_available=receipts is not None, corroborated_orders=corroborated)
    result['line_counts']['receipt'] = len(receipts) if receipts is not None else None
    for order in result['rows']:
        order['checks']['receipt'] = (receipts is not None and order['whole']
                                      and all(row['line_id'] in receipts for row in order['lines']))
    if version != db.execute('PRAGMA data_version').fetchone()[0] or _stamp(path) != stamp:
        raise ValueError('核对过程中资料已变化，请重新校对')
    return result
