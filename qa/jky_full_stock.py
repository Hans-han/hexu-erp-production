"""Read-only adapter for jky_local_catalog exports in the loopback acceptance process."""
import contextlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from unittest.mock import patch

import inventory_catalog
import jackyun_api
import jackyun_report
from jky_local_catalog import STOCK
import retail_reference
import sku_price


def _read(path):
    with open(path, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise ValueError('需使用私有快照')
        raw = stream.read(jackyun_report.MAX_FILE_BYTES + 1)
    if len(raw) > jackyun_report.MAX_FILE_BYTES:
        raise ValueError('快照过大')
    obj = json.loads(raw.decode(), object_pairs_hook=jackyun_api._unique,
                     parse_constant=jackyun_api._reject_constant)
    if (not isinstance(obj, dict) or not isinstance(obj.get('rows'), list)
            or not 0 < len(obj['rows']) <= inventory_catalog.MAX_ITEMS
            or inventory_catalog.ts(obj.get('end')) > inventory_catalog.now()):
        raise ValueError('快照范围无效')
    return obj


def _stock(doc):
    rows, keys, owners = [], set(), set()
    for raw in doc['rows']:
        if not isinstance(raw, dict):
            raise ValueError('库存明细无效')
        row = {key: raw.get(key, '') for key in (*STOCK, 'warehouseId', 'warehouseName')}
        if any(not isinstance(s,str) or len(s)>512 or not s.isprintable() or s.strip()!=s
               for s in row.values()):
            raise ValueError('库存文字无效')
        key = inventory_catalog.dimension(row)
        if key in keys or not all(re.fullmatch('[0-9]{1,32}', v) for v in key):
            raise ValueError('重复或缺少库存维度')
        keys.add(key)
        owners.add(row['ownerId'])
        if len(owners) > 1 or not row['warehouseName'] or not (row['goodsName'] or row['goodsNo']):
            raise ValueError('货主、仓库或货品无效')
        row['useQuantity'] = jackyun_report._parse_qty(raw.get('useQuantity'))
        if row['useQuantity'] is None:
            raise ValueError('缺少可用量')
        for field in ('currentQuantity', 'lockedQuantity', 'purchasingQuantity', 'reserveQuantity'):
            row[field] = inventory_catalog._optional_quantity(raw.get(field))
        # The CLI export contains no quantityId. Never fabricate a bindable inventory ID.
        row.update(ownerName='货主编号 '+row['ownerId'], quantityId=None, warehouseCode='')
        rows.append(row)
    stamp = doc['end']
    return dict(kind='inventory', start=stamp, end=stamp, observed_at=stamp,
                local_export=True, rows=rows)


def _prices(doc, catalog):
    ref = doc.get('reference')
    if (doc['end'] != catalog['end'] or not isinstance(ref, dict)
            or ref.get('state') not in ('ready', 'stale')
            or inventory_catalog.ts(ref.get('observed_at')) > inventory_catalog.now()):
        return None
    details = {}
    for row in catalog['rows']:
        key = row['ownerId'], row['skuId']
        detail = {k: row[k] for k in sku_price.DETAIL}
        if details.setdefault(key,detail) != detail:
            details[key] = None
    seen, result = set(), {}
    for r in doc['rows']:
        key = r['ownerId'], r['skuId']
        if key in seen:
            return None
        seen.add(key)
        detail = details.get(key)
        cents = r.get('price1_cents')
        if (detail and not r.get('issue') and type(cents) is int and 0 <= cents <= sku_price.MAX_PRICE
                and all(detail[k] == r.get(k, '') for k in STOCK)
                and detail['displayUnit'] in ('',detail['unitName'])):
            result[sku_price._digest(detail)] = cents
    if 0 < len(result) <= retail_reference.MAX_ROWS:
        return dict(schema=1, observed_at=ref['observed_at'], prices=result)


@contextlib.contextmanager
def attach(private_dir):
    """Expose only validated data for this process. Never publish a production catalog."""
    directory = Path(private_dir)
    if os.getenv('ERP_LOCAL_CONTEXT') != 'acceptance':
        raise ValueError('只限本机验收')
    errors = (ValueError, OSError, TypeError, KeyError, RecursionError, OverflowError)
    try:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError('需要私有目录')
        catalog = _stock(_read(directory/'stock.json'))
    except errors:
        catalog = None
    if not catalog:
        with patch.dict(os.environ, ERP_JKY_INVENTORY_FILE=''):
            yield
        return
    with tempfile.TemporaryDirectory(prefix='hexu-stock-') as temp:
        path = Path(temp)/'local-export'
        path.touch(mode=0o600)
        try:
            prices = _prices(_read(directory/'prices.json'), catalog)
        except errors:
            prices = None
        if prices:
            jackyun_report._write_atomic(Path(temp)/retail_reference.FILE, json.dumps(prices).encode())
        original = jackyun_report.load_report

        def load_report(target):
            if Path(target) == path and os.getenv('ERP_LOCAL_CONTEXT') == 'acceptance':
                return dict(catalog, rows=[row.copy() for row in catalog['rows']])
            return original(target)

        # These readers bind load_report at import time. Restore all aliases on exit.
        import compact_products
        import stock_alerts
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, ERP_JKY_INVENTORY_FILE=str(path)))
            for consumer in (jackyun_report, compact_products, stock_alerts):
                stack.enter_context(patch.object(consumer, 'load_report', load_report))
            yield
