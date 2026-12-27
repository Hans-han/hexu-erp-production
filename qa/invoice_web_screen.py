"""Screen private Jackyun exports in the local acceptance workspace.

This is a warning list, never a source of positive clearance. Web refunds
lack the shop identifier, ERP order number and platform child order number.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
from zipfile import ZipFile

import order_snapshot as snap
from jky_local_catalog import store
from qa import local_wms, sales_clients
from sales_evidence import COMPLETED_STATUS

FILE = 'invoice-web-screen.json'
AFTER = '网店售后单号 网店订单号 销售渠道 处理状态 退款状态 退款金额 退款申请时间 网店规格编码 数量 金额'.split()
QUOTES = '客户报价单号 客户编号 销售渠道 有效时间（起） 有效时间（止） 作废时间 状态 货品状态 货品编号 货品条码 规格 单位 报价'.split()


def _integer(s, factor=1):
    try:
        x = Decimal(s)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('售后数量或金额无法识别') from None
    if not x.is_finite() or not 0 <= x <= 10**10 or len(x.as_tuple().digits)>18:
        raise ValueError('售后数量或金额异常')
    x *= factor
    if x != x.to_integral_value():
        raise ValueError('售后数量或金额精度异常')
    return int(x)


def _cases(rows):
    # Refund total is a HEADER value repeated for each item in a merged export.
    cases = {}
    for r in rows:
        ref = r['销售渠道'], r['网店售后单号']
        if not all(ref) or not r['网店订单号'] or not r['退款状态']:
            raise ValueError('售后数据缺少关联信息')
        head = (r['网店订单号'], r['退款状态'], _integer(r['退款金额'], 100),
                r['处理状态'], str(snap.date_time(r['退款申请时间'])))
        prior, lines = cases.setdefault(ref, (head, []))
        if head != prior:
            raise ValueError('同一渠道售后单存在冲突，停止导入')
        lines.append((r['网店规格编码'], _integer(r['数量']), _integer(r['金额'], 100)))
    return cases


def _candidates(rows, orders, cases):
    by_order, by_spec = defaultdict(list), defaultdict(list)
    for row in rows:
        web = row['web_order_no']
        if row['trade_sku'] and row['trade_sku']==row['barcode']:
            # Count even cancelled, split and out-of-period lines for uniqueness.
            by_spec[web, row['trade_sku'], row['qty'], row['sale_cents']].append(row['line_id'])
        if row['status']!=COMPLETED_STATUS or row['gift']!=0:
            continue
        linked = orders.get((row['order_no'],web,row['sku'],row['spec'],row['qty']), [])
        if (len(linked)!=1 or linked[0]['订单状态']!='已完成'
                or _integer(linked[0]['单价'],100)!=row['source_sale_unit_cents']):
            continue
        by_order[web,linked[0]['销售渠道']].append(row)
    matches = []
    for (channel,_), ((web,state,cents,stage,when),items) in cases.items():
        hits = sorted({r['line_id'] for r in by_order[web,channel] if r['ordered_at'] and r['ordered_at']<=when})
        if not hits:
            continue
        choice = None
        if len(items)==1 and items[0][0]:
            exact = by_spec[(web,)+items[0]]
            if len(exact)==1 and exact[0] in hits:
                choice=exact[0]
        result = {'退款成功':'success','退款关闭':'closed'}.get(state,'other')
        matches.append(dict(lines=hits, exact=choice, state=result,
                            pending=stage=='待转入审核', cents=cents if result=='success' else 0))
    return matches


def _project(doc, rows):
    scoped = {r['line_id']:r for r in rows}
    affected, paid, precise, examples = set(), set(), set(), {}
    totals = Counter(success=0,closed=0,other=0,amount=0,unique=0,unique_paid=0,
                     unique_amount=0,pending=0,pending_amount=0)
    for case in doc['matches']:
        hits = scoped.keys() & set(case['lines'])
        if not hits:
            continue
        state, cents = case['state'], case['cents']
        if state not in ('success','closed','other') or type(cents)!=int or not 0<=cents<=10**12:
            raise ValueError('售后档案金额或状态无效')
        totals[state]+=1
        affected.update(hits)
        if state=='success':
            totals['amount']+=cents
            paid.update(hits)
            if case['pending']:
                totals['pending']+=1
                totals['pending_amount']+=cents
        choice = case['exact']
        if choice in hits:
            precise.add(choice)
            totals['unique']+=1
            if state=='success':
                totals['unique_paid']+=1
                totals['unique_amount']+=cents
        # Show one lead per affected order line. Never allocate a header refund by row.
        for key in hits:
            rank = (state=='success', state=='other', key==choice)
            if key not in examples or rank>examples[key]:
                examples[key]=rank
    def details(key):
        success,other,exact=examples[key]
        label='退款成功' if success else '状态待查' if other else '退款关闭'
        return dict(line_id=key,order_no=scoped[key]['order_no'],goods_name=scoped[key]['goods_name'],
                    reason=label+(' · 规格相符' if exact else ' · 主单候选'))
    ordered=sorted(examples,key=lambda k:(examples[k],scoped[k]['ordered_at'],k),reverse=True)
    return dict(totals, orders=len({scoped[k]['order_no'] for k in affected}),
                success_orders=len({scoped[k]['order_no'] for k in paid}),
                lines=len(affected), exact_lines=len(precise), samples=[details(k) for k in ordered[:50]],
                **{k:doc[k] for k in ('loaded_at','cases','details','active','pending_quotes','active_rows')})


def _bound(path):
    return [list(local_wms._private_file(p)[1:]) for p in (path,path.with_name('quote-web.json'))]


def screen(path, rows, stamp):
    if stamp is None:
        return None
    try:
        if not stamp or stamp[3]>16_000_000 or local_wms._private_file(path.with_name(FILE))!=stamp:
            raise ValueError
        with open(stamp[0], 'rb', opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as fh:
            doc=json.load(fh)
        if doc['version']!=1 or doc['bound']!=_bound(path) or len(doc['matches'])>50000:
            raise ValueError
        result=_project(doc,rows)
        if 'order_through' in doc:
            through=snap.checked_until(doc['order_through'])[:10]
            result['order_through']=through
            if rows and not any(r['ordered_at'][:10]<=through for r in rows):
                return {'unavailable':True,'order_through':through}
        return result
    except (OSError,ValueError,KeyError,TypeError,RecursionError):
        return {'unavailable':True}


def _original(file):
    if file.is_symlink() or not file.is_file() or file.stat().st_size>32_000_000:
        raise ValueError('请选择吉客云原始导出文件')
    with ZipFile(file) as book:
        if sum(x.file_size for x in book.infolist())>128_000_000:
            raise ValueError('导出表过大，请分期处理')


def collect(path, quote_file, refund_file, sheets, expected):
    from qa.quote_export import read
    if os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or os.getenv('ERP_FULL_SUITE')=='1':
        raise ValueError('仅限本机验收目录')
    path=local_wms._identity(path)[0]
    bound=_bound(path)
    for file in (quote_file,refund_file):
        _original(file)
    quotes=list(read(quote_file,QUOTES))
    active=[r for r in quotes if r['状态']=='已生效' and not r['作废时间']]
    if (not active or len({r['客户报价单号'] for r in quotes})!=sheets
            or list(read(quote_file,['阶梯报价'],2))):
        raise ValueError('报价份数不符、缺生效报价或存在阶梯价')
    old=json.loads(path.with_name('quote-web.json').read_text())['quotes']
    def signature(items):
        return Counter(tuple(r[k] for k in QUOTES) for r in items)
    if signature(active)!=signature(old):
        raise ValueError('生效报价已变化，请先刷新本地报价和销售明细，未覆盖旧档案')
    cases=_cases(read(refund_file,AFTER))
    if not cases or len(cases)!=expected:
        raise ValueError('售后单量与查询结果不符')
    data=_warnings(path,bound,quotes,active,cases)
    store(path.parent,FILE,data)
    return {k:v for k,v in data.items() if k not in ('matches','bound')}


def _warnings(path,bound,quotes,active,cases):
    """Build refund warnings against the exact private file pair, without publishing."""
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        cols=snap.line_columns(db.execute('SELECT format FROM snapshot').fetchone()[0])
        # One pass across the full history, with a bounded set of identifiers.
        keys=sorted({head[0] for head,_ in cases.values()})
        rows=[r for r in db.execute(f"""SELECT line_id,order_no,web_order_no,ordered_at,status,gift,
            sku,spec,qty,sale_cents,barcode,trade_sku,source_sale_unit_cents FROM (SELECT {cols} FROM lines)
            WHERE web_order_no IN (SELECT value FROM json_each(?))""",(json.dumps(keys),))]
    orders,_=sales_clients.source(path,rows)
    data=dict(version=1,bound=bound,loaded_at=str(snap._now()),cases=len(cases),
              details=sum(len(v[1]) for v in cases.values()),active=len({r['客户报价单号'] for r in active}),
              pending_quotes=len({r['客户报价单号'] for r in quotes if r['状态']=='待审核'}),
              active_rows=len(active),matches=_candidates(rows,orders,cases))
    if _bound(path)!=bound:
        raise ValueError('校对期间原单或报价发生变化，请重试')
    return data


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('orders','quotes','after'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--sheets',type=int,required=True)
    parser.add_argument('--cases',type=int,required=True)
    args=parser.parse_args()
    print(collect(args.orders,args.quotes,args.after,args.sheets,args.cases))
