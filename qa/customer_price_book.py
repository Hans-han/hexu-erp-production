"""Local customer sale prices from confirmed records or dated Jackyun quotations. Never books a sale.

The existing sd_contract_prices table also requires a supply price and has
no channel, variant or unit dimension. Never manufacture a supplier price or
let a channel-specific price become a general customer/SKU contract.
"""
from collections import Counter, defaultdict, namedtuple
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs

import finance_control
import jky_goods_brand
import order_snapshot as snap
import sales_desk
import sales_pricing
from sales_evidence import CANCELLED_STATUSES, COMPLETED_STATUS
from qa import invoice_source_review as source, invoice_web_screen, jky_full_stock, sales_clients

PATH='/api/local-price-book'
SCHEMA="""CREATE TABLE IF NOT EXISTS local_customer_prices(
 revision INTEGER PRIMARY KEY, client TEXT NOT NULL, sku TEXT NOT NULL, spec TEXT NOT NULL,
 unit TEXT NOT NULL, channel TEXT NOT NULL, name TEXT NOT NULL, barcode TEXT NOT NULL,
 sale INTEGER NOT NULL CHECK(sale>0), starts TEXT NOT NULL, ends TEXT NOT NULL CHECK(ends>=starts),
 evidence TEXT NOT NULL, actor TEXT NOT NULL, actor_id INTEGER NOT NULL, created_at TEXT NOT NULL,
 token TEXT NOT NULL UNIQUE, line_count INTEGER NOT NULL, api_channel TEXT NOT NULL,
 revoked_at TEXT, revoked_by TEXT, revoked_by_id INTEGER, revoked_reason TEXT,
 client_name TEXT NOT NULL DEFAULT '')"""
DIMS=('client','sku','spec','unit','channel')
COLS=(*DIMS,'name','barcode','sale','starts','ends','revision','evidence','actor','created_at',
      'revoked_at','revoked_by','revoked_reason','line_count','api_channel')
SAFE=('missing_customer','missing_fields','conflict','matched','pending')
MAX_PRICE=100000000
CANCELLED=CANCELLED_STATUSES|{'4121','4122'}
ARCHIVE='catalog-oms.customerQuotation.query.json'
_References=namedtuple('_References','lines quotes catalog units refunds owners api order_nos web_nos archive conflicts')


def _signature(path):
    path=Path(path).absolute()
    if (os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or os.getenv('ERP_FULL_SUITE')=='1'
            or path!=Path(os.getenv('ERP_JKY_ORDERS_FILE','')).absolute()):
        raise PermissionError
    return (*source._sources(path),source._stamp(path.with_name('stock.json')),source._stamp(path.with_name(ARCHIVE)))


def _id(s):
    return bool(isinstance(s,str) and s==s.strip() and s.isprintable() and 0<len(s)<=256
                and s.casefold() not in ('-','—','0','null','none','unknown','未知','未提供','待核'))


def _digest(seq):
    return sha256(json.dumps(seq,ensure_ascii=False,default=str,separators=(',',':')).encode()).hexdigest()


def _key(row):
    return tuple(row[k] for k in DIMS)


