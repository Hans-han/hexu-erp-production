"""Read-only replenishment inputs bound to an exact private stock snapshot."""
from datetime import timedelta
import hashlib
import json
import os
import re
import stat

import order_snapshot as snap
from qa import jky_full_stock as stock

NAME = 'restock-supply.json'
FIELDS = {'owner_id','warehouse_id','sku_id','unit','lead_days','unreserved_pending','arrivals','evidence'}


def _qty(value):
    if type(value) is not int or not 0 <= value <= 10_000_000:
        raise ValueError('补货数量无效')
    return value


def fingerprint(catalog):
    """Same timestamp does not authorize using evidence with replaced stock levels."""
    columns = ('ownerId','warehouseId','skuId','goodsNo','skuBarcode','skuName','unitName',
               'currentQuantity','useQuantity','lockedQuantity')
    rows = sorted(tuple(r[k] for k in columns) for r in catalog['rows'])
    return hashlib.sha256(json.dumps([catalog['end'],rows], ensure_ascii=False,
                                     separators=(',', ':'),allow_nan=False).encode()).hexdigest()


def read(root, cutoff, stock_sha256):
    path = root / NAME
    if not path.exists() and not path.is_symlink():
        return {}, '未取得已核待发、采购在途和交期'
    try:
        with open(path, 'rb', opener=lambda p, f:os.open(p, f|os.O_NOFOLLOW|os.O_NONBLOCK)) as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or not 0 < info.st_size <= 4*1024*1024):
                raise ValueError('补货来源文件不合规')
            obj = json.loads(stream.read(info.st_size+1), object_pairs_hook=stock.jackyun_api._unique,
                             parse_constant=stock.jackyun_api._reject_constant)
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
    except (KeyError, TypeError, OSError, ValueError, OverflowError, RecursionError):
        return {}, '待发、在途或交期凭据不通过核验'


if __name__ == '__main__':
    import argparse
    from pathlib import Path

    parser=argparse.ArgumentParser(description='只读核对本机库存快照指纹')
    parser.add_argument('snapshot',type=Path)
    args=parser.parse_args()
    catalog=stock._stock(stock._read(args.snapshot))
    print(json.dumps(dict(stock_as_of=catalog['end'],stock_sha256=fingerprint(catalog))))
