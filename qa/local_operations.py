"""Admin-only, read-only operating views over the local warehouse, sales and ticket ledgers."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

import order_snapshot as snap
from qa import jky_full_stock as stock, local_wms as wms, local_platform_after as platform_after, local_restock_evidence as restock

PRODUCTS={'产品管理','绑定产品辅料管理','补货建议','全平台补货建议'}
ORDERS={'平台订单','订单管理','自发货管理','订单规则','订单标发','运营计划','运营待办'}


def _params(query):
    if (type(query) is not dict or set(query)-{'feature','query','warehouse','status','offset','limit','days','floor','created_from','created_to','created_missing'}
        or any(type(v) is not str or not v.isprintable() or len(v)>120 for v in query.values())
        or query.get('feature') not in PRODUCTS|ORDERS|{'售后订单'}):
        raise ValueError('运营查询范围无效')
    low,high=query.get('created_from',''),query.get('created_to','')
    missing=query.get('created_missing','')
    if (missing not in ('','0','1') or low and high and low>high or
            (low or high) and missing=='1' or
            query['feature']!='产品管理' and (low or high or missing=='1')):
        raise ValueError('创建时间筛选无效')
    for day in (low,high):
        if day:
            snap.checked_until(day)
    values=[]
    for key,default,lo,hi in [('offset',0,0,300000),('limit',50,1,100),('days',7,1,90),('floor',0,0,999999)]:
        v=query.get(key,str(default))
        if not re.fullmatch('[0-9]{1,6}',v) or not lo<=int(v)<=hi:
            raise ValueError('查询参数超限')
        values.append(int(v))
    return values


def _created(raw):
    # Inventory observation / latest change timestamps are not product creation.
    value=raw.get('goodsCreateTime') or raw.get('goodsCreatedAt')
    if isinstance(value,str):
        try:
            t=snap.date_time(value)
            if t.year>=2000 and t<=snap._now():
                return value
        except ValueError:
            pass
    return ''


def _times(root,catalog):
    """Do not join a time using a fuzzy name, an ambiguous code, or opposing barcodes."""
    path=root/'product-times.json'
    if not path.exists() and not path.is_symlink():
        return {}
    with open(path,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW|os.O_NONBLOCK)) as file:
        info=os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_nlink!=1
                or info.st_mode&0o077 or not 0<info.st_size<=16*1024*1024):
            raise ValueError('商品时间资料必须为私有文件')
        doc=json.loads(file.read(info.st_size),object_pairs_hook=stock.jackyun_api._unique)
    if (type(doc) is not dict or doc.get('format')!='goods-times.v1'
            or type(doc.get('rows')) is not list or len(doc['rows'])>100000):
        raise ValueError('商品时间资料格式无效')
    by_sku=defaultdict(list)
    by_barcode=Counter()
    for entry in doc['rows']:
        if type(entry) is not dict:
            raise ValueError('商品时间行无效')
        sku,barcode=entry.get('sku'),entry.get('barcode','')
        if not all(type(x) is str and len(x)<=512 and x.isprintable() and x==x.strip() for x in (sku,barcode)):
            raise ValueError('商品编码格式无效')
        if barcode:
            by_barcode[barcode]+=1
        if sku:
            by_sku[sku].append((barcode,_created({'goodsCreateTime':entry.get('created_at')})))
    candidates=defaultdict(set)
    attributes=defaultdict(set)
    for row in catalog:
        sku,barcode,identifier=row['goodsNo'],row['skuBarcode'],row['skuId']
        attributes[identifier].add((sku,barcode))
        candidates[('sku',sku)].add(identifier)
        if barcode:
            candidates[('barcode',barcode)].add(identifier)
    result={}
    for identifier,fields in attributes.items():
        if len(fields)!=1:
            continue
        sku,barcode=next(iter(fields))
        choices=by_sku.get(sku,[])
        if barcode and (by_barcode[barcode]>1 or len(candidates[('barcode',barcode)])!=1):
            continue
        exact=[v for code,v in choices if barcode and code==barcode]
        if len(exact)==1 and exact[0]:
            result[identifier]=exact[0]
        elif len(choices)==1 and len(candidates[('sku',sku)])==1:
            code,stamp=choices[0]
            if stamp and not (code and barcode) and (not code or
                (by_barcode[code]==1 and not candidates.get(('barcode',code)))):
                if not (barcode and by_barcode[barcode]):
                    result[identifier]=stamp
    return result


def _stock(root,orders,feature,days,floor):
    out=dict(state='unconfigured',observed_at=None,summary={})
    path=root/'stock.json'
    import full_runtime
    if full_runtime.enabled() and os.getenv('ERP_JKY_INVENTORY_FILE'):
        import jackyun_report
        catalog=jackyun_report.load_report(os.environ['ERP_JKY_INVENTORY_FILE'])
        if catalog.get('kind')!='inventory':return [],out
        doc=dict(rows=catalog['rows'],end=catalog['end'])
    else:
        if not path.exists():return [],out
        doc=stock._read(path)
        catalog=stock._stock(doc)
    times=_times(root,catalog['rows']) if feature=='产品管理' else {}
    stamp=doc['end']
    out.update(state='stale' if snap._now()-snap.date_time(stamp)>timedelta(hours=4) else 'ready',observed_at=stamp)
    per_warehouse='补货' in feature
    grouped=defaultdict(list)
    identities=defaultdict(set)
    for r,original in zip(catalog['rows'],doc['rows']):
        r['created_at']=_created(original)
        grouped[(r['skuId'],r['warehouseId'] if per_warehouse else '')].append(r)
        identities[r['goodsNo']].add(r['skuId'])
    demand={}
    interval=None
    if '补货' in feature:
        inbound, supply_gap=restock.read(root,stamp,restock.fingerprint(catalog))
        with wms._open(orders) as idx:
            meta=idx.summary
            start,end=map(snap.date_time,(meta['start'],meta['end']))
            out['summary'].update(start=meta['start'],end=meta['end'])
            coverage=meta.get('coverage')
            if coverage:
                out['summary'].update(coverage=coverage)
            if coverage or os.getenv('ERP_LOCAL_CALENDAR')=='1' and os.getenv('ERP_LOCAL_EXPORT')!='1':
                # Window metadata may span uncollected days; only use the verified uninterrupted tail.
                begin=start.date()+timedelta(days=int(start.strftime('%H:%M:%S')!='00:00:00'))
                if coverage:
                    begin=max(begin,date.fromisoformat(coverage['since']))
                stop=end.date()+timedelta(days=int(end.strftime('%H:%M:%S')=='23:59:59'))
                interval=(stop-begin).days
                if interval>0:
                    dimension="coalesce(nullif(inventory_warehouse_name,''),warehouse_name)" if per_warehouse else "''"
                    sql=f"""SELECT sku,{dimension},barcode,spec,unit,sum(qty),count(distinct nullif(source_platform,'')),
                        sum(CASE WHEN combo_role<>'' OR combo_sku<>'' THEN 1 ELSE 0 END)
                        FROM (SELECT {idx.columns} FROM main.lines)
                        WHERE status='9090' AND ordered_at>=? AND ordered_at<? AND sku<>''
                        GROUP BY 1,2,3,4,5"""
                    demand=defaultdict(list)
                    for code,warehouse,barcode,spec,unit,qty,count,combo in idx.db.execute(sql,(str(begin),str(stop))):
                        demand[code,warehouse].append((barcode,spec,unit,qty,count,combo))
                    out['summary'].update(days=interval,first=str(begin),last=str(stop-timedelta(days=1)))
            if out['state']=='stale':
                out['summary']['blocked']='库存快照超过 4 小时'
            elif not interval or interval<1:
                out['summary']['blocked']='没有连续、完整的下单日'
            elif coverage and not coverage['archive']:
                out['summary']['blocked']='归档订单尚未核齐'
            elif snap.date_time(stamp).date()<stop:
                out['summary']['blocked']='库存快照早于销量统计截止'

    if '补货' in feature and not out['summary'].get('blocked') and supply_gap:
        out['summary']['blocked']=supply_gap

    warehouses=defaultdict(set)
    for r in catalog['rows']:
        warehouses[r['warehouseName']].add(r['warehouseId'])
    rows=[]
    for (key,wh),parts in grouped.items():
        head=parts[0]
        sku=head['goodsNo']
        whs=sorted({r['warehouseName'] for r in parts})
        same=len({(r['goodsNo'],r['goodsName'],r['skuName'],r['unitName']) for r in parts})==1
        created={r['created_at'] for r in parts if r['created_at']}
        if key in times:
            created.add(times[key])
        available=sum(r['useQuantity'] for r in parts) if same else None
        item=dict(key=key+('/'+wh if wh else ''),sku=sku,sku_id=key,goods_name=head['goodsName'],
            barcode=head['skuBarcode'],spec=head['skuName'] or head.get('displaySpec',''),unit=head['unitName'],
            created_at=next(iter(created)) if len(created)==1 else '',warehouses=whs,available=available,
            parts=[dict(warehouse=r['warehouseName'],available=r['useQuantity']) for r in parts])
        if '补货' in feature:
            unique=same and len(identities[sku])==1 and sku and len(warehouses[whs[0]])==1
            variants=demand.get((sku,whs[0]),[]) if unique else []
            matched=(len(variants)==1 and not variants[0][-1]
                     and all((head['skuBarcode'],head['skuName'],head['unitName']))
                     and variants[0][:3]==(head['skuBarcode'],head['skuName'],head['unitName']))
            sold,platforms=variants[0][3:5] if matched else (None,None)
            evidence=inbound.get((head['ownerId'],head['warehouseId'],key,head['unitName']))
            status=('仓库或规格待核' if not unique or (variants and not matched) else out['summary'].get('blocked')
                    or ('无匹配销量依据' if sold is None else '该仓 SKU 未核待发、在途或交期' if evidence is None else ''))
            lead,pending,on_time,later=evidence if evidence is not None else (None,None,None,None)
            target=max(floor,(sold*(days+lead)+interval-1)//interval) if not status else None
            qty=max(0,target+pending-available-on_time) if target is not None and available is not None else None
            item.update(sold=sold,platforms=platforms,target=target,suggested=qty,
                        lead_days=lead,pending=pending,on_time=on_time,later=later,
                        status=status or ('建议补货' if qty else '无需补货'))
        else:
            item['status']='资料冲突' if not same or len(created)>1 else '可用不足' if available<=0 else '有可用量'
        rows.append(item)
    if '补货' in feature:
        out['summary']['matched']=sum(r['sold'] is not None for r in rows)
    rows.sort(key=lambda r:(-(r.get('suggested') or 0),r.get('sold') is None,-(r.get('sold') or 0),
                            r.get('available') or 0,r['sku'],r['key']))
    return rows,out


def _after():
    rows=[]
    path=Path(os.environ['ERP_DB']) if os.environ.get('ERP_DB') else None
    # Sales desk work orders and platform refund records are distinct sources.
    # The order snapshot has no authenticated platform returns feed.
    out=dict(state='unconfigured',observed_at=None,
             summary=dict(platform_source='not_connected',local_ticket_count=None))
    if not path or not path.exists():
        return rows,out
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise PermissionError('本机账套权限无效')
    with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sd_lines'").fetchone():
            return rows,out
        for key,payload in db.execute('SELECT line_id,payload FROM sd_lines'):
            obj=json.loads(payload)
            source=obj['source']
            if key!=source['line_id']:
                raise ValueError('售后来源不一致')
            for i,t in enumerate(obj['tickets'],1):
                rows.append(dict(key=key+'/'+str(i),order_no=source['order_no'],web_order_no=source.get('web_order_no',''),
                    sku=source['sku'],goods_name=source['goods_name'],status=t['state'],kind=t['kind'],day=t['day'],
                    qty=t['qty'],refund=t['refund'],warehouses=[]))
    rows.sort(key=lambda r:(r['day'],r['key']),reverse=True)
    out['state']='ready'
    out['summary']['local_ticket_count']=len(rows)
    return rows,out


def _orders(orders,feature,query,offset,limit):
    with wms._open(orders) as index:
        db=index.db
        meta=index.summary
        # Logistics status never implies a merchant's shipping method.
        stage="CASE WHEN audit_status IN ('待审核','审核中','待复核') THEN audit_status ELSE logistics_status END"
        terms,args=[],[]
        if feature in ('订单管理','平台订单','订单规则','运营计划'):
            stage="CASE WHEN status IN ('1010','1020') THEN audit_status ELSE coalesce(nullif(status_label,''),status) END"
        if feature=='运营待办':
            terms.append(f"{stage} IN ('待审核','审核中','待复核','待发货','部分发货','取消失败','递交失败')")
        if feature in ('订单标发','自发货管理'):
            terms.append("status NOT IN ('5010','5020','5030','4122','9090','6000','3010') AND signed_at=''")
        statuses=dict(db.execute(f'SELECT {stage},count(*) FROM tasks'+snap._where(terms)+' GROUP BY 1'))
        if feature in ('平台订单','订单管理','运营计划','运营待办','订单标发','自发货管理'):
            statuses = {'待审核':0,'审核中':0, **statuses}
        if query.get('status'):
            terms.append(f'{stage}=?')
            args.append(query['status'])
        if query.get('warehouse'):
            terms.append('warehouse=?')
            args.append(query['warehouse'])
        search=query.get('query','').strip()
        if search:
            terms.append(f"""(instr(search_text,lower(?))>0 OR order_no IN
                (SELECT order_no FROM (SELECT {index.columns} FROM main.lines)
                  WHERE instr(lower(sku||char(10)||goods_name||char(10)||source_platform),lower(?))>0))""")
            args.extend([search,search])
        clause=snap._where(terms)
        total=db.execute('SELECT count(*) FROM tasks'+clause,args).fetchone()[0]
        sql=f"""SELECT order_no,web_order_no,ordered_at,client,warehouse,carrier,tracking_no,
             status code,{stage} status,audit_status,logistics_status FROM tasks{clause}
             ORDER BY ordered_at DESC,order_no LIMIT ? OFFSET ?"""
        result={r['order_no']:dict(r,items=[]) for r in db.execute(sql,(*args,limit,offset))}
        if result:
            marks=','.join('?' for _ in result)
            for row in db.execute(f'SELECT {index.columns} FROM main.lines WHERE order_no IN ({marks}) ORDER BY order_no,line_id',tuple(result)):
                line=snap._checked_row(dict(row))
                item={k:line[k] for k in ('line_id','goods_name','sku','spec','qty','source_platform','web_order_no','sale_cents')}
                result[row['order_no']]['items'].append(item)
        for r in result.values():
            items=r['items']
            r.update(key=items[0]['line_id'],platform='、'.join(sorted({i['source_platform'] for i in items if i['source_platform']})),
                     qty=sum(i['qty'] for i in items),sale=sum(i['sale_cents'] for i in items) if all(i['sale_cents'] is not None for i in items) else None,
                     candidate=r['logistics_status']=='待发货' and r['audit_status']=='已审核' and bool(r['carrier'] and r['tracking_no']))
        if feature in ('平台订单','订单管理') and result:
            stamp,tickets,_,_=platform_after.projects(Path(orders).absolute().parent,index)
            by_order=defaultdict(list)
            for ticket in tickets:
                if ticket['line_id']:
                    by_order[ticket['order_no']].append(ticket)
            for order_no,row in result.items():
                cases=by_order.get(order_no,[])
                row['platform_after']=dict(state='identified' if cases else 'not_verified' if stamp else 'not_connected',
                    case_count=len(cases),cases=cases[:10])
        return dict(state='stale' if snap._now()-snap.date_time(meta['end'])>snap.STALE_AFTER else 'ready',
                    observed_at=meta['observed_at'],summary=dict(start=meta['start'],end=meta['end'],coverage=meta.get('coverage')),
                    statuses=statuses,warehouses=meta['warehouses'],total=total,rows=list(result.values()))


def report(root,orders,query):
    offset,limit,days,floor=_params(query)
    root=Path(root).absolute()
    if wms._identity(orders)[0].parent!=root:
        raise PermissionError('不可跨账套查询')
    feature=query['feature']
    if feature in ORDERS:
        return _orders(orders,feature,query,offset,limit)
    rows,out=_after() if feature=='售后订单' else _stock(root,orders,feature,days,floor)
    if feature=='售后订单':
        with wms._open(orders) as index:
            stamp,tickets,_,_=platform_after.projects(root,index)
        if stamp:
            out['state']='ready'
            out['observed_at']=stamp
            out['summary'].update(platform_source='snapshot',platform_ticket_count=len(tickets),
                platform_unmatched=sum(t['match']!='已关联' for t in tickets))
            rows=sorted(rows+tickets,key=lambda r:(r['day'],r['key']),reverse=True)
    if feature=='产品管理':
        out['summary']['dated']=sum(bool(r['created_at']) for r in rows)
        out['summary']['undated']=len(rows)-out['summary']['dated']
        low,high=query.get('created_from',''),query.get('created_to','')
        if query.get('created_missing')=='1':
            rows=[r for r in rows if not r['created_at']]
        elif low or high:
            rows=[r for r in rows if r['created_at'] and (not low or low<=r['created_at'][:10])
                  and (not high or r['created_at'][:10]<=high)]
    statuses=Counter(r['status'] for r in rows)
    warehouses=sorted({name for r in rows for name in r['warehouses'] if name})
    term=query.get('query','').strip().casefold()
    selected=[r for r in rows if (not query.get('warehouse') or query['warehouse'] in r['warehouses'])
              and (not query.get('status') or query['status']==r['status'])
              and (not term or any(term in str(r.get(k,'')).casefold() for k in (
                  'order_no','web_order_no','sku','sku_id','goods_name','spec','barcode','kind','case_id','web_sub_order_no')))]
    return dict(out,statuses=dict(statuses),warehouses=warehouses,total=len(selected),rows=selected[offset:offset+limit])
