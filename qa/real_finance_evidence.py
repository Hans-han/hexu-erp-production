"""Local original-document checks. No application writes or access to remote APIs.

report() and worklist() are separate projections behind the local administrator gateway.
The disposable CLI uses _scan(...,trial=True) to obtain exact private joins.
"""
from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock
from types import SimpleNamespace
import unicodedata

import jky_goods_brand
import order_snapshot as snap
import purchase_flow_evidence as flow
import sales_desk as desk
import sales_pricing
import source_calibration as calibration
from qa import auto_purchases
from qa import (order_finance_hints, customer_price_book as book, invoice_source_review as review, supplier_catalog, pending_receipts,
                invoice_web_screen as screen, local_jky_finance as fin, local_match,
                local_platform_after as after, local_stats, local_wms, order_actions, sales_clients, sendable_review)
from sales_evidence import COMPLETED_STATUS

# The sample reader stays on the developer's Mac. The normal finance reports
# and receipt follow-up must work in a clean checkout without this extension.
try:
    import qa.receipt_observations as receipt_observations
except ModuleNotFoundError as exc:
    if exc.name != 'qa.receipt_observations':
        raise
    receipt_observations = None

try:
    import qa.verified_channels as verified_channels
except ModuleNotFoundError as exc:
    if exc.name != 'qa.verified_channels':
        raise
    verified_channels = None


def require(ok, message):
    if not ok:
        raise ValueError(message)


ORIGINALS = 'finance-originals.json'
FORMAT = 'jackyun.finance-originals.v1'
CATALOG = 'catalog-oms.customerQuotation.query.json'
SUPPLIER = 'supplier-quotes.json'
SUPPLIER_FORMAT = 'jackyun.supplier-quotes.v1'
INPUTS = (order_finance_hints.FILE,'quote-web.json', jky_goods_brand.FILE, 'stock.json', 'prices.json',
          screen.FILE, after.FILE, fin.HISTORY, fin.LINKS, fin.SETTLEMENTS,
          'order_audit.json', auto_purchases.FILE, flow.NAME, ORIGINALS, CATALOG, SUPPLIER, supplier_catalog.FILE, pending_receipts.FILE)
if receipt_observations is not None:
    INPUTS += (receipt_observations.FILE,receipt_observations.RECHECK)
if verified_channels is not None:
    INPUTS += (verified_channels.FILE,)
IDENTITY = ('line_id', 'order_no', 'web_order_no', 'web_sub_order_no', 'ordered_at',
            'sku', 'barcode', 'spec', 'unit', 'qty', 'sale_cents')


def _json(file):
    expected=local_wms._private_file(file)
    require(expected[3] <= 16_000_000, 'evidence file too large')
    with open(file,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW|os.O_NONBLOCK)) as fp:
        require(flow._stamp(os.fstat(fp.fileno()))==expected[1:],'evidence replaced')
        raw=fp.read(expected[3]+1)
        require(len(raw)==expected[3] and flow._stamp(os.fstat(fp.fileno()))==expected[1:],
                'evidence changed')
    return json.loads(raw, object_pairs_hook=after._uniq)


def _inventory(source):
    return {name: local_wms._private_file(source.with_name(name))
            for name in (source.name, *INPUTS) if os.path.lexists(source.with_name(name))}


def _originals(folder):
    file = folder / ORIGINALS
    if not file.exists():
        return {}
    data = _json(file)
    require(data['format']==FORMAT and type(data['rows']) is list and len(data['rows'])<=50000,
            'invalid finance projection')
    result = {}
    for entry in data['rows']:
        key=entry['line_id']
        require(key not in result and set(entry)=={*IDENTITY,'client_code','channel','request','incoming'},
                'ambiguous finance projection')
        result[key]=entry
    return result


def _quote(item,refs,catalog):
    if not item or not item['channel'] or item['warning']:
        return None
    hits=set()
    for offers, via in ((refs.quotes,item['channel']),(refs.api,item['api_channel']),(catalog,item['api_channel'])):
        choices=offers.get((item['client'],item['sku']),())
        if not choices:
            continue
        candidate,reason=sales_clients.offer_decision(choices,item,via,item['ordered_at'])
        if candidate:
            if not book._id(candidate['sheet']) or candidate['cents']!=item['sale']:
                return None
            hits.add(candidate['sheet'])
        elif reason.endswith('需人工确认'):
            return None
    return next(iter(hits)) if len(hits)==1 else None


