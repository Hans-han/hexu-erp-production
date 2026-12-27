"""Read-only SKU and unit joins for warehouse demand, independent of invoice prices."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
import os

import jackyun_api
import sales_pricing
from qa import local_wms

GOODS = 'catalog-erp-goods.goods.sku.search.json'
UNITS = 'catalog-erp-goods.pricelist.get.json'
_KEYS = ('goodsNo', 'skuId', 'skuBarcode')


def _rows(path):
    # These two projections contain no agreement details used for costing.
    stamp = local_wms._private_file(path)
    if stamp[3] > 16_000_000:
        raise ValueError('商品档案超出范围')
    with open(path, 'rb', opener=lambda p,f: os.open(p,f|os.O_NOFOLLOW|os.O_NONBLOCK)) as fp:
        data = fp.read(stamp[3]+1)
    if len(data) != stamp[3] or stamp != local_wms._private_file(path):
        raise ValueError('商品档案已变化')
    obj = json.loads(data, object_pairs_hook=jackyun_api._unique,
                     parse_constant=jackyun_api._reject_constant)
    rows = obj['rows']
    ts = datetime.fromisoformat(obj['observed_at'])
    now = datetime.now(jackyun_api.BEIJING)
    # Use the existing 7-day maximum for local item references.
    if (ts.tzinfo is None or not now-timedelta(days=7)<=ts<=now+timedelta(minutes=2)
            or not isinstance(rows,list) or not 0<len(rows)<=100_000):
        raise ValueError('商品档案缺失或过期')
    return rows


def _unique(rows):
    index = {}
    counts = {k:Counter(r[k] for r in rows) for k in _KEYS}
    for r in rows:
        if all(counts[k][r[k]]==1 for k in _KEYS):
            index[r['goodsNo']] = r
    return index


def strong_matches(root, inventory):
    """Only intersect three sources. An explicit value is never corrected here."""
    try:
        stamp = [local_wms._private_file(root/name) for name in (GOODS,UNITS)]
        goods = _unique(_rows(root/GOODS))
        units = _unique(_rows(root/UNITS))
        if stamp != [local_wms._private_file(root/name) for name in (GOODS,UNITS)]:
            return {}
        stock = defaultdict(set)
        by_barcode = defaultdict(set)
        for r in inventory:
            stock[r['goodsNo']].add(tuple(r[k] for k in ('skuId','skuBarcode','goodsName','skuName','unitName','ownerId')))
            by_barcode[r['skuBarcode']].add(r['goodsNo'])
        exact = {}
        for sku,values in stock.items():
            if len(values)!=1 or sku not in goods or sku not in units:
                continue
            sku_id,barcode,name,spec,unit,owner = next(iter(values))
            g,u = goods[sku],units[sku]
            if (not all((sku_id,sku,barcode,name,spec,unit,owner))
                    or not sales_pricing.valid_barcode(barcode) or len(by_barcode[barcode])!=1
                    or type(g.get('isBlockup')) is not int or g['isBlockup']!=0
                    or type(g.get('isPackageGood')) is not int or g['isPackageGood']!=0
                    or type(u.get('isCurrentActive')) is not int or u['isCurrentActive']!=1):
                continue
            if ((g['skuId'],g['skuBarcode'],g['goodsName'],g['skuName'])==(sku_id,barcode,name,spec)
                    and (u['skuId'],u['skuBarcode'],u['unitName'])==(sku_id,barcode,unit)):
                exact[sku] = name,barcode,spec,unit
        return exact
    except (OSError,ValueError,AttributeError,TypeError,KeyError,OverflowError,RecursionError):
        # No reference is safer than attempting a name-only join.
        return {}


def restore(refs,sku,name,barcode,spec,unit,trade_sku,trade_spec,trade_unit,combo):
    if not combo and sku in refs and (not barcode or not unit):
        ref_name,ref_barcode,ref_spec,ref_unit = refs[sku]
        if (name==ref_name and spec==ref_spec and (not barcode or barcode==ref_barcode)
                and (not unit or unit==ref_unit) and (not trade_sku or trade_sku in (sku,ref_barcode))
                and (not trade_spec or trade_spec==spec) and (not trade_unit or trade_unit==ref_unit)):
            return ref_barcode,ref_spec,ref_unit
    return barcode,spec,unit
