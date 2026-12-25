"""Local read-only order / settlement / receivable evidence, for finance users only."""
from collections import defaultdict
from contextlib import closing
from datetime import timedelta
from pathlib import Path
import re
import sqlite3

import jky_financial as fin
import jky_settlement as settlement
import order_snapshot as snap
from qa import local_jky_finance as local

KINDS = (*fin.METHODS, 'settlement')
STATES = ('matched', 'difference', 'review', 'missing')
ERRORS = (OSError, TypeError, ValueError, KeyError, RecursionError, OverflowError)


def _file(path):
    local._private(path)
    fin._require(path.is_file() and path.stat().st_nlink == 1)
    return path


def _meta(origin='none', state='unconfigured', **values):
    fields = dict(start=None, end=None, observed_at=None, attempted_at=None, total=None, sync_error=None)
    return dict(fields, origin=origin, state=state, **values)


def _observations(folder):
    """Status summaries are not source documents and must never join an order."""
    out = {k: _meta() for k in KINDS}
    try:
        doc = fin._read_json(_file(folder / 'erp-observation.json'))
        fin._require(type(doc) is dict)
    except ERRORS:
        return out
    for kind in out:
        item = doc.get(kind)
        if type(item) is not dict:
            continue
        try:
            state = item.get('state')
            fin._require(state in ('ready', 'error', 'stale', 'unconfigured', 'unavailable'))
            total = item.get('total')
            fin._require(total is None or type(total) is int and 0 <= total <= 10**9)
            error = item.get('sync_error')
            fin._require(error in (None, 'validation', 'pending', 'upstream', 'upstream_null',
                                   'units_unsubscribed', 'expired', 'coverage_lost', 'budget'))
            dates = {}
            for key in ('start', 'end', 'observed_at', 'attempted_at'):
                value = item.get(key)
                if value:
                    fin._time(value, '%Y-%m' if key in ('start', 'end') and kind in fin.DIMENSIONS else fin.TIME)
                    dates[key] = value
            out[kind] = _meta('observation', state, total=total, sync_error=error, **dates)
        except ERRORS:
            continue
    return out


def _state(stamp):
    return 'stale' if fin._now() - fin._time(stamp) > timedelta(hours=24) else 'ready'


def _settlements(folder):
    target = folder / local.SETTLEMENTS
    if not target.exists():
        return None
    data = fin._read_json(_file(target))
    fin._require(type(data) is dict and set(data) == {'company', 'start', 'end', 'rows'})
    fin._require(fin._id(data['company']) == data['company'])
    fin._window('sales', data['start'], data['end'], fin._now())
    rows = data['rows']
    fin._require(type(rows) is list and len(rows) <= fin.MAX_SOURCE_ROWS)
    ids = {settlement._row(row, data['start'], data['end'])['settle_no'] for row in rows}
    fin._require(len(ids) == len(rows))
    return data


def read_settlement(path, query):
    """Project the local monthly sidecar using the standard settlement desk contract."""
    out = settlement.read(None, query)
    try:
        folder = Path(path).parent
        local._private(folder)
        src = _settlements(folder)
        if src:
            finance = folder / local.HISTORY
            if finance.exists():
                doc = fin._load(_file(finance))
                fin._require(doc['format'] == fin.LIVE and src['company'] == str(doc['scope']['companyId']))
            cutoff = src['end']
            order, offset, limit = out['order_no'], out['offset'], out['limit']
            rows = src['rows']
            matches = [r for r in rows if order is None or order in r['order_nos']]
            out.update(start=src['start'], end=cutoff, explicit_total=False, attempted_at=cutoff, state=_state(cutoff),
                       total=len(matches), source_total=len(rows), rows=matches[offset:offset + limit],
                       unlinked_total=sum(not r['order_nos'] for r in rows),
                       next_offset=offset + limit if offset + limit < len(matches) else None)
    except ERRORS:
        out.update(state='error', sync_error='validation')
    return out