def _supplier_stats(folder,rows,refs,*,groups=None,covered=None):
    """Product coverage only. Never return a price or supply an allocation.

    An undated sheet is at most a product reference, even after its audit.
    Only fill missing identity fields from a unique inventory variant.
    """
    keys=('quotes','quote_lines','quote_covered','quote_direct','quote_restored','quote_warnings',
          'quote_ambiguous','quote_excluded','quote_undated')
    file=folder/SUPPLIER
    if not file.exists():
        return {'supplier_'+key:None for key in keys}
    doc=_json(file)
    require(doc['format']==SUPPLIER_FORMAT and doc['source']=='吉客云网页供应商报价单只读核对'
            and date.fromisoformat(doc['observed_day'])<=snap._now().date()
            and type(doc['sheets']) is list and len(doc['sheets'])<=5000,'supplier source')
    counts=Counter(dict.fromkeys(keys,0))
    rejected={r['报价单号'] for r in doc['excluded'] if r['状态']=='作废'}
    require(len(rejected)==len(doc['excluded']),'conflicting supplier exclusions')
    counts['quote_excluded']=len(rejected)
    seen=set()
    index=defaultdict(list)
    for sheet in doc['sheets']:
        code=sheet['报价单号']
        require(book._id(code) and code not in seen,'duplicate supplier sheet')
        seen.add(code)
        if code in rejected or sheet['状态']!='已审核' or sheet['报价类型']!='货品报价' or sheet['币种']!='人民币':
            counts['quote_excluded']+=int(code not in rejected)
            continue
        require(all(book._id(sheet[k]) for k in ('供应商编号','供应商','结算公司'))
                and type(sheet['明细']) is list and sheet['明细'],'incomplete supplier header')
        audited=snap.date_time(sheet['审核时间'])
        start,end=sheet['有效起始时间'],sheet['有效截止时间']
        require(snap.date_time(sheet['报价时间'])<=audited and str(audited.date())<=doc['observed_day']
                and (not start or snap.date_time(start)) and (not end or snap.date_time(end))
                and (not start or not end or start<end),'supplier dates')
        counts['quotes']+=1
        counts['quote_undated']+=int(not start and not end)
        for item in sheet['明细']:
            identity=tuple(item[k] for k in ('货品编号','货品名称','规格','条码','单位'))
            qty,price,total=(Decimal(item[k]) for k in ('数量','供应商报价(含税)','含税金额'))
            require(all(book._id(k) for k in identity)
                    and all(v.is_finite() and 0<v<=10**10 for v in (qty,price,total))
                    and qty*price==total,'supplier line amount or identity')
            index[identity].append((max(start,str(audited)),end,price))
            counts['quote_lines']+=1
    variants=defaultdict(list)
    for (sku,name,spec,barcode,sku_id),units in refs.units.items():
        if barcode and sku_id:
            variants[sku,name,spec].append((barcode,units))
    totals=defaultdict(Counter)
    for row in rows.values():
        if row['gift']!=0 or row.get('combo_role') or row.get('combo_sku'):
            continue
        key=row['sku'],row['goods_name'],row['spec']
        barcode,unit=row['barcode'],row['unit']
        direct=bool(barcode and unit)
        if not direct:
            choices=[v for v in variants.get(key,()) if not barcode or v[0]==barcode]
            if len(choices)!=1 or len(choices[0][1])!=1 or unit and unit not in choices[0][1]:
                continue
            barcode=choices[0][0]
            unit=next(iter(choices[0][1]))
        matches=[price for a,b,price in index.get((*key,barcode,unit),())
                 if a<=row['ordered_at'] and (not b or row['ordered_at']<b)]
        if len(matches)!=1:
            counts['quote_ambiguous']+=int(len(matches)>1)
            continue
        counts['quote_covered']+=1
        if covered is not None:
            covered.add(row['line_id'])
        counts['quote_direct' if direct else 'quote_restored']+=1
        issues=sales_pricing.source_issues(row)
        counts['quote_warnings']+=int(bool(issues))
        if groups is not None:
            stats=totals[(*key,unit,matches[0])]
            stats['total']+=1
            stats['warning']+=int(bool(issues))
            stats.update(issues)
    if groups is not None:
        # Bounded, local admin only. No client, order identifiers, or raw documents.
        for (sku,name,spec,unit,price),stats in sorted(totals.items(),key=lambda kv:-kv[1]['total'])[:30]:
            groups.append(dict(sku=sku,name=name,spec=spec,unit=unit,reference=str(price),
                               lines=stats.pop('total'),warnings=stats.pop('warning'),issues=dict(stats)))
    return {'supplier_'+key:counts[key] for key in keys}


