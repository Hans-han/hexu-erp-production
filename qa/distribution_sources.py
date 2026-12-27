"""Local-only, read-only join of Jackyun sales exports to an order snapshot.

    python3 -B -m qa.distribution_sources --orders .../orders-partial.sqlite3 \
        --start 2026-11-26 --end 2026-12-25 --export ...xlsx [--verify ...xlsx]

Repeat with an updated snapshot and a dated workbook covering the desired
window. Rebuild the projection atomically, never merge by a shop nickname.
The API's source_shop_key identifies the platform connection, shared by many
resellers. The workbook version identifies the channel label, also shared.
Neither is a store ID. Sales must validate the channel / account relationship.
"""
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import argparse
import json
import os
import re
import sqlite3
import unicodedata
import zipfile

import jky_goods_brand
import order_snapshot as snap
import sales_pricing
from jky_local_catalog import store
from order_export_channels import channel_key
from qa import invoice_web_screen as screen, jky_full_stock, local_wms, quote_export, order_line_identity
from qa.month_export import serial
from sales_amounts import _parse_cents

FILE = 'distribution-sources.json'
VERSION = 'jackyun.distribution.sources.v1'
PARTIES = 'distribution-parties.json'
PARTY_FIELDS = ('客户名称','结算对象')
FIELDS = '订单编号 网店订单号 货品编号 规格 数量 货品名称 单价 金额 销售渠道 客户账号 客户编号 订单状态 赠品 订单类型'.split()
LIMIT = 50_000
MAX_BYTES = 24_000_000


def _path(path):
    p = Path(path).absolute()
    configured = os.environ.get('ERP_JKY_ORDERS_FILE')
    if (os.getenv('ERP_FULL_SUITE') == '1' or os.getenv('ERP_LOCAL_CONTEXT') not in (None, 'acceptance')
            or configured and p != Path(configured).absolute()):
        raise PermissionError('仅供当前本地验收账套使用')
    if p.suffix != '.sqlite3' or any(os.path.lexists(str(p) + ext) for ext in ('-wal', '-journal', '-shm')):
        raise ValueError('请选择已关闭的订单快照')
    return p


def _fingerprint(p):
    return local_wms._private_file(p)


def _sha(p):
    h = sha256()
    with open(p, 'rb', opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW)) as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()).hexdigest()


def _inputs(p):
    files = (p.with_name(n) for n in (screen.FILE,jky_goods_brand.FILE,'stock.json'))
    return tuple(_fingerprint(f) for f in files if os.path.lexists(f))


def _dependencies(inputs):
    """A private copy may be standalone. Reject mismatched supplemental data if present."""
    result = {}
    for path, _, _, size, *_ in inputs:
        if size > MAX_BYTES:
            raise ValueError('分销核对资料过大')
        if path.name == screen.FILE:
            # The screen's bound pair contains inode numbers that change on copy.
            with open(path, 'rb', opener=lambda name,flags:os.open(name,flags|os.O_NOFOLLOW)) as f:
                doc = json.loads(f.read(MAX_BYTES+1))
            doc.pop('bound')
            result[path.name] = _digest(doc)
        else:
            result[path.name] = _sha(path)
    return result