def _evidence(folder):
    sources = _observations(folder)
    by_order, by_settlement = defaultdict(list), defaultdict(list)
    archives = doc = None
    try:
        archives = _settlements(folder)
        if archives:
            end = archives['end']
            sources['settlement'] = _meta('local', _state(end), start=archives['start'], end=end,
                                          observed_at=end, total=len(archives['rows']))
            for row in archives['rows']:
                for no in row['order_nos']:
                    by_order[no].append(row)
    except ERRORS:
        sources['settlement'] = _meta('local', 'error', sync_error='validation')

    target = folder / local.HISTORY
    if target.exists():
        try:
            doc = fin._load(_file(target))
            fin._require(doc['format'] == fin.LIVE)
            for kind in fin.METHODS:
                src = doc['sources'].get(kind)
                error = doc['failures'].get(kind)
                attempted = doc.get('attempts', {}).get(kind, doc['attempted_at'])
                meta = _meta('local', 'error', attempted_at=attempted, sync_error=error)
                if src:
                    meta.update(start=src['start'], end=src['end'], total=len(src['rows']),
                                observed_at=src['observed_at'], state='stale' if error else _state(src['observed_at']))
                sources[kind] = meta
            if 'sales' not in doc['failures']:
                rows = doc['sources']['sales']['rows']
                sales = {r['bill_no']: r for r in rows}
                fin._require(len(rows) == len(sales))
                links = local.load_links(folder)
                if links:
                    # Avoid pairing links from a concurrent replacement snapshot.
                    fin._require(local._sales_key(fin._load(target)) == local._sales_key(doc))
                    for link in links:
                        by_settlement[link['source_bill_no']].append(sales[link['bill_no']])
        except ERRORS:
            doc = None
            by_settlement.clear()
            for kind in fin.METHODS:
                sources[kind] = _meta('local', 'error', sync_error='validation')
    if archives and target.exists() and (not doc or archives['company'] != str(doc['scope']['companyId'])):
        by_settlement.clear()
        by_order.clear()
        sources['settlement'] = _meta('local', 'error', sync_error='validation')
    return sources, by_order, by_settlement


def _judge(row, status, settlements, bills, sources):
    """An exact amount match is not evidence of payment or ledger write-off."""
    if status in ('4121', '4122', '5010', '5020', '5030'):
        return 'review', '订单取消或取消中'
    if not status:
        return 'review', '订单信息不一致'
    if sources['settlement']['origin'] == 'local' and sources['settlement']['sync_error']:
        return 'review', '结算主体或数据异常'
    if not settlements:
        return 'missing', '缺少对应结算单' if row['due_cents'] is not None else '缺少订单应收或人民币币种'
    if any(len(doc['order_nos']) > 1 for doc in settlements):
        return 'review', '合并结算，不能将总额分摊到单笔订单'
    if len(settlements) != 1:
        return 'review', '同一订单对应多张结算单'
    if settlements[0]['status'] != '已审核':
        return 'review', '结算单' + settlements[0]['status']
    row['settlement_cents'] = settlements[0]['amount_cents']
    if not bills:
        return 'missing', '缺少关联财务单'
    if len(bills) != 1:
        return 'review', '同一结算对应多张财务单'
    bill = bills[0]
    if bill.get('bill_type') != fin.SALES_RECEIVABLE:
        return 'review', '关联单为应付或方向未确认'
    if not row['company'] or not row['customer']:
        return 'missing', '订单缺少公司或客户'
    if row['company'] != bill['company'] or row['customer'] != bill['unit']:
        return 'review', '公司或客户不一致'
    row['receivable_cents'] = bill['amount_cents']
    due = row['due_cents']
    if None in (due, row['settlement_cents'], row['receivable_cents']):
        return 'missing', '金额或人民币币种缺失'
    if min(due, row['settlement_cents'], row['receivable_cents']) < 0:
        return 'review', '存在负数，请核对红冲或退货'
    if any(sources[k]['state'] != 'ready' for k in ('sales', 'settlement')):
        return 'review', '结算或财务快照已过期'
    row['difference_cents'] = row['receivable_cents'] - due
    row['settlement_difference_cents'] = row['settlement_cents'] - due
    if row['difference_cents']:
        return 'difference', '财务应收与订单应收不同'
    if row['settlement_difference_cents']:
        return 'difference', '结算金额与订单应收不同'
    return 'matched', '三方金额一致'