def _purchase(row,audits,counts):
    raw=audits.get(row['line_id'])
    if (not raw or not calibration._matched(row,raw) or raw.get('amount_checked') is not True
            or raw.get('status')!='已完成'
            or raw.get('web_order_no')!=row['web_order_no'] or raw.get('sub_no')!=row['web_sub_order_no']
            or not row['web_sub_order_no'] or raw.get('goods_name')!=row['goods_name']
            or not raw.get('sale') or Decimal(raw['sale'])*100!=row['source_sale_unit_cents']
            or not raw.get('total') or Decimal(raw['total'])*100!=row['sale_cents']):
        return None
    link,state=calibration._purchase(row,raw,raw)
    if (state!='verified' or counts[tuple(link[k] for k in flow.PURCHASE)]!=1
            or Decimal(link['unit_price'])*100!=calibration._cost(link['unit_price'])
            or calibration._cost(link['unit_price'])*row['qty']>desk.LIMIT):
        return None
    return link


def _request_fields(raw):
    """Use the exact sales desk title, tax and request-note representation."""
    if (not isinstance(raw,dict) or raw.get('kind') not in desk.INVOICE_KINDS
            or not all(book._id(raw.get(k)) for k in ('title','evidence_ref'))
            or not isinstance(raw.get('tax'),str)):
        return None
    try:
        title=desk._text(raw,'title','抬头')
        tax=desk._text(raw,'tax','税号',False,24).upper()
        note=desk._text(raw,'evidence_ref','开票备注',size=200)
    except ValueError:
        return None
    if (tax and not re.fullmatch('[A-Z0-9]{8,24}',tax)) or (raw['kind']=='专票' and not tax):
        return None
    return dict(kind=raw['kind'],title=title,tax=tax,evidence_ref=note)


def _documents(folder,row,item,entry,link,*,products=None):
    if (not entry or not item or any(entry[k]!=row[k] for k in IDENTITY)
            or type(entry['qty']) is not int or type(entry['sale_cents']) is not int
            or entry['client_code']!=item['client'] or not entry['channel'] or entry['channel']!=item['channel']):
        return None,None
    request=_request_fields(entry['request'])
    inv=entry['incoming']
    if (not isinstance(inv,dict) or not link or inv.get('state')!='已审核' or inv.get('currency')!='CNY'
            or not all(book._id(inv.get(k)) for k in ('number','supplier_name','line_ref','evidence_ref'))
            or type(inv.get('qty')) is not int or inv['qty']!=row['qty']
            or type(inv.get('amount_cents')) is not int or inv.get('name')!=row['goods_name']
            or inv['amount_cents']!=calibration._cost(link['unit_price'])*row['qty']):
        return request,None
    formal=dict(supplier=inv['supplier_name'],in_no=inv['number'],incoming=inv['name'],
                in_qty=inv['qty'],in_amount=inv['amount_cents'],confirmed=True)
    chain=flow.project(folder,row,link,formal)['invoice']
    if chain['state']!='linked' or any(chain[k]!=inv[k] for k in ('number','supplier_name','line_ref','evidence_ref')):
        return request,None
    # A link proves allocation, not that the desk accepts this invoice number,
    # amount, or physical variant. Memoize product checks for this scan only.
    line=dict(source=row,sku=row['sku'])
    variant=(row['sku'],row['goods_name'],row['spec'],formal['supplier'])
    try:
        desk.incoming_invoice.checked_receipt(formal,line,dict(supply_total=inv['amount_cents']))
        if products is None or variant not in products:
            desk.incoming_invoice._check_product(line,formal['incoming'],formal['supplier'])
            if products is not None:
                products.add(variant)
    except ValueError:
        return request,None
    return request,formal


