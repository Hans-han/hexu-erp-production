"""Reconcile a customer-approved sales price sheet to a read-only Jackyun snapshot."""
import base64
from collections import Counter, defaultdict
from contextlib import closing
import csv
import os
from pathlib import Path
import re
import sqlite3
import zipfile
import zlib
from xml.etree import ElementTree as ET

import invoice_import
import invoice_need
import order_snapshot
import sales_batch
import sales_review

HEADER = ('订单号','SKU','下游客户','品牌','销售平台','数量','供货单价（元）','对下单价（元）','商品行 ID','原单签名')
PAIR_HEADER = HEADER + ('网店订单号',)
DIMENSIONS = ('client','brand','platform')


def _values(data):
    content=data.get('content')
    fmt=data.get('format')
    if not isinstance(content,str) or len(content)>invoice_import.MAX_BYTES*4//3 or fmt not in ('xlsx','csv'):
        raise ValueError('请上传不超过 3 MB 的 Excel 或 CSV 价表')
    try:
        raw=base64.b64decode(content,validate=True)
        rows=invoice_import._csv_rows(raw) if fmt=='csv' else invoice_import._xlsx_rows(raw,pricing=True)
        header=None
        result=[]
        for pos,cells in rows:
            if not any(cells.values()):
                continue
            if any(not isinstance(v,str) or len(v)>120 or not v.isprintable() for v in cells.values()):
                raise ValueError(f'第 {pos} 行请勿使用公式、换行、超长数字或超过 120 字的内容')
            if max(cells)>=len(PAIR_HEADER):
                raise ValueError('请使用核价模板，不要增加列')
            row=tuple(cells.get(i,'').strip() for i in range(len(PAIR_HEADER)))
            if header is None:
                header=row
                if row not in (PAIR_HEADER,HEADER+('',),HEADER[:8]+('','','')):
                    raise ValueError('请使用核价模板表头，保留商品行 ID、原单签名和网店订单号')
                continue
            if len(result)>=order_snapshot.PAGE_SIZE:
                raise ValueError('每份价表最多核对 50 行')
            if any(row[i] and not header[i] for i in range(8,len(row))):
                raise ValueError('请保留商品行 ID、签名和网店订单号的列名')
            result.append((pos,row if header==PAIR_HEADER else row[:-1]+(None,)))
    except (csv.Error,zipfile.BadZipFile,ET.ParseError,KeyError,RuntimeError,zlib.error,OSError,EOFError,LookupError):
        raise ValueError('文件无法读取，请另存为 XLSX 或 CSV') from None
    if not result:
        raise ValueError('价表没有商品行')
    return result


def _targets(entries):
    """Resolve across pages. Bare order and SKU may only select one exact source line."""
    path=Path(os.getenv('ERP_JKY_ORDERS_FILE') or '')
    if not path.is_file() or path.is_symlink():
        raise ValueError('销售快照缺失，请同步后核对')
    targets={}
    numbers=list({row[0] for _,row in entries})
    pairs={row[:2] for _,row in entries}
    try:
        with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
            src.execute('PRAGMA trusted_schema=OFF')
            marks=','.join('?' for _ in numbers)
            for order,sku,key in src.execute(f'SELECT order_no,sku,line_id FROM lines WHERE order_no IN ({marks})',numbers):
                pair=order,sku
                if pair in pairs:
                    targets[pair]=None if pair in targets else key
    except sqlite3.Error:
        raise ValueError('销售快照暂不可用，请刷新后再试') from None
    return targets


def _price(value):
    if not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,2})?',value):
        return None
    yuan,_,fraction=value.partition('.')
    return int(yuan)*100+int(fraction.ljust(2,'0'))


def verify(row,item,n,confirmation):
    if (type(item['qty'])!=int or any(item[k]!=row[k] for k in ('order_no','sku','qty'))):
        raise ValueError(f'第 {n} 行订单号、SKU 或数量与原单不一致')
    if any(not isinstance(item[k],str) or re.match(r"^['’]?[=+@＝＋＠]",item[k].strip()) for k in DIMENSIONS):
        raise ValueError(f'第 {n} 行客户、品牌、平台须为纯文本')
    if type(item['sale'])!=int or type(item['supply'])!=int:
        raise ValueError('单价须为整数分')
    if (row['sale_cents']!=item['sale']*row['qty'] or not min(item['supply'],item['sale'])) and confirmation is not True:
        raise ValueError('存在零价、原单销售额缺失或金额差异，请核实依据并明确确认')


