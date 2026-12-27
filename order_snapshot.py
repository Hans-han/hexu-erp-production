"""One complete, read-only Jackyun sales modification window. No CLI or ledger writes."""
from collections import OrderedDict
from threading import Lock
from copy import deepcopy
from contextlib import closing
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unicodedata

from jackyun_sync import (MAX_LINES, MAX_ORDERS, METHOD, TIME_FORMAT, date_time,
                          id_text, source_key, whole)
from sales_amounts import line_amounts, validate_amounts, MONEY_FIELDS, MAX_LINE_CENTS, _parse_cents


BJ = dt.timezone(dt.timedelta(hours=8))
STALE_AFTER = dt.timedelta(hours=24)
PAGE_SIZE = 50
# Only allowlisted business fields are persisted. Never request recipients or contact details.
FIELDS = ('tradeId', 'tradeNo', 'tradeTime', 'gmtModified', 'tradeStatus', 'tradeStatusExplain', 'isDelete',
          'chargeCurrencyCode', 'onlineTradeNo', 'shopId', 'customerName', 'customerCode', 'customerTypeName',
          'seller', 'shopTypeCode', 'warehouseCode', 'warehouseName',
          'assemblyGoodsDetail', 'tradeOrderAssemblyGoodsDtoList',
          'goodsDetail.sourceTradeNo', 'goodsDetail.sourceSubtradeNo', 'goodsDetail.brandName',
          'goodsDetail.specName', 'goodsDetail.specId', 'goodsDetail.barcode', 'goodsDetail.subTradeId', 'goodsDetail.goodsNo',
          'goodsDetail.cateName', 'goodsDetail.unit', 'goodsDetail.tradeGoodsUnit', 'goodsDetail.platCode',
          'goodsDetail.tradeGoodsNo', 'goodsDetail.tradeGoodsName', 'goodsDetail.tradeGoodsSpec',
          'goodsDetail.inventoryWarehouseName', 'goodsDetail.isFit', 'goodsDetail.customerPrice',
          'goodsDetail.goodsName', 'goodsDetail.sellCount', 'goodsDetail.sellPrice',
          *('goodsDetail.' + key for key in MONEY_FIELDS.values()),
          'goodsDetail.isGift', 'goodsDetail.isPlatGift', 'scrollId')
LEGACY_COLUMNS = ('line_id', 'order_no', 'sku', 'goods_name', 'ordered_at', 'status', 'qty', 'amount_cents')
BASE_COLUMNS = LEGACY_COLUMNS + ('sale_cents', 'allocated_cents', 'gift')
V3_COLUMNS = BASE_COLUMNS + ('web_order_no', 'source_client', 'spec', 'barcode', 'source_brand', 'source_salesperson')
V4_COLUMNS = V3_COLUMNS + ('source_shop_key', 'source_platform', 'source_sale_unit_cents')
DETAIL_COLUMNS = ('status_name', 'web_sub_order_no', 'goods_type', 'category', 'combo_role', 'combo_name',
                  'combo_sku', 'trade_goods_name', 'trade_sku', 'trade_spec', 'unit', 'trade_unit',
                  'warehouse_code', 'warehouse_name', 'inventory_warehouse_name', 'platform_code')
EXTRA_DEFAULTS = {**dict.fromkeys(V4_COLUMNS[len(BASE_COLUMNS):-1], ''), 'source_sale_unit_cents': None,
                  **dict.fromkeys(DETAIL_COLUMNS, ''), 'source_customer_unit_cents': None}
EXTRA_COLUMNS = tuple(k for k, default in EXTRA_DEFAULTS.items() if default == '')
COLUMNS = BASE_COLUMNS + tuple(EXTRA_DEFAULTS)
UNASSIGNED = '__unassigned__'
LEGACY_FORMAT = 'jackyun.sales.window.v1'
AMOUNT_FORMAT = 'jackyun.sales.window.v2'
PROFILE_FORMAT = 'jackyun.sales.window.v3'
V4_FORMAT = 'jackyun.sales.window.v4'
FORMAT = 'jackyun.sales.window.v5'
PROFILE_FORMATS = (PROFILE_FORMAT, V4_FORMAT, FORMAT)
AMOUNT_FORMATS = (AMOUNT_FORMAT, *PROFILE_FORMATS)
STATUS_NAMES = {
    '1010':'待审核', '1020':'审核中', '1030':'预售', '1050':'待复核', '2000':'备货等待',
    '2010':'备货等待等补货', '2020':'服务等待', '2030':'备货等待等生产', '2040':'采购等待',
    '3010':'虚拟发货', '4040':'代销发货待递交', '4041':'代销发货已递交',
    '4110':'待发货待递交', '4111':'待发货递交中', '4112':'待发货已递交', '4113':'待发货-递交失败',
    '4121':'待发货-取消中', '4122':'待发货已取消', '4123':'待发货取消失败', '4130':'待发货部分发货',
    '5010':'已取消', '5020':'已取消被合并', '5030':'已取消被拆分', '6000':'发货在途', '9090':'已完成',
}
LEGACY_STATUS_SQL = 'CASE status ' + ' '.join(
    f"WHEN '{code}' THEN '{name}'" for code, name in STATUS_NAMES.items()) + " ELSE '' END"


def requested_fields(*, delivery=False):
    fields = FIELDS
    if delivery:
        import sales_delivery
        fields += sales_delivery.FIELDS
    # Only request a platform name on deployments where this optional field
    # was verified. Never treat the shop name or a source-type ID as a platform.
    if os.environ.get('ERP_JKY_SALES_PLATFORM_FIELD') == 'platformName':
        return fields + ('platformName',)
    return fields