def _order_window(path,start=None,end=None,*,trial=False):
    require(path.parent==Path(calibration.ROOT).absolute(),'purchase scope mismatch')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.row_factory=sqlite3.Row
        meta,=db.execute('SELECT * FROM main.snapshot LIMIT 2')
        idx=SimpleNamespace(db=db,columns=snap.line_columns(meta['format']))
        coverage=dict(snap.coverage_info(idx.db,meta),observed_at=meta['observed_at'])
        end=end or coverage['coverage_end'][:10]
        start=start or max(meta['start'][:10],str(date.fromisoformat(end)-timedelta(days=29)))
        review_doc=review.read(path,start,end)
        sql=f"""SELECT * FROM (SELECT {idx.columns} FROM main.lines) WHERE status=?
                AND ordered_at>=? AND ordered_at<? AND gift IS NOT 1 ORDER BY ordered_at DESC,line_id"""
        rows={r['line_id']:dict(r) for r in idx.db.execute(sql,(COMPLETED_STATUS,start,
                       str(date.fromisoformat(end)+timedelta(days=1))))}
        require(len(rows)==review_doc['eligible'],'source counts disagree')
        # This projection lives solely in the evidence scan, never in the
        # source snapshot. It does not modify the login's sales scope.
        if verified_channels is not None and (path.parent/verified_channels.FILE).exists():
            review_doc=dict(review_doc,platform_resolved=verified_channels.enrich(db,path.parent,rows))
        platform=sendable_review._after_sales(idx,path.parent,rows) if trial else {}
    return start,end,coverage,review_doc,rows,platform


def _groups(path,rows):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        fmt,=db.execute('SELECT format FROM main.snapshot LIMIT 1').fetchone()
        return sendable_review.whole_groups(SimpleNamespace(db=db,columns=snap.line_columns(fmt)),rows)


def _delivery(path,rows,sources,settled,bills,refs,receipts,proven):
    """Independent, complete-order evidence counts. No extrapolation from one line."""
    groups=_groups(path,rows)
    def known(kind):
        return sources[kind]['origin']=='local' and not sources[kind]['sync_error']
    def all_rows(ids):
        return sum(all(k in ids for k in keys) for keys in groups.values())
    out=dict(eligible_orders=len({r['order_no'] for r in rows.values()}),identity_orders=len(groups),
             receipt_orders=all_rows(receipts) if receipts is not None else None,
             refund_warning_orders=len({r['order_no'] for k,r in rows.items() if k in refs.refunds}),
             settlement_orders=None,settled_bill_orders=None)
    out.update({k:all_rows(ids) for k,ids in proven.items()})
    out.update(order_finance_hints.compare(path.parent,rows,groups,receipts))
    if known('settlement'):
        single={no:docs for no,docs in settled.items() if no in groups and len(docs)==1 and
                docs[0]['order_nos']==[no] and docs[0]['status']=='已审核'}
        out['settlement_orders']=len(single)
        if known('sales'):
            out['settled_bill_orders']=0
            if single and bills:
                with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                    db.execute('PRAGMA trusted_schema=OFF')
                    db.execute('PRAGMA query_only=ON')
                    has_due=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery'").fetchone()
                    if has_due:
                        keys=list(single)
                        for start in range(0,len(keys),400):
                            batch=keys[start:start+400]
                            marks=','.join('?' for _ in batch)
                            # One native order header only. No summing item amounts in lieu of the due.
                            sql=f"""SELECT order_no,company,due_cents FROM delivery WHERE order_no IN ({marks})
                                     GROUP BY order_no HAVING count(*)=1"""
                            for no,company,due in db.execute(sql,batch):
                                if type(due) is not int or not 0<=due<=10**13:
                                    continue
                                docs=single[no]
                                candidate=dict(company=company,due_cents=due,customer=rows[groups[no][0]]['source_client'])
                                related=bills.get(docs[0]['settle_no'],())
                                state,_=local_match._judge(candidate,COMPLETED_STATUS,docs,related,sources)
                                out['settled_bill_orders']+=int(state=='matched')
    return out


