"""Local, read-only Jackyun sales settlement evidence. No ledger or order mutations.

Each document carries its total exactly once even if multiple trades are linked.
Keep this cursor-based source separate from the company's paged AR/AP snapshots.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re

import jackyun_api as api
import jky_financial as fin
from jky_financial import _require, _time, _text, TIME

FORMAT = 'jackyun.settlement.v1'
STATUS = {'1010': '待审核', '2010': '已审核', '5010': '已取消'}
ERRORS = {'upstream', 'validation', 'budget', 'coverage_lost', 'expired'}
COLS = json.dumps(['tradeNo'] + ['tradeSettleOrder.' + name for name in (
    'companyId', 'settleNo', 'settleStatus', 'gmtCreate', 'settleTime', 'auditTime',
    'settleFee', 'mainTradeNo', 'chargeCurrency', 'chargeCurrencyCode'
)] + ['tradeSettleOrderFin.docCreateDate'], separators=(',', ':'))
# This field limits the response. It is a shop order number, not a tradeNo.
DETAIL = '["sourceTradeNo"]'
BATCH = 200
PAGE = 25
DAYS = 42
SECOND = dt.timedelta(seconds=1)
WEEK = dt.timedelta(days=7)
DATES = ('created_at', 'settled_at', 'audited_at', 'document_at')


def validate_request(params):
    _require(set(params) - {'scrollId'} == {
        'gmtCreatedBegin', 'gmtCreatedEnd', 'cols', 'detailCols', 'pageSize', 'hasQueryHistory'})
    _require(params['cols'] == COLS and params['detailCols'] == DETAIL)
    _require(type(params['pageSize']) is int and params['pageSize'] == BATCH)
    _require(type(params['hasQueryHistory']) is int and params['hasQueryHistory'] in (0, 1))
    start, end = _time(params['gmtCreatedBegin']), _time(params['gmtCreatedEnd'])
    _require(start <= end <= fin._now() and end - start < WEEK)
    if 'scrollId' in params:
        _cursor(params['scrollId'])


def _cursor(value):
    _require(type(value) is str and 0 < len(value) <= 8192 and value.isprintable() and value == value.strip())
    return value


def _number(value):
    value = _text(value)
    _require(not re.search(r'[,，;；\[\]]', value))
    return value


def _orders(value):
    if value is None or value == '':
        return []
    if type(value) is str:
        _require(len(value) <= 24000)
        value = json.loads(value) if value.startswith('[') else re.split('[,，;；]', value)
    _require(type(value) is list and len(value) <= 200)
    return [_number(x.strip() if type(x) is str else x) for x in value]


def _row(row, start, end):
    _require(type(row) is dict and set(row) == {'settle_no','order_nos','status','amount_cents',*DATES})
    _number(row['settle_no'])
    orders = row['order_nos']
    _require(type(orders) is list and len(orders) <= 200 and orders == sorted(set(_orders(orders))))
    _require(row['status'] in STATUS.values())
    amount = row['amount_cents']
    _require(amount is None or type(amount) is int and abs(amount) <= 10**13)
    for key in DATES:
        if row[key] is not None:
            _time(row[key])
    _require(row['created_at'] is not None and start <= row['created_at'] <= end)
    return row


def _extract(raw, company, start, end):
    _require(type(raw) is dict)
    header, extra = raw.get('tradeSettleOrder'), raw.get('tradeSettleOrderFin') or {}
    _require(type(header) is dict and type(extra) is dict and fin._id(header.get('companyId')) == company)
    no = _number(raw.get('settleNo') or header.get('settleNo'))
    _require(header.get('settleNo', no) == no)
    orders = set()
    for source in (raw, header):
        for field in ('mainTradeNo', 'tradeNo'):
            orders.update(_orders(source.get(field)))
    code = header.get('chargeCurrencyCode')
    name = header.get('chargeCurrency')
    _require(code in (None, '', 'CNY') and name in (None, '', '人民币', '人民币元', 'CNY'))
    cents = fin._cents(header.get('settleFee')) if code or name else None
    row = dict(settle_no=no, order_nos=sorted(orders),
               status=STATUS.get(str(header.get('settleStatus'))), amount_cents=cents,
               created_at=header.get('gmtCreate'), settled_at=header.get('settleTime') or None,
               audited_at=header.get('auditTime') or None, document_at=extra.get('docCreateDate') or None)
    return _row(row, start, end)


def _empty_scroll(metadata):
    """Validate the gateway's explicit empty result with null pagination.

    A null page is not an assertion that the order has no settlement. Only
    accept an explicit empty list and no contradictory status or cursor.
    """
    for obj in metadata:
        _require(str(obj.get('code', 200)) == '200')
        _require(obj.get('scrollId') in (None, '') and obj.get('subCode') in (None, ''))
        _require(obj.get('msg') in (None, '', '查询成功', '操作成功', '成功', 'success', 'SUCCESS'))
        _require(all(obj.get(key, True) is True for key in ('success', 'isSuccess')))
        _require(not any(obj.get(key) for key in (
            'error', 'errorCode', 'errorMessage', 'errorMsg', 'hasError', 'masked',
            'isMasked', 'desensitized', 'permissionDenied', 'partial', 'truncated')))
        for key in ('hasMore', 'hasNext'):
            if key in obj:
                _require(str(obj[key]).lower() in ('0', 'false'))


def _segment(fetch, company, start, end, history, found):
    params = dict(gmtCreatedBegin=start, gmtCreatedEnd=end, pageSize=BATCH,
                  cols=COLS, detailCols=DETAIL, hasQueryHistory=history)
    cursors = set()
    count = 0
    expected = None
    promised_more = False
    while True:
        validate_request(params)
        payload = fetch(api.SETTLEMENT, dict(params))
        _require(type(payload) is dict and str(payload.get('code')) == '200')
        result = payload.get('result')
        _require(type(result) is dict and type(result.get('data')) is dict)
        data = result['data']
        batch = data.get('tradeSettleOrderDtoList')
        _require(type(batch) is list and len(batch) <= BATCH)
        meta = [payload, result, data]
        null_page = 'pageInfo' in result and result['pageInfo'] is None
        for parent in (payload, result, data):
            if 'pageInfo' in parent:
                if parent is result and null_page:
                    continue
                _require(type(parent['pageInfo']) is dict)
                meta.append(parent['pageInfo'])
        _require(all(type(obj) is dict and not obj.get('noPrivilegeItem') and
                     not obj.get('desensitizationItem') for obj in meta + batch))
        if null_page:
            _require(not batch)
            _empty_scroll(meta)
        if not batch:
            # A cursor alone may lead to a terminal empty page. An explicit
            # hasNext/hasMore on the previous page promised at least one row.
            _require(not promised_more and data.get('scrollId') in (None, ''))
        total = fin._page_field(meta, 'total', 'totalResults')
        if count == 0:
            expected = total
        count += len(batch)
        _require(total == expected and (total is None or count <= total <= fin.MAX_SOURCE_ROWS))
        for raw in batch:
            row = _extract(raw, company, start, end)
            no = row['settle_no']
            # An archive move or repeated page could double-count the whole document.
            _require(no not in found and len(found) < fin.MAX_SOURCE_ROWS)
            found[no] = row
        cursor = data.get('scrollId')
        # A short/empty page may still advertise another page. Do not replace
        # an older snapshot with an incomplete one when a cursor is missing.
        promised_more = any(str(info.get(flag, '')).lower() in ('1', 'true')
                            for info in meta for flag in ('hasMore', 'hasNext'))
        if promised_more:
            _require(batch and cursor and count != expected)
        if count == expected or not batch or (expected is None and not cursor and len(batch) < BATCH):
            _require(expected is None or count == expected)
            return expected is not None
        cursor = _cursor(cursor)
        _require(cursor not in cursors)
        params['scrollId'] = cursor
        cursors.add(cursor)


def _collect(company, now, fetch, max_calls):
    # 42 Beijing calendar days including today. Archive and active records are both
    # queried. A cursor or an incomplete explicit count always requires another page.
    first = now.replace(hour=0, minute=0, second=0) - dt.timedelta(days=DAYS - 1)
    begin, found, explicit = first, {}, True
    bounded = fin._bounded_fetch(fetch, max_calls)
    if bounded.remaining < 2 * ((DAYS + 6)//7):
        # A complete empty read alone needs both archive modes for each week.
        raise fin.BudgetReached()
    while begin <= now:
        end = min(now, begin + WEEK - SECOND)
        for history in (0, 1):
            explicit &= _segment(bounded, company, begin.strftime(TIME), end.strftime(TIME), history, found)
        begin = end + SECOND
    return dict(start=first.strftime(TIME), end=now.strftime(TIME), explicit_total=explicit,
                rows=sorted(found.values(), key=lambda r:(r['created_at'], r['settle_no']), reverse=True))


def _validate(doc):
    _require(type(doc) is dict and set(doc) == {'format','company','attempted_at','failure','source'})
    _require(doc['format'] == FORMAT and doc['company'] == fin._id(doc['company']))
    attempted = _time(doc['attempted_at'])
    _require(attempted <= fin._now() and (doc['failure'] is None or doc['failure'] in ERRORS))
    src = doc['source']
    if src is None:
        _require(doc['failure'] is not None)
        return doc
    _require(type(src) is dict and set(src) == {'start','end','explicit_total','rows'})
    start, end = _time(src['start']), _time(src['end'])
    _require(start == end.replace(hour=0,minute=0,second=0) - dt.timedelta(days=DAYS - 1) and end <= attempted)
    _require(type(src['explicit_total']) is bool and type(src['rows']) is list and len(src['rows']) <= fin.MAX_SOURCE_ROWS)
    ids = {_row(r,src['start'],src['end'])['settle_no'] for r in src['rows']}
    _require(len(ids) == len(src['rows']))
    return doc


class Expired(Exception):
    pass


def refresh(path, config, fetch, *, max_calls=None):
    """Publish all windows together. A failed round leaves the previous evidence intact."""
    def build(old):
        now = fin._now()
        company, _ = fin._requests(fin._current(config, now), now)
        prior = _validate(fin._read_json(old)) if old else None
        _require(not prior or prior['company'] == company)
        source = prior['source'] if prior else None
        error = None
        try:
            candidate = _collect(company, now, fetch, max_calls)
            _require(len(fin._encode(candidate)) <= fin.MAX_BYTES - 2048)
            current = {r['settle_no'] for r in candidate['rows']}
            if source and any(r['created_at'] >= candidate['start'] and r['settle_no'] not in current
                              for r in source['rows']):
                error = 'coverage_lost'
            else:
                source = candidate
        except Expired:
            error = 'expired'
        except fin.BudgetReached:
            error = 'budget'
        except OSError:
            error = 'upstream'
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            error = 'validation'
        return _validate(dict(format=FORMAT, company=company, attempted_at=fin._now().strftime(TIME),
                              failure=error, source=source))
    doc = fin._write(path, build)
    return doc['failure'] or len(doc['source']['rows'])


def read(path, query):
    _require(type(query) is dict and not set(query) - {'source','view','order_no','offset'})
    _require(query.get('source','jackyun') == 'jackyun' and query.get('view','settlement') == 'settlement')
    order = _number(query['order_no']) if 'order_no' in query else None
    offset = query.get('offset', 0)
    _require(type(offset) in (str,int) and re.fullmatch('[0-9]{1,5}', str(offset)) and int(offset) <= fin.MAX_SOURCE_ROWS)
    offset = int(offset)
    out = dict(source='jackyun', view='settlement', order_no=order, state='unconfigured',
               start=None, end=None, attempted_at=None, sync_error=None, total=None, source_total=None,
               explicit_total=None, unlinked_total=None, rows=[], offset=offset, limit=PAGE, next_offset=None)
    if not path:
        return out
    try:
        file = Path(path)
        _require(not file.is_symlink())
        if not file.exists():
            return out
        doc = _validate(fin._read_json(file))
        out.update(attempted_at=doc['attempted_at'], sync_error=doc['failure'], state='error')
        src = doc['source']
        if src:
            rows = src['rows']
            matched = [r for r in rows if order is None or order in r['order_nos']]
            stale = fin._now() - _time(src['end']) > dt.timedelta(hours=24)
            out.update(state='stale' if stale or doc['failure'] else 'ready',
                       start=src['start'], end=src['end'], explicit_total=src['explicit_total'],
                       source_total=len(rows), total=len(matched), unlinked_total=sum(not r['order_nos'] for r in rows),
                       rows=matched[offset:offset+PAGE], next_offset=offset+PAGE if offset+PAGE<len(matched) else None)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        out.update(state='error', sync_error='validation')
    return out


def run(args):
    until = _time(args.until)
    config = json.loads(Path(args.config).read_text(encoding='utf-8'))
    app = None

    def fetch(method, params):
        nonlocal app
        if fin._now() > until:
            raise Expired()
        if app is None:
            app = json.loads((Path(os.environ['CREDENTIALS_DIRECTORY'])/'app.json').read_text(encoding='utf-8'))
        return api.call(method, params, app, timeout=35)

    count = refresh(args.output, config, fetch, max_calls=args.max_calls)
    print('settlement documents', count)
    return 0 if type(count) is int else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--max-calls', type=int, required=True, choices=range(1,fin.MAX_CALLS+1),
                        help='本轮剩余可用调用次数，不得超出既有预算')
    for option in ('config','output','until'):
        parser.add_argument('--' + option, required=True)
    try:
        status = run(parser.parse_args())
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        parser.exit(1, '结算采集失败，未发布不完整结果。\n')
    parser.exit(status)
