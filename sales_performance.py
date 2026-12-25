"""Daily sales by Beijing order date. These projections never return a pricing record."""
from contextlib import closing
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

import order_snapshot as snapshot
import sales_adjustments
from sales_amounts import MAX_TOTAL_CENTS
import trade

PAGE = 50
DIMS = ('owner', 'brand', 'client')
MODES = {'pair': ('owner','brand'), 'owner': ('owner',), 'brand': ('brand',)}
FALLBACK = {'owner':'未分配', 'brand':'品牌待核', 'client':'客户待核'}


def _key(field, value):
    # Stable selectors keep customer and employee names out of request URLs.
    return hashlib.sha256((field + '\n' + value).encode()).hexdigest()[:24] if value else '-'


def _source(day, today):
    """Read one immutable snapshot, not a series of pages across different syncs."""
    path = os.getenv('ERP_JKY_ORDERS_FILE')
    missing = dict(state='unavailable', start=None, end=None, observed_at=None, complete=False, excluded=None)
    if not path:
        return {}, missing
    try:
        p = Path(path)
        if p.is_symlink():
            raise ValueError
        if not p.exists():
            return {}, missing
        if not p.is_file():
            raise ValueError
        with closing(sqlite3.connect(p.absolute().as_uri()+'?mode=ro&immutable=1', uri=True)) as src:
            src.execute('PRAGMA trusted_schema=OFF')
            src.row_factory = sqlite3.Row
            meta, = src.execute('SELECT * FROM snapshot LIMIT 2').fetchall()
            _, end = snapshot._window(meta['start'], meta['end'], meta['observed_at'])
            if (not 0 <= meta['size'] <= snapshot.MAX_LINES or not 0 <= meta['excluded'] <= snapshot.MAX_ORDERS
                    or src.execute('SELECT count(*) FROM lines').fetchone()[0] != meta['size']):
                raise ValueError
            columns = snapshot.line_columns(meta['format'])
            rows = {}
            for item in src.execute(f'SELECT {columns} FROM lines WHERE ordered_at BETWEEN ? AND ?',
                                    (day+' 00:00:00', day+' 23:59:59')):
                row = snapshot._checked_row(dict(item))
                if row['line_id'] in rows:
                    raise ValueError
                rows[row['line_id']] = row
            complete = (day < today and meta['start'] <= day+' 00:00:00'
                        and meta['end'] >= day+' 23:59:59' and meta['excluded'] == 0)
            day_reported, archive_verified = None, None
            if p.name in ('orders-six.sqlite3','orders-partial.sqlite3'):
                coverage=src.execute('SELECT missing,archive FROM coverage').fetchall()
                if len(coverage)!=1:
                    raise ValueError('半年快照缺采集记录')
                missing_days=json.loads(coverage[0][0])
                if type(missing_days) is not list or any(type(d) is not str for d in missing_days):
                    raise ValueError('日期覆盖无效')
                day_reported=(meta['start'][:10]<=day<=meta['end'][:10] and day not in missing_days)
                archive_verified=bool(coverage[0][1])
                complete=complete and day_reported and archive_verified
            return rows, dict(day_reported=day_reported,archive_verified=archive_verified,state='stale' if snapshot._now()-end > snapshot.STALE_AFTER else 'ready',
                              start=meta['start'], end=meta['end'], observed_at=meta['observed_at'],
                              complete=complete, excluded=meta['excluded'])
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError, IndexError):
        return {}, dict(missing, state='error')