def _complete_orders(groups,prepared):
    """A source-only trial must not promote a single valid line from a partial order."""
    by_line={entry[0]['line_id']:entry for entry in prepared}
    ready=[]
    count=0
    for keys in groups.values():
        if any(k not in by_line for k in keys):
            continue
        identities={(by_line[k][0]['source_salesperson'],by_line[k][2]['kind'],by_line[k][2]['title'],
                     by_line[k][2]['tax']) for k in keys}
        if len(identities)==1:
            count+=1
            ready.extend(by_line[k] for k in keys)
    return count,ready


def _scan(path,start,end,*,trial=False):
    start,end,coverage,review_doc,rows,platform=_order_window(path,start,end,trial=trial)
    stamp=book._signature(path)
    refs=book._refs(stamp)
    valid=book._inspect(stamp,start,end)[2]
    audits=auto_purchases.report_rows(path.parent,sample_time=coverage['observed_at'],snapshot_path=path)
    counts=Counter(tuple(r['purchase_link'][k] for k in flow.PURCHASE)
                   for r in audits.values() if r.get('purchase_link'))
    archive=path.with_name(CATALOG)
    catalog=sales_clients.api_prices([q for q in _json(archive)['rows'] if q.get('currencyCode')=='CNY']) if archive.exists() else {}
    docs=_originals(path.parent)
    sources,settled,bills=local_match._evidence(path.parent)
    def local_count(key):
        source=sources[key]
        return source['total'] if source['origin']=='local' and not source['sync_error'] else None
    order_nos={r['order_no'] for r in rows.values()}
    stale=snap.is_stale(coverage)
    web=review_doc.get('web_screen') or {}
    dims=('source_client','source_brand','source_platform','source_salesperson')
    result=dict(start=start,end=end,stale=stale,coverage_state=coverage['coverage_state'],coverage_end=coverage['coverage_end'],
                lines=len(rows),orders=len(order_nos),aligned=review_doc['aligned'],
                present={k:sum(book._id(r[k]) for r in rows.values()) for k in dims},
                quotes=review_doc['quotes'],quote_source=review_doc['quote_evidence'],
                customer_missing=review_doc['missing_customer'],no_offer=review_doc['no_customer_quote'],
                aligned_amount=review_doc['matched'],zero_amount=review_doc['zero'],
                refund_screen={k:v for k,v in web.items() if type(v) is int},
                after_sales=dict(Counter(platform.values())),
                purchase_audit_rows=len(audits),invoice_documents=sum(bool(r['incoming']) for r in docs.values()),
                sales_bills=local_count('sales'),settlements=local_count('settlement'),
                payable_bills=local_count('payable'),
                orders_with_settlement=len(order_nos & settled.keys()),
                linked_sales_bills=len({b['bill_no'] for no in order_nos for s in settled.get(no,())
                                        for b in bills.get(s['settle_no'],())}))
    if 'platform_resolved' in review_doc:
        result['platform_resolved']=review_doc['platform_resolved']
    # Keep even aggregate commercial details out of CLI logs.
    groups=None if trial else []
    covered=set()
    result.update(_supplier_stats(path.parent,rows,refs,groups=groups,covered=covered))
    result['supplier_catalog']=supplier_catalog.read(path.parent,rows,refs.units,
                                                     overlap=covered,include_groups=not trial)
    receipt_decisions={}
    result['pending_receipts']=pending_receipts.read(path.parent,rows,refs,decisions=receipt_decisions)
    if result['pending_receipts']['state']=='ready' and receipt_observations is not None:
        result['observations']=receipt_observations.lookup(path.parent,rows,refs,decisions=receipt_decisions)[0]
    if groups is not None:
        result['supplier_groups']=groups
    keys=('customer_quote','purchase','client_brand_platform_owner','invoice_request','incoming',
          'after_sales','order_fresh')
    gaps=Counter(dict.fromkeys(keys,0))
    prepared=[]
    products=set()
    proven={k:set() for k in ('quote_orders','purchase_orders','incoming_orders')}
    for key,row in rows.items():
        item=valid.get(key)
        quote=_quote(item,refs,catalog)
        link=_purchase(row,audits,counts)
        req,inv=_documents(path.parent,row,item,docs.get(key),link,products=products)
        for metric,found in zip(('quote_orders','purchase_orders','incoming_orders'),(quote,link,inv)):
            if found:
                proven[metric].add(key)
        dimensions=all(book._id(row.get(k)) for k in dims)
        ok=(quote,link,dimensions,req,inv,platform.get(key)=='verified' and key not in refs.refunds,not stale)
        gaps.update(k for k,yes in zip(keys,ok) if not yes)
        if trial and all(ok):
            prepared.append((row,link,req,inv))
    receipts=({k for k,(kind,_) in receipt_decisions.items() if kind=='matched'}
              if result['pending_receipts']['state']=='ready' else None)
    result['delivery_checks']=_delivery(path,rows,sources,settled,bills,refs,receipts,proven)
    if not trial and result['delivery_checks']['settled_bill_orders']:
        result['_bill_clocks']=[sources[k]['observed_at'] for k in ('sales','settlement')]
    if trial:
        result['complete_orders'],prepared=_complete_orders(_groups(path,rows) if prepared else {},prepared)
    result.update(missing=dict(gaps),complete=len(prepared))
    return result,prepared,list(rows.values())


