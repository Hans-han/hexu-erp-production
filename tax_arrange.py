"""Reconcile out-of-order fragments against selected, reviewed invoice lines.

No ledger writes. Only tax attributes and a seller name can be suggested.
An external serial links input fragments, never replaces the ERP export serial.
"""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import re
import unicodedata

import tax_export

_KEYS = ('order','sku','product','buyer','tax_id')
_LABELS = dict(order='订单号', sku='SKU', product='品名', buyer='购方抬头', tax_id='购方税号',
               kind='发票类型', quantity='数量', amount='含税金额', price='含税单价',
               code='税收分类编码', rate='税率', unit='单位', spec='规格型号', seller='销方名称')
_ITEM = ('code', 'rate', 'unit', 'spec')
_AMOUNTS = ('quantity','amount','price')


def _clean(s):
    return unicodedata.normalize('NFKC', s or '').strip()


def _key(s):
    return ' '.join(_clean(s).casefold().split())


def _index(lines):
    """Use exact identities from approved snapshots only. Never rank by row position."""
    index = {k: defaultdict(set) for k in _KEYS}
    for n, line in enumerate(lines):
        inv, source = line['invoice'], line['source']
        aliases = line.get('name_map') or {}
        product = aliases.get('product') or {}
        values = dict(order=[source['order_no']],
                      sku=[line['sku'], source.get('sku'), product.get('sku'),
                           product.get('code'), product.get('barcode')],
                      product=[source['goods_name'], inv['name'], inv.get('incoming'),
                               aliases.get('ledger'), aliases.get('incoming'), product.get('name')],
                      buyer=[inv['title']['title']], tax_id=[inv['title']['tax']])
        for field, alternatives in values.items():
            for name in alternatives:
                if name and isinstance(name, str):
                    index[field][_key(name)].add(n)
    return index


def _number(value):
    value = _clean(value)
    if not re.fullmatch(r'(?:[0-9]{1,18}|[0-9]{1,3}(?:,[0-9]{3}){1,5})(?:\.[0-9]{1,16})?', value):
        return None
    return Decimal(value.replace(',', ''))


def _attributes(fields, issues):
    proposed = {}
    for k in ('seller', *_ITEM):
        if not fields.get(k):
            continue
        raw = fields[k].strip()
        if k == 'rate':
            value = _clean(raw).replace(' ', '')
            rate = _number(value.removesuffix('%'))
            if rate is not None and '%' not in value and rate < 1:
                rate *= 100
            raw = next((x for x in tax_export._RATES if Decimal(x)==rate), None)
            if not raw:
                issues.append('税率不在支持范围，请核实一般计税税率')
                continue
        elif k == 'code':
            raw = _clean(raw)
            if not re.fullmatch('[0-9]{19}', raw) or raw in ('0'*19,'9'*19):
                issues.append('税收分类编码须为 19 位数字，请核实源文件是否按文本保存')
                continue
        elif (not raw.isprintable() or raw.startswith(('=', '+', '@')) or
              not 1 <= len(raw) <= {'spec':40, 'unit':20, 'seller':100}[k] or k=='seller' and len(raw)<2):
            issues.append(_LABELS[k]+'格式有误')
            continue
        proposed[k] = raw
    return proposed


def _compare(fields, invoice):
    problems = []
    kind = _clean(fields.get('kind'))
    kinds = {'普票':'普票','普通发票':'普票','增值税普通发票':'普票','专票':'专票','增值税专用发票':'专票','专用发票':'专票'}
    if kind and kinds.get(kind)!=invoice['kind']:
        problems.append('票种与已审核的'+invoice['kind']+'不符')
    qty = invoice['out_qty']
    amount = Decimal(invoice['amount']).scaleb(-2)
    for k in _AMOUNTS:
        if not fields.get(k):
            continue
        raw = _clean(fields[k])
        if k!='quantity':
            raw = raw.removeprefix('¥').removesuffix('元').strip()
        value = _number(raw)
        if k=='price':
            # A price quoted to arbitrary precision must reproduce the invoice amount.
            if value is None or value<=0 or value>=10**16 or (value*qty).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)!=amount:
                problems.append('单价 × 数量与已审核含税金额不符')
        elif value != (qty if k=='quantity' else amount):
            problems.append(_LABELS[k]+'与已审核的'+str(qty if k=='quantity' else amount)+'不符')
    return problems