def _records(db, day, today, scope=None):
    import sales_desk as desk
    live, window = _source(day, today)
    saved = {}
    # Use approved adjustments once. Never add their net figure to the original sale.
    for line_id, payload, pending in db.execute(f"""SELECT s.line_id,s.payload,
                 EXISTS(SELECT 1 FROM sd_adjustments a WHERE a.line_id=s.line_id AND a.state='pending')
                 FROM ({sales_adjustments.effective_sql()}) s WHERE s.day=?""", (day,)):
        line = json.loads(payload)
        if line['source']['line_id'] != line_id or line['source']['ordered_at'][:10] != day:
            raise ValueError('销售行与下单日不符，请核对销售单')
        saved[line_id] = (line, pending)
    reviews = {r['line_id']:dict(r) for r in db.execute("""SELECT line_id,source_hash,client,brand,platform
            FROM sd_reviewed_assignments WHERE ordered_at BETWEEN ? AND ?""",
            (day+' 00:00:00', day+' 23:59:59'))}
    if scope is not None:
        # Scope before summaries, counts, choice lists and unmatched indicators.
        live = {k:r for k,r in live.items() if scope.allows(r,saved.get(k,(None,))[0],reviews.get(k))}
        saved = {k:item for k,item in saved.items() if k in live}
        window.update(complete=False,excluded=None,personal=True)
    # A line missing from the new feed could have been deleted, changed or rolled off.
    # Include its booked amount only when the ERP has a still-valid daily recheck.
    absent = [line for key,(line,_) in saved.items() if key not in live]
    approved = set()
    if absent and window['state']=='ready':
        states, _, checked = desk._statuses(db, absent, dict(finance=False))
        if checked.get('observed_at') == window['observed_at']:
            approved = {key for key,value in states.items() if value['reviewed_today'] and not value['hold']}
    window['unmatched'] = len(absent)-len(approved)
    result = []
    for key in sorted(live.keys() | approved):
        line, pending = saved.get(key, (None,False))
        src = live[key] if key in live else line['source']
        review = reviews.get(key)
        if review and not snapshot.assignment_matches(src, review['source_hash']):
            review = None
        void = src['status'] in desk.VOID or src['status']=='4121'
        changed = bool(line and not snapshot.source_matches(line['source'],src))
        # No old customer, brand or employee should follow a line which changed identity.
        assignment = (line if not changed else None) or review or {}
        owner = (assignment.get('attribution') or {}).get('owner') or src.get('source_salesperson','')
        brand = assignment.get('brand') or src.get('source_brand','')
        client = assignment.get('client') or src.get('source_client','')
        booked = bool(line and not changed and not void)
        gross = refund = net = None
        if booked:
            totals = desk._totals(line)
            gross, refund, net = totals['gross'], totals['refund'], totals['net']
            pending = bool(pending or totals['pending'])
        state = ('取消中' if src['status']=='4121' else '已取消' if void else '原单变更' if changed else
                 '待核价' if not booked else '售后处理中' if pending else '已复核' if key in approved else '已核价')
        result.append(dict(_original=src, line_id=key, order_no=src['order_no'], web_order_no=src.get('web_order_no',''),
                           ordered_at=src['ordered_at'], goods_name=src['goods_name'], sku=src['sku'], qty=src['qty'],
                           owner=owner.strip(), brand=brand.strip(), client=client.strip(), state=state,
                           source_cents=src['sale_cents'] if not void else None, gross=gross, refund=refund,
                           net=net, void=void, pending=bool(booked and pending)))
    return result, window


def _summary(rows):
    active = [r for r in rows if not r['void']]
    booked = [r for r in active if r['net'] is not None]
    def amount(items, field):
        if not items:
            return None
        value = sum(r[field] for r in items)
        if not 0 <= value <= MAX_TOTAL_CENTS:
            raise ValueError('业绩金额过大，请缩小筛选范围')
        return value
    known = [r for r in active if r['source_cents'] is not None]
    return dict(lines=len(rows), orders=len({r['order_no'] for r in active}),
                cancelled=len(rows)-len(active), unassigned=sum(not r['owner'] for r in active),
                unpriced=len(active)-len(booked), pending=sum(r['pending'] for r in active),
                known_cents=amount(known,'source_cents'), missing_amounts=len(active)-len(known),
                gross=amount(booked,'gross'), refund=amount(booked,'refund'), net=amount(booked,'net'))


