"""A read-only price1 snapshot. It is never used as authority for an adjustment."""
import argparse
from datetime import date, timedelta
import fcntl
import json
import os
from pathlib import Path
import re

import inventory_catalog as inventory
import jackyun_api
import jackyun_price_api as prices
from jackyun_report import _write_atomic
import sku_price

BATCH, MAX_ROWS = 100, 2000
AGE = timedelta(hours=12)
FILE = 'retail-price1.json'


def _target(path):
    return path.with_name(FILE)


def _collect(app, items, until):
    def guard():
        if inventory.now().date() > until:
            raise ValueError('授权期已结束')
    guard()
    if not 0 < len(items) <= MAX_ROWS or len({pair[0] for pair in items}) != 1:
        raise ValueError('清单超出范围')
    details = []
    signatures = {}
    for row in items.values():
        if row['issue']:
            continue
        d = row['detail']
        try:
            prices._identity(d)
        except prices.PriceError:
            continue
        details.append(d)
        signatures[d['skuId']] = row['key']
    if not details or len(signatures) != len(details):
        raise ValueError('无可核对的规格')
    prices._check_type(app)
    results = {}
    for i in range(0, len(details), BATCH):
        guard()
        page = prices.read_batch(app, details[i:i+BATCH])
        for sku, cents in page.items():
            results[signatures[sku]] = cents
    if not results:
        raise ValueError('未取得任何匹配记录')
    guard()
    return dict(schema=1, observed_at=inventory.now().strftime(inventory.TIME_FORMAT), prices=results)


def refresh(app, until):
    path, stamp, items, source = sku_price._catalog()
    if source['state'] != 'ready' or not path.is_absolute() or path.is_symlink():
        raise ValueError('库存快照不可用')
    target = _target(path)
    if target.is_symlink() or target == path:
        raise ValueError('目标文件无效')
    with path.with_name('.retail-price1.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = _collect(app, items, until)
        if stamp != sku_price._stamp(path):
            raise ValueError('核对期间库存已变动')
        _write_atomic(target, json.dumps(data, separators=(',',':')).encode(), group_read=True)
    values = data['prices'].values()
    return dict(catalog=len(items), matched=sum(x is not None for x in values),
                zero=sum(x == 0 for x in values), missing=sum(x is None for x in values),
                unmatched=len(items)-len(values), observed_at=data['observed_at'])


def _load(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 512000:
        raise ValueError('读取失败')
    doc = json.loads(path.read_bytes(), object_pairs_hook=jackyun_api._unique,
                     parse_constant=jackyun_api._reject_constant)
    if (type(doc) is not dict or set(doc) != {'schema','observed_at','prices'}
            or type(doc['schema']) is not int or doc['schema'] != 1
            or type(doc['prices']) is not dict or not 0 < len(doc['prices']) <= MAX_ROWS):
        raise ValueError('结构不符')
    for key, val in doc['prices'].items():
        if (not re.fullmatch('[a-f0-9]{64}', key)
                or val is not None and not (type(val) is int and 0 <= val <= sku_price.MAX_PRICE)):
            raise ValueError('字段不符')
    age = inventory.now() - inventory.ts(doc['observed_at'])
    if age < timedelta(0):
        raise ValueError('时间不符')
    return 'ready' if age <= AGE else 'stale', doc['observed_at'], doc['prices']


def annotate(path, matches, page, inventory_state):
    """Only called by the finance-only retail view, never by the order ledger."""
    state, observed, data = 'unavailable', '', {}
    if path and _target(path).exists():
        try:
            state, observed, data = _load(_target(path))
        except (OSError, ValueError, TypeError, RecursionError, OverflowError):
            state = 'error'
    if inventory_state != 'ready' and state == 'ready':
        state = 'stale'
    for row in page:
        key = row['key']
        row['remote_price'] = None
        row['remote_issue'] = ''
        if row['issue'] or state not in ('ready','stale'):
            continue
        d = row['detail']
        if d.get('displayUnit') and d['displayUnit'] != d['unitName']:
            row['remote_issue'] = '原单位与展示单位不同，未换算'
        elif key not in data:
            row['remote_issue'] = '未匹配唯一有效价目'
        elif data[key] is None:
            row['remote_issue'] = '吉客云未返回零售价'
        else:
            row['remote_price'] = data[key]
    matched = sum(not r['issue'] and data.get(r['key']) is not None for r in matches)
    return dict(state=state, observed_at=observed, matched=matched, total=len(matches))


def main():
    parser = argparse.ArgumentParser(description='只读核对本账套在库规格的零售价')
    parser.add_argument('--until', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    try:
        if inventory.now().date() > args.until:
            raise ValueError()
        app = json.loads((Path(os.environ['CREDENTIALS_DIRECTORY'])/'app.json').read_bytes())
        print('price1 snapshot', refresh(app, args.until))
    except Exception as exc:
        print('零售价快照未更新，已保留上次结果', exc.code if isinstance(exc, prices.PriceError) else type(exc).__name__)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
