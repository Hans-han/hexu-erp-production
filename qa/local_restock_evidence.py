"""Read-only replenishment inputs bound to an exact private stock snapshot."""
from datetime import timedelta
import csv
import io
import hashlib
import json
import os
import re
import stat

import order_snapshot as snap
from qa import jky_full_stock as stock

NAME = 'restock-supply.json'
EXPORT = 'restock-supply.csv'
# Normalised extract from the warehouse and purchase exports. Column order
# is irrelevant; no zero is implied by an absent quantity or arrival record.
KEYS = ('货主ID','仓库ID','规格ID','单位')
BASE = ('库存时间',*KEYS,'货品编号','货品条码','规格','现存','可用','锁定',
        '未占用待发','采购交期天数','采购在途','凭据编号')
ARRIVAL = ('采购明细号','预计到货日期','未到货数量')

FIELDS = {'owner_id','warehouse_id','sku_id','unit','lead_days','unreserved_pending','arrivals','evidence'}


def _qty(value):
    if type(value) is not int or not 0 <= value <= 10_000_000:
        raise ValueError('补货数量无效')
    return value


def fingerprint(catalog):
    """Same timestamp does not authorize using evidence with replaced stock levels."""
    columns = ('ownerId','warehouseId','skuId','goodsNo','skuBarcode','skuName','unitName',
               'currentQuantity','useQuantity','lockedQuantity')
    columns+=tuple(k for k in ('purchasingQuantity','reserveQuantity')
                   if any(r.get(k) is not None for r in catalog['rows']))
    rows = sorted(tuple(r.get(k) for k in columns) for r in catalog['rows'])
    return hashlib.sha256(json.dumps([catalog['end'],rows], ensure_ascii=False,
                                     separators=(',', ':'),allow_nan=False).encode()).hexdigest()


def _bytes(path):
    with open(path, 'rb', opener=lambda p, f:os.open(p, f|os.O_NOFOLLOW|os.O_NONBLOCK)) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or not 0 < info.st_size <= 4*1024*1024):
            raise ValueError('补货来源文件不合规')
        payload=stream.read(info.st_size+1)
        if len(payload)!=info.st_size or os.fstat(stream.fileno()).st_mtime_ns!=info.st_mtime_ns:
            raise ValueError('读取期间补货来源发生变化')
        return payload


def _count(text):
    if not re.fullmatch(r'[0-9]{1,8}(?:\.0+)?',text):
        raise ValueError('需明确非负整件数')
    return _qty(int(text.split('.')[0]))


def _export(path,catalog,stock_sha256):
    records=csv.DictReader(io.StringIO(_bytes(path).decode('utf-8-sig'),newline=''),strict=True)
    expected=(*BASE,*ARRIVAL)
    if not records.fieldnames or sorted(records.fieldnames)!=sorted(expected):
        raise ValueError('仓库和采购导出列待核')
    index={(r['ownerId'],r['warehouseId'],r['skuId'],r['unitName']):r for r in catalog['rows']}
    grouped={}
    for row in records:
        if len(row)!=len(expected) or any(v is None or v!=v.strip() for v in row.values()):
            raise ValueError('仓库和采购导出缺列')
        key=tuple(row[f] for f in KEYS)
        ref=index[key]
        summary=tuple(row[f] for f in BASE)
        if key in grouped:
            if summary!=grouped[key][0] or not row['采购明细号']:
                raise ValueError('同仓商品的数量或交期不一致')
        else:
            if (row['库存时间']!=catalog['end'] or
                    (row['货品编号'],row['货品条码'],row['规格'])!=(ref['goodsNo'],ref['skuBarcode'],ref['skuName']) or
                    any(not row[k] for k in ('货品编号','货品条码','规格')) or
                    tuple(_count(row[k]) for k in ('现存','可用','锁定'))!=
                    (ref['currentQuantity'],ref['useQuantity'],ref['lockedQuantity'])):
                raise ValueError('仓库与库存快照不对应')
            item=dict(zip(('owner_id','warehouse_id','sku_id','unit'),key),
                      lead_days=_count(row['采购交期天数']),unreserved_pending=_count(row['未占用待发']),
                      arrivals=[],evidence=row['凭据编号'])
            grouped[key]=summary,item,_count(row['采购在途'])
        _,item,total=grouped[key]
        if total:
            qty=_count(row['未到货数量'])
            if not qty:
                raise ValueError('在途明细数量必须为正')
            item['arrivals'].append(dict(line=row['采购明细号'],eta=row['预计到货日期'],qty=qty))
        elif any(row[k] for k in ARRIVAL):
            raise ValueError('已无在途时不应有未到货行')
    if not grouped or any(sum(x['qty'] for x in item['arrivals'])!=total for _,item,total in grouped.values()):
        raise ValueError('在途明细与汇总不符')
    return dict(format='restock-supply.v1',stock_as_of=catalog['end'],stock_sha256=stock_sha256,
                rows=[item for _,item,_ in grouped.values()])