def _preview(db,entries):
    import sales_desk as desk
    targets=_targets(entries)
    keys=[row[8] or targets.get(row[:2]) for _,row in entries]
    counts=Counter(keys)
    sources=desk._sources([k for k in counts if k])
    live_rows=[s['row'] for s in sources.values()]
    if live_rows:
        shops=defaultdict(set)
        clients,brands,existing,_,sources,reviewed=sales_batch._matches(db,live_rows,shops=shops)
        evidence = sales_review.Evidence()
        evidence.inspect(db,live_rows)
    cutoff=db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    output=[]
    orders,products=defaultdict(set),defaultdict(set)
    for key,(pos,values) in zip(keys,entries):
        order,sku,client,brand,platform,qty,supply,sale,identity,fingerprint,web=values
        item=dict(order_no=order,sku=sku,client=client,brand=brand,platform=platform,
                  qty=int(qty) if re.fullmatch(r'[0-9]{1,9}',qty) else None,
                  supply=_price(supply),sale=_price(sale))
        reasons=[]
        record=dict(pos=pos,values=item,issues=reasons,registered=False,variance=False)
        output.append(record)
        if not all((order,sku,client,brand,platform)):
            reasons.append('缺订单号、SKU、客户、品牌或平台')
        if bool(identity)!=bool(fingerprint):
            reasons.append('商品行 ID 与原单签名须成对保留')
        if item['sale'] is None or item['supply'] is None:
            reasons.append('缺单价或金额格式有误，最多两位小数')
        if not identity and (order,sku) in targets and not key:
            reasons.append('同一订单有多行同 SKU，请使用完整模板')
            continue
        if key not in sources:
            reasons.append('未找到原单，请核对订单号、SKU 和前导零')
            continue
        current=sources[key]
        row=current['row']
        saved=existing.get(key)
        record['web_order_no']=row.get('web_order_no','')
        if web is not None and web!=record['web_order_no']:
            reasons.append('网店订单号与原单不符')
        if counts[key]>1:
            reasons.append('重复商品行')
        # New templates bind all prefilled fields. Older sheets only carried the
        # order/amount signature and continue through the same manual review.
        terms=invoice_need.agreement(db,row)
        signature=invoice_need.signed(sales_batch._signature(row,clients,brands,shops),terms)
        if terms and (invoice_need.agreement_block(terms) or client!=terms['client'] or item['sale']!=terms['price_cents']):
            reasons.append(invoice_need.CHECK)
        if fingerprint and fingerprint!=signature and (terms or fingerprint!=current['signature']):
            reasons.append('导出后原单已变化')
        if any(row[k]!=item[k] for k in ('order_no','sku','qty')):
            reasons.append('订单号、SKU 或数量不符')
        if any(re.match(r"^['’]?[=+@＝＋＠]",v) for v in (client,brand,platform)):
            reasons.append('归属信息不接受公式')
        if saved:
            registered=desk._load(db,key)
            issue=desk._hold(registered,current)
            if any(saved[k]!=item[k] for k in (*DIMENSIONS,'sku','supply','sale')):
                reasons.append('与已核归属或价格不符，禁止覆盖')
        else:
            issue=sales_batch._block(row,current['stale'],cutoff)
            issue=issue or sales_batch._assignment_block(row,reviewed.get(key),clients[sales_batch.customer_key(row)],
                                                         brands[(row['sku'],row['goods_name'])])
            issue=issue or sales_batch.price_block(row,item,reviewed.get(key))
            issue=issue or '、'.join(evidence.problems(row,item['supply'],item['brand']))
        if issue:
            reasons.append(issue)
        import sales_pricing
        contract, problems = sales_pricing.contract_check(db,client,sku,row['ordered_at'][:10],item['supply'],item['sale'])
        record['contract'] = contract
        if not saved:
            reasons.extend(problems)
        rule=desk._match(db,client,sku,row['ordered_at'][:10])
        if rule and any(rule[k]!=item[k] for k in ('supply','sale')):
            reasons.append('与适用客户价目不符')
        delta=None
        if item['sale'] is not None and item['supply'] is not None:
            if max(item['sale'],item['supply'])*row['qty']>desk.LIMIT:
                reasons.append('金额超限')
            elif row['sale_cents'] is not None:
                delta=item['sale']*row['qty']-row['sale_cents']
        record.update(registered=bool(saved),saved=saved,name=row['goods_name'],qty=row['qty'],
                      amount=row['sale_cents'],delta=delta,variance=delta!=0 or not item['sale'] or not item['supply'],
                      rule=rule and {k:rule[k] for k in ('starts','supply','sale')})
        party=sales_batch.customer_key(row)
        goods=(row['sku'],row['goods_name'])
        orders[party].update(clients[party])
        products[goods].update(brands[goods])
        orders[party].add((client,platform))
        products[goods].add(brand)
        record['match']=(party,goods)
        item.update(line_id=key,signature=signature)
    for record in output:
        if 'match' in record:
            party,goods=record.pop('match')
            if len(orders[party])>1 or len(products[goods])>1:
                record['issues'].append('同一订单客户、平台或同一商品品牌冲突')
    return output


def review(db,data,version):
    if data['action']=='price_sheet_template':
        import jobs
        rows=sales_batch.read(db,data)['snapshot']['rows']
        def values(row):
            hint=row.get('suggestion')
            line=row['registered'] or hint or row
            prices=row['registered'] or (hint if hint and not hint['conflicts'] else {})
            return [row['order_no'],row['sku'],*[line[k] for k in DIMENSIONS],str(row['qty']),
                    *[f"{prices[k]//100}.{prices[k]%100:02d}" if prices.get(k) is not None else ''
                      for k in ('supply','sale')],
                    row['line_id'],row['signature'],row.get('web_order_no','')]
        return dict(content=base64.b64encode(jobs.xlsx(PAIR_HEADER,map(values,rows))).decode('ascii'))
    return dict(version=version,items=_preview(db,_values(data)))
