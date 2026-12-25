"""Local-only Jackyun rehearsal. No transport, workers, credentials or persistence.

Create a PreviewBook per local user session. Supply a fresh, server-owned source
to both calls. Only kind, target_cents, dates and the confirmation token belong
to the UI. demo_source documents the exact projections, in integer fen. A real
projection must have demo=False and observed_at as an additional Unix second.
Its before_cents is price1 or the current customer quote, never an order amount.
An empty futurePeriods requires a complete check for this customer, channel,
unit and SKU. Each present period is an inclusive [start, end] date pair.
"""
from datetime import date, datetime
from decimal import Decimal
import json
import secrets
import sqlite3
from contextlib import closing
from threading import Lock
import time

from jackyun_api import BEIJING
import jackyun_price_api as retail

QUOTE = 'oms.customerQuotation.add'
TTL = 90
_MAX_AGE = 300
_COMMON = {'demo', 'kind', 'ownerId', 'skuId', 'goodsNo', 'skuBarcode', 'unitName',
           'currencyCode', 'unique', 'before_cents'}
_FIELDS = {
    'retail': _COMMON | {'companyCode', 'departCode', 'price1_only', 'priceFieldName',
                         'priceTypeName', 'isCurrentActive'},
    'quote': _COMMON | {'companyId', 'departId', 'channelId', 'customerId', 'customerCode',
                        'quotationMode', 'quotationType', 'flatPriceConfirmed', 'futurePeriods'},
}


def demo_source(kind):
    """Synthetic examples only. Never fill gaps in real rows from this fixture."""
    row = dict(demo=True, kind=kind, ownerId='9001', skuId='9002', goodsNo='DEMO-AA120',
               skuBarcode='0000120001', unitName='件', currencyCode='CNY', unique=True)
    if kind == 'retail':
        return dict(row, before_cents=6800, companyCode='DEMO-CO', departCode='DEMO-D',
                    price1_only=True, priceFieldName='price1', priceTypeName='零售价',
                    isCurrentActive=1)
    if kind == 'quote':
        return dict(row, before_cents=4550, customerCode='DEMO-B2B-01', customerId='9003',
                    companyId='9004', departId='9005', channelId='9006', quotationMode=0,
                    quotationType=0, flatPriceConfirmed=True, futurePeriods=[])
    raise ValueError('仅可演练商品零售价或新增客户报价')


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (ValueError, TypeError):
        pass
    raise ValueError('请填写完整、有效的起止日期')


def _quote(row, target, start, end, now):
    # Official oms.customerQuotation.queryOrder: 0 = SKU, 0 = number.
    # We only rehearse a single, non-tiered numeric price.
    if (any(type(row[k]) is not int or row[k] != 0 for k in ('quotationMode', 'quotationType'))
            or row['flatPriceConfirmed'] is not True):
        raise ValueError('仅支持已确认的单一规格、固定数字报价，请先核对报价规则')
    if (not retail._text(row['customerCode']) or
            not all(retail._identifier(row[k]) and int(row[k]) <= 2**63-1
                    for k in ('customerId', 'companyId', 'departId', 'channelId', 'skuId'))):
        raise ValueError('请先核对客户、公司、部门、渠道与商品规格编号')
    if not datetime.fromtimestamp(now, BEIJING).date() < _date(start) <= _date(end):
        raise ValueError('报价最早明天生效，结束日不得早于生效日')
    periods = row['futurePeriods']
    if type(periods) is not list:
        raise ValueError('请先核对现有报价的有效期')
    for period in periods:
        if (type(period) is not list or len(period) != 2 or _date(period[0]) > _date(period[1])
                or (period[0] <= end and start <= period[1])):
            raise ValueError('现有报价日期重叠或不完整，请先核对有效期')
    # Per the add method example, customerCode is a sibling of tradeQuotation.
    # Keep 19-digit IDs as text across the browser round trip.
    header = {k: row[k] for k in ('customerId', 'companyId', 'departId', 'channelId',
                                   'currencyCode', 'quotationMode', 'quotationType')}
    header.update(expirydateBegin=start + ' 00:00:00', expirydateEnd=end + ' 23:59:59')
    item = dict(skuId=row['skuId'], goodsNo=row['goodsNo'], barcode=row['skuBarcode'],
                unit=row['unitName'], quotedPrice=target / 100)
    return dict(customerCode=row['customerCode'], tradeQuotation=header,
                tradeQuotationGoodsDtoList=[item])