_LOCK=Lock()


@lru_cache(maxsize=2)
def _evidence(path,inventory,today):
    # Do not cache source rows, credentials, price decisions in the active
    # ledger, or the six-hour and 24-hour freshness checks.
    report,_,_=_scan(path,None,None)
    for key in ('complete','after_sales','stale'):
        report.pop(key)
    return report


def _bound(path):
    path=Path(path).absolute()
    require(os.getenv('ERP_LOCAL_CONTEXT')=='acceptance' and os.getenv('ERP_FULL_SUITE')!='1'
            and path.parent==Path(calibration.ROOT).absolute()
            and path==Path(os.environ['ERP_JKY_ORDERS_FILE']).absolute()
            and path.resolve()==path,'not local')
    stem={'orders-partial.sqlite3':'orders-partial','orders-month.sqlite3':'orders-month',
          'orders-export.sqlite3':'orders-export','orders-recent.sqlite3':'orders-recent',
          'orders.sqlite3':'local','orders-window.sqlite3':'window'}.get(path.name)
    require(stem,'unsupported ledger')
    ledger=Path(os.environ['ERP_DB']).absolute()
    require(ledger.resolve()==ledger and ledger.name=='local.sqlite3'
            and ledger.parent.parent==path.parent
            and ledger.parent.name in (stem+'-acceptance',stem+'-assistant-acceptance'),'unbound ledger')
    # Data-version protects a running SQLite transaction. Check inode too,
    # since atomic file replacement does not update the old connection.
    return local_wms._private_file(ledger)[:3],tuple(_inventory(path).items()),snap._now().date()


def summary(source):
    """Read source counters and live local inbox counts without exposing records."""
    path=Path(source).absolute()
    try:
        stamp=_bound(path)
        with _LOCK:
            result=deepcopy(_evidence(path,*stamp[1:]))
        require(stamp==_bound(path),'evidence changed')
        with local_stats._ledger() as db:
            require(db is not None and db.execute('PRAGMA query_only').fetchone()==(1,)
                    and db.execute('PRAGMA database_list').fetchone()[2]==str(stamp[0][0]),'ledger mismatch')
            version=db.execute('PRAGMA data_version').fetchone()
            require(db.execute("SELECT value FROM erp_settings WHERE key='local_jky_ledger'").fetchone()
                    ==('acceptance-v1',),'not an acceptance ledger')
            live=sendable_review.read(path,db,result['start'],result['end'])
            require(live['total']==result['lines'],'ledger period mismatch')
            db.rollback()
            require(version==db.execute('PRAGMA data_version').fetchone() and stamp==_bound(path),'ledger changed')
        # An application may have pending requests unrelated to this order
        # window. Show only the projection aligned with this exact snapshot.
        total=result['lines']
        stale=snap.is_stale(dict(coverage_state=result.pop('coverage_state'),coverage_end=result['coverage_end']))
        if any(local_match._state(t)!='ready' for t in result.pop('_bill_clocks',())):
            result['delivery_checks']['settled_bill_orders']=0
        gaps=result['missing']
        gaps['order_fresh']=total if stale else 0
        gaps['after_sales']=total-live['after_sales']['verified']
        result.update(state='ready',stale=stale,after_sales=live['after_sales'],
                      after_verified=live['after_sales']['verified'],quoted=total-gaps['customer_quote'],
                      purchased=total-gaps['purchase'],invoice_verified=total-gaps['incoming'],
                      registered=live['incoming']['registered'],priced=live['priced'],unpriced=live['unpriced'],
                      sendable=live['sendable'],finance_ready=live['finance_ready'],in_progress=live['in_progress'],
                      sendable_orders=0 if stale else live['sendable_orders'],
                      finance_ready_orders=0 if stale else live['finance_ready_orders'])
        return result
    except (sqlite3.Error,ValueError,OSError,KeyError,TypeError,AttributeError,OverflowError,
            ArithmeticError,RecursionError,IndexError,PermissionError):
        return dict(state='unavailable')