def _orders(db, out, *, history=False):
    meta, = db.execute('SELECT format,start,end,observed_at,size FROM snapshot')
    if history:
        from qa.local_wms import _history_coverage
        out['coverage']=_history_coverage(db,meta)
        max_lines=600000
    else:
        fin._window('sales', meta['start'], meta['end'], fin._time(meta['observed_at']))
        max_lines=300000
    fin._require(fin._time(meta['observed_at']) <= fin._now() and
                 0 <= meta['size'] <= max_lines and db.execute('SELECT count(*) FROM lines').fetchone()[0] == meta['size'])
    out.update(start=meta['start'], end=meta['end'], observed_at=meta['observed_at'])
    delivery = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery'").fetchone()
    if delivery:
        fin._require(db.execute('SELECT count(*)=count(DISTINCT order_no) FROM delivery').fetchone()[0])
    # A legacy snapshot has no order-level due. Never substitute sellTotal,
    # customerTotal or the sum of line-level allocations.
    join = 'LEFT JOIN delivery d USING(order_no)' if delivery else ''
    header = 'd.company,d.due_cents' if delivery else "'' AS company,NULL AS due_cents"
    fields = snap.line_columns(meta['format'])
    return db.execute(f"""
        WITH orders AS (
            SELECT order_no, max(ordered_at) AS ordered_at, max(source_client) AS customer,
                   group_concat(DISTINCT nullif(web_order_no,'')) AS web,
                   CASE WHEN min(status)=max(status) AND min(ordered_at)=max(ordered_at)
                     AND min(source_client)=max(source_client) THEN min(status) END AS status,
                   CASE WHEN count(sale_cents)=count(*) THEN sum(sale_cents) END AS sale_cents
            FROM (SELECT {fields} FROM lines)
            GROUP BY order_no
        )
        SELECT orders.*, {header} FROM orders {join} ORDER BY ordered_at DESC,order_no
    """)


def read(path, params):
    """One row per Jackyun trade, not per line. Restrict at the finance route."""
    fin._require(type(params) is dict and not set(params) - {'offset', 'limit', 'keyword', 'status'}
                 and all(type(v) is str for v in params.values()))
    offset, limit = params.get('offset', '0'), params.get('limit', '25')
    keyword, status = params.get('keyword', ''), params.get('status') or 'all'
    fin._require(re.fullmatch(r'[0-9]{1,6}', offset) and re.fullmatch(r'[0-9]{1,3}', limit)
                 and 1 <= int(limit) <= 100 and status in (*STATES, 'all')
                 and len(keyword) <= 120 and (not keyword or keyword.isprintable()))
    offset, limit, keyword = int(offset), int(limit), keyword.strip().casefold()
    path = Path(path)
    local._private(path.parent)
    _file(path)
    sources, by_order, by_settlement = _evidence(path.parent)
    counts = dict.fromkeys(('all', *STATES), 0)
    out = dict(offset=offset, limit=limit, sources=sources, counts=counts, rows=[])
    with closing(sqlite3.connect(path.absolute().as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA temp_store=MEMORY')
        db.row_factory = sqlite3.Row
        for item in _orders(db, out, history=path.name in ('orders-partial.sqlite3','orders-six.sqlite3')):
            no = item['order_no']
            docs = by_order.get(no, ())
            refs = [doc['settle_no'] for doc in docs]
            bills = [bill for ref in refs for bill in by_settlement.get(ref, ())]
            numbers = [bill['bill_no'] for bill in bills]
            web = item['web'].split(',') if item['web'] else []
            if keyword and not any(keyword in s.casefold() for s in
                                   (no, item['company'], item['customer'], *web, *refs, *numbers) if s):
                continue
            due = item['due_cents']
            fin._require(due is None or type(due) is int and 0 <= due <= 10**13)
            row = dict(order_no=no, web_order_nos=sorted(web), ordered_at=item['ordered_at'],
                       customer=item['customer'], company=item['company'], sale_cents=item['sale_cents'],
                       due_cents=due, settlement_nos=refs, settlement_cents=None, bill_nos=numbers,
                       receivable_cents=None, difference_cents=None, settlement_difference_cents=None)
            row['status'], row['reason'] = _judge(row, item['status'], docs, bills, sources)
            counts['all'] += 1
            counts[row['status']] += 1
            if status in ('all', row['status']) and offset < counts[status] <= offset + limit:
                out['rows'].append(row)
    out['total'] = counts[status]
    out['next_offset'] = offset + limit if offset + limit < counts[status] else None
    return out
