"""ERP retail price history bound to validated Jackyun inventory identities. No remote calls."""
from access import can_finance
from collections import defaultdict
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import unicodedata

import inventory_catalog
import inventory_display
import jackyun_report
import trade

FIELDS = {'key', 'price', 'note'}
PAGE = 20
MAX_PRICE = 10**13
DETAIL = ('ownerId', 'ownerName', 'skuId', 'skuBarcode', 'unitName', 'goodsNo',
          'goodsName', 'skuName', 'displayUnit', 'displaySpec')


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sd_retail(
        id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, sku_id TEXT NOT NULL,
        signature TEXT NOT NULL, detail TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK(amount>0), old_price INTEGER,
        actor TEXT NOT NULL, day TEXT NOT NULL, note TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS sd_retail_history ON sd_retail(owner_id,sku_id,id);
    """)


def _digest(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def _fold(s):
    return unicodedata.normalize('NFKC', s).casefold()


def _stamp(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def _catalog():
    path = Path(os.getenv('ERP_JKY_INVENTORY_FILE', ''))
    try:
        stamp = _stamp(path)
        source = inventory_display.with_display_units(jackyun_report.load_report(path))
        if source.get('kind') != 'inventory' or stamp != _stamp(path):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        return None, None, {}, dict(state='unavailable', error='请检查吉客云完整库存快照和同步记录。')
    stale = inventory_catalog.now() - inventory_catalog.ts(source['end']) > timedelta(hours=4)
    items, barcode_owners = {}, defaultdict(set)
    for stock in source['rows']:
        pair = (stock['ownerId'], stock['skuId'])
        detail = {k: stock.get(k, '') for k in DETAIL}
        row = items.setdefault(pair, dict(detail=detail, issue='', warehouses=0))
        row['warehouses'] += 1
        if detail != row['detail']:
            row['issue'] = '分仓的条码、单位或货品资料不一致'
        barcode_owners[_fold(stock['skuBarcode'])].add(pair)
    for row in items.values():
        detail = row['detail']
        code = _fold(detail['skuBarcode'])
        if not row['issue']:
            if not all(detail[k] for k in ('unitName','goodsNo','goodsName','skuBarcode')) or ',' in code:
                row['issue'] = '货号、品名、条码或单位不完整'
            elif len(barcode_owners[code]) > 1:
                row['issue'] = '同一条码对应多个规格'
        row['key'] = _digest(detail)
    return path, stamp, items, dict(state='stale' if stale else 'ready',
        end=source['end'], owner=source['rows'][0]['ownerName'],
        error='库存快照超过 4 小时，仅可查看。请更新后再调价或导出。' if stale else '')


def read(db, data):
    q = data.get('q', '')
    if not isinstance(q, str) or len(q) > 120 or not q.isprintable():
        raise ValueError('搜索词格式无效')
    offset = trade.integer(data.get('offset', 0), '起始位置', 0, 1000000)
    export = data.get('export') == '1'
    path, _, items, source = _catalog()
    if export and source['state'] != 'ready':
        raise ValueError(source['error'])
    if items:
        for rec in db.execute("""SELECT p.id AS retail_id,p.owner_id,p.sku_id,p.signature,p.amount AS price,p.old_price,p.actor,p.day,p.note
                 FROM sd_retail p JOIN (SELECT MAX(id) last_id FROM sd_retail
                 WHERE owner_id=? GROUP BY sku_id) latest ON latest.last_id=p.id""",
                 (next(iter(items))[0],)):
            row = items.get((rec['owner_id'], rec['sku_id']))
            if row is None:
                continue
            if row['key'] != rec['signature']:
                row['changed'] = True
            elif not row['issue']:
                row.update({k: rec[k] for k in ('price','old_price','actor','day','note','retail_id')})
    word = _fold(q.strip())
    matches = [row for row in items.values()
               if not word or any(word in _fold(row['detail'][k])
                                  for k in ('goodsName','skuName','displaySpec','skuBarcode','goodsNo','skuId'))]
    exact = [r for r in matches if word and word == _fold(r['detail']['skuBarcode'])]
    if exact:
        matches = exact
    matches.sort(key=lambda r: (r['detail']['goodsNo'],r['detail']['skuId']))
    priced = [r for r in matches if 'price' in r]
    page = priced if export else matches[offset:offset+PAGE]
    if not export:
        for row in page:
            d = row['detail']
            row['history'] = trade.rows(db, """SELECT amount AS price,old_price,actor,day,note,signature
                FROM sd_retail WHERE owner_id=? AND sku_id=? ORDER BY id DESC LIMIT 6""",
                (d['ownerId'], d['skuId']))
    from retail_reference import annotate
    upstream = annotate(path, matches, page, source['state'])
    return dict(rows=page, total=len(matches), priced=len(priced), source=source, offset=offset, limit=PAGE,
                upstream=upstream,
                blocked=sum(bool(r['issue']) for r in matches),
                revision=_digest([(r['key'],r['issue'],r.get('price')) for r in matches]))


def write(db, data, who, today):
    if not can_finance(who['role']) or (who['name'].casefold()=='preview' and not who.get('unified_admin')) or who.get('ad_scoped'):
        raise PermissionError('统一零售价仅由管理员或财务维护')
    price = data.get('price')
    if type(price) is not int or not 0 < price <= MAX_PRICE:
        raise ValueError('统一零售价应为正整数分，最高 1,000 亿元')
    note = trade.text_field(data,'note','调价依据',200)
    if not note.isprintable():
        raise ValueError('调价依据包含无效字符')
    path, stamp, items, source = _catalog()
    if source['state'] != 'ready':
        raise ValueError(source['error'])
    row = next((r for r in items.values() if r['key']==data.get('key')), None)
    if not row or row['issue']:
        raise ValueError('规格资料已变化或不唯一，请重新选择')
    d = row['detail']
    pair = (d['ownerId'],d['skuId'])
    import price_flow
    price_flow.lock_price(db,*pair)
    old = db.execute("""SELECT signature,amount FROM sd_retail WHERE owner_id=? AND sku_id=?
        ORDER BY id DESC LIMIT 1""", pair).fetchone()
    before = old[1] if old and old[0] == row['key'] else None
    if before == price:
        raise ValueError('统一零售价未变化，无需重复保存')
    try:
        if _stamp(path) != stamp:
            raise ValueError('库存快照已变化，请刷新后重新核对')
    except OSError:
        raise ValueError('库存快照已变化，请刷新后重新核对') from None
    db.execute("""INSERT INTO sd_retail(owner_id,sku_id,signature,detail,amount,old_price,actor,day,note)
               VALUES(?,?,?,?,?,?,?,?,?)""", (*pair,row['key'],json.dumps(d,ensure_ascii=False),
               price,before,who['name'],today,note))
