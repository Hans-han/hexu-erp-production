"""Private, single-SKU Jackyun adapter for the isolated approval worker.

Official method contracts are retrievable with jky-cli docs get --method <name>.
The ordinary read-only collector does not acquire any new methods. The worker
owns credentials, freshness checks, approvals and the one-shot execution lock.
Only this adapter builds API parameters. Never pass browser fields as scope.

Read scope requires owner_id only, with optional group_id. Adjustments also
require company_code and depart_code (strings).
price1_only=True must attest that the company/department maps to the selected
sales scope and a partial adjustment preserves unspecified price fields.
No remote compare-and-set or idempotency key is documented.
"""
from contextlib import closing
from decimal import Decimal
import http.client
import json
import re

import jackyun_api as gateway

TYPES = 'erp.pricetype.get'
LIST = 'erp-goods.pricelist.get'
ADJUST = 'erp.salesgoodsskuprice.create'
_COLUMNS = 'skuId,skuBarcode,goodsNo,unitName,currencyCode,isCurrentActive,price1'
_LIMIT = 256_000
_MAX_CENTS = 10**13

_ERRORS = {
    'unauthorized': '本次调价未获授权',
    'scope': '请先核对吉客云货主、公司、部门、销售范围和单字段更新设置',
    'identity': '货主、规格、货号或条码不唯一或不匹配',
    'unit': '计价单位或人民币币种不匹配，不能自动换算',
    'amount': '零售价金额无效或超出范围',
    'precision': '吉客云调价接口仅确认支持整元，请勿自动取整',
    'unsubscribed': '吉客云应用未订阅相应接口，请核对应用权限',
    'network': '吉客云连接失败或超时',
    'response': '吉客云返回缺失或格式异常',
    'rejected': '吉客云未确认请求成功，请核对权限及平台记录',
    'ambiguous': '条码未匹配到唯一有效价目，不能自动新建或覆盖',
    'type': '未确认吉客云的 price1 唯一对应零售价',
    'conflict': '吉客云原价已变化，请重新核价和审批',
    'other_prices': '回读时其他价位信息发生变化，请人工核对',
    'mismatch': '回读零售价与审批价不一致，请核对调价单状态',
}


class PriceError(ValueError):
    """A sanitized failure before the adjustment has been attempted."""
    def __init__(self, code):
        self.code = code
        self.message = _ERRORS[code]
        super().__init__(self.message)


def _identifier(value):
    return type(value) is str and re.fullmatch(r'[0-9]{1,32}', value) and int(value) > 0


def _text(value):
    return (type(value) is str and 0 < len(value) <= 512 and value.strip() == value
            and value.isprintable() and not any(c in value for c in ',，;；'))


def _identity(detail):
    if (type(detail) is not dict or not _identifier(detail.get('ownerId'))
            or not _identifier(detail.get('skuId')) or not _text(detail.get('goodsNo'))
            or not _text(detail.get('skuBarcode'))):
        raise PriceError('identity')
    if not _text(detail.get('unitName')) or detail.get('displayUnit', '') not in ('', detail['unitName']):
        raise PriceError('unit')


def validate_target(detail, target_cents):
    _identity(detail)
    if type(target_cents) is not int or not 0 < target_cents <= _MAX_CENTS:
        raise PriceError('amount')
    # The write schema says INTEGER despite the read schema supporting decimals.
    if target_cents % 100:
        raise PriceError('precision')


def _scope(scope, detail, *, read_only=False):
    _identity(detail)
    if (type(scope) is not dict or scope.get('owner_id') != detail['ownerId']
            or (scope.get('group_id', '') != '' and not _identifier(scope['group_id']))):
        raise PriceError('scope')
    codes = ('company_code', 'depart_code')
    if not read_only or any(k in scope for k in codes):
        if not all(_text(scope.get(k)) for k in codes):
            raise PriceError('scope')


def _checked_object(pairs):
    obj = gateway._unique(pairs)
    for key in ('noPrivilegeItem', 'desensitizationItem'):
        if obj.get(key) not in (None, '', [], {}):
            raise PriceError('rejected')
    return obj


