"""Pure joins for local sales, hash-bound pending receipt exports and direct API pages.

Receipt prices are observations only. A supply allocation requires a unique,
approved purchase line, including the explicit PO number from the export.
"""
from collections import Counter, defaultdict
from decimal import Decimal

import jky_order_audit as audit
from qa import pending_receipts as pending


def _amount(value):
    raw = audit._value(value)
    if raw is not None:
        return Decimal(raw)
    return None


def _taxed(receipt, qty):
    if receipt.get('currencyCode') != 'CNY':
        return None
    amounts = []
    for price, total in [('transHasTaxPrice', 'transHasTaxAmount'),
                         ('baceCurrencyWithTaxPrice', 'baceCurrencyWithTaxAmount')]:
        if price not in receipt and total not in receipt:
            continue
        unit, subtotal = _amount(receipt.get(price)), _amount(receipt.get(total))
        if not unit or unit * qty != subtotal or unit * 100 != int(unit * 100):
            return None
        amounts.append(unit)
    return amounts[0] if len(set(amounts)) == 1 else None


def _code(value):
    out = audit._one_code(value)
    return out if audit.CODE.fullmatch(out) else ''


def _linked(row, item, header, export, movement):
    # The API billNo is the associated sales order, not a PO or a web order.
    doc, number, web = export[0], export[5], export[6]
    sku, name, spec, barcode, _, unit = export[19:25]
    qty = pending._number(export[25])
    return (qty > 0 and qty == row['qty'] == _amount(item.get('sellCount')) == _amount(movement.get('quantity'))
            and all([doc, number, web, sku, name, spec, barcode, unit, row['warehouse_code']])
            and number == export[8] == row['order_no'] == movement.get('billNo')
            and doc == movement.get('goodsdocNo')
            and web == row['web_order_no'] == (audit._one_code(item.get('sourceTradeNo')) or header)
            and row['web_sub_order_no'] and row['web_sub_order_no'] == audit._one_code(item.get('sourceSubtradeNo'))
            and export[1] == movement.get('inouttypeName') == '采购入库'
            and export[2] >= row['ordered_at'] and export[4] == row['warehouse_name']
            and row['warehouse_code'] == movement.get('warehouseCode')
            and sku == row['sku'] == item.get('goodsNo') == movement.get('goodsNo')
            and name == row['goods_name'] == item.get('goodsName')
            and spec == row['spec'] == item.get('specName') == movement.get('skuName')
            and barcode == row['barcode'] == item.get('barcode') == movement.get('skuBarcode')
            and unit == row['unit'] == item.get('unit') == movement.get('unitName')
            and (not movement.get('skuId') or audit._same(item,movement))
            and (not movement.get('sourceBillNo') or not export[7] or movement['sourceBillNo']==export[7])
            and row.get('gift') == 0 and not row.get('combo_role') and not row.get('combo_sku')
            and not any(str(item.get(k)).lower() in ('1','true') for k in ('isGift','isPlatGift','isFit')))


def _candidate(item, movement, po, price, choices):
    vendor = _code(movement.get('vendCode'))
    if not po or not price or not vendor:
        return None
    same = [r for r in choices if r.get('goodsNo') == item['goodsNo'] and audit._same(item, r)]
    if len(same) != 1:
        return None
    buy = same[0]
    identity = _code(buy.get('id'))
    if not identity or _amount(buy.get('quantity')) != _amount(item['sellCount']):
        return None
    entry = dict(orderNum=po,id=identity,vendCode=vendor,evidence_ref=movement['goodsdocNo'])
    if _amount(audit._supply(item,entry,choices)) == price:
        return entry
    return None


def _line(row, index, exports, movements, buys):
    trade,item,header = index[row['line_id']]
    if (str(trade.get('tradeStatus')) != '9090' or trade.get('warehouseCode') != row['warehouse_code']
            or trade.get('tradeTime') != row['ordered_at'] or row['status'] != '9090'):
        return None
    choices = [e for e in exports if (e[19],e[21],pending._number(e[25])) ==
               (row['sku'],row['spec'],row['qty'])]
    if len(choices) != 1:
        return None
    export = choices[0]
    docs = movements[export[0],row['sku'],row['barcode'],row['unit']]
    if len(docs) != 1 or not _linked(row,item,header,export,docs[0]):
        return None
    doc = docs[0]
    po = _code(export[23])
    price = _taxed(doc,row['qty'])
    allocation = _candidate(item,doc,po,price,buys[po])
    return (export[0], row['sku'],row['barcode'],row['unit']),po,price,allocation


def match(groups, trades, refs, inbound, purchase_rows, *, details=None):
    """Return only unambiguous whole-order allocations and anonymous flags.

    The supplied detail columns contain no cost-accounting status. The caller
    must read that status from the corresponding digest-bound header.
    """
    by_order, movements, buys = defaultdict(list),defaultdict(list),defaultdict(list)
    exported = Counter()
    for number, exported_lines in refs.items():
        for row in exported_lines:
            if len(row) != len(pending.DETAILS) or row[0] != number:
                raise ValueError('采购凭证行与入库单号不一致')
            by_order[row[5]].append(row)
            # Even a stale or incomplete sale may be claiming the same
            # purchase. Never let dropping it create a false one-to-one link.
            if row[23]:
                exported[row[23].upper(),row[19],row[22],row[24]] += 1
    for movement in inbound:
        key = tuple(movement.get(k) for k in ('goodsdocNo','goodsNo','skuBarcode','unitName'))
        movements[key].append(movement)
    for purchase in purchase_rows:
        buys[purchase.get('orderNum')].append(purchase)

    results, candidates = {}, {}
    claims = Counter()
    for number, rows in groups.items():
        results[number]=dict(receipt=False,has_po=False,unit_price=False)
        if not rows or number not in trades or len(by_order[number]) != len(rows):
            continue
        try:
            index = audit._index(dict(rows=rows),[trades[number]])
            items = [_line(row,index,by_order[number],movements,buys) for row in rows]
        except (ValueError,TypeError,KeyError,ArithmeticError,AttributeError):
            continue
        if not all(items) or len({v[0] for v in items}) != len(rows):
            continue
        results[number]=dict(receipt=True,has_po=all(v[1] for v in items),
                             unit_price=all(v[2] for v in items))
        if details is not None:
            for row, (identity, po, price, _) in zip(rows, items):
                details[row['line_id']] = dict(receipt_no=identity[0], purchase_no=po,
                    sku=row['sku'], qty=row['qty'], unit=row['unit'],
                    taxed_cents=int(price*100) if price else None)
        proposed = {r['line_id']:v[3] for r,v in zip(rows,items)
                    if v[3] and exported[v[1].upper(),r['sku'],r['barcode'],r['unit']] == 1}
        claims.update(_key(a) for a in proposed.values())
        if len(proposed)==len(rows):
            candidates[number]=proposed
    allocations = {}
    for values in candidates.values():
        if all(claims[_key(a)]==1 for a in values.values()):
            allocations.update(values)
    return allocations, results


def _key(a):
    return a['orderNum'].upper(), a['id'].upper()