def line_columns(version):
    # Old snapshots cannot establish new line amounts. Do not copy customerTotal.
    if version == FORMAT:
        return ','.join(COLUMNS)
    if version == V4_FORMAT:
        projection = list(V4_COLUMNS)
    elif version == PROFILE_FORMAT:
        projection = list(V3_COLUMNS)
    elif version == AMOUNT_FORMAT:
        projection = list(BASE_COLUMNS)
    elif version == LEGACY_FORMAT:
        projection = list(LEGACY_COLUMNS) + ['NULL AS sale_cents','NULL AS allocated_cents','NULL AS gift']
    else:
        raise ValueError('销售单快照格式无效')
    # The same status fallback is needed for raw SQL scope checks and screen rows.
    # sales_evidence consumes these by position as well as by column name.
    for k, default in EXTRA_DEFAULTS.items():
        if k not in projection:
            value = "''" if default == '' else 'NULL'
            projection.append((LEGACY_STATUS_SQL if k == 'status_name' else value) + ' AS ' + k)
    return ','.join(projection)


DETAIL_IDENTITY = ('web_sub_order_no', 'goods_type', 'combo_role', 'combo_sku', 'combo_name',
                   'trade_sku', 'trade_spec', 'unit', 'trade_unit', 'platform_code')


def source_signature(row, *, identity=DETAIL_IDENTITY):
    """Bind writes to known merchandise identifiers, preserving v2–v4 on older rows."""
    values = {k:row[k] for k in BASE_COLUMNS}
    keys = row.keys()
    for k in ('web_order_no', *identity):
        if k in keys and row[k]:
            values[k] = row[k]
    raw = json.dumps(values, ensure_ascii=False, separators=(',', ':'), sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def assignment_hash(row):
    """Record which identifiers were present, without storing a second copy of the order."""
    known = [k for k in DETAIL_IDENTITY if row.get(k)]
    return source_signature(row) + (':' + ','.join(known) if known else '')


def assignment_matches(row, saved):
    """An older attribution may gain new metadata, but never lose or change a known ID."""
    if not isinstance(saved, str):
        return False
    digest, _, fields = saved.partition(':')
    known = fields.split(',') if fields else []
    if not set(known).issubset(DETAIL_IDENTITY):
        return False
    return digest == source_signature(row, identity=known)


def prefill_signature(row):
    """Protect the whole suggestion without invalidating existing ledger approvals."""
    values = {**EXTRA_DEFAULTS, **dict(row)}
    raw = json.dumps([values[k] for k in COLUMNS], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def source_matches(prior, current):
    """A one-time metadata upgrade is safe. A changed recorded identifier needs review."""
    if not isinstance(prior,dict) or not isinstance(current,dict):
        return False
    return (all(k in prior and k in current and prior[k] == current[k] for k in BASE_COLUMNS)
            and all(prior.get(k) in ('', None) or prior[k] == current.get(k) for k in EXTRA_DEFAULTS))


def _now():
    return dt.datetime.now(BJ).replace(tzinfo=None, microsecond=0)


def _window(start, end, observed_at):
    lower, upper, observed = map(date_time, (start, end, observed_at))
    if not lower <= upper <= observed <= _now() or upper - lower > dt.timedelta(days=7):
        raise ValueError('销售单修改时间须在采集前，跨度不超过 7 天')
    return lower, upper


def history_coverage(db, start, end, *, include_days=False):
    """Validate the day manifest written by sales_period, including the continuous tail."""
    if end < start or (end - start).days > 184:
        raise ValueError('历史快照采集范围无效')
    row, = db.execute('SELECT days,expected,since,missing,archive FROM main.coverage LIMIT 2').fetchall()
    recorded, expected, since, raw, archive = row
    all_days = {str(start.date() + dt.timedelta(days=i)) for i in range((end.date() - start.date()).days + 1)}
    missing = json.loads(raw)
    if (type(missing) is not list or any(type(day) is not str or day not in all_days for day in missing)
            or len(missing) != len(set(missing)) or type(expected) is not int or type(recorded) is not int
            or expected != len(all_days) or recorded != expected - len(missing) or archive not in (0, 1)):
        raise ValueError('历史快照采集范围无效')
    tail = dt.date.fromisoformat(max(missing)) + dt.timedelta(days=1) if missing else start.date()
    if since != str(tail):
        raise ValueError('连续订单日期无效')
    result = dict(days=recorded, expected=expected, since=since, archive=bool(archive))
    if include_days:
        result['collected_dates'] = sorted(all_days - set(missing))
    return result


def coverage_info(db, meta, *, day=None):
    """Report the actual end, independently of publication time or the last nonempty sale."""
    try:
        end = date_time(meta['end'])
        if not db.execute("SELECT 1 FROM main.sqlite_master WHERE name='coverage' COLLATE NOCASE").fetchone():
            return dict(coverage_state='window', coverage_end=meta['end'], coverage_missing_days=None)
        manifest = history_coverage(db, date_time(meta['start']), end, include_days=True)
        dates = manifest['collected_dates']
        missing = manifest['expected'] - manifest['days']
        last = dates[-1] if dates else None
        state = 'complete' if not missing else 'partial'
        actual_end = meta['end']
        if last != str(end.date()):
            state = 'missing_tail'
            actual_end = last + ' 23:59:59' if last else None
        info = dict(coverage_state=state, coverage_end=actual_end, coverage_missing_days=missing)
        if day is not None:
            info['coverage_day_reported'] = day in dates
        return info
    except (sqlite3.Error, TypeError, ValueError, OverflowError, RecursionError):
        return dict(coverage_state='invalid', coverage_end=None, coverage_missing_days=None)


def is_stale(info):
    """Recheck age at read time even when the aggregate itself came from a cache."""
    return (info['coverage_state'] in ('missing_tail', 'invalid')
            or _now() - date_time(info['coverage_end']) > STALE_AFTER)


def _text(value, size=120):
    value = id_text(value)
    if not value.isprintable() or len(value) > size:
        raise ValueError('销售单字段格式不符')
    return value


def _optional(value):
    # Bad or missing optional display fields must not discard a genuine sale.
    try:
        return _text(value)
    except ValueError:
        return ''


def _label(value):
    text = _optional(value)
    return '' if text in ('-', '--') else text


def _single_number(value):
    text = _label(value)
    return '' if text == '0' or re.search(r'[,，;；、|\s]', text) else text


def _assembly_rows(raw, reference):
    # The documented parent value is JSON text, whereas the child example is
    # an object. Retain only matching identifiers and approved product labels.
    if isinstance(raw, str):
        if len(raw) > 1_000_000:
            return
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list) or len(raw) > MAX_LINES:
        return
    for item in raw:
        if not isinstance(item, dict):
            continue
        if item.get('tradeId') not in (None, '') and _optional(item['tradeId']) != reference:
            continue
        sub = _single_number(item.get('subTradeId'))
        sku = _label(item.get('goodsNo'))
        if sub and sku:
            yield sub, sku, _label(item.get('goodsName'))


def _assemblies(order, reference):
    # Never expand the accounting lines. A bundle and its components can both
    # be present in the evidence lists without representing additional sales.
    parents, children = {}, {}
    for sub, sku, name in _assembly_rows(order.get('assemblyGoodsDetail'), reference):
        if parents.setdefault(sub, (sku, name)) != (sku, name):
            parents[sub] = None  # conflicting parent data for this detail
    for sub, sku, _ in _assembly_rows(order.get('tradeOrderAssemblyGoodsDtoList'), reference):
        children.setdefault(sub, set()).add(sku)
    return parents, children


def _combo(item, assemblies):
    parents, children = assemblies
    sub, sku = _single_number(item.get('subTradeId')), _label(item.get('goodsNo'))
    parent = parents.get(sub)
    child = sku in children.get(sub, ())
    role = name = code = ''
    fit = item.get('isFit')
    kind = '普通货品' if type(fit) in (int, str) and fit in (0, '0') else ''
    if sub in children or sub in parents or (type(fit) in (int, str) and fit in (1, '1')):
        kind = '组合装'
    if child and (not parent or parent[0] != sku):
        role, kind = 'child', '组合装子件'
        if parent:
            code, name = parent
    elif parent and parent[0] == sku and not child:
        role, kind = 'parent', '组合装母件'
        code, name = sku, parent[1] or _label(item.get('goodsName'))
    return dict(goods_type=kind, combo_role=role, combo_name=name, combo_sku=code)


_CLIENT_PLACEHOLDERS = frozenset({
    'none','null','unknown','undefined','na','n/a','未提供','未识别','待核对','客户待核对',
    '无','未知','默认客户','默认','散客','散户','零售客户','个人买家','个人','消费者','匿名','未归属','__unassigned__',
})


def customer_display_name(value):
    # Old immutable snapshots can contain placeholders that passed a populated
    # customerCode check. A code (or mask) is not the name of a business.
    name=_optional(value).strip()
    folded=unicodedata.normalize('NFKC',name).strip().casefold()
    if folded in _CLIENT_PLACEHOLDERS or not any(ch.isalpha() for ch in folded):
        return ''
    if re.fullmatch(r'[a-z]{1,4}[-_ ]?\d{4,}',folded):
        return ''
    return name


def _b2b(order):
    # Explicit business profiles only. Do not infer a customer from receiver, shop or SKU.
    name = customer_display_name(order.get('customerName'))
    kind = _optional(order.get('customerTypeName')).casefold()
    if not name or re.search(r'散客|零售|个人|个人买家|消费者|b2c|consumer',kind):
        return ''
    business = (re.search(r'企业|公司|批发|经销|分销|经销商|机构|b2b', kind)
                or re.search(r'(公司|企业|集团|商行|商贸|商店|经营部|工作室|合作社|门市部|商社|中心|厂|店)$',name)
                or _optional(order.get('customerCode')) not in ('','0'))
    return name if business and name != UNASSIGNED else ''


def _shop_key(order):
    """Keep a stable join key for same-shop corrections, never the shop credential or name."""
    shop = _optional(order.get('shopId'))
    if not re.fullmatch(r'[A-Za-z0-9_-]+', shop) or not shop.strip('0'):
        return ''
    return source_key(METHOD, 'shop', shop)


def validate_extras(row):
    for k in EXTRA_COLUMNS:
        if row[k] != '' and _text(row[k]) != row[k]:
            raise ValueError('销售单扩展字段格式不符')
    if row['source_shop_key'] and not re.fullmatch(r'JKY-[0-9a-f]{64}', row['source_shop_key']):
        raise ValueError('销售单店铺标识无效')
    if row['combo_role'] not in ('', 'parent', 'child'):
        raise ValueError('组合装明细关系无效')
    for k in ('source_sale_unit_cents', 'source_customer_unit_cents'):
        price = row[k]
        if price is not None and (type(price) is not int or not 0 <= price <= MAX_LINE_CENTS):
            raise ValueError('原单单价无效')


# A merged worksheet can be filtered by trade time without including the date
# column. The isolated acceptance importer alone supplies this optional bound.
LOCAL_EXPORT_END = None


def _checked_row(row):
    if type(row) is not dict or not set(BASE_COLUMNS) <= set(row) <= set(COLUMNS):
        raise ValueError('销售单字段不在允许范围内')
    if len(row) < len(COLUMNS):
        row = {**EXTRA_DEFAULTS, **row}
    validate_extras(row)
    if not isinstance(row['line_id'], str) or not re.fullmatch(r'JKY-[0-9a-f]{64}', row['line_id']):
        raise ValueError('明细标识无效')
    for k in ('order_no', 'sku', 'goods_name', 'status'):
        if k in ('sku','goods_name') and row[k] == '' and (row['sku'] or row['goods_name']):
            continue
        if _text(row[k]) != row[k]:
            raise ValueError('销售单字段格式不符')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', row['status']):
        raise ValueError('销售单状态码无效')
    if not row['status_name'] and row['status'] in STATUS_NAMES:
        row = dict(row, status_name=STATUS_NAMES[row['status']])
    if row['ordered_at'] != '' or not LOCAL_EXPORT_END:
        date_time(row['ordered_at'])
    if type(row['qty']) is not int or not 1 <= row['qty'] <= 999999999:
        raise ValueError('销售件数须为正整数')
    validate_amounts(row)
    return row


def _line(order, item, reference, assemblies, fallback_web=''):
    if not isinstance(item, dict):
        raise ValueError('商品行格式无效')
    cny = order.get('chargeCurrencyCode') == 'CNY'
    return _checked_row(dict(
        line_id=source_key(METHOD, reference, _text(item.get('subTradeId'))),
        order_no=_text(order.get('tradeNo')), sku=_text(item['goodsNo']) if item.get('goodsNo') else '',
        goods_name='' if item.get('goodsName') in (None, '') else _text(item['goodsName']),
        web_order_no=_single_number(item.get('sourceTradeNo')) or fallback_web,
        web_sub_order_no=_single_number(item.get('sourceSubtradeNo')),
        source_client=_b2b(order), spec=_optional(item.get('specName')),
        barcode=_optional(item.get('barcode')), source_brand=_optional(item.get('brandName')),
        category=_label(item.get('cateName')), unit=_label(item.get('unit')),
        trade_unit=_label(item.get('tradeGoodsUnit')), trade_spec=_label(item.get('tradeGoodsSpec')),
        trade_sku=_label(item.get('tradeGoodsNo')), trade_goods_name=_label(item.get('tradeGoodsName')),
        warehouse_code=_label(order.get('warehouseCode')), warehouse_name=_label(order.get('warehouseName')),
        inventory_warehouse_name=_label(item.get('inventoryWarehouseName')),
        platform_code=_label(item.get('platCode')) or _label(order.get('shopTypeCode')),
        source_salesperson=_optional(order.get('seller')),
        source_shop_key=_shop_key(order),
        source_platform=_optional(order.get('platformName')) if type(order.get('platformName')) is str else '',
        source_sale_unit_cents=_parse_cents(item.get('sellPrice')) if cny else None,
        source_customer_unit_cents=_parse_cents(item.get('customerPrice')) if cny else None,
        ordered_at=order.get('tradeTime'), status=_text(order.get('tradeStatus'), 32),
        status_name=_label(order.get('tradeStatusExplain')),
        qty=whole(item.get('sellCount')),
        **_combo(item, assemblies),
        **line_amounts(order.get('chargeCurrencyCode'), item)))


def collect(start, end, fetch, *, shop_ids=(), page_size=100, newer_orders=None, newer_lines=0, archive=None, packages=None, channels=None, deliveries=None):
    """Fetch via an injected reader. Fail closed on partial pages, duplicate IDs or scope drift."""
    lower, upper = _window(start, end, _now().strftime(TIME_FORMAT))
    if type(page_size) is not int or not 1 <= page_size <= 200 or isinstance(shop_ids, (str, bytes)):
        raise ValueError('销售单分页或店铺范围无效')
    shops = {_text(shop) for shop in shop_ids}
    if any(not re.fullmatch(r'[A-Za-z0-9_-]+', shop) for shop in shops):
        raise ValueError('店铺编号格式无效')
    fields = ','.join(requested_fields(delivery=deliveries is not None))
    if deliveries is not None:
        import sales_delivery
        headers = []
    rows, orders, seen = [], set(), set()
    # Optional archive projection. Publish only after the whole segment passes,
    # never copy upstream trade IDs, recipients or partial pages.
    versions = {}
    index, cursor, expected, excluded = 0, '', None, 0
    while True:
        request = dict(startModified=start, endModified=end, pageIndex=index, pageSize=page_size,
                       hasTotal=1, fields=fields, scrollId=cursor)
        if shops:
            request['shopIds'] = ','.join(sorted(shops))
        payload = fetch(request)
        if not isinstance(payload, dict) or str(payload.get('code')) != '200':
            raise ValueError('销售单查询失败')
        result = payload.get('result')
        data = result.get('data') if isinstance(result, dict) else None
        if not isinstance(data, dict):
            raise ValueError('销售单响应结构不正确')
        if deliveries is not None and (result.get('noPrivilegeItem') or result.get('desensitizationItem')):
            raise ValueError('销售单字段未完整授权，保留原快照')
        total = whole(data['totalResults']) if 'totalResults' in data else None
        batch = data.get('trades')
        if (total is not None and total > MAX_ORDERS) or (index and expected != total):
            raise ValueError('销售单总数超限或分页过程中发生变化')
        expected = total
        if (not isinstance(batch, list) or len(batch) > page_size or len(orders)+len(batch) > MAX_ORDERS
                or (total is not None and len(batch) != min(page_size, total - len(orders)))):
            raise ValueError('销售单分页不完整')
        if channels is not None and not shops:
            channels.prepare(batch)
        for order in batch:
            if not isinstance(order, dict):
                raise ValueError('销售单格式无效')
            if shops and _text(order.get('shopId')) not in shops:
                raise ValueError('销售单店铺超出允许范围')
            reference = _text(order.get('tradeId'))
            modified = date_time(order.get('gmtModified'))
            if reference in orders or not lower <= modified <= upper:
                raise ValueError('订单重复或修改时间超出窗口')
            orders.add(reference)
            # Segments are fetched newest first. Count every order for upstream
            # paging, but an older copy must not revive a deleted or edited order.
            if newer_orders is not None and source_key(METHOD, reference, '') in newer_orders:
                continue
            if archive is not None:
                key = source_key(METHOD, reference, '')
                try:
                    order_no = _text(order.get('tradeNo'))
                except ValueError:
                    order_no = None
                versions[key] = (order.get('gmtModified'), order_no, [])
            if str(order.get('isDelete')).lower() not in ('0', 'false', '否'):
                excluded += 1
                continue
            details = order.get('goodsDetail')
            if not details:
                excluded += 1
                continue
            if not isinstance(details, list) or newer_lines + len(rows) + len(details) > MAX_LINES:
                raise ValueError('销售单明细为空或超限')
            try:
                # If a merged header has multiple source orders, never copy one
                # of those numbers onto a line whose own source ID is missing.
                header = _single_number(order.get('onlineTradeNo'))
                fallback = header if header and all(
                    isinstance(item,dict) and (item.get('sourceTradeNo') in (None,'')
                        or _optional(item['sourceTradeNo'])==header) for item in details) else ''
                assemblies = _assemblies(order, reference)
                group = [_line(order, item, reference, assemblies, fallback) for item in details]
            except ValueError:
                excluded += 1
                continue
            if channels is not None:
                if shops:
                    channels.prepare([order])
                for row in group:
                    channels.apply(row, order)
            if packages is not None:
                for row, item in zip(group, details):
                    sub = _single_number(item.get('subTradeId'))
                    if sub not in assemblies[0] or assemblies[0][sub] is not None:
                        packages.apply(row, item)
            if archive is not None:
                versions[key] = (order.get('gmtModified'), order_no, group)
            if deliveries is not None:
                headers.append(sales_delivery.shipping(order))
            for row in group:
                if row['line_id'] in seen:
                    raise ValueError('同一订单存在重复明细')
                seen.add(row['line_id'])
                rows.append(row)
        # Some Jackyun tenants ignore hasTotal. A full page then requires another
        # cursor read, including at MAX_ORDERS. The same cursor may yield new rows.
        if len(orders) == total or (total is None and len(batch) < page_size):
            break
        cursor = data.get('scrollId')
        if not isinstance(cursor, str) or not cursor.strip() or len(cursor) > 4096:
            raise ValueError('销售单缺少下一页游标')
        index += 1
    if deliveries is not None:
        sales_delivery.verify_orders(headers, rows)
        deliveries.extend(headers)
    if newer_orders is not None:
        # Never persist raw trade IDs or advance the caller's state on a partial page.
        newer_orders.update(source_key(METHOD, reference, '') for reference in orders)
    if archive is not None:
        archive.update(versions)
    return dict(start=start, end=end, observed_at=_now().strftime(TIME_FORMAT),
                excluded_orders=excluded, rows=rows)


def _fold(value):
    return unicodedata.normalize('NFKC', value).strip().casefold()


def search_query(value, single_limit=100):
    """A pasted two-cell ID pair is exact. A single keyword retains substring search."""
    if not isinstance(value,str) or len(value)>250 or not value.replace('\t',' ').isprintable():
        raise ValueError('请填写查询词，或按顺序粘贴订单编号和网店订单号')
    text=value.strip(' ')
    if '\t' in text:
        parts=[v.strip(' ') for v in text.split('\t')]
    else:
        parts=text.split()
        # Preserve ordinary product phrases such as "精华 50ml" and "body lotion".
        # Tab is the unambiguous delimiter for unusual identifiers.
        if len(parts)!=2 or not all(re.fullmatch(r'[A-Za-z0-9_./:-]+',p) and
                (re.search(r'[0-9_-]',p) or re.fullmatch('[A-Z]+',p)) for p in parts):
            if len(value)>single_limit:
                raise ValueError(f'查询词请控制在 {single_limit} 个字以内')
            return text.casefold()
    if len(parts)!=2 or not all(1<=len(p)<=120 for p in parts):
        raise ValueError('请粘贴两个完整单号，每个最多 120 个字')
    return tuple(parts)


def matches_pair(row, pair):
    return pair==(row.get('order_no'),row.get('web_order_no'))


def _values(rows):
    for row in rows:
        row = _checked_row(row)
        words = '\n'.join(_fold(row[k]) for k in (
            'order_no', 'web_order_no', 'web_sub_order_no', 'sku', 'goods_name', 'spec', 'barcode',
            'trade_sku', 'trade_goods_name', 'trade_spec', 'combo_name', 'combo_sku', 'goods_type',
            'category', 'warehouse_code', 'warehouse_name', 'inventory_warehouse_name', 'status_name') if row[k])
        yield (*(row[k] for k in COLUMNS), words)


def publish(path, report, *, group_read=False, deliveries=None):
    """Build a disposable database next to the destination. Only a full commit becomes visible."""
    target = Path(path)
    if not str(path).strip() or target.is_symlink():
        raise ValueError('销售单快照路径无效')
    if not isinstance(report, dict) or set(report) - {'excluded_orders'} != {'start', 'end', 'observed_at', 'rows'}:
        raise ValueError('销售单快照字段不符')
    excluded = report.get('excluded_orders', 0)
    if type(excluded) is not int or not 0 <= excluded <= MAX_ORDERS:
        raise ValueError('销售单快照排除行数无效')
    _window(report['start'], report['end'], report['observed_at'])
    rows = report['rows']
    if not isinstance(rows, list) or len(rows) > MAX_LINES:
        raise ValueError('销售单快照明细无效')
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.orders-', suffix='.tmp', dir=target.parent)
    os.close(fd)
    try:
        with closing(sqlite3.connect(name)) as db, db:
            db.execute('CREATE TABLE snapshot (format TEXT, start TEXT, end TEXT, observed_at TEXT, size INTEGER, excluded INTEGER)')
            db.execute('INSERT INTO snapshot VALUES (?,?,?,?,?,?)',
                       (FORMAT, report['start'], report['end'], report['observed_at'], len(rows), excluded))
            details = ', '.join(k+' TEXT' for k in DETAIL_COLUMNS)
            db.execute(f'''CREATE TABLE lines (
                line_id TEXT PRIMARY KEY, order_no TEXT, sku TEXT, goods_name TEXT,
                ordered_at TEXT, status TEXT, qty INTEGER, amount_cents INTEGER,
                sale_cents INTEGER, allocated_cents INTEGER, gift INTEGER,
                web_order_no TEXT, source_client TEXT, spec TEXT, barcode TEXT,
                source_brand TEXT, source_salesperson TEXT, source_shop_key TEXT,
                source_platform TEXT, source_sale_unit_cents INTEGER, {details},
                source_customer_unit_cents INTEGER, words TEXT)''')
            placeholders = ','.join('?' for _ in (*COLUMNS,'words'))
            db.executemany(f'INSERT INTO lines VALUES ({placeholders})', _values(rows))
            db.execute('CREATE INDEX latest ON lines(ordered_at DESC, order_no, line_id)')
            if deliveries is not None:
                import sales_delivery
                sales_delivery.verify_orders(deliveries, rows)
                sales_delivery.write(db, map(sales_delivery.checked, deliveries))
        os.chmod(name, 0o640 if group_read else 0o600)
        os.replace(name, target)
    except sqlite3.IntegrityError:
        raise ValueError('销售单快照中存在重复明细') from None
    finally:
        Path(name).unlink(missing_ok=True)
    return True


def checked_until(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("截止日期须为 YYYY-MM-DD 格式")
    match = re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", value)
    if match is None:
        raise ValueError("截止日期须为 YYYY-MM-DD 格式")
    year, month, day = (int(part) for part in match.groups())
    try:
        date = dt.date(year, month, day)
    except ValueError:
        raise ValueError("截止日期不是合法日期") from None
    return f"{date.isoformat()} 23:59:59"


def _where(clauses):
    return " WHERE " + " AND ".join(clauses) if clauses else ""


def _confirmed_clients(db, ledger, version, clause, args):
    """Resolve only exact, current line IDs. Never guess a client from goods or a shop."""
    tables = {r[0] for r in ledger.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('sd_lines','sd_reviewed_assignments')")}
    if not tables or not any(ledger.execute('SELECT 1 FROM '+t+' LIMIT 1').fetchone() for t in tables):
        return
    cursor = db.execute('SELECT line_id FROM lines' + clause, args)
    while True:
        ids = [row[0] for row in cursor.fetchmany(400)]
        if not ids:
            return
        marks = ','.join('?' for _ in ids)
        priced, reviewed = {}, {}
        if 'sd_lines' in tables:
            priced = {key:json.loads(body) for key,body in ledger.execute(
                f'SELECT line_id,payload FROM sd_lines WHERE line_id IN ({marks})', ids)}
        if 'sd_reviewed_assignments' in tables:
            reviewed = {key:(signature,client) for key,signature,client in ledger.execute(
                f'SELECT line_id,source_hash,client FROM sd_reviewed_assignments WHERE line_id IN ({marks})', ids)}
        keys = list(priced.keys() | reviewed.keys())
        if not keys:
            continue
        sql = 'SELECT ' + line_columns(version) + ' FROM lines WHERE line_id IN (' + ','.join('?' for _ in keys) + ')'
        for row in db.execute(sql,keys):
            key = row['line_id']
            if key in priced:
                saved = priced[key]
                if not source_matches(saved.get('source'), dict(row)):
                    continue
                name, origin = saved.get('client'), 'priced'
            else:
                signature, name = reviewed[key]
                if not assignment_matches(row, signature):
                    continue
                origin = 'reviewed'
            name = customer_display_name(name)
            if name:
                yield key, name, origin



_counts=OrderedDict()
_counts_lock=Lock()


def _snapshot_key(target):
    st=target.stat()
    return (str(target.absolute()),st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def _selection(db, q, cutoff, size, version, client, ledger, out, scope=None, pricing='', stale=False, review='', audit=None, profile_source=False, since='', snapshot_key=None):
    cache_key=None
    needle = q if isinstance(q,tuple) else _fold(q)
    clauses = []
    params = []
    if isinstance(needle,tuple):
        # Compare both columns on a single line, before counts, scope and paging.
        if version in PROFILE_FORMATS:
            clauses.append('order_no=? AND web_order_no=?')
            params.extend(needle)
        else:
            clauses.append('0')
    elif needle:
        clauses.append("instr(words, ?) > 0")
        params.append(needle)
    if since:
        clauses.append('ordered_at>=?')
        params.append(since+' 00:00:00')
    if cutoff:
        if LOCAL_EXPORT_END and cutoff < LOCAL_EXPORT_END:
            clauses.append("ordered_at <> ''")
        clauses.append("ordered_at <= ?")
        params.append(cutoff)
    source = ' FROM lines'
    fields = line_columns(version)
    if pricing or review or scope is not None or ledger is not None:
        # Changing temp_store after filtering would drop the prior temporary tables.
        db.execute('PRAGMA temp_store=MEMORY')
    # When neither price source exists, supply is missing on every
    # unbooked, eligible row. Use the same eligibility predicates directly
    # instead of generating a signed editing form per line just to filter.
    if (pricing=='review' and not stale and not review and version==FORMAT
            and size>50000
            and not ledger.execute('SELECT 1 FROM sd_rules LIMIT 1').fetchone()
            and not ledger.execute('SELECT 1 FROM sd_contract_prices LIMIT 1').fetchone()):
        import sales_desk
        close=ledger.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
        if not close:
            clauses.append('0')
        else:
            excluded=(*sales_desk.VOID,'4121')
            clauses.extend(['ordered_at>?','status NOT IN ('+','.join('?' for _ in excluded)+')','gift IS NOT 1'])
            params.extend((close[0]+' 23:59:59',*excluded))
            if ledger.execute('SELECT 1 FROM sd_lines LIMIT 1').fetchone():
                db.execute('CREATE TEMP TABLE booked(id TEXT PRIMARY KEY)')
                db.executemany('INSERT INTO booked VALUES(?)',ledger.execute('SELECT line_id FROM sd_lines'))
                clauses.append('line_id NOT IN (SELECT id FROM temp.booked)')
    elif pricing or review:
        import sales_batch
        db.execute('CREATE TEMP TABLE pending_price(id TEXT PRIMARY KEY)')
        db.executemany('INSERT INTO pending_price VALUES(?)',
                       sales_batch.pending_keys(ledger,db,version,clauses,params,stale,
                                                pricing=pricing or 'source_review'))
        clauses.append('line_id IN (SELECT id FROM temp.pending_price)')
    if scope is not None:
        if ledger is None:
            raise PermissionError
        db.execute('CREATE TEMP TABLE permitted_sales(key TEXT PRIMARY KEY)')
        db.executemany('INSERT INTO permitted_sales VALUES(?)',
                       scope.page_keys(ledger,db,fields,_where(clauses),params))
        clauses.append('line_id IN (SELECT key FROM temp.permitted_sales)')
    if ledger is not None or client:
        # Keep customer labels in memory on this one read-only connection. Aggregate,
        # options and pagination see the same source, including labels beyond page 1.
        raw = "business_customer_name(source_client)" if version in PROFILE_FORMATS else "''"
        label = raw
        origin = f"CASE WHEN {raw}='' THEN '' ELSE 'jackyun' END"
        if ledger is not None:
            db.execute('CREATE TEMP TABLE customer_labels(link_key TEXT PRIMARY KEY, label TEXT, basis TEXT)')
            db.executemany('INSERT INTO customer_labels VALUES (?,?,?)',
                           _confirmed_clients(db,ledger,version,_where(clauses),params))
            if db.execute('SELECT 1 FROM temp.customer_labels LIMIT 1').fetchone():
                source += ' LEFT JOIN temp.customer_labels ON link_key=line_id'
                label = f'coalesce(label,{raw})'
                origin = f'coalesce(basis,{origin})'
        group_clauses,group_args=list(clauses),list(params)
        if audit not in (None,'all'):
            group_clauses.append('status=?')
            group_args.append(audit)
        # Reuse aggregates only when all predicates reduce to immutable
        # source columns. Client overrides, booked lines, scopes and
        # temporary ID filters always run on their own ledger snapshot.
        if (snapshot_key and size>50000 and scope is None and source==' FROM lines'
            and not client and not profile_source and not needle
            and not any('temp.' in condition for condition in clauses)):
            cache_key=(snapshot_key,version,tuple(clauses),tuple(params),audit,cutoff)
            with _counts_lock:
                hit=_counts.get(cache_key)
            if hit:
                summary,selection=deepcopy(hit)
                out.update(summary)
                return selection
        groups = db.execute('SELECT '+label+',count(*),count(DISTINCT order_no)'+source+
                            _where(group_clauses)+' GROUP BY 1 ORDER BY 1',group_args)
        for name,count,orders in groups:
            if name:
                name=_text(name)
                out['clients'].append(name)
                out['client_groups'].append(dict(name=name,orders=orders,lines=count))
            else:
                out['unassigned']=count
                out['unassigned_orders']=orders
        if client:
            clauses.append(label+'=?')
            params.append('' if client==UNASSIGNED else client)
        fields += ', ' + label + ' AS client, ' + origin + ' AS client_source'
    if profile_source:
        known = [f"nullif({label},'') IS NOT NULL"]
        if version in PROFILE_FORMATS:
            known.append("nullif(source_brand,'') IS NOT NULL")
        if version in (V4_FORMAT, FORMAT):
            known.append("nullif(source_platform,'') IS NOT NULL")
        clauses.append('('+' OR '.join(known)+')')
    if audit is not None:
        counts = db.execute("SELECT count(distinct CASE WHEN status='1010' THEN order_no END), "
                            "count(distinct CASE WHEN status='1020' THEN order_no END)"+
                            source+_where(clauses), params).fetchone()
        out['audit_counts'] = {'1010':counts[0], '1020':counts[1]}
        if audit != 'all':
            clauses.append('status=?')
            params.append(audit)
    clause, args = _where(clauses), tuple(params)
    if audit in (None,'all') and not cutoff and not since and not needle and not client and scope is None and not pricing and not review and not profile_source:
        return source, fields, clause, args, size, None, None, None
    aggregate_args = args
    counts = ['count(*)']
    if cutoff:
        # A modified order may have been placed days before the selected day.
        # Count the selected day's visible orders separately, before paging.
        counts.extend(('count(distinct order_no)',
                       'count(distinct case when ordered_at>=? then order_no end)'))
        aggregate_args = (cutoff[:10]+' 00:00:00', *args)
    # Count after search/date filtering, before pagination. Keep the three meanings independent.
    coverage = None
    if version in AMOUNT_FORMATS:
        counts.extend((
            'count(case when sale_cents=0 then 1 end)',
            'count(*) - count(sale_cents)',
            'count(case when amount_cents=0 and sale_cents>0 then 1 end)',
            'count(case when sale_cents=0 and gift=1 then 1 end)',
            'count(*) - count(allocated_cents)',
        ))
    result = db.execute('SELECT ' + ','.join(counts) + source + clause, aggregate_args).fetchone()
    if version in AMOUNT_FORMATS:
        coverage = dict(zip(('zero_sales', 'unknown_sales', 'terminal_zero_with_sale',
                             'zero_gifts', 'unknown_allocated'), result[-5:]))
    selection=source, fields, clause, args, result[0], result[1] if cutoff else None, result[2] if cutoff else None, coverage
    if ledger is not None and not client and cache_key and len(out['clients'])<=4096:
        summary={k:out[k] for k in ('clients','client_groups','unassigned','unassigned_orders','audit_counts') if k in out}
        with _counts_lock:
            _counts[cache_key]=deepcopy((summary,selection))
            while len(_counts)>12:_counts.popitem(last=False)
    return selection


def page(path, q='', offset=0, *, until=None, client='', ledger=None, limit=PAGE_SIZE, scope=None, pricing='', review='', audit=None, profile_source=False, since=None):
    """Page over a single immutable file, even while a publisher atomically replaces it."""
    cutoff = checked_until(until)
    if since is not None:
        if not since or not checked_until(since) or cutoff is None or since>until:
            raise ValueError('订单日期范围无效')
    if audit not in (None,'all','1010','1020'):
        raise ValueError('请选择有效的审核状态')
    if pricing not in ('','pending','review'):
        raise ValueError('请选择有效的核价筛选条件')
    if review not in ('','needed') or (pricing and review):
        raise ValueError('请选择有效的原单核对条件')
    if ((pricing or review) and ledger is None) or (pricing and scope is not None):
        raise PermissionError
    if type(profile_source) is not bool or (profile_source and ledger is None):
        raise ValueError('来源筛选条件不正确')
    if not isinstance(client,str) or len(client)>120 or client != client.strip() or not client.isprintable():
        raise ValueError('请从下拉框选择有效客户')
    if type(limit) is not int or not 1 <= limit <= 20000:
        raise ValueError('订单明细读取上限无效')
    q = search_query(q)
    if isinstance(offset, bool) or not isinstance(offset, (str, int)) or not re.fullmatch(r'[0-9]{1,6}', str(offset)):
        raise ValueError('订单起始行无效')
    offset = int(offset)
    if offset > MAX_LINES:
        raise ValueError('订单起始行超限')
    out = dict(source='jackyun', state='unavailable', start=None, end=None, observed_at=None,
               rows=[], offset=offset, total=None, limit=limit, next_offset=None)
    if audit is not None:
        out.update(audit=audit,audit_counts=None)
    if pricing:
        out['pricing']=pricing
    if review:
        out['review']=review
    if ledger is not None or client:
        out.update(client=client,clients=[],client_groups=[],unassigned=0,unassigned_orders=0)
    if cutoff:
        out.update(until=until, order_count=None, day_order_count=None)
    if not path:
        return out
    try:
        target = Path(path)
        if target.is_symlink():
            raise ValueError
        if not target.exists():
            return out
        if not target.is_file():
            raise ValueError
        stamp=_snapshot_key(target)
        uri = target.absolute().as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.row_factory = sqlite3.Row
            meta = db.execute('SELECT format,start,end,observed_at,size,excluded FROM snapshot').fetchone()
            if not meta or not 0 <= meta['excluded'] <= MAX_ORDERS:
                raise ValueError
            _window(meta['start'], meta['end'], meta['observed_at'])
            freshness = coverage_info(db, meta, day=until)
            stale = is_stale(freshness)
            size = db.execute('SELECT count(*) FROM lines').fetchone()[0]
            if size != meta['size'] or size > MAX_LINES:
                raise ValueError
            from functools import lru_cache
            db.create_function('business_customer_name',1,lru_cache(maxsize=2048)(customer_display_name),deterministic=True)
            source, fields, clause, args, total, distinct, day_count, coverage = _selection(
                db, q, cutoff, size, meta['format'], client, ledger, out, scope, pricing,
                stale, review, audit, profile_source, since or '',stamp)
            if stamp!=_snapshot_key(target):raise ValueError
            records = db.execute('SELECT ' + fields + source + clause +
                                 ' ORDER BY ordered_at DESC,order_no,line_id LIMIT ? OFFSET ?', (*args, limit, offset))
            rows = []
            for record in records:
                row = _checked_row({k:record[k] for k in COLUMNS})
                if ledger is not None or client:
                    row.update(client=record['client'],client_source=record['client_source'])
                if scope is not None:
                    row['source_salesperson']=scope.owner
                rows.append(row)
            out['sales_coverage'] = coverage
            out['legacy_amounts'] = meta['format'] == LEGACY_FORMAT
        out.update(freshness, state='stale' if stale else 'ready',
                   start=meta['start'], end=meta['end'], observed_at=meta['observed_at'], total=total, rows=rows,
                   excluded_orders=meta['excluded'] if scope is None else None, next_offset=offset + limit if offset + limit < total else None)
        if cutoff:
            out['order_count'] = distinct
            # A backdated order can appear outside the modification window.
            # Its absence there cannot establish that the earlier day was empty.
            known_day = freshness.get('coverage_day_reported', freshness['coverage_state'] == 'window')
            if known_day and not LOCAL_EXPORT_END and (day_count or meta['start'][:10] <= until <= meta['end'][:10]):
                out['day_order_count'] = day_count
        # Expose only the write time. The web process never opens a worker checkpoint.
        try:
            progress = target.with_name(target.name + '.resume').lstat()
            published = target.lstat()
            saved = dt.datetime.fromtimestamp(progress.st_mtime, BJ).replace(tzinfo=None, microsecond=0)
            if (stat.S_ISREG(progress.st_mode) and stat.S_IMODE(progress.st_mode) == 0o600
                    and progress.st_uid == published.st_uid and progress.st_size > 0
                    and progress.st_mtime_ns > published.st_mtime_ns
                    and dt.timedelta(0) <= _now()-saved <= dt.timedelta(hours=48)):
                out['resume_at'] = saved.strftime(TIME_FORMAT)
        except (OSError, ValueError, OverflowError):
            pass  # Optional metadata must never hide a complete sales window.
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError, RecursionError, AttributeError):
        out['state'] = 'error'
        if 'audit_counts' in out:
            out['audit_counts'] = None
        if 'clients' in out:
            out.update(clients=[],client_groups=[],unassigned=0,unassigned_orders=0)
    return out
