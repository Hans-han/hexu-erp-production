"""Customer features projected strictly from the current sales scope."""
import json
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from statistics import median
import trade

VIEWS=('my_clients','my_quotes','repurchase')

def key(r):
    return (r['订单编号'],r['网店订单号'],r['货品编号'],r['规格'],Decimal(r['数量']))

def source(path, rows):
    file=path.parent/'quote-web.json'
    orders,quotes=defaultdict(list),defaultdict(list)
    if file.is_file() and not file.is_symlink() and not file.stat().st_mode&0o077 and file.stat().st_size<64000000:
        doc=json.loads(file.read_text())
        allowed={r['order_no'] for r in rows}
        for x in doc['orders']:
            if x['订单编号'] in allowed and x['网店订单号'] and x['赠品']=='否' and '取消' not in x['订单状态']:
                orders[key(x)].append(x)
        for q in doc['quotes']:
            quotes[q['客户编号'],q['货品编号']].append(q)
    return orders,quotes

def offer_decision(options,r,channel,now):
    unit=(r.get('unit') or '').strip()
    if not unit:
        return None,'原单单位待核'
    if not options:
        return None,'未找到该客户的商品报价'
    active=[]
    for q in options:
        if (q['状态']=='已生效' and not q['作废时间'] and q['货品状态']=='未修改'
            and q['有效时间（起）'] and q['有效时间（起）']<=now
            and (not q['有效时间（止）'] or q['有效时间（止）']>now)):
            active.append(q)
    if not active:
        return None,'报价未生效、已到期或已作废'
    scoped=[q for q in active if not q['销售渠道'] or q['销售渠道']==channel]
    if not scoped:
        return None,'销售渠道不符或待核'
    variants=[q for q in scoped if q['规格']==r['spec']
              and (not q['货品条码'] or q['货品条码']==r.get('barcode'))]
    if not variants:
        return None,'商品规格或条码不符或待核'
    candidates=[q for q in variants if (q['单位'] or '').strip()==unit]
    if not candidates:
        return None,'报价单位与原单不符或待核'
    if len(candidates)>1:
        return None,'多份有效报价，需人工确认'
    q=candidates[0]
    try:
        cents=Decimal(q['报价'])*100
        if cents.is_finite() and 0<cents<=100000000 and cents==int(cents):
            return dict(cents=int(cents),sheet=q['客户报价单号'],unit=unit,start=q['有效时间（起）'],end=q['有效时间（止）']),None
    except (InvalidOperation,TypeError,ValueError):
        pass
    return None,'报价金额无效，需人工确认'

def offer(options,r,channel,now):
    return offer_decision(options,r,channel,now)[0]

def cycle(days):
    dates=sorted({date.fromisoformat(d) for d in days if d})
    if len(dates)<3:return {}
    interval=round(median((b-a).days for a,b in zip(dates,dates[1:])))
    return dict(interval=interval,due=(dates[-1]+timedelta(days=interval)).isoformat())

def api_prices(docs):
    by=defaultdict(list)
    for h in docs:
        if h.get('mode')!='按规格报价' or h.get('currencyCode') not in (None,'','CNY') or not h.get('customerCode'):continue
        for g in h.get('items',[]):
            channel=str(h.get('channelId') or '')
            if channel=='0':channel=''
            if not channel and h.get('channelName'):continue
            by[h['customerCode'],g.get('goodsNo')].append(dict(zip(
                '状态 作废时间 货品状态 有效时间（起） 有效时间（止） 销售渠道 规格 单位 货品条码 报价 客户报价单号'.split(),
                [h.get('quotationStatusExplain'),h.get('invalidTime'),g.get('editStatusExplain'),h.get('expirydateBegin'),
                 h.get('expirydateEnd'),channel,g.get('skuName'),g.get('unit'),g.get('barcode'),g.get('quotedPrice'),h.get('quotationNo')])))
    return by

