"""Admin-only preflight over original order lines. No submissions or customer details."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import invoice_aliases
import invoice_batch
import invoice_corrections
import invoice_meta
import invoice_names
import invoice_need
import invoice_requests
import invoice_totals
import order_snapshot as snap
import sales_adjustments
import sales_desk as desk
from sales_evidence import COMPLETED_STATUS
import sales_pricing
from qa import local_platform_after as after, local_wms

_REASONS = ('exempt', 'unpriced', 'in_progress', 'source', 'closed', 'variance', 'after_sales',
            'net_amount', 'missing_name', 'need', 'title_missing', 'title_choose', 'returned', 'sendable')
_AFTER = ('verified', 'missing', 'conflict', 'expired', 'not_applicable')


def _after_sales(index, root, rows):
    """Batch equivalent of order_evidence, including sibling issues on split orders."""
    scopes = {k: tuple(row[f] for f in after.IDENTITY) for k,row in rows.items()}
    applicable = {k: refs for k,refs in scopes.items() if any(refs[i] for i in (0,2,3))}
    states = dict.fromkeys(scopes, 'not_applicable')
    if not applicable:
        return states
    try:
        stamp, _, verified, orders = after.read(root)
        if not stamp:
            states.update(dict.fromkeys(applicable, 'missing'))
            return states
        stale = snap._now() - snap.date_time(stamp) > timedelta(hours=6)
        relevant = {(refs[0], refs[2]) for refs in applicable.values()}
        candidates = {refs for refs in applicable.values() if all(refs)}
        for pair in relevant:
            candidates.update(orders.get(pair, {}))
        owners = after._candidates(index, candidates)
        blocked = {pair for pair in relevant if any(
            refs not in owners or any(c['state'] != 'closed_without_refund' for c in cases)
            for refs,cases in orders.get(pair, {}).items())}
        for key, refs in applicable.items():
            if (refs[0],refs[2]) in blocked or (all(refs) and owners.get(refs, {}).get('line_id') != key):
                states[key] = 'conflict'
            elif not all(refs) or refs[:3] not in verified:
                states[key] = 'missing'
            else:
                states[key] = 'expired' if stale else 'verified'
    except (OSError, ValueError, KeyError, TypeError):
        states.update(dict.fromkeys(applicable, 'conflict'))
    return states


def _variance(line):
    row = line['source']
    check = line.get('price_check') or {}
    if check.get('confirmed') is True and check.get('actor') and check.get('reason'):
        return False
    return bool(check.get('issues') or check.get('delta') or not line['supply'] or not line['sale']
                or line['sale']*row['qty'] != row.get('sale_cents') or sales_pricing.source_issues(row))


def _can_review(db, line, totals, inventory):
    """An already submitted sale with reusable evidence, not a tax export or approval."""
    key = line['source']['line_id']
    try:
        data = invoice_batch._reuse(dict(line_id=key, reuse_incoming=True, review_confirmed=True), line)
        title = db.execute('SELECT * FROM sd_titles WHERE client=? AND id=?',
                           (line['client'], data['title_id'])).fetchone()
        if not title:
            return False
        mapping = line.get('name_map') or {}
        if mapping:
            if not inventory:
                inventory.append(invoice_aliases.Inventory(invoice_names._products()))
            invoice_aliases.check_product(inventory[0], line['source'], line['sku'], mapping['product'])
        data.update(kind=line.get('invoice_kind'), amount=totals['net'], out_qty=desk._invoice_qty(line,totals),
                    name=mapping.get('outgoing',line['source']['goods_name']))
        checked = desk._check_application(data, line, totals, dict(title))
        invoice_totals.ensure_unsealed(db, checked['in_no'], None, line=line)
        invoice_corrections.check_incoming(db, checked['in_no'])
        invoice_requests.approve(dict(line), checked, totals)
        return True
    except (ValueError, TypeError, KeyError, OSError):
        return False


def whole_groups(index,rows):
    """Every non-gift sibling must be present, complete and from this same order."""
    orders=defaultdict(list)
    for key,r in rows.items():
        orders[r['order_no']].append(key)
    complete={}
    numbers=list(orders)
    for start in range(0,len(numbers),400):
        held=numbers[start:start+400]
        marks=','.join('?' for _ in held)
        for no,n in index.db.execute(f"""SELECT order_no,count(*) FROM (SELECT {index.columns} FROM main.lines)
                WHERE order_no IN ({marks}) AND gift IS NOT 1 GROUP BY order_no""",held):
            keys=orders[no]
            if (not no or n!=len(keys) or any(rows[k]['gift']!=0 or not rows[k]['web_order_no'] for k in keys)
                    or any(len({rows[k][field] for k in keys})!=1
                           for field in ('web_order_no','ordered_at','source_shop_key','source_client'))):
                continue
            complete[no]=keys
    return complete


def _whole_actions(groups,actions,exempt):
    # A request with multiple customers, invoice types or purchase titles is
    # not an automatic single-order handoff. Ignore only explicit exemptions.
    for number,keys in groups.items():
        active=[k for k in keys if k not in exempt]
        if active and all(k in actions for k in active) and len({actions[k] for k in active})==1:
            yield number,active


def _whole_ready(groups,actions,exempt):
    return sum(1 for _ in _whole_actions(groups,actions,exempt))


def _check(db, lines, evidence, counts, sendable, approved, decisions=None):
    ready = 0
    inventory = []
    for offset in range(0, len(lines), invoice_requests.LIMIT):
        batch = lines[offset:offset+invoice_requests.LIMIT]
        projection = invoice_meta.read(db, dict(role='admin', ad_scoped=False),
            dict(edit=True, source=True, finance=False), dict(ids=json.dumps([r['source']['line_id'] for r in batch])))
        meta = {r['line_id']:r for r in projection['items']}
        for line in batch:
            key = line['source']['line_id']
            item = meta[key]
            submitted = invoice_requests.pending(line)
            totals = desk._totals(line)
            if item['need_lock'] and not submitted:
                reason = 'source'
            elif _variance(line):
                reason = 'variance'
            elif totals['pending'] or evidence[key] not in ('verified','not_applicable'):
                reason = 'after_sales'
            elif totals['net'] <= 0 or item['qty'] <= 0:
                reason = 'net_amount'
            elif not line['source']['goods_name']:
                reason = 'missing_name'
            elif invoice_requests.problem(line,totals):
                reason = 'after_sales'
            elif submitted:
                if (item['status']=='pending' and not item['hold'] and line.get('incoming_invoice')
                        and _can_review(db,line,totals,inventory)):
                    ready += 1
                    request=line.get('invoice_request') or {}
                    approved[key]=(line['client'],line.get('invoice_kind'),request.get('title_id'))
            else:
                need = item['invoice_need']
                titles = [t for t in item['titles'] if t['title'] and (need!='special' or t['has_tax'])]
                if not titles:
                    reason = 'title_missing'
                elif len(titles)>1 or item.get('reselect_title'):
                    reason = 'title_choose'
                elif item['hold'] or item['status']!='none':
                    reason = 'source'
                else:
                    reason = 'sendable'
                    sendable[key]=(line['client'],need,titles[0]['id'])
            if not submitted:
                counts[reason] += 1
                if decisions is not None:
                    decisions[key] = reason
    return ready


def _report(index, db, path, start, end, *, details=None):
    # Only the in-process automation engine requests private details. Never
    # merge them with the redacted report returned by read().
    decisions = {} if details is not None else None
    ledger_keys, agreements, prices = set(), {}, {}
    def record(key, reason):
        counts[reason] += 1
        if decisions is not None:
            decisions[key] = reason

    sql = f"""SELECT * FROM (SELECT {index.columns} FROM main.lines)
              WHERE status=? AND ordered_at>=? AND ordered_at<? AND (gift=0 OR gift IS NULL)"""
    rows = {r['line_id']:dict(r) for r in index.db.execute(sql,(COMPLETED_STATUS,start,
                str(date.fromisoformat(end)+timedelta(days=1))))}
    evidence = _after_sales(index,path.parent,rows)
    counts = Counter(dict.fromkeys(_REASONS,0))
    breakdown = Counter(dict.fromkeys(_AFTER,0))
    breakdown.update(evidence.values())
    incoming = Counter(registered=0,draft=0,missing=0)
    priced = 0
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    candidates = []
    exempt=set()
    keys = list(rows)
    lookup = invoice_need.agreements(db)
    for offset in range(0,len(keys),400):
        batch = keys[offset:offset+400]
        marks = ','.join('?' for _ in batch)
        lines = {k:json.loads(v) for k,v in db.execute(
            f'SELECT line_id,payload FROM ({sales_adjustments.effective_sql()}) WHERE line_id IN ({marks})', batch)}
        needs = {(k,identity):value for k,identity,value in db.execute(
            f'SELECT line_id,identity,need FROM sd_invoice_needs WHERE line_id IN ({marks})',batch)}
        drafts = set(map(tuple,db.execute(f'SELECT line_id,identity FROM sd_incoming_drafts WHERE line_id IN ({marks})',batch)))
        adjusted = {r[0] for r in db.execute(
            f"SELECT DISTINCT line_id FROM sd_adjustments WHERE state!='rejected' AND line_id IN ({marks})",batch)}
        for key in batch:
            row = rows[key]
            line = lines.get(key)
            if line and not snap.source_matches(line['source'],row):
                record(key, 'source')
                incoming['missing'] += 1
                continue
            priced += int(bool(line))
            terms = lookup(row) if lookup else None
            if details is not None:
                if line:
                    ledger_keys.add(key)
                    prices[key] = {field:line.get(field) for field in ('client','sku','sale','supply')}
                if terms:
                    agreements[key] = terms
            identity = (key,invoice_need._choice_identity(row,terms)) if needs or drafts else None
            if line and ((line.get('incoming_invoice') or {}).get('confirmed') or (line.get('invoice') or {}).get('in_no')):
                incoming['registered'] += 1
            elif identity in drafts and (not line or invoice_need.matches_unpriced(line,row)):
                incoming['draft'] += 1
            else:
                incoming['missing'] += 1
            need = invoice_need.value(line) if line else needs.get(identity,'pending')
            closed = not cutoff or row['ordered_at'][:10] <= cutoff[0] or key in adjusted
            if line and (line.get('invoice') or invoice_requests.pending(line)):
                record(key, 'in_progress')
                if invoice_requests.pending(line) and not line.get('invoice') and not closed and line.get('incoming_invoice'):
                    candidates.append(line)
            elif line and invoice_need.agreement_block(terms,line):
                record(key, 'variance')
            elif need=='none':
                exempt.add(key)
                record(key, 'exempt')
            elif not line:
                record(key, 'unpriced')
            elif line.get('invoice_request'):
                record(key, 'returned')
            elif closed:
                record(key, 'closed')
            elif need not in invoice_need.KINDS:
                record(key, 'need')
            else:
                candidates.append(line)
    sendable,approved={},{}
    ready = _check(db,candidates,evidence,counts,sendable,approved,decisions)
    whole=reviewable=0
    if details is not None:
        details.update(rows=rows, evidence=evidence, decisions=decisions, sendable=sendable,
                       priced=ledger_keys, prices=prices, terms=agreements, groups=whole_groups(index,rows), ready={})
    if sendable or approved:
        from qa import customer_price_book as book, invoice_web_screen as web
        meta,=index.db.execute('SELECT * FROM snapshot LIMIT 2')
        if not snap.is_stale(snap.coverage_info(index.db,meta)):
            groups=details['groups'] if details is not None else whole_groups(index,rows)
            if os.path.lexists(path.with_name(web.FILE)):
                flagged=book._refs(book._signature(path)).refunds
                groups={no:ids for no,ids in groups.items() if not flagged.intersection(ids)}
            if details is not None:
                details['ready'] = dict(_whole_actions(groups,sendable,exempt))
            whole=_whole_ready(groups,sendable,exempt)
            reviewable=_whole_ready(groups,approved,exempt)
    return dict(start=start,end=end,total=len(rows),priced=priced,unpriced=len(rows)-priced,
                sendable_orders=whole,finance_ready_orders=reviewable,
                exempt=counts['exempt'],in_progress=counts['in_progress'],sendable=counts['sendable'],
                finance_ready=ready,counts=dict(counts),incoming=dict(incoming),after_sales=dict(breakdown))


def read(path, ledger, start, end):
    """Return only mutually exclusive counts to a local administrator."""
    path = Path(path).absolute()
    if (os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or ledger is None
            or Path(os.getenv('ERP_JKY_ORDERS_FILE','')).absolute()!=path):
        raise ValueError('开票预检需要对应的本地订单和账本')
    first,last = map(date.fromisoformat,(start,end))
    if str(first)!=start or str(last)!=end or not 0<=(last-first).days<30:
        raise ValueError('开票预检应选择 1 到 30 天')
    identity = local_wms._identity(path)
    previous = ledger.row_factory
    try:
        ledger.row_factory=sqlite3.Row
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA query_only=ON')
            meta, = db.execute('SELECT format,end,size FROM snapshot LIMIT 2')
            if (end>meta['end'][:10] or not 0<=meta['size']<=600000
                    or db.execute('SELECT count(*) FROM lines').fetchone()[0]!=meta['size']):
                raise ValueError('订单快照范围有误')
            index = SimpleNamespace(db=db,columns=snap.line_columns(meta['format']))
            with invoice_need.distribution_context(ledger):
                result = _report(index,ledger,path,start,end)
        if local_wms._identity(path)!=identity:
            raise ValueError('订单快照已更新，请重试')
        return result
    finally:
        ledger.row_factory=previous