def _build(kind, row, target, start, end, now):
    if type(kind) is not str or kind not in _FIELDS:
        raise ValueError('仅可演练商品零售价或新增客户报价')
    if (type(row) is not dict or row.get('kind') != kind or type(row.get('demo')) is not bool
            or set(row) != _FIELDS[kind] | (set() if row['demo'] else {'observed_at'})):
        raise ValueError('缺少已核对的价目或报价资料，或含不可回写字段')
    if not row['demo'] and (type(row['observed_at']) is not int
                            or not 0 <= now - row['observed_at'] < _MAX_AGE):
        raise ValueError('来源资料已过期，请重新取数')
    retail._identity(row)
    if row['unique'] is not True or row['currencyCode'] != 'CNY':
        raise ValueError('须唯一匹配商品规格和人民币计价单位')
    before = row['before_cents']
    if type(before) is not int or not 0 <= before <= retail._MAX_CENTS:
        raise ValueError('请先核对原价，不可用成交金额代替')
    if type(target) is not int or not 0 < target <= retail._MAX_CENTS:
        raise ValueError('新价格必须大于零，最多保留两位小数')
    if kind == 'retail':
        if (start != '' or end != '' or row['priceFieldName'] != 'price1'
                or row['priceTypeName'] != '零售价' or type(row['isCurrentActive']) is not int
                or row['isCurrentActive'] != 1):
            raise ValueError('请仅选择当前有效的零售价，不能指定报价有效期')
        if before == target:
            raise ValueError('新旧零售价相同，无需调价')
        scope = dict(owner_id=row['ownerId'], company_code=row['companyCode'],
                     depart_code=row['departCode'], price1_only=row['price1_only'])
        request = retail.adjustment_request(scope, row, target)
        method = retail.ADJUST
    else:
        request = _quote(row, target, start, end, now)
        method = QUOTE
    return dict(kind=kind, method=method, simulation_only=True, demo=row['demo'],
                before_cents=before, target_cents=target, start=start, end=end, request=request)


def _readback(draft, source):
    """Rehearse the exact request in a fresh, private DB. Read back by the original scope.
    A new local table per run keeps fixture prices stable and cannot touch the sales ledger.
    """
    data = json.loads(json.dumps(draft['request'], allow_nan=False), parse_float=Decimal)
    with closing(sqlite3.connect(':memory:')) as db:
        if draft['kind'] == 'retail':
            db.execute("""CREATE TABLE price(company, department, currency, barcode,
                           cents INTEGER, PRIMARY KEY(company, department, currency, barcode))""")
            scope = (source['companyCode'], source['departCode'], source['currencyCode'], source['skuBarcode'])
            db.execute("INSERT INTO price VALUES(?,?,?,?,?)", (*scope, source['before_cents']))
            item, = data['salesGoodsPriceAdjustmentList']
            updated = db.execute("""UPDATE price SET cents=?
                                  WHERE company=? AND department=? AND currency=? AND barcode=? AND cents=?""",
                                 (item['price1'] * 100, data['companyCode'], data['departCode'],
                                  data['currencyCode'], item['skuBarcode'], draft['before_cents']))
            if updated.rowcount != 1:
                raise ValueError('预演调价范围或原价不符')
            read = db.execute("SELECT cents FROM price WHERE company=? AND department=? AND currency=? AND barcode=?",
                              scope).fetchall()
        else:
            head = data['tradeQuotation']
            item, = data['tradeQuotationGoodsDtoList']
            cents = item['quotedPrice'] * 100
            if cents != int(cents):
                raise ValueError('报价有分以下尾数')
            db.execute("""CREATE TABLE quotes(company, department, channel, client, client_code, currency,
                           sku_id, goods, barcode, unit, start, end, cents INTEGER)""")
            db.execute("INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (head['companyId'], head['departId'], head['channelId'], head['customerId'],
                        data['customerCode'], head['currencyCode'], item['skuId'], item['goodsNo'], item['barcode'],
                        item['unit'], head['expirydateBegin'], head['expirydateEnd'], int(cents)))
            scope = tuple(source[k] for k in ('companyId','departId','channelId','customerId','customerCode',
                                              'currencyCode','skuId','goodsNo','skuBarcode','unitName'))
            read = db.execute("""SELECT cents FROM quotes WHERE company=? AND department=? AND channel=?
                                AND client=? AND client_code=? AND currency=? AND sku_id=? AND goods=?
                                AND barcode=? AND unit=? AND start=? AND end=?""",
                              (*scope, draft['start'] + ' 00:00:00', draft['end'] + ' 23:59:59')).fetchall()
        if read != [(draft['target_cents'],)]:
            raise ValueError('本地模拟回读的目标或金额不符，请重新核对')
        return read[0][0]


class PreviewBook:
    """One outstanding preview per type. Re-preview replaces the previous token."""

    def __init__(self):
        self._lock = Lock()
        self._pending = {}

    def preview(self, kind, source, target_cents, *, start='', end=''):
        with self._lock:
            now = int(time.time())
            draft = _build(kind, source, target_cents, start, end, now)
            # Store a detached projection. Caller edits to the UI result cannot
            # alter a confirmation or supply additional method parameters.
            proof = json.dumps(source, sort_keys=True, allow_nan=False)
            token = secrets.token_urlsafe(24)
            self._pending[kind] = (token, now, proof, target_cents, start, end)
            scope = '仅调整商品零售价' if kind == 'retail' else '仅新增未来客户报价'
            return dict(draft, token=token, expires_at=now + TTL, status='preview',
                        message=f'{scope}。仅本地预览，不会发送到吉客云。')

    def simulate(self, token, source):
        with self._lock:
            kind = next((k for k, p in self._pending.items()
                         if type(token) is str and token == p[0]), None)
            if not kind:
                raise ValueError('预览不存在、已被替换或已使用，请重新预览')
            _, created, proof, target, start, end = self._pending.pop(kind)
            now = int(time.time())
            if not 0 <= now - created < TTL:
                raise ValueError('预览已过期，请重新预览')
            draft = _build(kind, source, target, start, end, now)
            if proof != json.dumps(source, sort_keys=True, allow_nan=False):
                raise ValueError('原价、商品或适用范围已变化，请重新预览')
            return dict(draft, status='simulated', after_cents=_readback(draft, source),
                        message='本地模拟回读一致。未发送到吉客云，原订单与价目保持不变。')