def project(db,who,view,path,rows,modules,observed,period=None,quote_rows=None):
    import datetime
    now=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
    orders,quotes=({} ,api_prices(quote_rows)) if period and quote_rows else source(path,rows) if not period or view=='my_quotes' else ({},defaultdict(list))
    groups={}
    payments={}
    cash=view=='my_clients' and 'collection' in modules
    if cash:
        import collection_desk as cd
        payments=cd._visible_rows(db,who,cd._access(who))[0]
    missing=0
    for r in rows:
        if r['void'] or r['gift'] or not r['qty'] or Decimal(str(r['qty']))<=0:continue
        name=r['client']
        if not name:
            missing+=1
            continue
        matches=orders.get((r['order_no'],r['web_order_no'],r['sku'],r['spec'],Decimal(str(r['qty']))),[])
        code=channel=''
        if (len(matches)==1 and name==r['source_client'] and r['source_sale_unit_cents'] is not None
            and Decimal(matches[0]['单价'])*100==r['source_sale_unit_cents']):
            code,channel=matches[0]['客户编号'],matches[0]['销售渠道']
        display=channel
        if period:
            # A shop name from a previous export cannot be used as a channel ID.
            code=r['api_code'] if name==r['source_client'] and r['api_code']!='0' else ''
            channel=r['api_channel']
            display='渠道 '+channel if channel else '渠道待核'
        identity=json.dumps([code,name,channel],ensure_ascii=False)
        group=groups.setdefault(identity,dict(id=identity,name=name,code=code,channel=display,lines=[],products={}))
        line={k:r[k] for k in ('line_id','order_no','web_order_no','goods_name','sku','spec','qty','ordered_at','status_name','source_sale_unit_cents')}
        if view=='my_clients':
            entry=payments.get('S'+r['line_id'])
            line.update(titles=r['titles'],payment={k:entry.get(k) for k in ('received','balance','status')} if entry else None)
        group['lines'].append(line)
        if view=='my_clients':continue
        sku=json.dumps([r['sku'],r['spec'],r['barcode'],r['goods_name'],r['unit']],ensure_ascii=False)
        product=group['products'].setdefault(sku,dict(**line,id=sku,days=set(),unit=r['unit']))
        if r['ordered_at'] and (not period or (r['ordered_at'][:10]>=period['since'] and r['status'] in ('6000','9090') and channel)):
            product['days'].add(r['ordered_at'][:10])
        if view=='my_quotes' and 'quote_reason' not in product:
            if not code or not r['sku']:
                product['offer'],product['quote_reason']=None,'客户编号或商品货号待核'
            else:
                options=quotes[code,r['sku']]
                if period and not quote_rows:options=[q for q in options if not q['销售渠道']]
                product['offer'],product['quote_reason']=offer_decision(options,r,channel,now)
        if view=='repurchase' and 'sales_follow' in modules:
            if 'signature' not in product:product.update(signature=r['signature'],task=r['task'],client=name)
            if r['task'] and not r['task']['done']:
                product.update(task=r['task'],signature=r['signature'],line_id=r['line_id'],order_no=r['order_no'])
    for group in groups.values():
        group['orders']=len({x['order_no'] for x in group['lines']})
        if view!='my_clients':del group['lines']
        group['products']=list(group['products'].values())
        for p in group['products']:
            dates=p.pop('days')
            p['visits']=len(dates)
            if view=='repurchase' and group['code'] and p['sku']:
                p.update(cycle(dates))
                p['lastPurchase']=max(dates,default='')
                p['recent']=sorted(dates,reverse=True)[:4]
                if p.get('due') and p['ordered_at'][:10]>p['lastPurchase']:p.pop('due')
    return dict(customers=list(groups.values()),period=period,missing=missing,observed=observed,cash=cash,today=trade.today().isoformat(),
                **({"quote_export": "orders_excel" in modules} if view=="my_quotes" else {}))


def compact(report,view,data):
    """Return a picker plus only the selected client's details or reminder page."""
    from hashlib import sha256
    groups=report['customers']
    # Keep customer names and IDs out of URLs. These references only select from
    # this request's already authorized groups and never authorize a lookup.
    for c in groups:
        c['id']=sha256(c['id'].encode()).hexdigest()[:32]
    report['directory']=[[c['id'],' · '.join(p for p in (c['name'],c['channel'],c['code'] or '编号待核') if p)]
                         for c in groups]
    selected=data.get('customer','')
    if selected:
        groups=[c for c in groups if c['id']==selected]
        if not groups:report['unavailable']=True
    elif view=='my_quotes':
        groups=next(([c] for c in groups if any(p['offer'] for p in c['products'])),groups[:1])
    if view!='repurchase':
        report['customers']=groups[:1]
        return
    report.pop('customers')
    phases={'待回访':0,'即将复购':0,'已安排':0,'已跟进':0,'记录不足':0,'全部':0}
    tab=data.get('phase','待回访')
    q=data.get('q','').strip().lower()
    raw=str(data.get('page',1))
    if tab not in phases or len(q)>180 or not raw.isascii() or not raw.isdigit() or not 1<=len(raw)<=6 or int(raw)<1:
        raise ValueError('请核对回访条件和页码')
    rows=[]
    for c in groups:
        customer={k:c[k] for k in ('id','name','channel','code')}
        for p in c['products']:
            task=p.get('task')
            phase=('已安排' if task and not task['done'] else
                   '已跟进' if task and task['note'].startswith('回访复购需求') else
                   '记录不足' if not p.get('due') else
                   '待回访' if p['due']<=report['today'] else '即将复购')
            phases['全部']+=1
            phases[phase]+=1
            if tab not in ('全部',phase):continue
            if q and not any(q in (field or '').lower() for field in (c['name'],p['sku'],p['goods_name'],p['spec'])):continue
            rows.append((p,customer))
    rows.sort(key=lambda pair:pair[0].get('due') or '9999')
    size=20
    page=int(raw) if (int(raw)-1)*size<len(rows) else 1
    report.update(counts=phases,page=page,size=size,total=len(rows),
                  reminders=[dict(p,customer=c) for p,c in rows[(page-1)*size:page*size]])