def _call(app, method, params):
    """Bounded HTTPS, no proxy, retry, redirect, fallback, or raw errors."""
    if method not in (TYPES, LIST, ADJUST):
        raise PriceError('scope')
    try:
        body = gateway._body(method, params, app)
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise PriceError('scope') from None
    headers = {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
               'Accept': 'application/json', 'Accept-Encoding': 'identity'}
    try:
        with closing(http.client.HTTPSConnection(gateway.HOST, timeout=8)) as conn:
            conn.request('POST', gateway.PATH, body=body, headers=headers)
            with closing(conn.getresponse()) as res:
                if res.status != 200 or res.getheader('Content-Encoding', 'identity').lower() != 'identity':
                    raise OSError()
                raw = res.read(_LIMIT + 1)
                if len(raw) > _LIMIT or res.getheader('Content-Length') not in (None, str(len(raw))):
                    raise PriceError('response')
    except PriceError:
        raise
    except (OSError, ValueError, http.client.HTTPException):
        raise PriceError('network') from None
    try:
        msg = json.loads(raw.decode('utf-8'), parse_float=Decimal,
                         parse_constant=gateway._reject_constant, object_pairs_hook=_checked_object)
    except PriceError:
        raise
    except (ValueError, RecursionError, ArithmeticError):
        raise PriceError('response') from None
    if not isinstance(msg, dict):
        raise PriceError('response')
    if msg.get('subCode') == '0130020310':
        raise PriceError('unsubscribed')
    read_success = (method in (TYPES, LIST) and msg.get('subCode') == '0030000004'
                    and msg.get('msg') in ('成功', '操作成功', '查询成功', 'success', 'SUCCESS'))
    if (type(msg.get('code')) not in (int, str) or msg['code'] not in (200, '200')
            or (not read_success and msg.get('subCode') not in ('', None, 0, '0'))):
        raise PriceError('rejected')
    if not isinstance(msg.get('result'), dict) or 'data' not in msg['result']:
        raise PriceError('response')
    return msg['result']


def _check_type(app):
    data = _call(app, TYPES, {'bizData': '{}'})['data']
    if isinstance(data, dict) and 'pricetypelist' in data:
        if 'priceFieldName' in data or 'priceTypeName' in data:
            raise PriceError('type')
        rows = data['pricetypelist']
    else:
        rows = [data] if isinstance(data, dict) else data
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise PriceError('type')
    matches = [(r.get('priceFieldName'), r.get('priceTypeName')) for r in rows
               if r.get('priceFieldName') == 'price1' or r.get('priceTypeName') == '零售价']
    if matches != [('price1', '零售价')]:
        raise PriceError('type')


def _cents(raw):
    if type(raw) not in (int, Decimal, str) or not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,12})?', str(raw)):
        raise PriceError('amount')
    exact = Decimal(raw) * 100
    if not 0 <= exact <= _MAX_CENTS or exact != int(exact):
        raise PriceError('amount')
    return int(exact)


def _complete_page(result, size):
    """A single returned row is not unique when the gateway reports more pages."""
    for meta in (result, result.get('pageInfo')):
        if meta is None:
            continue
        if type(meta) is not dict:
            raise PriceError('response')
        if (any(meta.get(k) not in (None, False, 0, '0') for k in ('hasMore', 'hasNext'))
                or any(str(meta[k]) != str(size) for k in ('total', 'totalCount') if k in meta)
                or any(str(meta[k]) not in ('0', '1') for k in ('pages', 'totalPages') if k in meta)):
            raise PriceError('ambiguous')

def _read(app, scope, detail, *, read_only=False):
    _scope(scope, detail, read_only=read_only)
    _check_type(app)
    # Do not hide other SKUs or units under the same barcode. The documented
    # write row has only a barcode selector, no SKU ID or unit selector.
    query = dict(skuBarcodes=detail['skuBarcode'], pageIndex=0, pageSize=2,
                 isDeletes='0', cols=_COLUMNS)
    if scope.get('group_id'):
        query['groupId'] = scope['group_id']
    result = _call(app, LIST, query)
    rows = result['data']
    if type(rows) is not list or len(rows) != 1 or not isinstance(rows[0], dict):
        raise PriceError('ambiguous')
    _complete_page(result, 1)
    row = rows[0]
    if str(row.get('isCurrentActive')) != '1' or str(row.get('isDelete', 0)) != '0':
        raise PriceError('ambiguous')
    if (str(row.get('skuId')) != detail['skuId'] or row.get('skuBarcode') != detail['skuBarcode']
            or row.get('goodsNo') != detail['goodsNo']):
        raise PriceError('identity')
    for name, config in (('ownerId','owner_id'), ('companyCode','company_code'),
                         ('departCode','depart_code'), ('groupId','group_id')):
        if name in row and str(row[name]) != scope.get(config, ''):
            raise PriceError('scope')
    if row.get('unitName') != detail['unitName'] or row.get('currencyCode') != 'CNY':
        raise PriceError('unit')
    # Some gateways ignore cols. Do not persist or return any extra prices.
    extra = {k: v for k, v in row.items()
             if k != 'price1' and (k == 'minPrice' or re.fullmatch(r'price[0-9]+', k))}
    return _cents(row.get('price1')), extra