def match(lines, fragments, index=None):
    """Intersect all identifying fields before inspecting numeric checks.

    Fields on an invoice header may follow its details on another sheet. A
    repeated external serial shares the buyer and invoice kind, not the SKU:
    one incoming group can contain different products. Output remains one
    approved application per invoice.
    """
    index = index or _index(lines)
    all_rows = set(range(len(lines)))
    serials = {tax_export._serial(line):{i} for i,line in enumerate(lines)}
    links = defaultdict(list)
    stages = []
    for part in fragments:
        fields = part['fields']
        hits = all_rows.copy()
        problems = list(part.get('issues', []))
        for key in _KEYS:
            if fields.get(key):
                hits &= index[key].get(_key(fields[key]), set())
                if not hits:
                    problems.append(_LABELS[key]+'与所选申请不匹配，请核对来源或品名映射')
                    break
        serial = _key(fields.get('serial'))
        if serial:
            if serial in serials:
                hits &= serials[serial]
                if not hits:
                    problems.append('流水号与所选申请不符')
            links[serial].append(len(stages))
        stages.append((fields,hits,problems))

    for serial, members in links.items():
        # Cross-sheet association is by the invoice identity. Multiple detail
        # rows may have different items but can never bridge incompatible buyers.
        def party(n):
            inv = lines[n]['invoice']
            return (inv['title']['tax'],inv['title']['title'],inv['kind'])
        parties = {party(n) for n in all_rows}
        identity = False
        for i in members:
            fields, hits, _ = stages[i]
            parties &= {party(n) for n in hits
                        if not fields.get('kind') or not _compare({'kind':fields['kind']},lines[n]['invoice'])}
            identity |= any(fields.get(k) for k in _KEYS)
        common = set.intersection(all_rows, *(stages[i][1] for i in members))
        for i in members:
            fields,hits,problems = stages[i]
            hits.intersection_update(n for n in (common or all_rows) if party(n) in parties)
            if not hits:
                problems.append('同一流水号下的购方、票种或商品资料有冲突')
            elif not identity and serial not in serials:
                problems.append('未找到该流水号对应的订单或商品')

    results = []
    for part,(fields,hits,problems) in zip(fragments,stages):
        patch = _attributes(fields,problems)
        if not fields and not problems:
            problems.append('未识别到可核对的开票字段')
        if hits and not problems:
            if len(hits)>1 and any(fields.get(k) for k in _AMOUNTS):
                problems.append('数量或金额可能对应多行，请补充订单号和 SKU 后核对')
            else:
                for n in sorted(hits):
                    problems.extend(_compare(fields,lines[n]['invoice']))
                    if problems:
                        break
        targets = {}
        if not problems and any(k in patch for k in _ITEM):
            for n in sorted(hits):
                line = lines[n]
                targets.setdefault((line['sku'],line['invoice']['name']),line['source']['line_id'])
        results.append(dict(source=part['source'], fields=fields, issues=list(dict.fromkeys(problems)),
                            choices=list(targets.values()), values={} if problems else patch))
    # Never use a detail tied to a header that failed its own checks.
    for members in links.values():
        if len(members)>1 and any(results[i]['issues'] for i in members):
            for i in members:
                if not results[i]['issues']:
                    results[i].update(issues=['同流水号的其他资料待核对'], values={}, choices=[])
    return results


def preview(db, data, rights, version):
    import tax_intake
    if data.keys() - {'action','version','entries','text','files','links','_actor'}:
        raise ValueError('请只提供选中的申请和待整理资料')
    lines = tax_export.selected(db,data,rights,version,{'line_id'})
    index = _index(lines)
    parts = tax_intake.parse(dict(text=data.get('text',''),files=data.get('files',[])),known=index)
    if not parts:
        raise ValueError('未找到开票资料，请粘贴文字或上传有数据的表格')
    # Only carry the previous round's identity fields across an external
    # serial. Never trust previous proposed prices, taxes or a client-side match.
    prior = data.get('links', [])
    if not isinstance(prior,list) or len(prior)>500:
        raise ValueError('同批资料请控制在 500 条以内')
    incoming = {_key(p['fields'].get('serial')) for p in parts}
    anchors = []
    for fields in prior:
        if (not isinstance(fields,dict) or fields.keys()-{'serial','kind',*_KEYS} or
                any(not isinstance(v,str) or len(v)>256 for v in fields.values())):
            raise ValueError('来源流水关联字段有误，请重新整理')
        serial = _key(fields.get('serial'))
        if serial and serial in incoming:
            anchors.append(dict(source='前次资料',fields=fields))
    results = match(lines, parts+anchors, index)
    return dict(ok=True, version=version, parts=results[:len(parts)])
