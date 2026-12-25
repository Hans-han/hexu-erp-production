"""Retain actual sales-channel labels from the original Jackyun workbook, read-only upstream."""
from collections import Counter
from contextlib import closing
from decimal import Decimal
from pathlib import Path
import argparse
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import order_export_channels as channels
from jky_local_catalog import ROOT, store
from qa.month_export import read, serial
from sales_amounts import _parse_cents


def publish(file, snapshot):
    p = Path(snapshot).absolute()
    identity = channels.fingerprint(p)
    labels, book = {}, Counter()
    for r in read(file):
        label = r['销售渠道']
        if label and (len(label) > 180 or not label.isprintable()):
            raise ValueError('导出销售渠道格式不正确')
        key = channels.channel_key(label) if label else ''
        if label and labels.setdefault(key, label) != label:
            raise ValueError('渠道标识冲突')
        q = Decimal(r['数量'])
        if q != int(q):
            raise ValueError('导出数量与订单快照无法校验')
        # The original export can be linked to its snapshot without exposing customer identities.
        book[(r['订单编号'], r['货品编号'], r['货品名称'], r['规格'], int(q),
              _parse_cents(r['金额']), serial(r['下单时间']), key)] += 1
    with closing(sqlite3.connect(p.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        observed_at, size = db.execute('SELECT observed_at,size FROM snapshot').fetchone()
        linked = Counter(db.execute("""SELECT order_no,sku,goods_name,spec,qty,sale_cents,ordered_at,source_shop_key
                                       FROM lines"""))
    if sum(book.values()) != size or book != linked or channels.fingerprint(p) != identity:
        raise ValueError('工作簿与本地快照不是同一批完整订单；未写入渠道')
    store(p.parent, channels.FILE, dict(observed_at=observed_at, snapshot=identity, labels=labels))
    return len(labels), sum(count for key,count in book.items() if key[-1])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    args = parser.parse_args()
    n, count = publish(args.file, ROOT / channels.SOURCE)
    print(f'吉客云导出销售渠道已核对：{n} 个渠道、{count} 行。仅本地展示。')