def report(root,source,args):
    """Called only from the loopback administrator GET gateway."""
    if (args or Path(root)!=Path(source).parent or os.getenv('ERP_LOCAL_CONTEXT')!='acceptance'
            or os.getenv('ERP_FULL_SUITE')=='1'):
        raise ValueError('仅限本机管理员核对财务凭证')
    return summary(source)


_RECEIPT_KINDS=('conflicts','ambiguous','unmatched','matched')
_RECEIPT_COLUMNS=('line_id','order_no','web_order_no','sku','goods_name','spec','qty','ordered_at')
_RECEIPT_LOCK=Lock()


def _fold(text):
    return unicodedata.normalize('NFKC',text).casefold()


@lru_cache(maxsize=1)
def _receipt_index(path,stamp):
    """Private, on-demand projection. No task, receipt or amount data is cached."""
    inventory=dict(stamp[1])
    if any(name not in inventory for name in (path.name,pending_receipts.FILE,'quote-web.json')):
        return dict(state='missing'),()
    start,end,coverage,review_doc,rows,_=_order_window(path)
    if review_doc['evidence']=='invalid':
        return dict(state='invalid'),()
    decisions={}
    stats=pending_receipts.read(path.parent,rows,book._refs(book._signature(path)),decisions=decisions)
    if stats['state']!='ready':
        return dict(state=stats['state']),()
    require(rows.keys()==decisions.keys(),'incomplete classification')
    observed={}
    if receipt_observations is not None:
        _,observed=receipt_observations.lookup(path.parent,rows,book._refs(book._signature(path)),decisions=decisions)
    paired=set()
    if order_finance_hints.FILE in inventory:
        matched={k for k,(kind,_) in decisions.items() if kind=='matched'}
        order_finance_hints.compare(path.parent,rows,_groups(path,rows),matched,confirmed=paired)
    buckets={kind:[] for kind in _RECEIPT_KINDS}
    for line_id,row in rows.items():
        kind,reason=decisions[line_id]
        if line_id in paired:
            reason='原单供应商结算金额与入库剩余金额一致，尚不能认定成本或已结算。'+reason
        fields={key:row[key] for key in _RECEIPT_COLUMNS}
        if line_id in observed:
            fields['movement']=observed[line_id]
        searchable=_fold('\n'.join(fields[k] for k in ('order_no','web_order_no','sku','goods_name','spec')))
        buckets[kind].append((searchable,dict(fields,kind=kind,reason=reason)))
    require(all(len(items)==stats[kind] for kind,items in buckets.items()),'receipt counts disagree')
    buckets['all']=[item for bucket in buckets.values() for item in bucket]
    buckets['corroborated']=[(term,{k:v for k,v in row.items() if k!='movement'})
                             for term,row in buckets['matched'] if row['line_id'] in paired]
    if receipt_observations is not None:
        buckets['observed']=[item for item in buckets['matched'] if 'movement' in item[1]]
    return dict(state='ready',start=start,end=end,coverage_end=coverage['coverage_end']),buckets


_SALES_GAPS = {
    'customer_missing': ('missing_customer', '请按渠道与店铺确认客户编号、结算主体'),
    'no_offer': ('no_customer_quote', '请核实该客户、渠道及商品在下单日有效的报价'),
    'zero_amount': ('zero', '非赠品零金额，请核对原单与促销依据'),
}


