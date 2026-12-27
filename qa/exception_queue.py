"""Read-only exception workbench. Only the local admin gateway mounts this route.

Groups are navigation aids, never price rules. Never infer a customer ID,
a settlement party, a unit price or approval from a common display name.
"""
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock

from qa import distribution_sources as ds, real_finance_evidence as ev

LOCK=Lock()
SIZE=10
KINDS=('customer','quote','refund','purchase','zero','paired')
GAPS={'customer':'customer_missing','quote':'no_offer','zero':'zero_amount'}


def _sign(path):
    extra=[]
    for name in (ds.FILE,ds.PARTIES,'paired-documents.json','paired-checks.json'):
        item=path.with_name(name)
        extra.append(ds._fingerprint(item) if os.path.lexists(item) else None)
    return ev._bound(path),tuple(extra),ds._inputs(path) if extra[0] else None


def _group(kind,r):
    if kind=='customer' and r['shop']:
        # Different transaction types or conflicting codes must be examined separately.
        return (r['shop'],r['client_code'])
    if kind=='quote' and r['client_code'] and r['sku'] and r['shop'] and r['unit']:
        return tuple(r[k] for k in ('shop','client_code','sku','spec','unit','barcode','goods_name'))
    return (r['order_no'],r['web_order_no']) if r['order_no'] and r['web_order_no'] else (r['line_id'],)


def _cards(kind,items):
    groups=defaultdict(list)
    for row in items:
        groups[_group(kind,row)].append(row)
    result=[]
    for key,lines in groups.items():
        gid=sha256(json.dumps([kind,key],ensure_ascii=False).encode()).hexdigest()
        result.append((gid,lines))
    return sorted(result,key=lambda item:(-len(item[1]),item[0]))


def _project(row,party,shop):
    r={k:row[k] for k in ev._RECEIPT_COLUMNS}
    r.update(shop=shop,**{k:party.get(k) or '' for k in
              ('client_code','channel','account','order_type','unit','barcode')})
    r['customer_name']=party.get('export_client') or ''
    r['entity']=party.get('export_entity') or ''
    r['_term']=ev._fold('\n'.join(str(v) for k,v in r.items() if k not in ('line_id','shop') and v))
    return r


@lru_cache(maxsize=1)
def _build(path,signature):
    stamp=signature[0]
    start,end,coverage,doc,rows,_=ev._order_window(path)
    parties,shops=ds._index(path)
    if doc.get('evidence')=='invalid' or doc.get('quote_evidence')=='invalid':
        raise ValueError('please refresh sources')
    byline={k:shop for shop,keys in shops.items() for k in keys}
    entries={k:_project(row,parties.get(k,{}),byline.get(k,'')) for k,row in rows.items()}
    available={}
    gap_ids=ev.review.read(path,start,end,gaps=True)
    for kind,label in GAPS.items():
        if kind!='zero' and doc['quote_evidence'] not in ('web','api'):
            continue
        ids=gap_ids[label]
        if len(set(ids))!=len(ids) or len(ids)!=doc[ev._SALES_GAPS[label][0]]:
            raise ValueError('inconsistent order totals')
        available[kind]=[entries[k] for k in ids]
    with ev._RECEIPT_LOCK:
        info,buckets=ev._receipt_index(path,stamp)
    if info['state']=='ready':
        for kind,types in (('purchase',('ambiguous','conflicts','unmatched')),('paired',('corroborated',))):
            available[kind]=[dict(entries[item['line_id']],reason=item['reason'])
                             for t in types for _,item in buckets[t]]
    if ev.book.invoice_web_screen.FILE in dict(stamp[1]):
        refunds=ev.book._refs(ev.book._signature(path)).refunds
        available['refund']=[r for k,r in entries.items() if k in refunds]
    groups={kind:_cards(kind,items) for kind,items in available.items()}
    stats={k:dict(groups=len(groups[k]),lines=len(v),orders=len({r['order_no'] for r in v}))
           for k,v in available.items()}
    stats['names']=sum(bool(r['customer_name']) for r in entries.values()) if signature[1][1] else None
    stats['entities']=sum(bool(r['entity']) for r in entries.values()) if signature[1][1] else None
    stats['shop_lines']=sum(bool(r['shop']) for r in entries.values()) if parties else None
    stats['missing_named']=sum(bool(r['customer_name']) for r in available.get('customer',[])) if signature[1][1] else None
    return dict(start=start,end=end,coverage_end=coverage['coverage_end'],stats=stats,lines=len(entries)),groups


