"""Offline comparison of two exports. No credentials, network, or ledger access.

python3 -B -m qa.quote_console_audit quote-web.json headers.json [details.json]
The report describes only the supplied rows. It cannot authorize a price or invoice.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import stat


def _require(test):
    if not test:
        raise ValueError('invalid quotation evidence')


def _unique(pairs):
    obj = dict(pairs)
    _require(len(pairs) == len(obj))
    return obj


def _file(path):
    # Never follow a downloaded symlink, process a stream, or compare a half-written response.
    with open(path, 'rb', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as fp:
        initial = os.fstat(fp.fileno())
        _require(stat.S_ISREG(initial.st_mode) and 0 < initial.st_size <= 64_000_000)
        raw = fp.read(initial.st_size + 1)
        def identity(info):
            return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
        _require(len(raw)==initial.st_size and
                 identity(initial)==identity(path.lstat())==identity(os.fstat(fp.fileno())))
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique,
                      parse_float=Decimal, parse_constant=lambda _: _require(False))


def _check_status(doc):
    _require(type(doc) is dict)
    for k in ('noPrivilegeItem','desensitizationItem','masked','permissionDenied','isMasked',
              'error','errorCode','errorMessage','errorMsg','hasError'):
        _require(not doc.get(k))
    _require(all(doc.get(k, True) is True for k in ('success','isSuccess')))
    _require(str(doc.get('code', 200)) == '200' and doc.get('subCode') in (None,'','0',0))
    _require(all(doc.get(k) in ('',None,'查询成功','成功') for k in ('msg','message')))


def _response(path):
    doc = _file(path)
    _check_status(doc)
    _require(str(doc['code']) == '200')
    result = doc['result']
    _check_status(result)
    data = result['data']
    _require(type(data) is list and 0 < len(data) <= 50000)
    page = result.get('pageInfo')
    if page is not None:
        _check_status(page)
        for k in ('total','totalResults','totalCount'):
            if k in page:
                _require(str(page[k]).isdigit() and int(page[k]) >= len(data))
    for row in data:
        _check_status(row)
    return data


def _text(v, *, optional=False, code=False):
    if optional and v in ('', None):
        return ''
    _require(type(v) is str and 0 < len(v) <= 500 and v == v.strip() and v.isprintable()
             and v.casefold() not in ('未知','无权限','-','—','null','none','n/a','*','＊','待确认')
             and not re.search(r'[*＊]{2,}|…|脱敏|已隐藏|已遮蔽',v))
    if code:
        _require(not re.search('[*＊]',v))
    return v


def _id(v):
    return _text(str(v) if type(v) is int and v > 0 else v, code=True)


def _stamp(v):
    if v in ('',None):
        return ''
    _require(type(v) is str and len(v)==19 and str(datetime.strptime(v,'%Y-%m-%d %H:%M:%S')) == v)
    return v


def _terms(client, channel, start, end, void):
    start, end = _stamp(start), _stamp(end)
    _require(not _stamp(void) and (not start or not end or start < end))
    return _text(client,code=True), _text(channel,optional=True), start, end


def _api_header(row):
    h = row['tradeQuotation']
    _check_status(h)
    _require(str(h['quotationStatus']) == '2' and h.get('quotationStatusExplain','已生效') == '已生效'
             and str(h.get('isDelete',0)) == '0' and not row.get('isHideQuotation'))
    terms = _terms(row['customerCode'],h['channelName'],h['expirydateBegin'],h['expirydateEnd'],h['invalidTime'])
    return _id(h['quotationId']), _text(h['quotationNo'],code=True), terms


def _line(no, sku, spec, barcode, unit):
    return (no, _text(sku,code=True), _text(spec,optional=True),
            _text(barcode,optional=True,code=True), _text(unit))


def _price(v):
    # Do not substitute a retail or default price for a missing quoted price.
    if type(v) in (int,str,Decimal) and re.fullmatch(r'\d{1,10}(?:\.\d{1,10})?',str(v)):
        cents = Decimal(v)*100
        if 0 < cents <= 100000000 and cents == int(cents):
            return int(cents)
    return None


def _amount_counts(pairs):
    good = [(a,b) for a,b in pairs if a and b]
    equal = sum(a==b for a,b in good)
    return dict(paired_lines=len(pairs),price_equal=equal,price_different=len(good)-equal,
                price_unverified=len(pairs)-len(good))


def _details(path, ids, matched, modes, lines):
    observed, seen, heads = {}, set(), set()
    rates_zero = fees_zero = source_flags = costs = sell_differences = 0
    for row in _response(path):
        entries = [row]
        if 'tradeQuotation' in row:
            sid, no, terms = _api_header(row)
            _require(sid not in heads and ids[sid] == no and matched.get(no) == terms
                     and modes[no] == row.get('quotationModeExplain'))
            heads.add(sid)
            entries = row['tradeQuotationGoodsDtoList']
            _require(type(entries) is list and entries)
        for item in entries:
            _check_status(item)
            key = _id(item['quotationId'])
            number = ids[key]
            if 'tradeQuotation' in row:
                _require(key == sid)
            if item.get('quotationNo'):
                _require(item['quotationNo'] == number)
            if item.get('customerCode'):
                _require(item['customerCode'] == matched[number][0])
            identity = key, _id(item['id'])
            _require(identity not in seen and item['editStatusExplain'] == '未修改'
                     and not item.get('isDelete') and not item.get('isGift')
                     and not item.get('errorInfo') and not item.get('tradeQuotationLadderPriceDtoList'))
            seen.add(identity)
            line = _line(number,item['goodsNo'],item['skuName'],item['barcode'],item['unit'])
            _require(line not in observed)
            price = observed[line] = _price(item['quotedPrice'])
            # sellPrice is not quotedPrice. The source code is not the actual cost.
            sale = _price(item.get('sellPrice'))
            sell_differences += int(bool(price and sale and price != sale))
            source_flags += int(item.get('costPriceSource') is not None)
            costs += int(_price(item.get('costPrice')) is not None)
            rates_zero += int(str(item.get('taxRate')) == '0')
            fees_zero += int(str(item.get('taxFee')) == '0')
    # Never promote a goods-level offer to a SKU price. Compare the two numeric
    # fields only if that item occurs exactly once in each sheet, units agree,
    # and the export explicitly left both variant fields blank.
    strict = [(observed[k],lines[k]) for k in observed.keys() & lines.keys()
              if k[0] in matched and modes[k[0]] == '按规格报价' and k[2] and k[3]]
    by_goods = defaultdict(list)
    web_goods = defaultdict(list)
    for lookup, items in ((by_goods,observed),(web_goods,lines)):
        for k in items:
            if k[0] in matched and modes[k[0]] == '按货品报价':
                lookup[k[:2]].append(k)
    goods = []
    for key in by_goods.keys() & web_goods.keys():
        if len(by_goods[key]) == len(web_goods[key]) == 1:
            a,b = by_goods[key][0], web_goods[key][0]
            if not b[2] and not b[3] and not a[3] and a[4]==b[4]:
                goods.append((observed[a],lines[b]))
    paired = len(strict) + len(goods)
    return dict(api_lines=len(observed),variant=_amount_counts(strict),goods_only=_amount_counts(goods),
                web_unpaired=len(lines)-paired,api_unpaired=len(observed)-paired,
                sell_quoted_differences=sell_differences,cost_source_flags=source_flags,
                positive_cost_prices=costs,zero_tax_rates=rates_zero,zero_tax_fees=fees_zero)


def audit(web: Path, headers: Path, details: Path | None=None) -> dict:
    """Return only bounded counters, or reject ambiguous/untrusted input without printing any identifiers."""
    try:
        rows = _file(Path(web))['quotes']
        _require(type(rows) is list and 0 < len(rows) <= 50000)
        local, lines = {}, {}
        for row in rows:
            _require(row['状态']=='已生效' and row['货品状态']=='未修改')
            no = _text(row['客户报价单号'],code=True)
            terms = _terms(row['客户编号'],row['销售渠道'],row['有效时间（起）'],row['有效时间（止）'],row['作废时间'])
            _require(local.setdefault(no,terms)==terms)
            item = _line(no,row['货品编号'],row['规格'],row['货品条码'],row['单位'])
            _require(item not in lines)
            lines[item] = _price(row['报价'])
        ids, remote, modes = {}, {}, {}
        for row in _response(Path(headers)):
            key, no, terms = _api_header(row)
            _require(key not in ids and no not in remote)
            ids[key], remote[no] = no, terms
            modes[no] = row.get('quotationModeExplain')
        common = remote.keys() & local.keys()
        matched = {n: remote[n] for n in common if remote[n] == local[n]}
        dated = {n for n in matched if matched[n][2]}
        dated_sku = {n for n in dated if modes[n]=='按规格报价'}
        report = dict(web_sheets=len(local),api_sheets=len(remote),web_lines=len(lines),
                      header_matches=len(matched),header_differences=len(common)-len(matched),
                      web_only=len(local)-len(common),api_only=len(remote)-len(common),
                      distinct_clients=len({v[0] for v in matched.values()}),
                      missing_start=len(matched)-len(dated),dated_variant_sheets=len(dated_sku),
                      dated_variant_lines=sum(k[0] in dated_sku for k in lines),
                      missing_start_lines=sum(k[0] in matched and k[0] not in dated for k in lines),
                      web_unverified_prices=sum(v is None for v in lines.values()),
                      detail_counts=None,complete_coverage_verified=False,approval_authorized=False)
        if details is not None:
            report['detail_counts'] = _details(Path(details), ids, matched, modes, lines)
        return report
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,RecursionError,OverflowError):
        raise ValueError('报价来源不完整、字段冲突、权限受限或文件无效，未作确认') from None


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description='只读比对本机报价文件，仅统计所给记录，不确认核价或送审')
    cli.add_argument('web',type=Path)
    cli.add_argument('headers',type=Path)
    cli.add_argument('details',type=Path,nargs='?')
    try:
        print(json.dumps(audit(**vars(cli.parse_args())),ensure_ascii=False,indent=2))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