def read_price(app, scope, detail):
    """Return the current retail price in integer fen. Never submit an adjustment."""
    return _read(app, scope, detail, read_only=True)[0]


def read_batch(app, details):
    """Read one complete SKU page after the caller has verified _check_type.

    Values are fen, or None for a matched row without a price. Unmatched and
    ambiguous SKUs are omitted. A partial or out-of-scope page is unusable.
    """
    if type(details) is not list or not 1 <= len(details) <= 100:
        raise PriceError('scope')
    by_id = {}
    for detail in details:
        if (type(detail) is not dict or not _identifier(detail.get('skuId'))
                or not _identifier(detail.get('ownerId')) or detail['skuId'] in by_id):
            raise PriceError('identity')
        if detail['ownerId'] != details[0]['ownerId']:
            raise PriceError('scope')
        by_id[detail['skuId']] = detail

    query = dict(skuIds=','.join(by_id), pageIndex=0, pageSize=110, isDeletes='0',
                 isCurrentActive=1, cols=_COLUMNS)
    result = _call(app, LIST, query)
    rows = result.get('data')
    if type(rows) is not list:
        raise PriceError('response')
    if len(rows) >= query['pageSize']:
        raise PriceError('ambiguous')
    _complete_page(result, len(rows))

    prices = {}
    seen = set()
    for row in rows:
        if type(row) is not dict or str(row.get('skuId')) not in by_id:
            raise PriceError('identity')
        sku_id = str(row['skuId'])
        if sku_id in seen:
            prices.pop(sku_id, None)
            continue
        seen.add(sku_id)
        detail = by_id[sku_id]
        if (str(row.get('isCurrentActive')) != '1' or str(row.get('isDelete', 0)) != '0'
                or row.get('currencyCode') != 'CNY'
                or ('ownerId' in row and str(row['ownerId']) != detail['ownerId'])
                or any(row.get(k) != detail.get(k) for k in ('goodsNo', 'skuBarcode', 'unitName'))):
            continue
        try:
            _identity(detail)
            prices[sku_id] = None if row.get('price1') is None else _cents(row['price1'])
        except PriceError:
            continue
    return prices


def adjustment_request(scope, detail, target_cents):
    """Build one validated, unsigned retail adjustment without credentials or I/O."""
    validate_target(detail, target_cents)
    _scope(scope, detail)
    if scope.get('price1_only') is not True:
        raise PriceError('scope')
    return dict(companyCode=scope['company_code'], departCode=scope['depart_code'],
                currencyCode='CNY', salesGoodsPriceAdjustmentList=[
                    dict(skuBarcode=detail['skuBarcode'], price1=target_cents // 100)])


def sync_price(app, scope, detail, expected_cents, target_cents, *, authorized=False, before_write=None):
    """Execute at most one adjustment. Never resubmit a pending or mismatched attempt."""
    if authorized is not True:
        raise PriceError('unauthorized')
    # Keep the validated request and the two reads on the same scope.
    if type(scope) is dict:
        scope = scope.copy()
    if type(detail) is dict:
        detail = detail.copy()
    request = adjustment_request(scope, detail, target_cents)
    if type(expected_cents) is not int or not 0 <= expected_cents <= _MAX_CENTS:
        raise PriceError('amount')
    if type(app) is not dict:
        raise PriceError('scope')
    app = app.copy()
    before, others = _read(app, scope, detail)
    if before != expected_cents:
        raise PriceError('conflict')
    number = ''

    def outcome(status, after=None, code=''):
        return dict(status=status, before=before, after=after, adjustment_no=number,
                    code=code, message=_ERRORS.get(code, ''))

    if before == target_cents:
        return outcome('unchanged', before)
    # Recheck the approval and claim after the network reads, immediately before
    # submission. A callback exception means no adjustment was attempted.
    if before_write is not None:
        if before_write() is False:
            raise PriceError('unauthorized')
    try:
        reply = _call(app, ADJUST, request)['data']
        if (type(reply) is not dict or type(reply.get('adjustmentNo')) is not str
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_/-]{0,79}', reply['adjustmentNo'])):
            raise PriceError('response')
        number = reply['adjustmentNo']
        after, observed = _read(app, scope, detail)
        if others != observed:
            return outcome('mismatch', after, 'other_prices')
        if after != target_cents:
            return outcome('mismatch', after, 'mismatch')
        return outcome('verified', after)
    except PriceError as exc:
        return outcome('pending', code=exc.code)
    except Exception:
        # The request may have taken effect even if the response is unusable.
        return outcome('pending', code='response')