@lru_cache(maxsize=1)
def _paired(path,stamp):
    from qa import paired_checks
    return paired_checks.inspect(path,_build(path,stamp)[1]['paired'])


def _page(groups,term,offset,group):
    if group:
        lines=next((v for gid,v in groups if gid==group),None)
        if lines is None:
            raise ValueError('stale group')
        result=[{k:v for k,v in r.items() if k!='_term'} for r in lines if term in r['_term']]
        return len(result),result[offset:offset+SIZE]
    result=[]
    for gid,lines in groups:
        selected=[r for r in lines if term in r['_term']] if term else lines
        if not selected:
            continue
        result.append((gid,selected))
    cards=[]
    for gid,items in result[offset:offset+SIZE]:
        first=items[0]
        card={k:first[k] if all(x[k]==first[k] for x in items) else ''
              for k in ('shop','account','channel','order_type','customer_name','client_code',
                        'entity','goods_name','sku','unit','spec','order_no','web_order_no')}
        if len(items)==1 and 'diagnosis' in first:
            card['diagnosis']=first['diagnosis']
        cards.append(dict(card,group=gid,lines=len(items),orders=len({r['order_no'] for r in items}),
                          skus=len({r['sku'] for r in items if r['sku']}),reason=first.get('reason','')))
    return len(result),cards


def report(root,source,args):
    path=Path(source).absolute()
    if path.parent!=Path(root).absolute() or set(args)-{'kind','offset','q','group'}:
        raise ValueError('核对范围无效')
    kind=args.get('kind','customer')
    term=args.get('q','')
    group=args.get('group','')
    offset=args.get('offset','0')
    if (kind not in KINDS or not re.fullmatch(r'(0|[1-9][0-9]{0,4}0)',offset)
        or not re.fullmatch(r'(?:[0-9a-f]{64})?',group) or len(term)>90 or not term.isprintable()):
        raise ValueError('请检查筛选条件')
    try:
        stamp=_sign(path)
        with ev.local_stats._ledger() as db:
            ev.require(db is not None and db.execute('PRAGMA query_only').fetchone()==(1,)
                and db.execute('PRAGMA database_list').fetchone()[2]==str(stamp[0][0][0]),'ledger mismatch')
            version=db.execute('PRAGMA data_version').fetchone()
            ev.require(db.execute("SELECT value FROM erp_settings WHERE key='local_jky_ledger'").fetchone()
                ==('acceptance-v1',),'not an acceptance ledger')
            with LOCK:
                meta,groups=_build(path,stamp)
                if kind=='paired' and groups.get(kind) and stamp[1][0] and stamp[1][2]:
                    from qa import paired_checks
                    paired,summary=paired_checks.decorate(db,groups[kind],_paired(path,stamp))
                    meta=dict(meta,reconcile=summary)
                    groups=dict(groups,paired=paired)
            db.rollback()
            ev.require(version==db.execute('PRAGMA data_version').fetchone(),'ledger changed')
        if kind not in groups:
            out=dict(meta,state='missing',kind=kind)
        else:
            n,rows=_page(groups[kind],ev._fold(term.strip()),int(offset),group)
            out=dict(meta,state='ready',kind=kind,offset=int(offset),total=n,rows=rows,group=group)
        if stamp!=_sign(path):
            raise ValueError('changed')
        return out
    except (ValueError,TypeError,KeyError,OSError,IndexError,AttributeError,sqlite3.Error,ArithmeticError,RecursionError):
        return dict(state='unavailable')
