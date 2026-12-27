"""Read-only preflight. Source reconciliation never confirms prices or authorizes invoicing."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json
from pathlib import Path
import sqlite3
from threading import Lock

import jky_goods_brand
import order_snapshot as snap
from qa import invoice_web_screen, local_wms, sales_clients, sales_exceptions
from sales_evidence import COMPLETED_STATUS

_LOCK = Lock()
_NO_EXPORT = '缺少可交叉核对的销售明细'
_BAD = (OSError, ValueError, TypeError, KeyError, AttributeError, InvalidOperation, RecursionError)


def _stamp(path):
    try:
        return local_wms._private_file(path)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return False


def _sources(path):
    return (local_wms._identity(path), _stamp(path.with_name('quote-web.json')),
            _stamp(path.with_name(jky_goods_brand.FILE)), _stamp(path.with_name(invoice_web_screen.FILE)),
            snap._now().date())


def _key(row):
    return row['order_no'], row['web_order_no'], row['sku'], row['spec'], row['qty']


def _web(path, stamp, rows):
    if stamp is None:
        return 'missing', {}, {}
    if not stamp or stamp[3] >= 64000000:
        return 'invalid', {}, {}
    try:
        orders, quotes = sales_clients.source(path, rows)
        if not orders:
            return 'unlinked', {}, {}
        return 'ready', orders, quotes
    except _BAD:
        return 'invalid', {}, {}


def _api(db, tables):
    if 'offers' not in tables or 'crm' not in tables:
        return None
    raw = db.execute('SELECT substr(payload,1,16000001) FROM offers LIMIT 2').fetchall()
    if not raw:
        return None
    try:
        if len(raw) != 1 or len(raw[0][0]) > 16000000:
            return False
        docs = json.loads(raw[0][0])
        if not isinstance(docs, list):
            return False
        return sales_clients.api_prices([q for q in docs if q.get('currencyCode') == 'CNY'])
    except _BAD:
        return False


def _check(row, web, repeats):
    key = _key(row)
    n, unit, total = row['qty'], row['source_sale_unit_cents'], row['sale_cents']
    if row['gift'] != 0:
        return 'missing', '赠品状态不明确', False
    if not all(key[:3]) or type(n) is not int or n <= 0:
        return 'missing', '缺订单编号、网店单号、货号或数量', False
    if repeats[key] != 1 or len(web) > 1:
        return 'conflicts', '同一商品行不能唯一对应', False
    if unit is None or total is None:
        return 'missing', '原单单价或销售金额缺失', False
    if type(unit) is not int or type(total) is not int or unit < 0 or unit*n != total:
        return 'conflicts', '单价与行金额不符', False
    if not web:
        return 'missing', _NO_EXPORT, False
    other = web[0]
    if other.get('same_source'):
        return 'missing', '仅有同一份销售导出，需独立原单复核', False
    if other.get('订单状态') != '已完成' or (row['api_code'] and other.get('客户编号') != row['api_code']):
        return 'conflicts', '订单状态或客户编号不一致', False
    try:
        price = Decimal(other.get('单价'))
        if not price.is_finite() or price*100 != unit:
            return 'conflicts', '导出单价与原单不符', False
    except (TypeError, ValueError, InvalidOperation):
        return 'missing', '导出单价无法核实', False
    if unit == 0:
        return 'zero', '非赠品零价', True
    return 'matched', '', True


def _quotes(row, web, quotes, api, result):
    # Re-use the sales workbench's checks on customer, dates, channel, unit and variant.
    try:
        state, candidate = sales_exceptions.quote_comparison(row, {}, web, quotes, api)
    except _BAD:
        return '报价证据异常'
    if state == '客户无报价':
        result['no_customer_quote'] += 1
    elif state == '未核对' and not (row['api_code'] or web[_key(row)][0].get('客户编号')):
        result['missing_customer'] += 1
        return '缺客户编码'
    if candidate and candidate.get('sheet') and state in ('一致', '价差'):
        result['quoted'] += 1
        result['agreed' if state == '一致' else 'quote_conflicts'] += 1
        return '' if state == '一致' else '客户报价与原单不符'
    return state if state not in (None, '一致', '价差') else '报价待核'


@lru_cache(maxsize=6)
def _review(sources, start, end, gaps=False):
    identity, web_stamp, product_stamp, screen_stamp, _ = sources
    path = identity[0]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        meta, = db.execute('SELECT format,end,size FROM snapshot LIMIT 2')
        if (end > meta['end'][:10] or not 0 <= meta['size'] <= 600000
                or db.execute('SELECT count(*) FROM lines').fetchone()[0] != meta['size']):
            raise ValueError('订单复核区间超出快照范围')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        cols = snap.line_columns(meta['format'])
        extra, join = "'' api_code,'' api_channel", ''
        if 'crm' in tables:
            extra = "coalesce(nullif(c.code,'0'),'') api_code,coalesce(nullif(c.channel,'0'),'') api_channel"
            join = 'LEFT JOIN crm c USING(line_id)'
        rows = [dict(r) for r in db.execute(f"""
            SELECT l.line_id,order_no,web_order_no,sku,spec,qty,goods_name,status,ordered_at,gift,
                   source_sale_unit_cents,sale_cents,barcode,unit,combo_role,source_brand,{extra}
            FROM (SELECT {cols} FROM lines) l {join}
            WHERE status=? AND ordered_at>=? AND ordered_at<? ORDER BY ordered_at DESC,l.line_id
            """, (COMPLETED_STATUS, start, str(date.fromisoformat(end)+timedelta(days=1))))]
        api = _api(db, tables)
    gifts = sum(r['gift'] == 1 for r in rows)
    result = dict(orders=len({r['order_no'] for r in rows}), lines=len(rows), gifts=gifts,
                  eligible=len(rows)-gifts, aligned=0, matched=0, zero=0, conflicts=0, missing=0,
                  quotes=0, quoted=0, agreed=0, quote_conflicts=0, missing_customer=0,
                  no_customer_quote=0, catalog_matched=0, exceptions=[])
    rows = [r for r in rows if r['gift'] != 1]
    state, web, quotes = _web(path, web_stamp, rows)
    catalog = jky_goods_brand.cache(path.parent) if product_stamp else {}
    result.update(evidence=state, catalog_available=bool(catalog))
    repeats = Counter(map(_key, rows))
    critical, ordinary = [], []
    # Private worklist uses the same comparison as the headline counts, not
    # the first 50 exceptions. Never include raw quotation or customer data.
    groups = dict(customer_missing=[], no_offer=[], zero_amount=[]) if gaps else None
    for r in rows:
        brand, _, problem = jky_goods_brand.project(r, catalog)
        if brand and not problem and catalog.get(r['sku'], {}).get('variants'):
            result['catalog_matched'] += 1
        bucket, reason, aligned = _check(r, web.get(_key(r), ()), repeats)
        result[bucket] += 1
        # An embedded quote can establish a customer price even if a second
        # sales export is unavailable. Never count that as dual-source alignment.
        direct = (api and r['api_code'] and r['api_channel'] and not web.get(_key(r))
                  and bucket == 'missing' and reason == _NO_EXPORT)
        result['aligned'] += int(aligned)
        quote_issue = None
        if direct or (aligned and api is not False and (api or quotes)):
            quote_issue = _quotes(r, web, quotes, api or None, result)
            reason = reason or quote_issue
        if groups is not None:
            if quote_issue == '缺客户编码':
                groups['customer_missing'].append(r['line_id'])
            elif quote_issue == '客户无报价':
                groups['no_offer'].append(r['line_id'])
            if bucket == 'zero':
                groups['zero_amount'].append(r['line_id'])
        target = critical if bucket != 'matched' or reason == '客户报价与原单不符' else ordinary
        if reason and len(target) < 50:
            target.append(dict(line_id=r['line_id'], order_no=r['order_no'], goods_name=r['goods_name'], reason=reason))
    linked = bool(result['aligned'])
    if not linked and state == 'ready':
        result['evidence'] = 'unlinked'
    books = api or (quotes if linked else {})
    result['quote_evidence'] = ('invalid' if api is False or (not api and state == 'invalid') else
                                'api' if api else 'web' if books else 'missing')
    if books and result['quote_evidence'] != 'invalid':
        result['quotes'] = len({q['客户报价单号'] for group in books.values() for q in group
                                if q.get('状态') == '已生效' and not q.get('作废时间') and q.get('客户报价单号')})
    if gaps:
        return groups
    result['web_screen'] = invoice_web_screen.screen(path, rows, screen_stamp)
    result['exceptions'] = (critical + ordinary)[:50]
    return result


def read(path, start, end, *, gaps=False):
    """For the authenticated administrator cockpit only. Dates are inclusive Beijing order days."""
    first, last = map(date.fromisoformat, (start, end))
    if str(first) != start or str(last) != end or not 0 <= (last-first).days < 30:
        raise ValueError('原单复核应选择 1 到 30 天')
    path = Path(path).absolute()
    with _LOCK:
        sources = _sources(path)
        result = _review(sources, start, end, gaps=True) if gaps else _review(sources, start, end)
        if _sources(path) != sources:
            raise ValueError('原单或报价快照已更新，请重试')
        return deepcopy(result)
