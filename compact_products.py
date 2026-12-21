"""Read-only catalog of stock identities, with an explicit link to the internal library."""
import hashlib
import json
import os

from inventory_display import with_display_units
from jackyun_report import load_report

PREFIX = 'JKY:'
LIMIT = 25


def _stock():
    path = os.environ.get('ERP_JKY_INVENTORY_FILE')
    if not path:
        return 'unconfigured', {}, ''
    try:
        source = with_display_units(load_report(path))
    except (OSError, ValueError, RecursionError):
        return 'error', {}, ''
    if source.get('kind') != 'inventory':
        return 'unsupported', {}, ''
    items = {}
    for row in source['rows']:
        # SKU numbers, names and barcodes may repeat or change. Only the owner
        # and immutable SKU identifier are used to address a product.
        sku = PREFIX + row['ownerId'] + ':' + row['skuId']
        identity = dict(sku=sku, sku_id=row['skuId'], owner=row['ownerName'], name=row['goodsName'],
                        spec=row.get('displaySpec') or row['skuName'], code=row['goodsNo'],
                        barcode=row['skuBarcode'], unit=row.get('displayUnit') or row['unitName'])
        fingerprint = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if sku not in items:
            items[sku] = dict(identity, signature=fingerprint, conflict=False, warehouses=1)
        else:
            items[sku]['warehouses'] += 1
            if items[sku]['signature'] != fingerprint:
                items[sku]['conflict'] = True
    return 'ready', items, source['observed_at']


def catalog(query):
    import products, trade
    if query.keys() - {'q', 'offset'}:
        raise ValueError('商品目录仅接受关键词和起始位置')
    tokens = products.field(query, 'q', 150).casefold().split()
    offset = trade.integer(query.get('offset', 0), '起始位置', 0, 1_000_000)
    state, items, observed = _stock()
    def match(item):
        search = ' '.join(item[k] for k in ('name', 'code', 'barcode', 'spec', 'sku_id', 'owner')).casefold()
        return all(word in search for word in tokens)
    exact = [item for item in items.values() if len(tokens) == 1 and
             any(item[key].casefold() == tokens[0] for key in ('code', 'barcode', 'sku_id'))]
    rows = exact or [item for item in items.values() if not tokens or match(item)]
    rows.sort(key=lambda item: (item['name'], item['sku']))
    return dict(state=state, observed_at=observed, rows=rows[offset:offset+LIMIT], total=len(rows),
                next_offset=offset+LIMIT if len(rows)>offset+LIMIT else None)


def bind(data):
    import products
    if data.keys() - {'sku', 'signature', 'brand', '_actor'}:
        raise ValueError('请使用库存商品建档')
    sku = products.field(data, 'sku', 100, True)
    state, items, _ = _stock()
    item = items.get(sku)
    if state != 'ready' or not item or item['conflict'] or item['signature'] != data.get('signature'):
        raise products.EditConflict('库存商品资料缺失或已变化，请重读目录核对货主、规格与条码')
    if not item['name'] or len(item['name']) > 160:
        raise ValueError('商品名称为空或过长，请先核实吉客云资料')
    return dict(data, name=item['name'])