def _rows(p, start, end):
    begin = date.fromisoformat(start)
    last = date.fromisoformat(end)
    if last < begin or (last-begin).days > 365 or last == date.max:
        raise ValueError('请选择有效的下单日期区间')
    with closing(sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        meta, = db.execute('SELECT format,start,end,size FROM snapshot LIMIT 2')
        if start < meta['start'][:10] or end > meta['end'][:10] or not 0 < meta['size'] <= 600_000:
            raise ValueError('日期超出订单快照范围')
        crm = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='crm'").fetchone()
        extra = "coalesce(nullif(c.code,'0'),'') api_code,coalesce(nullif(c.channel,'0'),'') api_channel" if crm else "'' api_code,'' api_channel"
        join = 'LEFT JOIN crm c USING(line_id)' if crm else ''
        sql = f"""SELECT l.*, {extra} FROM (SELECT {snap.line_columns(meta['format'])} FROM lines) l {join}
                  WHERE l.status='9090' AND l.gift=0 AND l.ordered_at>=? AND l.ordered_at<?
                  ORDER BY l.ordered_at,l.line_id LIMIT ?"""
        rows = [dict(row) for row in db.execute(sql, (start, (last+timedelta(days=1)).isoformat(), LIMIT+1))]
    if not rows or len(rows)>LIMIT:
        raise ValueError('所选日期没有已完成非赠品，或超过五万行')
    return rows


def _workbook(file, rows, dated, parties=None):
    """Do not read contact fields, tracking numbers, addresses or notes."""
    index = order_line_identity.Index(rows)
    wanted = {r['order_no'] for r in rows}
    matches, owners = {}, {}
    for x in quote_export.read(file, FIELDS + (['下单时间'] if dated else []),
                               optional=(*order_line_identity.OPTIONAL, *(PARTY_FIELDS if parties is not None else ()))):
        if x['订单编号'] not in wanted or x['赠品']=='是':
            continue
        qty = Decimal(x['数量'])
        if not qty.is_finite() or not 0 < qty <= 10**9 or qty != int(qty):
            raise ValueError('导出数量缺失或异常')
        if '商品行 ID' in x and not x['商品行 ID']:
            raise ValueError('商品行 ID 列不能部分留空')
        current = dict(order_no=x['订单编号'],web_order_no=x['网店订单号'],sku=x['货品编号'],
                       goods_name=x['货品名称'],spec=x['规格'],qty=int(qty),gift=0,
                       sale_cents=_parse_cents(x['金额']),source_sale_unit_cents=_parse_cents(x['单价']),
                       **order_line_identity.details(x))
        r = index.resolve(current,x.get('商品行 ID',''))
        if (not r or r['line_id'] in matches or x['订单状态']!='已完成' or x['赠品']!='否'
                or dated and serial(x['下单时间'])!=r['ordered_at']
                or current['source_sale_unit_cents']!=r['source_sale_unit_cents']
                or r['source_sale_unit_cents'] is None or r['sale_cents'] is None
                or r['api_code'] and r['api_code']!=x['客户编号']):
            raise ValueError('客户、双单号、时间、商品、金额或状态不一致，或明细不唯一，未更新')
        identity = tuple(x[k] for k in ('销售渠道','客户账号','客户编号','订单类型'))
        if owners.setdefault(r['order_no'],identity)!=identity:
            raise ValueError('同一订单存在多个客户归属')
        expected = snap._shop_key({'shopId': r['api_channel']}) if r['api_channel'] else channel_key(identity[0])
        if not r['source_shop_key'] or expected != r['source_shop_key']:
            raise ValueError('订单来源渠道与本地快照不一致')
        if parties is not None and any(k in x for k in PARTY_FIELDS):
            # Never derive a legal entity from an account nickname or a receiver.
            key=r['line_id']
            values=[_party(x.get(k,'')) for k in PARTY_FIELDS]
            old=parties.get(key,['',''])
            if any(a and b and a!=b for a,b in zip(old,values)):
                raise ValueError('两份明细的客户名称或结算对象不一致，请核对原单')
            parties[key]=[a or b for a,b in zip(old,values)]
        matches[r['line_id']] = identity
    if len(matches)!=len(rows):
        raise ValueError('订单导出缺少原批次明细，未覆盖现有索引')
    return matches


def _safe(text):
    folded = unicodedata.normalize('NFKC', text)
    if (not text.isprintable() or len(text)>180 or text.strip()!=text
            or folded.casefold() in ('0','-','--','未知','匿名','游客','暂无','null','none')
            or re.search(r'[@*•…]|(?<!\d)1[3-9]\d{9}(?!\d)', folded)):
        return ''
    return text


def _party(text):
    if not isinstance(text,str) or len(text)>120 or not _safe(text):
        return ''
    if text in ('待确认','待定','未设置','同客户','同客户名称','客户本人') or re.search(r'\d{15,}',text):
        return ''
    name=snap.customer_display_name(text)
    return name if name==text and name!=snap.UNASSIGNED else ''


def _references(p):
    folder = p.parent
    catalog = jky_goods_brand.cache(folder)
    units = defaultdict(set)
    if (folder/'stock.json').exists():
        for s in jky_full_stock._stock(jky_full_stock._read(folder/'stock.json'))['rows']:
            units[s['goodsNo'],s['goodsName'],s['skuName'],s['skuBarcode'],s['skuId']].add(s['unitName'])
    flagged = set()
    through = ''
    if (folder/screen.FILE).exists():
        path = folder/screen.FILE
        stamp = _fingerprint(path)
        if stamp[3]>16_000_000:
            raise ValueError('售后索引过大')
        doc = json.loads(path.read_bytes())
        if doc['version']!=1 or doc['bound']!=screen._bound(p) or _fingerprint(path)!=stamp:
            raise ValueError('售后索引与当前订单批次不一致')
        through = snap.checked_until(doc['order_through'])[:10] if doc.get('order_through') else ''
        for case in doc['matches']:
            if case['state']!='closed':
                flagged.update(case['lines'])
    return catalog, units, flagged, through


def _evidence(row, source, refs):
    catalog, units, flagged, through = refs
    channel, account, code, kind = map(_safe, source)
    issues = []
    if source[2] and not code:
        # A redacted customer number is not a missing number eligible for assignment.
        account = ''
    if not channel or not account or not kind:
        issues.append('渠道、客户账号或订单类型待核')
    if row['line_id'] in flagged:
        issues.append('存在售后或退款线索')
    if row['ordered_at'][:10] > through:
        issues.append('缺少同期售后筛查')
    if row['source_sale_unit_cents']<=0 or row['source_sale_unit_cents']*row['qty']!=row['sale_cents']:
        issues.append('原单零价或金额不一致')
    if row['combo_role'] or row['combo_sku'] or row['goods_type'].startswith('组合装'):
        issues.append('组合装计价待核')
    sku, name, spec = row['sku'], row['goods_name'], row['spec']
    barcode, unit = row['barcode'], row['unit']
    master = catalog.get(sku,{})
    variants = [v for v in master.get('variants',()) if v['spec']==spec and (not barcode or v['barcode']==barcode)]
    if not sku or not name or not spec or len(variants)!=1 or master.get('name')!=name:
        issues.append('商品档案缺失或规格冲突')
    else:
        variant = variants[0]
        seen = units.get((sku,name,spec,variant['barcode'],variant['skuId']),set())
        if len(seen)!=1 or unit and unit not in seen or not sales_pricing.valid_barcode(variant['barcode']):
            issues.append('库存单位或条码待核')
        else:
            barcode = variant['barcode']
            unit = next(iter(seen))
            if not unit:
                issues.append('商品单位缺失')
    return [row['line_id'],channel,account,code,kind,barcode,unit,issues]


def publish(path, export, start, end, verify=None):
    """Only publish when all completed, non-gift lines have exactly one source."""
    p = _path(path)
    before = _fingerprint(p)
    inputs = _inputs(p)
    hashes = _dependencies(inputs)
    screen._original(Path(export))
    if verify:
        screen._original(Path(verify))
    export_hash = _sha(export)
    verify_hash = _sha(verify) if verify else ''
    rows = _rows(p, start, end)
    parties = {}
    sources = _workbook(Path(export),rows,True,parties)
    if verify and _workbook(Path(verify),rows,False,parties)!=sources:
        raise ValueError('两份导出的客户账号、编号、渠道或订单类型不一致')
    refs = _references(p)
    data = [_evidence(row,sources[row['line_id']],refs) for row in rows]
    doc = dict(format=VERSION, start=start, end=end, snapshot=_sha(p), rows=data,
               export=export_hash, verified=verify_hash, references=hashes)
    if parties:
        doc['parties']=parties
    doc['digest'] = _digest(doc)
    if (_fingerprint(p)!=before or _inputs(p)!=inputs or export_hash!=_sha(export)
            or verify and verify_hash!=_sha(verify) or len(json.dumps(doc,ensure_ascii=False).encode()) > MAX_BYTES):
        raise ValueError('订单来源发生变化或投影过大')
    target = p.with_name(FILE)
    if os.path.lexists(target):
        _fingerprint(target)
    store(p.parent, FILE, doc)
    return len(data)


def supplement(path, verify):
    """Generate only a private name/entity projection for an existing, verified batch."""
    p=_path(path)
    file=Path(verify)
    screen._original(file)
    before=(_fingerprint(p),_fingerprint(p.with_name(FILE)),_inputs(p))
    raw,_=_load(*before)
    doc=json.loads(p.with_name(FILE).read_bytes())
    if not doc.get('verified') or _sha(file)!=doc['verified']:
        raise ValueError('补充资料必须与当前批次已校验的销售明细完全一致')
    parties={}
    rows=_rows(p,doc['start'],doc['end'])
    source=_workbook(file,rows,False,parties)
    if not parties or set(parties)!=set(raw):
        raise ValueError('补充资料缺少对应的客户名称或结算对象列')
    for key,(ch,account,code,kind) in source.items():
        r=raw[key]
        if tuple(map(_safe,(ch,code,kind)))!=(r['channel'],r['client_code'],r['order_type']) or (
                r['account'] and _safe(account)!=r['account']):
            raise ValueError('补充资料的客户归属与当前明细不符')
    obj=dict(format='distribution.parties.v1',source=doc['digest'],parties=parties)
    obj['digest']=_digest(obj)
    if (before!=(_fingerprint(p),_fingerprint(p.with_name(FILE)),_inputs(p)) or
            _sha(file)!=doc['verified'] or len(json.dumps(obj,ensure_ascii=False).encode())>MAX_BYTES):
        raise ValueError('补充期间原单发生变化或资料超限')
    if os.path.lexists(p.with_name(PARTIES)):
        _fingerprint(p.with_name(PARTIES))
    store(p.parent,PARTIES,obj)
    return {'lines':len(parties),'names':sum(bool(a) for a,b in parties.values()),
            'entities':sum(bool(b) for a,b in parties.values())}


@lru_cache(maxsize=2)
def _load(snapshot, sidecar, inputs, supplement_stamp=None):
    from qa.distribution_suggestions import unit_issue
    p = snapshot[0]
    if sidecar[3] > MAX_BYTES:
        raise ValueError('分销订单来源过大')
    with open(sidecar[0], 'rb', opener=lambda name,flags:os.open(name,flags|os.O_NOFOLLOW)) as data:
        doc = json.loads(data.read(MAX_BYTES+1))
    if doc.pop('digest')!=_digest(doc) or doc['format']!=VERSION or doc['snapshot']!=_sha(p):
        raise ValueError('分销来源与当前订单快照不一致，请重新导入')
    if any(doc['references'].get(name)!=value for name,value in _dependencies(inputs).items()):
        raise ValueError('售后、库存或商品档案已更新，请重新核对分销来源')
    parties=doc.get('parties',{})
    if supplement_stamp and not parties:
        if supplement_stamp[3]>MAX_BYTES:
            raise ValueError('客户名称来源过大')
        with open(supplement_stamp[0],'rb',opener=lambda path,flags:os.open(path,flags|os.O_NOFOLLOW)) as stream:
            extra=json.loads(stream.read(MAX_BYTES+1))
        if (_fingerprint(supplement_stamp[0])!=supplement_stamp or extra.pop('digest')!=_digest(extra)
                or extra.get('format')!='distribution.parties.v1'):
            raise ValueError('客户名称来源校验失败')
        # Never carry names across imports, even when a new file reuses an order ID.
        if extra['source']==_digest(doc):
            parties=extra['parties']
    raw = _rows(p, doc['start'], doc['end'])
    if len(raw)!=len(doc['rows']):
        raise ValueError('分销订单行数不一致')
    result = {}
    shops = defaultdict(list)
    for r, extra in zip(raw, doc['rows']):
        line, channel, account, code, kind, barcode, unit, issues = extra
        if line!=r['line_id'] or line in result:
            raise ValueError('分销原单顺序或身份异常')
        api_channel = r.pop('api_channel')
        r.pop('api_code')
        item = dict(r, raw_line=r, channel=channel, account=account, client_code=code, order_type=kind,
                    api_channel=api_channel, barcode=barcode, unit=unit, issues=issues,
                    unit_source='order' if r['unit'] else 'catalog' if unit else '',
                    barcode_source='order' if r['barcode'] else 'catalog' if barcode else '')
        if parties:
            labels=parties.get(line)
            if type(labels)!=list or len(labels)!=2 or any(_party(v)!=v for v in labels):
                raise ValueError('客户名称、结算对象或行标识异常')
            item['export_client'],item['export_entity']=labels
        item['packaging_review'] = bool(sales_pricing.source_issues(item) or unit_issue(item))
        item['source_version'] = snap.prefill_signature(r)
        identity = (channel, account, kind)
        if all(identity):
            shops[_digest(identity)].append(line)
        result[line] = item
    # A catalog correction can leave another row of the same SKU/spec with
    # a different barcode. Hold both variants, including a seemingly clean
    # one. This flag is derived at read time, never written to the source.
    barcodes = defaultdict(set)
    for item in result.values():
        if item['sku'] and item['spec'] and item['barcode']:
            barcodes[item['sku'],item['spec']].add(item['barcode'])
    for item in result.values():
        if len(barcodes[item['sku'],item['spec']])>1:
            item['issues'].insert(0,'同货号同规格对应多个条码，请核实商品档案')
    if snapshot!=_fingerprint(p) or sidecar!=_fingerprint(sidecar[0]) or inputs!=_inputs(p):
        raise ValueError('订单核对期间来源已改变')
    return result, dict(shops)


def _index(path):
    """Read-only internal index of the verified snapshot. Never cache permissions or agreements."""
    p = _path(path)
    if not os.path.lexists(p.with_name(FILE)):
        return {}, {}
    try:
        extra=p.with_name(PARTIES)
        return _load(_fingerprint(p),_fingerprint(p.with_name(FILE)),_inputs(p),
                     _fingerprint(extra) if os.path.lexists(extra) else None)
    except (OSError, sqlite3.Error, KeyError, TypeError, AttributeError, RecursionError) as e:
        raise ValueError('分销来源不可用，请重新核对本地导出') from e


def load(path, *, group=None, selected=None):
    """Copy only requested source lines. Caller still must enforce per-order visibility."""
    rows, by_shop = _index(path)
    keys = by_shop.get(group, ()) if group is not None else rows
    if selected is not None:
        keys = (k for k in selected if k in rows) if group is None else (k for k in keys if k in selected)
    return {k: dict(rows[k], raw_line=rows[k]['raw_line'].copy(), issues=list(rows[k]['issues'])) for k in keys}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description='将吉客云销售单合并导出与本地快照配对，仅更新本机分销来源')
    cli.add_argument('--orders', type=Path, required=True)
    cli.add_argument('--export', type=Path, required=True, help='含下单时间、账号和订单类型的销售单合并导出')
    cli.add_argument('--verify', type=Path, help='选填，同一批次第二份销售导出（可不含下单时间）')
    cli.add_argument('--start', required=True)
    cli.add_argument('--end', required=True)
    args = cli.parse_args()
    try:
        count = publish(args.orders, args.export, args.start, args.end, args.verify)
        print(f'已核对并保留 {count} 行销售单来源，仅供本机校对。')
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError, ArithmeticError, zipfile.BadZipFile) as exc:
        cli.error(str(exc) if isinstance(exc,ValueError) else '订单或工作簿无法读取，已停止导入')