@lru_cache(maxsize=2)
def _refs(stamp):
    identity,web,goods,screen,_,stock,archive=stamp
    path=identity[0]
    if goods is False or stock is False:
        raise ValueError('商品档案或库存快照不可读')
    if not web or web[3]>=64000000:
        raise ValueError('需要私有销售明细和客户报价快照')
    # Same dual-order-number join as the invoice preflight, indexed once per snapshot.
    with open(web[0],'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as f:
        doc=json.load(f)
    by_line=defaultdict(list)
    owners=defaultdict(set)
    order_nos=set()
    web_nos=set()
    quotes=defaultdict(list)
    for r in doc['orders']:
        # Presence with a different identity, quantity or status is a conflict,
        # not an API-only order. Include cancellations and gifts in this index.
        order_nos.add(r['订单编号'])
        web_nos.add(r['网店订单号'])
        if r['网店订单号'] and r['赠品']=='否':
            by_line[sales_clients.key(r)].append(r)
            if _id(r['客户编号']) and '取消' not in r['订单状态']:
                owners[r['订单编号'],r['网店订单号']].add((r['客户编号'],r['销售渠道']))
    for q in doc['quotes']:
        quotes[q['客户编号'],q['货品编号']].append(q)
    units=defaultdict(set)
    if stock:
        for s in jky_full_stock._stock(jky_full_stock._read(stock[0]))['rows']:
            units[s['goodsNo'],s['goodsName'],s['skuName'],s['skuBarcode'],s['skuId']].add(s['unitName'])
    refunds=set()
    if screen is not None:
        if not screen or screen[3]>16_000_000:
            raise ValueError('网页售后筛查不可读')
        with open(screen[0],'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as f:
            signals=json.load(f)
        if signals['version']!=1 or signals['bound']!=invoice_web_screen._bound(path) or len(signals['matches'])>50000:
            raise ValueError('请同步更新网页售后筛查再确认价格')
        for signal in signals['matches']:
            if signal['state']!='closed':
                refunds.update(signal['lines'])
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        api=source._api(db,tables)
        if api is False:
            raise ValueError('订单报价证据不可读')
    catalog={}
    if archive is not None:
        if not archive or archive[3]>16_000_000:
            raise ValueError('客户报价快照不可读')
        with open(archive[0],'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as stream:
            docs=json.load(stream)['rows']
        if not isinstance(docs,list):
            raise ValueError('客户报价明细不完整')
        # Jackyun may leave currency empty. Never infer CNY from a price alone.
        catalog=sales_clients.api_prices([q for q in docs if q.get('currencyCode')=='CNY'])
    # A sheet cannot silently change customers or validity when another
    # export/API snapshot arrives. Channel IDs and names are separate namespaces.
    headers={}
    channels={}
    conflicts=set()
    for namespace,prices in (('web',quotes),('api',api or {}),('api',catalog)):
        for (client,_),options in prices.items():
            for q in options:
                sheet=q['客户报价单号']
                header=(client,q['状态'],q['作废时间'] or '',q['有效时间（起）'],q['有效时间（止）'] or '')
                channel=q['销售渠道'] or ''
                if (headers.setdefault(sheet,header)!=header or
                        channels.setdefault((namespace,sheet),channel)!=channel):
                    conflicts.add(sheet)
    return _References(by_line,quotes,jky_goods_brand.cache(path.parent) if goods else {},
                       units,refunds,owners,api or {},order_nos,web_nos,catalog,conflicts)


def _read(path,where,args):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        meta,=db.execute('SELECT format,end,size FROM snapshot LIMIT 2')
        if not 0<=meta['size']<=600000:
            raise ValueError('订单快照超限')
        cols=snap.line_columns(meta['format'])
        crm=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='crm'").fetchone()
        extra="COALESCE(NULLIF(c.code,'0'),'') api_code, COALESCE(NULLIF(c.channel,'0'),'') api_channel" if crm else "'' api_code,'' api_channel"
        join='LEFT JOIN crm c USING(line_id)' if crm else ''
        selected='''l.line_id,l.order_no,l.web_order_no,l.ordered_at,l.status,l.qty,l.gift,l.sku,l.goods_name,
                    l.spec,l.unit,l.barcode,l.trade_unit,l.trade_spec,l.trade_sku,l.sale_cents,l.source_sale_unit_cents,
                    l.goods_type,l.combo_role,l.combo_sku,l.source_client'''
        rows=[dict(r) for r in db.execute(f"""SELECT {selected},{extra} FROM (SELECT {cols} FROM lines) l {join}
                 WHERE {where} ORDER BY l.ordered_at,l.line_id""",args)]
        return meta['end'][:10],rows


def _verified_offer(offer,quotes,row,barcode,via):
    # General quote discovery may tolerate a missing barcode. A price used
    # directly in the sales desk must identify one exact, dated variant.
    if not _id(offer['sheet']) or not _id(barcode):
        return None
    start,end=offer['start'],offer['end'] or ''
    try:
        for stamp in (start,end):
            if stamp and datetime.fromisoformat(stamp).isoformat(' ',timespec='seconds')!=stamp:
                return None
    except (ValueError,TypeError):
        return None
    lines=[q for q in quotes if q['客户报价单号']==offer['sheet'] and q['规格']==row['spec']
           and q['货品条码']==barcode and (q['单位'] or '').strip()==offer['unit']
           and (not q['销售渠道'] or q['销售渠道']==via)]
    if len(lines)!=1:
        return None
    exact,_=sales_clients.offer_decision(lines,dict(row,barcode=barcode,unit=offer['unit']),via,row['ordered_at'])
    if exact==offer:
        return offer['sheet'], start, end


def _item(row,refs,repeats):
    if (row['gift']!=0 or row['status'] not in snap.STATUS_NAMES or row['status'] in CANCELLED
            or not _id(row['order_no']) or not _id(row['web_order_no'])):
        return 'missing_fields',None
    linked=refs.lines.get(source._key(row),())
    if len(linked)>1 or repeats[source._key(row)]!=1:
        return 'conflict',None
    if linked and linked[0].get('same_source'):
        return 'missing_fields',None
    client=row['api_code'] or (linked[0]['客户编号'] if linked else '')
    if not _id(client):
        return 'missing_customer',None
    known=refs.owners.get((row['order_no'],row['web_order_no']))
    if known and (not linked or known!={(client,linked[0]['销售渠道'])}):
        return 'conflict',None
    sale=row['source_sale_unit_cents']
    if (type(sale)!=int or not 0<sale<=MAX_PRICE or type(row['qty'])!=int or row['qty']<=0
            or sale*row['qty']!=row['sale_cents'] or row['line_id'] in refs.refunds
            or row.get('combo_role') or row.get('combo_sku') or row['goods_type'].startswith('组合装')):
        return 'conflict',None
    if linked:
        if (row['status']==COMPLETED_STATUS and source._check(row,linked,repeats)[0]!='matched'
                or linked[0]['订单状态']!=snap.STATUS_NAMES[row['status']]
                or linked[0]['客户编号']!=client or Decimal(linked[0]['单价'])*100!=sale):
            return 'conflict',None
        channel=linked[0]['销售渠道']
    elif row['order_no'] in refs.order_nos or row['web_order_no'] in refs.web_nos:
        return 'conflict',None
    elif _id(row['api_channel']):
        channel='' # resolved only from a previously confirmed API channel ID
    else:
        return 'missing_fields',None
    sku,name,spec=row['sku'],row['goods_name'],row['spec']
    if not all(_id(s) for s in (sku,name,spec)) or linked and not _id(channel):
        return 'missing_fields',None
    unit,barcode=row['unit'],row['barcode']
    master=refs.catalog.get(sku,{})
    if master and master.get('variants'):
        variants=[v for v in master['variants'] if v['spec']==spec and (not barcode or barcode==v['barcode'])]
        if master['name']!=name or len(variants)!=1:
            return 'conflict',None
        barcode=variants[0]['barcode']
        seen=refs.units.get((sku,name,spec,barcode,variants[0]['skuId']),set())
        if len(seen)>1 or seen and unit and unit not in seen:
            return 'conflict',None
        if seen and not unit and sales_pricing.valid_barcode(barcode):
            unit=next(iter(seen))
    if not _id(unit):
        return 'missing_fields',None
    if row['trade_unit'] and row['trade_unit']!=unit:
        return 'conflict',None
    proofs=set()
    for offers,via in ((refs.quotes,channel),(refs.api,row['api_channel']),(refs.archive,row['api_channel'])):
        q=offers.get((client,sku),())
        if q:
            offer,reason=sales_clients.offer_decision(q,dict(row,unit=unit,barcode=barcode),via,row['ordered_at'])
            if offer and offer['cents']!=sale or not offer and reason.endswith('需人工确认'):
                return 'conflict',None
            # Transit is reviewed separately, with additional tax/currency checks.
            if offer and row['status']==COMPLETED_STATUS:
                if offer['sheet'] in refs.conflicts:
                    return 'conflict',None
                proofs.add(_verified_offer(offer,q,row,barcode,via))
    if len(proofs)>1:
        return 'conflict',None
    return '',dict(client=client,sku=sku,spec=spec,unit=unit,channel=channel,name=name,
                   quote=next(iter(proofs),None),
                   barcode=barcode,sale=sale,day=row['ordered_at'][:10],ordered_at=row['ordered_at'],line_id=row['line_id'],
                   restored=not row['unit'],warning=sales_pricing.source_issue(row),
                   api_channel=row['api_channel'],alias=row['source_client'])


@lru_cache(maxsize=6)
def _inspect(stamp,start,end):
    # The same checks apply in the proposal list and on an individual order.
    # A second line or a conflicting same-day price must also block prefill.
    through,rows=_read(stamp[0][0],"l.ordered_at>=? AND l.ordered_at<? AND l.gift IS NOT 1",
                       (start,(date.fromisoformat(end)+timedelta(days=1)).isoformat()))
    if end>through:
        raise ValueError('价格档案日期超出原单范围')
    refs=_refs(stamp)
    repeats=Counter(source._key(r) for r in rows if r['status'] not in CANCELLED)
    identities=defaultdict(set)
    channel_names=defaultdict(set)
    batches=defaultdict(list)
    items=[]
    for row in rows:
        if row['status'] in CANCELLED:continue
        issue,item=_item(row,refs,repeats)
        items.append((row['status']==COMPLETED_STATUS,issue,item))
        if not item:continue
        if _id(item['alias']):
            identities[item['client']].add(item['alias'])
        if item['channel'] and item['api_channel']:
            channel_names[item['client'],item['api_channel'],item['day']].add(item['channel'])
        for kind,via in (('web',item['channel']),('api',item['api_channel'])):
            if via:
                batches[_key(item)[:-1],item['day'],kind,via].append(item)
    blocked=set()
    for batch in batches.values():
        if (len({(r['sale'],r['barcode'],r['name']) for r in batch})>1
                or len({r['api_channel'] for r in batch if r['api_channel']})>1
                or len({r['channel'] for r in batch if r['channel']})>1):
            blocked.update(r['line_id'] for r in batch)
    completed=[]
    valid={}
    for done,issue,item in items:
        if item:
            # A second order can reveal that a channel ID now identifies a
            # different shop. Use this evidence to veto, never to teach a price.
            names=channel_names.get((item['client'],item['api_channel'],item['day']),())
            if item['line_id'] in blocked or len(identities[item['client']])>1 or len(names)>1:
                issue='conflict'
            item['observed_channel']=next(iter(names)) if len(names)==1 else ''
        if item and not issue:valid[item['line_id']]=item
        if done:completed.append((issue,item))
    return through,completed,valid


@lru_cache(maxsize=3)
def _items(stamp,start,end):
    return _inspect(stamp,start,end)[:2]


def _records(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_customer_prices'").fetchone():
        return []
    # Old ledgers are readable in query-only mode; migrate on the next write.
    has_name=any(c[1]=='client_name' for c in db.execute('PRAGMA table_info(local_customer_prices)'))
    return [dict(zip((*COLS,'client_name'),r)) for r in db.execute('SELECT '+','.join(COLS)+
            (',client_name' if has_name else ",''")+
            ' FROM local_customer_prices ORDER BY revision DESC')]


def _rules(db):
    rules=defaultdict(list)
    for table in ('sd_contract_prices','sd_rules'):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
            for client,sku,starts,ends,sale in db.execute(f'SELECT client,sku,starts,ends,sale FROM {table}'):
                rules[client,sku].append((starts,ends,sale))
    return rules


def _conflict(rules,item,starts,ends):
    return any(sale!=item['sale'] and (not a or a<=ends and b>=starts)
               for client in (item['client'],item['alias']) if client
               for a,b,sale in rules.get((client,item['sku']),()))


def _same(item,record):
    return (item['name']==record['name'] and item['sale']==record['sale']
            and item['barcode']==record['barcode'] and not (record['api_channel'] and
            item['api_channel'] and record['api_channel']!=item['api_channel']))


def _compatible(stamp,item,record):
    # An ID that has moved to a different named customer or channel needs a
    # fresh confirmation, even when the new snapshot no longer contains the
    # original order. Never relabel an existing price with the new name.
    if (record['client_name'] and _id(item['alias']) and record['client_name']!=item['alias']
            or item['observed_channel'] and item['observed_channel']!=record['channel']
            or record['api_channel'] and item['api_channel'] and record['api_channel']!=item['api_channel']):
        return False
    # At initial parsing one source may lack its channel key. Once a price
    # resolves that key, recheck the channel-specific quotes from that source.
    refs=_refs(stamp)
    for field,source in (('channel',refs.quotes),('api_channel',refs.api),('api_channel',refs.archive)):
        if item[field] or not record[field]:
            continue
        offers=source.get((item['client'],item['sku']),())
        if offers:
            offer,reason=sales_clients.offer_decision(offers,item,record[field],item['ordered_at'])
            if offer and offer['cents']!=item['sale'] or not offer and reason.endswith('需人工确认'):
                return False
    return True


def _quote_ref(item):
    sheet,start,end=item['quote']
    return dict({k:item[k] for k in (*DIMS,'name','barcode','sale')},source='jackyun',
                starts=start,ends=end or '长期有效',evidence='吉客云报价 '+sheet)


def _summarize(stamp,db,start,end):
    sales_desk._period(start,end)
    if date.fromisoformat(end)==date.max or (date.fromisoformat(end)-date.fromisoformat(start)).days>=30:
        raise ValueError('一次只能核对 1 至 30 天的原单')
    through,items=_items(stamp,start,end)
    records=_records(db)
    active=defaultdict(list)
    direct=defaultdict(list)
    for rec in records:
        if not rec['revoked_at']:
            active[_key(rec)].append(rec)
            if rec['api_channel']:
                direct[_key(rec)[:-1],rec['api_channel']].append(rec)
    upstream={}
    counts=Counter(dict.fromkeys(SAFE,0))
    dates=defaultdict(lambda:defaultdict(list))
    blocked_days=defaultdict(set)
    restored=warnings=0
    rules=_rules(db)
    for issue,item in items:
        if item:
            restored+=int(item['restored'])
        if issue:
            counts[issue]+=1
            if item:blocked_days[_key(item)].add(item['day'])
            continue
        day=item['day']
        scope=_key(item)
        # API-only rows can reuse confirmed channel IDs but cannot teach new prices.
        by_id=direct[scope[:-1],item['api_channel']]
        options=active[scope] if item['channel'] else by_id
        found=[r for r in options if r['starts']<=day<=r['ends']]
        if item['channel'] and any(r['channel']!=item['channel'] and r['starts']<=day<=r['ends'] for r in by_id):
            counts['conflict']+=1
            blocked_days[scope].add(day)
        elif not item['channel'] and not found:
            counts['missing_fields']+=1
        elif item['warning']:
            counts['conflict']+=1
            warnings+=1
            dates[scope,True][day].append(item)
        elif _conflict(rules,item,day,day):
            counts['conflict']+=1
            blocked_days[scope].add(day)
        elif found:
            ok=len(found)==1 and _same(item,found[0]) and _compatible(stamp,item,found[0])
            counts['matched' if ok else 'conflict']+=1
        elif item['quote']:
            counts['matched']+=1
            key=(scope,item['quote'],item['name'],item['barcode'],item['sale'])
            if key not in upstream:
                upstream[key]=dict(_quote_ref(item),lines=0,key=_digest(key))
            upstream[key]['lines']+=1
            # Do not infer a manual validity interval across a formal quotation.
            blocked_days[scope].add(day)
        else:
            dates[scope,False][day].append(item)
    groups=[]
    flagged=[]
    version=(len(records),sum(bool(r['revoked_at']) for r in records))
    for (key,warning),days in dates.items():
        prior=None
        for day,batch in days.items():
            row=batch[0]
            if not warning:counts["pending"]+=len(batch)
            if (not prior or not all(_same(r,prior) for r in batch)
                    or any(prior['ends']<r['starts']<=day for r in active[key])
                    or any(prior['ends']<d<day for d in blocked_days[key])
                    or any(_conflict(rules,dict(row,alias=a),prior['starts'],day)
                           for a in prior['aliases']|{r['alias'] for r in batch})):
                prior={k:row[k] for k in (*DIMS,'name','barcode','sale','api_channel')}
                prior.update(starts=day,ends=day,ids=[],warnings=set(),aliases=set())
                (flagged if warning else groups).append(prior)
            prior['ends']=day
            for r in batch:
                prior['ids'].append(r['line_id'])
                prior['aliases'].add(r['alias'])
                if r['warning']:prior['warnings'].add(r['warning'])
                if r['api_channel']:prior['api_channel']=r['api_channel']
    for collection in (groups,flagged):
        for g in collection:
            aliases={v for v in g['aliases'] if _id(v)}
            g['client_name']=next(iter(aliases)) if len(aliases)==1 else ''
            g['lines']=len(g['ids'])
            g['warning']='、'.join(sorted(g.pop('warnings')))
            if not g['warning']:
                g['token']=_digest((stamp,start,end,version,_key(g),g['starts'],g['ends'],g['sale'],g['ids']))
        collection.sort(key=lambda g:(-g['lines'],_key(g),g['starts']))
    if _signature(stamp[0][0])!=stamp:
        raise ValueError('订单或档案已更新，请刷新后核对')
    return dict(counts,start=start,end=end,total=len(items),restored_unit=restored,
                warning_lines=warnings,flagged_groups=flagged,group_count=len(groups),groups=groups,
                upstream_groups=list(upstream.values()),upstream_matched=sum(g['lines'] for g in upstream.values()),
                records=records,through=through)


def report(path,db,start,end):
    """For use within the administrator-only acceptance gateway."""
    data=_summarize(_signature(path),db,start,end)
    for g in data['groups']+data['flagged_groups']:
        for k in ('ids','aliases','api_channel'):
            g.pop(k)
    for r in data['records']:r.pop('api_channel')
    return data


def lookup(path,db,line_id):
    """Single exact price suggestion. An absent or conflicting price never updates an order."""
    try:
        stamp=_signature(path)
        records=[r for r in _records(db) if not r['revoked_at']]
        if not records:
            refs=_refs(stamp)
            if not (refs.quotes or refs.api or refs.archive):return None
        _,rows=_read(stamp[0][0],'l.line_id=?',(line_id,))
        if len(rows)!=1:return None
        row=rows[0]
        if not row['ordered_at'] or row['gift']!=0 or row['status'] in CANCELLED:
            return None
        if not records:
            linked=refs.lines.get(source._key(row),())
            if len(linked)!=1:return None
            key=linked[0]['客户编号'],row['sku']
            if key not in refs.quotes and key not in refs.api and key not in refs.archive:return None
        day=row['ordered_at'][:10]
        item=_inspect(stamp,day,day)[2].get(line_id)
        if not item:return None
        hits=[r for r in records if all(r[k]==item[k] for k in DIMS[:-1])
              and (r['channel']==item['channel'] or item['api_channel'] and r['api_channel']==item['api_channel'])
              and r['starts']<=item['day']<=r['ends']]
        if _signature(path)!=stamp:return None
        if not hits and item['quote'] and item['channel']:
            if item['warning'] or _conflict(_rules(db),item,day,day):return None
            revision='jky-'+_digest((stamp,line_id,_key(item),item['quote'],item['sale']))
            return dict(_quote_ref(item),revision=revision,state='match',warning='',
                        client_name=item['alias'] if _id(item['alias']) else '')
        if len(hits)!=1:return None
        rec=hits[0]
        if item['channel'] and item['channel']!=rec['channel']:return None
        if not _compatible(stamp,item,rec):return None
        ok=_same(item,rec) and not item['warning'] and not _conflict(_rules(db),item,item['day'],item['day'])
        return dict({k:rec[k] for k in (*DIMS,'name','barcode','sale','starts','ends','revision','evidence')},
                    client_name=item['alias'] if _id(item['alias']) else '',
                    warning=item['warning'],state='match' if ok else 'difference')
    except (ValueError,OSError,KeyError,TypeError,ArithmeticError,AttributeError,RecursionError,sqlite3.Error):
        return None


def aligned(fields,row,ref):
    """Do not show another customer's evidence, even for a partially assigned line."""
    return (not fields.get('client') or fields['client'] in (ref['client'],ref.get('client_name'))) and (
            not fields.get('sku') or fields['sku']==ref['sku']) and (
            not fields.get('platform') or fields['platform']==(row.get('source_platform') or ref['channel']))


def suggestible(hint,row,ref):
    """Use the same prefill eligibility in the detail pane and in the save transaction."""
    return (ref['state']=='match' and bool(hint) and all(hint.get(k) for k in ('client','sku','platform'))
            and aligned(hint,row,ref) and hint.get('sale') in (None,ref['sale'])
            and hint['sources'].get('sale') not in ('合同价','基础价','活动价') and not hint.get('conflicts'))


def verify_sale(db,line,data):
    """Record the sale reference separately. It never verifies a supplier price."""
    import sales_batch
    row=line['source']
    revision=data['price_book_revision']
    reference=type(revision)==str and revision.startswith('jky-') and len(revision)==68
    if (not (type(revision)==int or reference) or not db.in_transaction or not data.get('prefill_signature')
            or not os.getenv('ERP_JKY_ORDERS_FILE')):
        raise ValueError('请重新读取客户价格档案')
    ref=lookup(Path(os.environ['ERP_JKY_ORDERS_FILE']),db,row['line_id'])
    if (not ref or ref['revision']!=revision or line['sale']!=ref['sale'] or not aligned(line,row,ref)
            or not suggestible(sales_batch.suggestions(db,[row]).get(row['line_id']),row,ref)):
        raise ValueError('客户价格档案或订单已变化，请刷新后核对')
    if reference:
        line['price_check']['sale_quote']={k:ref[k] for k in ('evidence','starts','ends','revision')}
    else:
        line['price_check']['sale_book_revision']=revision


def _write(path,db,body,who):
    """Rebuild the proposal under the caller's IMMEDIATE transaction. No client-supplied prices."""
    if not db.in_transaction or who['role']!='admin' or who['ad_scoped']:
        raise PermissionError
    stamp=_signature(path)
    if not isinstance(body,dict) or body.get('confirmed') is not True:
        raise ValueError('请确认价格和依据')
    proof=body.get('evidence')
    if not isinstance(proof,str) or not proof.strip() or len(proof)>180 or not proof.isprintable():
        raise ValueError('请填写可追溯的依据，限 180 字')
    db.execute(SCHEMA)
    if not any(c[1]=='client_name' for c in db.execute('PRAGMA table_info(local_customer_prices)')):
        db.execute("ALTER TABLE local_customer_prices ADD COLUMN client_name TEXT NOT NULL DEFAULT ''")
    now=str(snap._now())
    if body.get('action')=='revoke':
        rev=body.get('revision')
        if (set(body)!={'action','revision','confirmed','evidence'} or type(rev)!=int or not 0<rev<2**53):
            raise ValueError('请选择要撤销的记录')
        result=db.execute("""UPDATE local_customer_prices
          SET revoked_at=?,revoked_by=?,revoked_by_id=?,revoked_reason=?
          WHERE revision=? AND revoked_at IS NULL""",(now,who['name'],who['id'],proof.strip(),rev))
        if result.rowcount!=1:
            raise ValueError('该价格不存在或已撤销，请刷新')
        return dict(ok=True,revision=rev,revoked=True)
    if set(body)!={'from','to','starts','ends','token','evidence','confirmed'}:
        raise ValueError('请从最新建议中选择价格')
    start,end,starts,ends=(body[k] for k in ('from','to','starts','ends'))
    sales_desk._period(starts,ends)
    doc=_summarize(stamp,db,start,end)
    group=next((g for g in doc['groups'] if body['token']==g['token']),None)
    if not group or group['warning']:
        raise ValueError('数据或价格已变化，请刷新后重新核对')
    if not start<=starts<=group['starts'] or ends<group['ends'] or ends>end and end!=doc['through']:
        raise ValueError('有效期应覆盖本组，扩展至未来须核对至快照最后一天')
    finance_control.ensure_open_day(db,starts)
    key=_key(group)
    ids=set(group['ids'])
    rules=_rules(db)
    if (any(_conflict(rules,dict(group,alias=alias),starts,ends) for alias in group['aliases'])
        or any(_key(r)[:-1]==key[:-1] and (r['channel']==group['channel']
               or group['api_channel'] and group['api_channel']==r['api_channel'])
               and not r['revoked_at'] and r['starts']<=ends and r['ends']>=starts
               for r in doc['records'])
        or any(item and _key(item)==key and starts<=item['day']<=ends and item['line_id'] not in ids and not _same(item,group)
               for _,item in _items(stamp,start,end)[1])):
        raise ValueError('有效期内已有其他价格或档案，请分段确认')
    if stamp!=_signature(path):
        raise ValueError('数据已变化，请刷新后重新核对')
    result=db.execute("""INSERT INTO local_customer_prices
         (client,client_name,sku,spec,unit,channel,name,barcode,sale,starts,ends,evidence,actor,actor_id,created_at,token,line_count,api_channel)
         VALUES(:client,:client_name,:sku,:spec,:unit,:channel,:name,:barcode,:sale,:starts,:ends,:evidence,:actor,:actor_id,
                :created_at,:token,:lines,:api_channel)""",
         dict(group,starts=starts,ends=ends,evidence=proof.strip(),actor=who['name'],actor_id=who['id'],created_at=now))
    return dict(ok=True,revision=result.lastrowid,lines=group['lines'])


def handle(env,path):
    import server,staff_modules
    try:
        method=env['REQUEST_METHOD']
        if method not in ('GET','POST'):
            return '405 Method Not Allowed',dict(error='不支持此操作')
        if method=='POST':
            server.verify_origin(env)
            body=server.parse_json(env,max_size=4096)
        with closing(server.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE' if method=='POST' else 'BEGIN')
            who=server.session(db,env)
            if not who or who['role']!='admin' or who['ad_scoped'] or staff_modules.selection(db,who) is not None:
                raise PermissionError
            if method=='POST':
                if not hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN','').encode(),who['csrf'].encode()):
                    raise PermissionError
                return '200 OK',_write(path,db,body,who)
            dates=parse_qs(env.get('QUERY_STRING',''),keep_blank_values=True)
            if set(dates)!={'from','to'} or any(len(x)!=1 for x in dates.values()):
                raise ValueError('请选择起止日期')
            return '200 OK',report(path,db,dates['from'][0],dates['to'][0])
    except PermissionError:
        return '403 Forbidden',dict(error='仅限本地工作台管理员')
    except server.ResponseError as e:
        return f'{e.status} '+{400:'Bad Request',403:'Forbidden',415:'Unsupported Media Type'}.get(e.status,'Request Error'),dict(error=str(e))
    except sqlite3.IntegrityError:
        return '400 Bad Request',dict(error='档案已变更或会计期间已关闭，请核实后再试')
    except ValueError as e:
        return '400 Bad Request',dict(error=str(e))
    except (sqlite3.Error,OSError,KeyError,TypeError,ArithmeticError,IndexError,AttributeError,RecursionError):
        return '503 Service Unavailable',dict(error='本机原单或价格证据无法读取')