def read(root, cutoff, stock_sha256, *, catalog=None):
    path = root / NAME
    export = root / EXPORT
    has_json = path.exists() or path.is_symlink()
    has_csv = catalog is not None and (export.exists() or export.is_symlink())
    if not has_json and not has_csv:
        return {}, '未取得已核待发、采购在途和交期'
    if has_json and has_csv:
        return {}, '待发和在途有两份凭据来源，需核对版本'
    try:
        obj = (_export(export,catalog,stock_sha256) if has_csv else
               json.loads(_bytes(path),object_pairs_hook=stock.jackyun_api._unique,
                          parse_constant=stock.jackyun_api._reject_constant))
        if (type(obj) is not dict or set(obj) != {'format','stock_as_of','stock_sha256','rows'}
                or obj['format'] != 'restock-supply.v1' or type(obj['rows']) is not list
                or len(obj['rows']) > 10_000):
            raise ValueError('补货来源格式无效')
        if (obj['stock_as_of'],obj['stock_sha256']) != (cutoff,stock_sha256):
            return {}, '待发与在途凭据未对应当前库存时点'
        date = snap.date_time(cutoff).date()
        index = {}
        lines = set()
        for row in obj['rows']:
            if type(row) is not dict or set(row) != FIELDS:
                raise ValueError('补货明细格式无效')
            owner, wh, sku, unit = (row[k] for k in ('owner_id','warehouse_id','sku_id','unit'))
            if any(type(v) is not str or not re.fullmatch('[0-9]{1,32}',v) for v in (owner,wh,sku)):
                raise ValueError('补货明细身份无效')
            if not (type(unit) is str and 0 < len(unit) <= 30 and unit.isprintable() and unit.strip()==unit):
                raise ValueError('补货单位无效')
            ident = owner,wh,sku,unit
            ref = row['evidence']
            if (ident in index or type(ref) is not str or not 0<len(ref)<=120
                    or not ref.isprintable() or not ref.strip()):
                raise ValueError('补货凭据缺失或重复')
            lead = _qty(row['lead_days'])
            pending = _qty(row['unreserved_pending'])
            if lead>180 or type(row['arrivals']) is not list or len(row['arrivals'])>180:
                raise ValueError('采购交期或在途明细无效')
            deadline = date+timedelta(days=lead)
            on_time, later = 0, 0
            for item in row['arrivals']:
                if type(item) is not dict or set(item) != {'line','eta','qty'}:
                    raise ValueError('采购在途需日期和已核明细号')
                line = item['line']
                if (type(line) is not str or not re.fullmatch(r'[A-Za-z0-9_.:/+-]{1,120}',line) or line in lines):
                    raise ValueError('采购在途明细重复或无效')
                lines.add(line)
                eta = snap.date_time(snap.checked_until(item['eta'])).date()
                if eta < date:
                    raise ValueError('逾期未入库不能自动抵扣')
                qty = _qty(item['qty'])
                if eta<=deadline:
                    on_time+=qty
                else:
                    later+=qty
            index[ident] = (lead,pending,on_time,later)
        return index, ''
    except (KeyError, TypeError, OSError, ValueError, OverflowError, RecursionError, csv.Error):
        return {}, '待发、在途或交期凭据不通过核验'


if __name__ == '__main__':
    import argparse
    from pathlib import Path

    parser=argparse.ArgumentParser(description='只读核对本机库存快照指纹')
    parser.add_argument('snapshot',type=Path)
    args=parser.parse_args()
    catalog=stock._stock(stock._read(args.snapshot))
    print(json.dumps(dict(stock_as_of=catalog['end'],stock_sha256=fingerprint(catalog))))
