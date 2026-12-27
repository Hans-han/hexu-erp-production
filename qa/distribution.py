"""Local, scoped distribution agreements. No remote calls, posting or order edits."""
import hashlib
import hmac
import json
import os
import sqlite3
from collections import defaultdict, Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import sales_scope
import order_snapshot
import sales_adjustments
import staff_modules

PATH = '/api/local-distribution'
FIELDS = ('sku','goods_name','spec','unit','barcode','trade_unit','trade_spec','trade_sku')
SCHEMA = """CREATE TABLE IF NOT EXISTS local_distribution(
 id INTEGER PRIMARY KEY, scope TEXT NOT NULL, shop TEXT NOT NULL,
 identity TEXT NOT NULL, details TEXT NOT NULL, actor TEXT NOT NULL, actor_id INTEGER NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 ended_at TEXT, ended_by INTEGER, reason TEXT, replaces INTEGER REFERENCES local_distribution(id))"""


class Changed(Exception):
    pass


def local():
    return os.getenv('ERP_LOCAL_CONTEXT')=='acceptance' and os.getenv('ERP_FULL_SUITE')!='1'


def _digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()).hexdigest()


def _access(db,who):
    import server
    if (not local() or not who or who['role'] not in ('admin','sales') or who['ad_scoped']
            or server.ai_reader(who) or who['name'].casefold()=='preview'):
        raise PermissionError
    mods=staff_modules.selection(db,who)
    if mods is not None and not {'sales','my_clients','my_quotes'}.issubset(mods):
        raise PermissionError
    scope=sales_scope.for_user(db,who,orders=True)
    return 'team',scope


def _identity(r):
    return (r['channel'],r['account'],r['order_type'])


def _product(r):
    from qa.distribution_suggestions import title_difference
    # Preserve prior agreement keys for ordinary name/marketing edits.
    # A newly conflicting title must not inherit an earlier pack approval.
    fields=[r.get(k) or '' for k in FIELDS]
    title=title_difference(r)
    if title:fields.append(title)
    return _digest(fields)


def _visible(db,scope,rows):
    if scope is None:
        return rows
    ids=set()
    for i in range(0,len(rows),400):
        ids.update(scope.visible(db,[r['raw_line'] for r in rows[i:i+400]]))
    return [r for r in rows if r['line_id'] in ids]


def _data(db,scope,path,selected=None,*,group=None,counts=None,skipped=None):
    from qa import distribution_sources
    raw=distribution_sources.load(path,group=group,selected=selected)
    candidates=[r for r in raw.values() if all(_identity(r))]
    if counts is not None:
        counts.update(_identity(r) for r in candidates)
    if skipped is not None:
        excluded=_visible(db,scope,[r for r in raw.values() if not all(_identity(r))])
        skipped.update(excluded=len(excluded),excluded_missing=sum(not r['client_code'] for r in excluded))
    return _context(db,_visible(db,scope,candidates))


def _context(db,source):
    """Resolve scoped ledger facts at request time, never from a previous user's cache."""
    reviewed,booked={},{}
    for i in range(0,len(source),400):
        ids=[r['line_id'] for r in source[i:i+400]]
        marks=','.join('?' for _ in ids)
        for k,c,sku,signature in db.execute(f'SELECT line_id,client,sku,source_hash FROM sd_reviewed_assignments WHERE line_id IN ({marks})',ids):
            reviewed[k]=(c,sku,signature)
        for k,payload in db.execute('SELECT line_id,payload FROM ('+sales_adjustments.effective_sql()+
                                    f') WHERE line_id IN ({marks})',ids):
            booked[k]=json.loads(payload)
    enriched=[]
    for r in source:
        key=r['line_id']
        raw=r['raw_line']
        assigned=[]
        issue=''
        sale=None
        customer=order_snapshot.customer_display_name(raw.get('source_client'))
        if customer and customer!=order_snapshot.UNASSIGNED:
            assigned.append(customer)
        if key in reviewed:
            c,sku,signature=reviewed[key]
            if not order_snapshot.assignment_matches(raw,signature):
                issue='归属确认后原单已变'
            elif sku!=raw['sku']:
                issue='已校对 SKU 不一致'
            if c:
                assigned.append(c)
        if key in booked:
            line=booked[key]
            prior=line.get('source')
            if (not order_snapshot.source_matches(prior,raw)
                or any(prior.get(k)!=raw.get(k) for k in ('spec','unit','source_sale_unit_cents'))):
                issue='已核价原单已变'
            elif line.get('sku')!=raw['sku']:
                issue='已核价 SKU 不一致'
            elif type(line.get('sale'))!=int or not line.get('client'):
                issue='已核价资料不完整'
            if line.get('client'):
                assigned.append(line['client'])
            sale=line.get('sale')
        enriched.append(dict(r,product=_product(r),assigned=assigned,identity_issue=issue,booked_sale=sale))
    return enriched