@lru_cache(maxsize=1)
def _sales_gap_index(path,stamp):
    # Do not require a purchase export to inspect a sales-side exception.
    start,end,coverage,doc,rows,_ = _order_window(path)
    if doc['evidence']=='invalid' or doc['quote_evidence']=='invalid':
        return dict(state='invalid'),()
    ids=review.read(path,start,end,gaps=True)
    index={}
    for kind,(metric,reason) in _SALES_GAPS.items():
        require(len(set(ids[kind]))==len(ids[kind])==doc[metric],'sales counts disagree')
        items=[]
        for key in ids[kind]:
            fields={k:rows[key][k] for k in _RECEIPT_COLUMNS}
            searchable=_fold('\n'.join(fields[k] or '' for k in ('order_no','web_order_no','sku','goods_name','spec')))
            items.append((searchable,dict(fields,kind=kind,reason=reason)))
        index[kind]=items
    return dict(state='ready',start=start,end=end,coverage_end=coverage['coverage_end'],
                quotes_ok=doc['quote_evidence'] in ('web','api')),index


def _receipt_page(path,index,kind,offset,keyword):
    bucket=index[kind]
    if keyword:
        bucket=[pair for pair in bucket if keyword in pair[0]]
    page=[row.copy() for _,row in bucket[offset:offset+10]]
    if page and kind not in _SALES_GAPS:
        # The code / source_ref pair belongs to the full order, even when the
        # matching product isn't its first line. Rebind only the visible page.
        keys=tuple({row['order_no'] for row in page})
        marks=','.join('?' for _ in keys)
        with local_wms._open(path) as wms:
            tasks=order_actions.project(wms,f' WHERE order_no IN ({marks})',keys)
            for row in page:
                order=tasks[row['order_no']]
                require(any(item['line_id']==row['line_id'] for item in order['items']),'task line mismatch')
                row.update(key=order['key'],source_ref=order['source_ref'])
            require(wms.identity==(local_wms._identity(path),local_wms._legacy_identity(path)),'orders changed')
    return dict(total=len(bucket),offset=offset,rows=page)


def worklist(root,source,args):
    """Only the local administrator GET may request sales or purchase follow-up rows."""
    path=Path(source).absolute()
    require(Path(root).absolute()==path.parent and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance'
            and os.getenv('ERP_FULL_SUITE')!='1','仅限本机管理员核对采购入库')
    require(isinstance(args,dict) and not set(args)-{'kind','offset','q'},'采购核对参数不正确')
    kind,offset,q=args.get('kind','all'),args.get('offset','0'),args.get('q','')
    allowed=('all','corroborated',*_RECEIPT_KINDS,*_SALES_GAPS)
    if receipt_observations is not None:
        allowed+=('observed',)
    require(kind in allowed and isinstance(offset,str)
            and re.fullmatch('0|[1-9][0-9]{0,4}0',offset) and int(offset)<=600000
            and isinstance(q,str) and len(q)<=128 and q.isprintable(),'采购核对筛选条件不正确')
    try:
        stamp=_bound(path)
        with _RECEIPT_LOCK:
            if kind in _SALES_GAPS:
                info,index=_sales_gap_index(path,stamp)
                if kind!='zero_amount' and info.get('state')=='ready' and not info['quotes_ok']:
                    return dict(state='missing')
            else:
                info,index=_receipt_index(path,stamp)
        require(stamp==_bound(path),'evidence changed')
        with local_stats._ledger() as db:
            require(db is not None and db.execute('PRAGMA query_only').fetchone()==(1,)
                    and db.execute('PRAGMA database_list').fetchone()[2]==str(stamp[0][0]),'ledger mismatch')
            version=db.execute('PRAGMA data_version').fetchone()
            require(db.execute("SELECT value FROM erp_settings WHERE key='local_jky_ledger'").fetchone()
                    ==('acceptance-v1',),'not an acceptance ledger')
            result=info.copy()
            if result['state']=='ready':
                result.update(_receipt_page(path,index,kind,int(offset),_fold(q.strip())))
            db.rollback()
            require(version==db.execute('PRAGMA data_version').fetchone() and stamp==_bound(path),'ledger changed')
        return result
    except (sqlite3.Error,ValueError,OSError,KeyError,TypeError,AttributeError,OverflowError,
            ArithmeticError,RecursionError,IndexError,PermissionError):
        return dict(state='unavailable')