def read(db, data, *, scope=None):
    """Called only after the sales desk's normal GET authorization."""
    import sales_desk as desk
    today = trade.today()
    basis = today if data.get('period')=='today' else today-timedelta(days=1)
    day = desk._day(data.get('day', basis.isoformat()))
    mode, offset = data.get('mode','pair'), data.get('offset',0)
    detail = data.get('detail_status','all')
    if (set(data)-{'view','period','day','mode','offset','detail_status',*DIMS} or data.get('view','performance')!='performance'
            or ('period' in data and ('day' in data or data['period'] not in ('today','yesterday')))
            or detail not in ('all','unpriced') or day > today.isoformat() or not isinstance(mode,str) or mode not in MODES
            or type(offset) not in (str,int) or not re.fullmatch('[0-9]{1,6}',str(offset))
            or int(offset) > snapshot.MAX_LINES or int(offset) % PAGE):
        raise ValueError('请核对业绩日期、分组和分页')
    filters = {k:data[k] for k in DIMS if k in data}
    if any(not isinstance(v,str) or not re.fullmatch('(?:[a-f0-9]{24}|-)',v) for v in filters.values()):
        raise ValueError('业绩筛选无效')
    rows, window = _records(db,day,today.isoformat(),scope)
    choices, keys = {}, {}
    for field in DIMS:
        values = sorted({r[field] for r in rows}, key=lambda v:(not v,v))
        keys[field] = {v:_key(field,v) for v in values}
        choices[field] = [dict(key=key, label=v or FALLBACK[field]) for v,key in keys[field].items()]
    rows = [r for r in rows if all(keys[field][r[field]] == value for field,value in filters.items())]
    buckets = {}
    for row in rows:
        buckets.setdefault(tuple(row[k] for k in MODES[mode]),[]).append(row)
    groups = []
    for names, items in buckets.items():
        dims = dict(zip(MODES[mode], names))
        groups.append(dict(**dims, filters={k:keys[k][v] for k,v in dims.items()}, **_summary(items)))
    groups.sort(key=lambda r:('owner' in r and not r['owner'],r['net'] is None,-(r['net'] or 0),-(r['known_cents'] or 0),
                              r.get('owner',''),r.get('brand','')))
    rows.sort(key=lambda r:(r['ordered_at'],r['order_no'],r['sku'],r['goods_name'],r.get('web_order_no',''),
                            r['owner'],r['brand'],r['client'],r['qty'],r['state'],r['net'] or 0), reverse=True)
    # Detail filters do not alter the KPI cards, rankings or exported summary.
    lines = rows if detail=='all' else [r for r in rows if not r['void'] and r['net'] is None]
    offset = min(int(offset), (max(0,len(lines)-1)//PAGE)*PAGE)
    page = lines[offset:offset+PAGE]
    prefix = '销售业绩'
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sd_display_history'").fetchone():
        import sales_workspace
        prefix = sales_workspace.filenames(db).get('performance',prefix)
        for row,display in zip(page,sales_workspace.labels(db,(r['_original'] for r in page))):
            row['display_name'] = display['name']
    for row in page:
        row.pop('_original')
        row.setdefault('display_name',row['goods_name'])
    owner_coverage=None
    if scope is None:
        active=[r for r in rows if not r['void']]
        unknown=[r for r in active if not r['owner']]
        subtotal=lambda items: _summary(items)['known_cents']
        owner_coverage=dict(active_lines=len(active),unassigned_lines=len(unknown),
                            assigned_cents=subtotal([r for r in active if r['owner']]),
                            unassigned_cents=subtotal(unknown))
    return dict(owner_coverage=owner_coverage,day=day, today=today.isoformat(), file_prefix=prefix, mode=mode, filters=filters, choices=choices, window=window,
                summary=_summary(rows), groups=groups, detail_count=len(lines), rows=page, offset=offset, limit=PAGE)