def _records(db,group=None):
    """The shop owns the effective contract. Include prior per-user records for conflict resolution."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_distribution'").fetchone():
        return []
    query='SELECT * FROM local_distribution WHERE ended_at IS NULL'
    if group is not None:
        query+=' AND shop=?'
    return [dict(r) for r in db.execute(query+' ORDER BY id',() if group is None else (group,))]


def _known(rows):
    codes={r['client_code'] for r in rows if r.get('client_code')}
    clients={c for r in rows if not r.get('identity_issue') for c in r['assigned'] if c}
    # An obsolete ERP assignment cannot erase a valid name on the current original.
    for r in rows:
        if r.get('identity_issue'):
            name=order_snapshot.customer_display_name(r.get('raw_line',r).get('source_client'))
            if name and name!=order_snapshot.UNASSIGNED:
                clients.add(name)
    return codes,clients


def _party_issue(rows,terms):
    window=[r for r in rows if terms['start']<=r['ordered_at'][:10]<=terms['end']]
    codes,clients=_known(window)
    names={r['export_client'] for r in window if r.get('export_client')}
    if len(names)>1 or (names and terms.get('origin_name_digest')
                        and _digest(next(iter(names)))!=terms['origin_name_digest']):
        return '有效期内吉客云原单客户名称变化，请核对客户或拆分有效期'
    entities={r['export_entity'] for r in window if r.get('export_entity')}
    if entities-{terms.get('entity')}:
        return '有效期内结算对象不一致，请核对结算主体或拆分有效期'
    if codes-{terms['code']}:
        return '有效期内客户编号不一致，请核对编号或拆分有效期'
    if clients-{terms['client']}:
        return '有效期内客户归属不一致，请核对客户或拆分有效期'
    return ''


def _flag(records,rows):
    for record in records:
        record['party_issue']=_party_issue(rows,json.loads(record['details']))


def _validate_periods(db,path,records,shops,counts=None):
    # A salesperson cannot use a partial view to bypass contradictory identities.
    # Include out-of-scope evidence in the check, but never in the response.
    for shop,visible in shops.items():
        if not records.get(shop):
            continue
        rows=visible
        if counts is None or counts[_identity(visible[0])]!=len(visible):
            rows=_data(db,None,path,group=shop)
        _flag(records[shop],rows)


def _rules(records,who):
    out=[]
    for record in records:
        if record['ended_at'] is None:
            obj=json.loads(record['details'])
            obj.update(id=record['id'],actor=record['actor'],can_revoke=(
                who['role']=='admin' or record['actor_id']==who['id']))
            if record.get('party_issue'):
                obj['party_issue']=record['party_issue']
            obj['amounts']={p['product']:p['cents'] for p in obj['prices']}
            obj['verified']={p['product'] for p in obj['prices'] if p.get('packaging_confirmed') is True}
            out.append(obj)
    return out


def _issue(r):
    if not all(r.get(k) for k in ('sku','goods_name','unit','barcode')):
        return '商品档案不完整'
    return ''


def _match(r,rules):
    day=r['ordered_at'][:10]
    active=[a for a in rules if a['start']<=day<=a['end']]
    result=dict(state='未维护' if not rules else '有效期外',client='',entity='',code='',
                price_cents=None,linked=False,consistent=False,conflict=False,manual_review=False)
    if not active:
        return result
    a=active[0]
    if r.get('identity_issue'):
        return dict(result,state=r['identity_issue'],conflict=True)
    if len(active)!=1:
        return dict(result,state='协议有效期重叠',conflict=True)
    if a.get('party_issue'):
        return dict(result,state='有效期内客户归属冲突',conflict=True)
    code=r.get('client_code') or ''
    upstream=order_snapshot.customer_display_name(r.get('source_client'))
    if r.get('export_entity') and r['export_entity']!=a['entity']:
        return dict(result,state='结算主体冲突',conflict=True)
    if ((code and a['code']!=code)
            or (upstream and upstream!=order_snapshot.UNASSIGNED and upstream!=a['client'])
            or any(c and c!=a['client'] for c in r['assigned'])):
        return dict(result,state='客户归属冲突',conflict=True)
    result.update(client=a['client'],entity=a['entity'],code=a['code'],linked=True,
                  revision=a.get('id'),state='未确认协议价')
    if r.get('issues') or _issue(r):
        return dict(result,state=(r.get('issues') or [_issue(r)])[0],conflict=True)
    if not r.get('source_sale_unit_cents') or r['qty']<=0:
        return dict(result,state='原单金额待核',conflict=True)
    price=a['amounts'].get(r['product'])
    verified=(r['product'] in a['verified'] if 'verified' in a else
              any(p['product']==r['product'] and p.get('packaging_confirmed') is True for p in a.get('prices',[])))
    packaging_ok=not r.get('packaging_review') or (verified and bool(r.get('trade_spec')))
    if price is None:
        return dict(result,manual_review=packaging_ok)
    ok=price==r['source_sale_unit_cents'] and price*r['qty']==r['sale_cents']
    if not packaging_ok:
        return dict(result,price_cents=price,conflict=True,state='价格相同，包装待复核' if ok else '价差及包装待复核')
    if r.get('booked_sale') is not None and price!=r['booked_sale']:
        return dict(result,price_cents=price,conflict=True,manual_review=True,state='已核价与协议价不一致')
    return dict(result,price_cents=price,consistent=ok,conflict=not ok,manual_review=not ok,
                state='协议价一致' if ok else '价格有差异')


def _bound_match(r,rules):
    m=_match(r,rules)
    day=r['ordered_at'][:10]
    ids=[a['id'] for a in rules if a['start']<=day<=a['end']]
    # Do not include ERP fields changed by saving the price itself in the version.
    token=_digest([ids,_identity(r),r['product'],order_snapshot.prefill_signature(r['raw_line']),
                   r['client_code'],r['issues'],r['packaging_review']])
    source_ok=m['consistent'] or (m['state']=='已核价与协议价不一致'
              and m['price_cents']==r['source_sale_unit_cents'] and m['price_cents']*r['qty']==r['sale_cents'])
    return dict(m,token=token,qty=r['qty'],sku=r['sku'],source_ok=source_ok,conflict=m['conflict'] or not ids)


def guards(db,*,selected=None):
    """One request-local index for domain checks, independent of who may see prices."""
    if not local():
        return None
    active=defaultdict(list)
    for record in _records(db):
        active[record['shop']].append(record)
    if not active:
        return None
    from qa import distribution_sources
    try:
        path=Path(os.environ['ERP_JKY_ORDERS_FILE'])
        raw,by_shop=distribution_sources._index(path)
        if not raw:
            raise ValueError('分销订单来源缺失')
        # An invoice or a collections batch can span many different shops.
        # Resolve each selected line once, keeping the full shop context below.
        selected_shops = None if selected is None else {
            _digest(_identity(raw[k])) for k in selected if k in raw
        }
        lookup={}
        for key,records in active.items():
            ids=by_shop.get(key,())
            if not ids or (selected_shops is not None and key not in selected_shops):
                continue
            context=_context(db,[raw[k] for k in ids])
            _flag(records,context)
            rules=_rules(records,dict(role='admin'))
            for r in context:
                lookup[r['line_id']]=(r,rules)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,sqlite3.Error) as e:
        raise ValueError('分销档案与订单来源无法核对，请先刷新分销资料') from e
    memo={}
    def check(item):
        row=dict(item)
        k=row.get('line_id')
        if k not in lookup:
            return None
        r,rules=lookup[k]
        for field in ('order_no','web_order_no','ordered_at','sku','goods_name','spec','qty','sale_cents',
                      'source_sale_unit_cents','barcode','web_sub_order_no','trade_goods_name','trade_spec','trade_unit','trade_sku','unit','status','gift'):
            if field in row and row[field]!=r['raw_line'].get(field):
                raise ValueError('原单数据已变化，请重新核对分销关系')
        if k not in memo:
            memo[k]=_bound_match(r,rules)
        return dict(memo[k])
    return check


def guard(db,row):
    lookup=guards(db,selected=[row['line_id']])
    return lookup(row) if lookup else None


def _totals(results):
    return dict(linked=sum(x['linked'] for x in results),
                priced=sum(x['price_cents'] is not None for x in results),
                consistent=sum(x['consistent'] for x in results),
                conflicts=sum(x['conflict'] for x in results))


def _groups(rows):
    shops=defaultdict(list)
    for row in rows:
        shops[_identity(row)].append(row)
    return {_digest(key):sorted(batch,key=lambda r:(r['ordered_at'],r['order_no'],r['line_id']))
            for key,batch in shops.items()}


def _products(rows):
    groups=defaultdict(list)
    for r in rows:
        groups[r['product']].append(r)
    products=[]
    for key,items in groups.items():
        r=items[0]
        amounts=[i['source_sale_unit_cents'] for i in items if i['source_sale_unit_cents']]
        issue=_issue(r)
        if not issue and all(i.get('issues') or i.get('identity_issue') for i in items):
            issue=r.get('identity_issue') or r['issues'][0]
        products.append(dict(id=key,sku=r['sku'],name=r['goods_name'],unit=r['unit'],barcode=r['barcode'],
            packaging_review=any(i.get('packaging_review') for i in items),spec=r['spec'],trade_unit=r['trade_unit'],trade_spec=r['trade_spec'],trade_sku=r['trade_sku'],
            lines=len(items),min_cents=min(amounts,default=0),max_cents=max(amounts,default=0),issue=issue))
    return sorted(products,key=lambda x:-x['lines'])


def _today():
    return datetime.now(order_snapshot.BJ).date()


def _version(rows,records):
    return _digest([[(r['line_id'],r['product'],r['ordered_at'],r['client_code'],r['qty'],
                      r['sale_cents'],r['source_sale_unit_cents'],r['issues'],r['assigned'],
                      r.get('booked_sale'),r.get('identity_issue'),r.get('packaging_review'),r.get('source_version'),
                      r.get('export_client'),r.get('export_entity')) for r in rows],
                    [(a['id'],a['ended_at'],a['details'],a.get('party_issue')) for a in records]])


def _renewal(day,rules):
    return any(a['end']<day for a in rules) and not any(a['start']<=day<=a['end'] for a in rules)


def _prefill(rows):
    """A name from the export is a draft hint, not a signed settlement instruction."""
    from qa.distribution_sources import _party, _safe
    if not rows or any(r.get('identity_issue') for r in rows):
        return None
    names={r.get('export_client','') for r in rows}
    entities={r.get('export_entity','') for r in rows}
    codes,known=_known(rows)
    if len(names)!=1 or len(codes)>1 or len(entities-{''})>1:
        return None
    name=next(iter(names))
    code=next(iter(codes),'')
    if (not name or name!=_party(name) or known-{name}
            or code and (len(code)>80 or _safe(code)!=code)):
        return None
    entity=next(iter(entities)) if len(entities)==1 else ''
    return dict(client=name,code=code,entity=_party(entity),lines=len(rows),
                coded=sum(bool(r.get('client_code')) for r in rows))


def _group(rows,records,who,detail,can_manage=True):
    from qa import distribution_suggestions
    channel,account,kind=_identity(rows[0])
    rules=_rules(records,who)
    matches=[_match(r,rules) for r in rows]
    today=_today()
    now=today.isoformat()
    end=(today+timedelta(days=30)).isoformat()
    current=[a for a in rules if a['start']<=now<=a['end']]
    expired=bool(rules) and all(a['end']<now for a in rules)
    expiring=any(a['end']<=end and not any(
        b['start']<= (date.fromisoformat(a['end'])+timedelta(days=1)).isoformat() and b['end']>a['end']
        for b in rules) for a in current)
    visible=defaultdict(set)
    for r,m in zip(rows,matches):
        if m['linked']:
            visible[m['revision']].add(r['product'])
    agreements=[]
    for a in rules:
        if not can_manage and a['id'] not in visible:
            continue
        info={k:v for k,v in a.items() if k not in ('amounts','verified','origin_name_digest')}
        if not can_manage:
            info.update(reference='',code='',actor='',can_revoke=False,
                        prices=[p for p in a['prices'] if p['product'] in visible[a['id']]])
        if not detail:
            info.pop('prices',None)
        agreements.append(info)
    products=[]
    codes,clients=_known(rows) if detail and can_manage else (set(),set())
    from qa.distribution_sources import _safe
    codes={s for s in codes if len(s)<=80 and _safe(s)}
    clients={s for s in clients if len(s)<=120 and _safe(s)}
    candidate=None
    if (len(codes)==len(clients)==1 and not rules and _known(rows)==(codes,clients)
            and any(r['client_code'] in codes and not r.get('identity_issue') and
                    order_snapshot.customer_display_name(r.get('raw_line',r).get('source_client')) in clients
                    for r in rows)):
        candidate=dict(code=next(iter(codes)),client=next(iter(clients)))
    if detail:
        products=_products(rows)
        if can_manage:
            distribution_suggestions.attach(products,rows,rules)
    return dict(id=_digest(_identity(rows[0])),version=_version(rows,records) if detail else '',
        channel=channel,account=account,order_type=kind,can_manage=can_manage,
        warning='' if can_manage else '店铺涉及其他销售的订单，请由主管统一维护关系。',
        start=rows[0]['ordered_at'][:10],end=rows[-1]['ordered_at'][:10],today=now,
        missing_count=sum(not r['client_code'] for r in rows),
        orders=len({r['order_no'] for r in rows}),lines=len(rows),amount_cents=sum(r['sale_cents'] for r in rows),
        products=products,samples=[],candidate=candidate,expired=expired,expiring=expiring,
        prefill=_prefill(rows) if detail and can_manage and not rules else None,
        known_clients=sorted(clients),known_codes=sorted(codes),
        uncovered=sum(m['state'] in ('未维护','有效期外') for m in matches),
        renewal=sum(_renewal(r['ordered_at'][:10],rules) for r in rows),
        exceptions=sum(not m['consistent'] for m in matches),agreements=agreements,**_totals(matches))


def _page_number(value,limit):
    if not isinstance(value,str) or not value.isascii() or not value.isdecimal() or len(value)>6 or not 1<=int(value)<=limit:
        raise ValueError('分页参数无效')
    return int(value)


def _order_page(shops,records,who,query):
    from qa.distribution_suggestions import unit_issue
    page=_page_number(query.get('page','1'),50000)
    size=_page_number(query.get('size','12'),100)
    key=query.get('group')
    state=query.get('state','')
    q=query.get('q','')
    if len(q)>120 or len(state)>80 or any(not s.isprintable() for s in (state,q)):
        raise ValueError('请缩短搜索内容')
    terms=q.casefold().split()
    found=[]
    states=set()
    version=''
    for shop,rows in shops.items():
        if key:
            version=_version(rows,records[shop])
        rules=_rules(records[shop],who)
        for r in rows:
            m=_match(r,rules)
            if not key and m['consistent']:
                continue
            states.add(m['state'])
            if state and state!=m['state']:
                if not ((state=='异常' and not m['consistent'])
                        or (state=='冲突' and m['conflict'])
                        or (state=='缺协议价' and m['linked'] and m['price_cents'] is None)
                        or (state=='未覆盖' and m['state'] in ('未维护','有效期外'))
                        or (state=='待续签' and _renewal(r['ordered_at'][:10],rules))):
                    continue
            if terms:
                text=' '.join(str(r.get(k) or '') for k in ('order_no','web_order_no','web_sub_order_no','line_id','sku','goods_name','spec',
                            'barcode','trade_sku','trade_spec','account','channel','order_type')).casefold()
                if not all(term in text for term in terms):
                    continue
            found.append((shop,r,m))
    found.sort(key=lambda item:(item[1]['ordered_at'],item[1]['line_id']),reverse=True)
    samples=[]
    for shop,r,m in found[(page-1)*size:page*size]:
        alert=r.get('identity_issue') or next(iter(r.get('issues',[])),None) or _issue(r) or (unit_issue(r) if not m['consistent'] else '')
        m.pop('code',None)  # Customer identifiers belong to the agreement editor.
        samples.append(dict(group=shop,account=r['account'],order_type=r['order_type'],channel=r['channel'],
            order_no=r['order_no'],web_order_no=r['web_order_no'],web_sub_order_no=r.get('web_sub_order_no',''),line_id=r['line_id'],day=r['ordered_at'][:10],
            product=r['product'],unit_cents=r['source_sale_unit_cents'],qty=r['qty'],alert=alert,
            **{k:r.get(k,'') for k in FIELDS},**m))
    return dict(samples=samples,states=sorted(states),total=len(found),size=size,page=page,version=version)


def _text(raw,key,n,optional=False):
    val=raw.get(key,'')
    if not isinstance(val,str) or not val.isprintable() or len(val)>n:
        raise ValueError('资料格式或长度有误')
    val=val.strip()
    if not (optional and not val) and val.casefold() in ('','-','—','0','未知','待确认','待定','null','none','未提供'):
        raise ValueError('请填写实际客户、结算主体及协议依据')
    return val


def _day(data,k):
    s=_text(data,k,10)
    try:
        if not '2000-01-01'<=s<='2099-12-31' or date.fromisoformat(s).isoformat()!=s:
            raise ValueError
    except ValueError:
        raise ValueError('请填写正确的协议有效期') from None
    return s


def _write(db,who,namespace,rows,group,body):
    import server
    if body.get('version')!=group['version']:
        raise Changed
    action=body.get('action')
    if action not in ('preview','confirm','amend','revoke'):
        raise ValueError('操作无效')
    old=body.get('id')
    if old is not None and (type(old)!=int or action=='confirm'):
        raise ValueError('请选择当前关系')
    if old is not None or action in ('amend','revoke'):
        existing=next((a for a in group['agreements'] if a['id']==old),None)
        if not existing or not existing['can_revoke']:
            raise PermissionError
    if action=='revoke':
        reason=_text(body,'reason',200)
    else:
        data={k:_text(body,k,n,k=='code') for k,n in [('client',120),('code',80),('entity',120),('reference',200)]}
        start,end=_day(body,'start'),_day(body,'end')
        if start>end:
            raise ValueError('结束日期不得早于开始日期')
        if any(a['id']!=old and a['start']<=end and start<=a['end'] for a in group['agreements']):
            raise ValueError('已有重叠有效期，请补充现有协议或调整日期')
        issue=_party_issue(rows,dict(data,start=start,end=end))
        if issue:
            raise ValueError(issue)
        # A verified display name may be an alias for the signed customer.
        # Keep only its digest so a later import cannot silently change that alias.
        original=next((r['export_client'] for r in rows if r.get('export_client')
                       and start<=r['ordered_at'][:10]<=end),None)
        if original:
            data['origin_name_digest']=_digest(original)
        options={p['id'] for p in group['products'] if not p['issue']}
        prices=body.get('prices',[])
        if type(prices)!=list or len(prices)>len(options):
            raise ValueError('请检查协议价格行')
        packable={p['id'] for p in group['products'] if p.get('packaging_review') and p.get('trade_spec')}
        amounts={}
        for p in prices:
            if not isinstance(p,dict) or not isinstance(p.get('product'),str) or p['product'] not in options or p['product'] in amounts:
                raise ValueError('商品不属于本店、重复或仍待核对')
            if type(p.get('cents'))!=int or not 0<p['cents']<=100000000:
                raise ValueError('请核对正数协议单价，最多两位小数')
            checked=p.get('packaging_confirmed',False)
            if type(checked)!=bool or (checked and p['product'] not in packable):
                raise ValueError('请核对商品与交易规格')
            amounts[p['product']]=p['cents']
        data.update(start=start,end=end,prices=[dict(product=p['product'],cents=p['cents'],
                    packaging_confirmed=p.get('packaging_confirmed',False)) for p in prices])
        proposal=dict(data,amounts=amounts)
        if action=='preview':
            # Preview the whole shop after this change, including other periods.
            existing=_records(db,group['id'])
            _flag(existing,rows)
            rules=[a for a in _rules(existing,who) if a['id']!=old]
            rules.append(proposal)
            return _totals([_match(r,rules) for r in rows])
        reason='重新确认关系'
    db.execute(SCHEMA)
    db.execute('CREATE INDEX IF NOT EXISTS distribution_active_shop ON local_distribution(shop) WHERE ended_at IS NULL')
    if old is not None:
        updated=db.execute("""UPDATE local_distribution SET ended_at=CURRENT_TIMESTAMP,ended_by=?,reason=?
                              WHERE id=? AND shop=? AND ended_at IS NULL""",
                           (who['id'],reason,old,group['id']))
        if updated.rowcount!=1:
            raise Changed
    if action!='revoke':
        db.execute("""INSERT INTO local_distribution(scope,shop,identity,details,actor,actor_id,replaces)
                      VALUES (?,?,?,?,?,?,?)""",(namespace,group['id'],json.dumps(_identity(rows[0]),ensure_ascii=False),
                      json.dumps(data,ensure_ascii=False),who['name'],who['id'],old))
    return dict(ok=True)


def request(db,who,path,query,body=None):
    namespace,scope=_access(db,who)
    key=body.get('group') if body is not None else query.get('group')
    if body is not None or 'group' in query:
        if not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):
            raise PermissionError
    counts=Counter()
    skipped={}
    rows=_data(db,scope,path,group=key,counts=counts,skipped=skipped if not query and body is None else None)
    if body is None and query=={'replay':'1'}:
        return replay(rows)
    records=defaultdict(list)
    for a in _records(db,key):
        records[a['shop']].append(a)
    shops={k:batch for k,batch in _groups(rows).items()
           if k in records or any(not r['client_code'] for r in batch)}
    if key and key not in shops:
        raise PermissionError
    _validate_periods(db,path,records,shops,counts)
    if body is None and query.get('orders')=='1':
        return _order_page(shops,records,who,query)
    def editable(batch):
        return scope is None or scope.pooled or len(batch)==counts[_identity(batch[0])]
    if key:
        batch=shops[key]
        if body is not None and not editable(batch):
            raise PermissionError
        group=_group(batch,records[key],who,True,editable(batch))
        if body is None:
            return group
        return _write(db,who,namespace,batch,group,body)
    groups=[_group(batch,records[shop],who,False,editable(batch)) for shop,batch in shops.items()]
    days=[r['ordered_at'][:10] for r in rows]
    return dict(start=min(days,default=''),end=max(days,default=''),today=_today().isoformat(),
                groups=sorted(groups,key=lambda x:-x['missing_count']),**skipped)


def handle(env,path):
    import server
    try:
        if (not local() or env.get('REMOTE_ADDR')!='127.0.0.1' or
                str(path)!=os.environ.get('ERP_JKY_ORDERS_FILE')):
            raise PermissionError
        method=env['REQUEST_METHOD']
        if method not in ('GET','POST'):
            return '405 Method Not Allowed',dict(error='不支持此操作')
        args=parse_qs(env.get('QUERY_STRING',''),keep_blank_values=True,max_num_fields=6)
        paging=args.get('orders')==['1'] and set(args)<={'group','orders','page','size','q','state'}
        if (any(len(v)!=1 for v in args.values()) or (not paging and set(args) not in (set(),{'group'}) and args!={'replay':['1']})
                or (method=='POST' and args)):
            raise ValueError('查询条件有误')
        body=None
        if method=='POST':
            server.verify_origin(env)
            body=server.parse_json(env,max_size=65536)
            if not isinstance(body,dict):
                raise ValueError('请检查输入')
        with closing(server.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE' if method=='POST' else 'BEGIN')
            who=server.session(db,env)
            if method=='POST' and (not who or not hmac.compare_digest(
                env.get('HTTP_X_CSRF_TOKEN','').encode(),who['csrf'].encode())):
                raise PermissionError
            return '200 OK',request(db,who,path,{k:v[0] for k,v in args.items()},body)
    except PermissionError:
        return '403 Forbidden',dict(error='请使用有客户及报价权限的本地账号')
    except Changed:
        return '409 Conflict',dict(error='资料已更新，请重新打开店铺核对')
    except server.ResponseError as e:
        return f'{e.status} Request Error',dict(error=str(e))
    except ValueError as e:
        return '400 Bad Request',dict(error=str(e))
    except (OSError,sqlite3.Error,KeyError,IndexError,AttributeError,ArithmeticError,TypeError,RecursionError):
        return '503 Service Unavailable',dict(error='本地订单或关系档案暂时无法读取')


def _trial(batch, first_day, approve_packs=False):
    """No agreement or price is written. Only records before the cutoff can seed a rule."""
    batch=sorted(batch,key=lambda r:(r['ordered_at'],r['order_no'],r['line_id']))
    first=batch[0]
    cutoff=first['ordered_at'][:10] if first_day else first['ordered_at']
    seed_orders={r['order_no'] for r in batch if r['ordered_at'].startswith(cutoff)}
    seed=[r for r in batch if r['order_no'] in seed_orders]
    test=[r for r in batch if r['order_no'] not in seed_orders]
    rules={}
    for key,items in _groups(seed).items():
        seen=defaultdict(set)
        checked=set()
        for r in items:
            if (r['issues'] or _issue(r) or r['assigned'] or r.get('identity_issue')
                    or not r['source_sale_unit_cents'] or r['qty']<=0
                    or r['sale_cents']!=r['qty']*r['source_sale_unit_cents']):
                continue
            if r['packaging_review']:
                if not (approve_packs and r.get('trade_spec')):
                    continue
                checked.add(r['product'])
            seen[r['product']].add(r['source_sale_unit_cents'])
        amounts={k:next(iter(v)) for k,v in seen.items() if len(v)==1}
        # Placeholders deliberately have no business identity and never leave the trial.
        rules[key]=[dict(client='',entity='',code='',amounts=amounts,start=cutoff[:10],end='9999-12-31',
                         prices=[dict(product=p,packaging_confirmed=True) for p in checked if p in amounts])]
    results=[_match(r,rules.get(_digest(_identity(r)),[])) for r in test]
    orders=defaultdict(list)
    for r,m in zip(test,results):
        orders[r['order_no']].append(m['consistent'])
    return dict(account=first['account'],channel=first['channel'],cutoff=cutoff,
        lines=len(batch),orders=len({r['order_no'] for r in batch}),seed=len(seed),seed_orders=len(seed_orders),
        later=len(test),later_orders=len(orders),matched_orders=sum(map(all,orders.values())),
        blocked=sum(m['linked'] and m['conflict'] and m['price_cents'] is None for m in results),
        different=sum(m['price_cents'] is not None and not m['consistent'] for m in results),
        missing=sum(m['linked'] and not m['conflict'] and m['price_cents'] is None for m in results),
        **_totals(results))


def replay(rows):
    shops=defaultdict(list)
    for r in rows:
        if not r['client_code']:
            shops[(r['channel'],r['account'])].append(r)
    largest=sorted(shops,key=lambda k:(-len(shops[k]),k))[:5]
    def run(first_day,approve_packs=False):
        stores=[_trial(shops[k],first_day,approve_packs) for k in largest]
        totals=Counter()
        for s in stores:
            totals.update({k:v for k,v in s.items() if type(v)==int})
        return dict(stores=stores,totals=dict(totals))
    from qa.distribution_suggestions import rolling
    return dict(day=run(True),first=run(False),packs=run(True,True),rolling=rolling([shops[k] for k in largest]))


def decorate(db,who,out,view):
    """Attach only to visible orders. Never alter a source, posted price, or cache."""
    if not local() or not os.getenv('ERP_JKY_ORDERS_FILE'):
        return
    try:
        _,scope=_access(db,who)
        if view=='line':
            live=out.get('live') or {}
            items=[live['row']] if live.get('row') else []
        else:
            where=out['snapshot'] if view=='source' else out
            items=where.get('rows') or []
        ids={r['line_id'] for r in items if r.get('line_id')}
        if not ids:
            return
        records=defaultdict(list)
        for a in _records(db):
            records[a['shop']].append(a)
        if not records:
            return
        index={}
        path=Path(os.environ['ERP_JKY_ORDERS_FILE'])
        shops=_groups(_data(db,scope,path,ids))
        _validate_periods(db,path,records,shops)
        for key,batch in shops.items():
            if key in records:
                rules=_rules(records[key],who)
                for r in batch:
                    index[r['line_id']]=(r,rules)
        def link(item):
            pair=index.get(item.get('line_id'))
            if not pair:
                return None
            r,rules=pair
            if any(k in item and item[k]!=r[k] for k in ('order_no','web_order_no','sku','spec','ordered_at')):
                return None
            result=_bound_match(r,rules)
            if scope is not None and not scope.pooled:
                result.pop('code',None)
            return result
        if view=='line' and items:
            matched=link(items[0])
            if matched:
                out['distribution']=matched
        elif view!='line':
            where['rows']=[dict(item,distribution=match) if (match:=link(item)) else item for item in items]
    except (OSError,sqlite3.Error,KeyError,IndexError,AttributeError,ArithmeticError,ValueError,TypeError):
        # A missing/corrupt sidecar or withdrawn permission cannot make an order unreadable.
        # The transactional guards reject attempts to proceed with an unverified source.
        return
