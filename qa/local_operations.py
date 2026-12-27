"""Admin-only, read-only operating views over the local warehouse, sales and ticket ledgers."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

import order_snapshot as snap
from qa import jky_full_stock as stock, local_wms as wms, local_platform_after as platform_after, local_restock_evidence as restock, restock_catalog, restock_web

PRODUCTS={'产品管理','绑定产品辅料管理','补货建议','全平台补货建议'}
ORDERS={'平台订单','订单管理','自发货管理','订单规则','订单标发','运营计划','运营待办'}

def _binding_ref(parts):
    # Identity is shared across warehouses. Stock counts and collection time may change.
    fields=('ownerId','skuId','goodsNo','goodsName','skuName','displaySpec','skuBarcode','unitName')
    facts={tuple(r.get(k,'') for k in fields) for r in parts}
    first=parts[0]
    if len(facts)!=1 or not first['goodsNo'] or not first['unitName'] or len(first['unitName'])>80:
        return ''
    return hashlib.sha256(json.dumps(next(iter(facts)),separators=(',',':')).encode()).hexdigest()


def _verify_materials(changed):
    path=wms._identity(Path(os.environ['ERP_JKY_ORDERS_FILE']))[0]
    products,_=_stock(path.parent,path,'绑定产品辅料管理',7,0)
    current={r['key']:r for r in products if r['binding_ref'] and r['status']!='资料冲突'}
    for row in changed:
        main=current.get(row['code'])
        material=current.get(row['material'])
        if (not main or not material or row.get('action')!='辅料'
                or row.get('unit')!=main['unit'] or row.get('material_unit')!=material['unit']
                or row.get('source_ref')!=main['binding_ref'] or row.get('material_ref')!=material['binding_ref']
                or row.get('sku')!=main['sku'] or row.get('goods_name','')!=main['goods_name']
                or row.get('material_name')!=' · '.join(filter(None,(material['goods_name'],material['sku'],material['spec'])))):
            raise ValueError('商品、辅料或单位已变化，请重新核对用量')


def validate_materials(rows,previous=None):
    """A component may serve many products; direct and indirect self-use are invalid."""
    if previous is not None:
        old={r['id']:r for r in previous}
        changed=[r for r in rows if r['feature']=='绑定产品辅料管理' and old.get(r['id'])!=r]
        if not changed:
            return  # Legacy drafts may be kept or deleted without blocking other work.
        _verify_materials(changed)
    edges=defaultdict(set)
    incoming=Counter()
    for row in rows:
        if row['feature']!='绑定产品辅料管理':
            continue
        code=row['code'].strip()
        material=row.get('material','').strip()
        if (not material or not code or row.get('qty') is None or material==code
                or material in edges[code] or code!=row['code'] or material!=row['material']):
            raise ValueError('请核对主商品、辅料和用量，重复绑定请修改原记录')
        edges[code].add(material)
        incoming[material]+=1
        incoming.setdefault(code,0)
    free=[code for code,count in incoming.items() if not count]
    while free:
        for material in edges.get(free.pop(),()):
            incoming[material]-=1
            if not incoming[material]:
                free.append(material)
    if any(incoming.values()):
        raise ValueError('辅料不能循环绑定，请先解除反向关联')


def _params(query):
    if (type(query) is not dict or set(query)-{'feature','query','warehouse','status','offset','limit','days','floor','created_from','created_to','created_missing',
            'order_from','order_to','candidate','source','platform','material_refs'}
        or any(type(v) is not str or not v.isprintable() or len(v)>120 for v in query.values())
        or query.get('feature') not in PRODUCTS|ORDERS|{'售后订单'}):
        raise ValueError('运营查询范围无效')
    feature=query['feature']
    if 'material_refs' in query and query!={'feature':'绑定产品辅料管理','material_refs':'1'}:
        raise ValueError('辅料校验参数无效')
    first,last=query.get('order_from',''),query.get('order_to','')
    if ((first or last) and feature not in ORDERS or first and last and first>last
            or query.get('candidate','') not in ('','1')
            or query.get('candidate') and feature!='订单标发'):
        raise ValueError('请核对订单日期及标发筛选范围')
    for day in (first,last):
        if day:
            snap.checked_until(day)
    if (query.get('source','') not in ('','erp','jackyun_platform','web')
            or query.get('source') and feature!='售后订单'
            or query.get('platform') and feature!='补货建议'):
        raise ValueError('请核对售后来源和补货平台')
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


def _stock(root,orders,feature,days,floor,platform=''):
    out=dict(state='unconfigured',observed_at=None,summary={})
    path=root/'stock.json'
    import full_runtime
    if full_runtime.enabled():
        if not full_runtime.readable('stock.json'):
            return [],out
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
    by_sku=defaultdict(list)
    for r,original in zip(catalog['rows'],doc['rows']):
        r['created_at']=_created(original)
        grouped[(r['skuId'],r['warehouseId'] if per_warehouse else '')].append(r)
        identities[r['goodsNo']].add(r['skuId'])
        by_sku[r['skuId']].append(r)
    refs={k:_binding_ref(parts) for k,parts in by_sku.items()}
    demand=defaultdict(dict)
    platforms=set()
    restored=Counter()
    interval=None
    if '补货' in feature:
        digest=restock.fingerprint(catalog)
        inbound,supply_gap=restock.read(root,stamp,digest,catalog=catalog)
        web_rows,web_summary=restock_web.read(root,catalog,digest)
        if web_summary:
            out['summary']['web_stock']=web_summary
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
                    # Reference lookups only enrich missing fields in this read.
                    # Never modify the original order, stock or price records.
                    refs_auto=restock_catalog.strong_matches(root,catalog['rows'])
                    context="goods_name,trade_sku,trade_spec,trade_unit" if refs_auto else "'','','',''"
                    sql=f"""SELECT sku,{dimension},barcode,spec,unit,coalesce(trim(source_platform),''),sum(qty),
                        sum(CASE WHEN combo_role<>'' OR combo_sku<>'' THEN 1 ELSE 0 END),{context},count(*)
                        FROM (SELECT {idx.columns} FROM main.lines)
                        WHERE status='9090' AND ordered_at>=? AND ordered_at<? AND sku<>''
                        GROUP BY 1,2,3,4,5,6,9,10,11,12"""
                    for code,warehouse,barcode,spec,unit,channel,qty,combo,name,tsku,tspec,tunit,n in idx.db.execute(sql,(str(begin),str(stop))):
                        key=restock_catalog.restore(refs_auto,code,name,barcode,spec,unit,tsku,tspec,tunit,combo)
                        if key!=(barcode,spec,unit):
                            restored[code,warehouse]+=n
                        entry=demand[code,warehouse].setdefault(key,{})
                        previous,old_combo=entry.get(channel,(0,0))
                        entry[channel]=(qty+previous,combo+old_combo)
                        if channel:
                            platforms.add(channel)
                    out['summary'].update(days=interval,first=str(begin),last=str(stop-timedelta(days=1)))
            out.update(platforms=sorted(platforms))
            out['summary'].update(platform=platform,stock_scope='warehouse',cover_days=days,minimum=floor)
            # Keep the primary status stable for existing table filters, while
            # explaining every independent missing input before users retry.
            blockers=[]
            if out['state']=='stale':
                blockers.append('库存快照超过 4 小时')
            if not interval or interval<1:
                blockers.append('没有连续、完整的下单日')
            if coverage and not coverage['archive']:
                blockers.append('归档订单尚未核齐')
            if interval and interval>0:
                if snap.date_time(stamp).date()<stop:
                    blockers.append('库存快照早于销量统计截止')
                elif snap.date_time(stamp).date()>stop+timedelta(days=1):
                    blockers.append('销量统计与库存快照相隔超过一天')
            if supply_gap:
                blockers.append(supply_gap)
            if blockers:
                out['summary'].update(blocked=blockers[0],blockers=blockers)

    warehouses=defaultdict(set)
    for r in catalog['rows']:
        warehouses[r['warehouseName']].add(r['warehouseId'])
    rows=[]
    for (key,wh),parts in grouped.items():
        head=parts[0]
        sku=head['goodsNo']
        whs=sorted({r['warehouseName'] for r in parts})
        same=len({(r['ownerId'],r['goodsNo'],r['goodsName'],r['skuName'],r['skuBarcode'],r['unitName']) for r in parts})==1
        created={r['created_at'] for r in parts if r['created_at']}
        if key in times:
            created.add(times[key])
        available=sum(r['useQuantity'] for r in parts) if same and all(type(r['useQuantity']) is int for r in parts) else None
        if available is not None and abs(available)>=2**53:
            available=None
        item=dict(key=key+('/'+wh if wh else ''),sku=sku,sku_id=key,binding_ref=refs[key],goods_name=head['goodsName'],
            barcode=head['skuBarcode'],spec=head['skuName'] or head.get('displaySpec',''),unit=head['unitName'],
            created_at=next(iter(created)) if len(created)==1 else '',warehouses=whs,available=available,
            parts=[dict(warehouse=r['warehouseName'],available=r['useQuantity']) for r in parts])
        if '补货' in feature:
            unique=same and len(parts)==1 and len(identities[sku])==1 and sku and whs[0] and len(warehouses[whs[0]])==1
            variants=demand.get((sku,whs[0]),{}) if unique else {}
            ident=(head['skuBarcode'],head['skuName'],head['unitName'])
            channels=variants.get(ident,{}) if len(variants)==1 and all(ident) else {}
            scope_issue=''
            if not same or len(parts)!=1:
                scope_issue='同一仓库的货主或库存记录不唯一'
            elif not sku or len(identities[sku])!=1:
                scope_issue='货号缺失或对应多个库存 SKU'
            elif not whs[0] or len(warehouses[whs[0]])!=1:
                scope_issue='仓库名称缺失或对应多个仓库编号'
            elif len(variants)>1:
                scope_issue='同仓同货号存在多种条码、规格或单位组合'
            elif variants and not channels:
                fields=[name for name,a,b in zip(('条码','规格','单位'),ident,next(iter(variants))) if not a or a!=b]
                scope_issue='库存与订单的'+'、'.join(fields)+'缺失或不一致'
            elif any(combo for _,combo in channels.values()):
                scope_issue='组合装需先核对套装与单件的换算关系'
                channels={}
            if platform and platform not in channels:
                continue
            sold=sum(q for q,_ in channels.values()) if channels else None
            # Platforms share one warehouse stock balance. Allocate it only once.
            breakdown=[dict(name=c,qty=v[0]) for c,v in sorted(channels.items(),key=lambda pair:(-pair[1][0],pair[0]))]
            evidence=inbound.get((head['ownerId'],head['warehouseId'],key,head['unitName']))
            # Warehouse exports are a separate observation, never a source of
            # authority for available stock, lead time or new purchase advice.
            web=web_rows.get((head['ownerId'],head['warehouseId'],key))
            if web and len(parts)==1:
                item['web_stock']=web
                if (web['changed'] or web['purchase_conflict']
                        or evidence and web['purchasing']!=evidence[2]+evidence[3]):
                    item['supply_issue']='分仓导出与原库存或在途明细不一致'
                    evidence=None
            purchasing=head.get('purchasingQuantity')
            supply_conflict=bool(evidence and purchasing is not None and (
                type(purchasing) is not int or purchasing != evidence[2]+evidence[3]))
            if supply_conflict:
                evidence=None
            if type(purchasing) is int and 0<=purchasing<2**53 and len(parts)==1:
                item['purchasing']=purchasing
            if supply_conflict:
                item['supply_issue']='采购在途总量与已核明细不一致'
            status=('仓库或规格待核' if not unique or (variants and not channels) else '可用库存待核' if available is None
                    else '销售仓库待核' if (sku,'') in demand else item.get('supply_issue') or out['summary'].get('blocked')
                    or ('无匹配销量依据' if sold is None else '该仓 SKU 未核待发、在途或交期' if evidence is None else ''))
            lead,pending,on_time,later=evidence if evidence is not None else (None,None,None,None)
            target=max(floor,(sold*(days+lead)+interval-1)//interval) if not status else None
            qty=max(0,target+pending-available-on_time) if target is not None and available is not None else None
            if qty is not None and max(target,qty)>=2**53:
                qty=target=None
                status='数量超出范围，需人工复核'
            if sold is not None and restored[sku,whs[0]]:
                item['restored_lines']=restored[sku,whs[0]]
            if scope_issue:
                item['scope_issue']=scope_issue
            item.update(sold=sold,platforms=sum(bool(c) for c in channels) if channels else None,channels=breakdown,
                        platform_sold=channels[platform][0] if platform else None,target=target,suggested=qty,
                        lead_days=lead,pending=pending,on_time=on_time,later=later,
                        status=status or ('建议补货' if qty else '无需补货'))
        else:
            item['status']='资料冲突' if available is None or len(created)>1 else '可用不足' if available<=0 else '有可用量'
        rows.append(item)
    if '补货' in feature:
        out['summary'].update(matched=sum(r['sold'] is not None for r in rows),
            restored_lines=sum(r.get('restored_lines',0) for r in rows),
            restored_items=sum('restored_lines' in r for r in rows),
            scope_pending=sum(r['status']=='仓库或规格待核' for r in rows),
            supply_verified=sum(r['lead_days'] is not None for r in rows))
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
        sql='SELECT line_id,payload FROM sd_lines'
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sd_adjustment_events'").fetchone():
            import sales_adjustments
            sql=f'SELECT line_id,payload FROM ({sales_adjustments.effective_sql()})'
        for key,payload in db.execute(sql):
            obj=json.loads(payload)
            source=obj['source']
            if key!=source['line_id']:
                raise ValueError('售后来源不一致')
            for i,t in enumerate(obj['tickets'],1):
                rows.append(dict(source='erp',key=key+'/'+str(i),order_no=source['order_no'],web_order_no=source.get('web_order_no',''),
                    sku=source['sku'],goods_name=source['goods_name'],status=t['state'],kind=t['kind'],day=t['day'],
                    qty=t['qty'],refund=t['refund'],warehouses=[]))
    rows.sort(key=lambda r:(r['day'],r['key']),reverse=True)
    out['state']='ready'
    out['summary']['local_ticket_count']=len(rows)
    return rows,out


def _web_after(path,index):
    """One lead per web case. Never allocate the same header refund across candidate lines."""
    from qa import invoice_web_screen as web
    document=path.with_name(web.FILE)
    try:
        stamp=wms._private_file(document)
    except FileNotFoundError:
        return [],{}
    if stamp[3]>16_000_000:
        raise ValueError('网页初筛文件过大')
    with open(document,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as handle:
        content=handle.read(stamp[3]+1)
    if len(content)!=stamp[3] or stamp!=wms._private_file(document):
        raise ValueError('网页初筛已变更')
    doc=json.loads(content,object_pairs_hook=platform_after._uniq)
    revision=hashlib.sha256(content).hexdigest()[:20]
    if (doc['version']!=1 or doc['bound']!=web._bound(path) or type(doc['matches']) is not list
            or len(doc['matches'])>50000 or snap.date_time(doc['loaded_at'])>snap._now()):
        raise ValueError('网页初筛与账套不一致')
    wanted=set()
    for case in doc['matches']:
        ids=case['lines']
        if (type(ids) is not list or not ids or len(set(ids))!=len(ids)
                or any(type(k) is not str or not re.fullmatch(r'JKY-[0-9a-f]{64}',k) for k in ids)
                or case['exact'] is not None and case['exact'] not in ids
                or type(case['pending']) is not bool):
            raise ValueError('网页初筛行无效')
        wanted.update(ids)
    sales={r['line_id']:r for r in index.db.execute("""SELECT line_id,order_no,web_order_no,goods_name,
          ordered_at,sku,qty FROM main.lines WHERE line_id IN (SELECT value FROM json_each(?))""",
          (json.dumps(sorted(wanted)),))}
    if wanted!=sales.keys():
        raise ValueError('网页初筛关联原单缺失')
    totals=web._project(doc,sales.values())
    statuses={'success':'网页退款成功','closed':'网页退款关闭','other':'网页退款状态待核'}
    rows=[]
    for n,case in enumerate(doc['matches']):
        hits=[sales[k] for k in case['lines']]
        exact=sales.get(case['exact'])
        original={r['order_no'] for r in hits}
        if len({r['web_order_no'] for r in hits})!=1 or not hits[0]['web_order_no']:
            raise ValueError('网页记录跨网店订单')
        order=exact['order_no'] if exact else hits[0]['order_no'] if len(original)==1 else ''
        rows.append(dict(source='web',key=f'web/{revision}/{n}',warehouses=[],order_no=order,
            web_order_no=hits[0]['web_order_no'],sku=exact['sku'] if exact else '',
            goods_name=exact['goods_name'] if exact else '',qty=None,kind='网页初筛',
            status=statuses[case['state']],day='',pending=case['pending'],
            refund=case['cents'] if case['state']=='success' else None,
            match='规格数量金额唯一候选' if exact else f'主单候选 · {len(hits)} 行'))
    return rows,dict(web_source='screen',web_loaded_at=doc['loaded_at'],web_ticket_count=len(rows),
                     web_order_through=snap.checked_until(doc['order_through'])[:10] if 'order_through' in doc else None,
                     web_success=totals['success'],web_unique=totals['unique_paid'])


def _orders(orders,feature,query,offset,limit):
    from qa import order_actions as work
    with wms._open(orders) as index:
        db=index.db
        meta=index.summary
        stage=work.SHIP_STAGE if feature in work.SHIPPING or feature=='运营待办' else work.ORDER_STAGE
        terms,args=[],[]
        if feature=='运营待办':
            terms.append(f"{stage} IN ('待审核','审核中','待复核','待发货','部分发货','取消失败','递交失败')")
        if feature in work.SHIPPING:
            terms.append(work.OPEN)
        if query.get('candidate')=='1':
            terms.append('0' if snap.is_stale(meta['freshness']) else work.ELIGIBLE)
        if query.get('order_from'):
            terms.append('ordered_at>=?')
            args.append(query['order_from']+' 00:00:00')
        if query.get('order_to'):
            terms.append('ordered_at<=?')
            args.append(query['order_to']+' 23:59:59')
        if query.get('warehouse'):
            terms.append('warehouse=?')
            args.append(query['warehouse'])
        search=query.get('query','').strip()
        if search:
            terms.append(f"""(instr(search_text,lower(?))>0 OR order_no IN
                (SELECT order_no FROM (SELECT {index.columns} FROM main.lines)
                  WHERE instr(lower(sku||char(10)||goods_name||char(10)||source_platform),lower(?))>0))""")
            args.extend([search,search])
        # Counts describe the selected dates, warehouse and keyword, before status filtering.
        statuses={'待审核':0,'审核中':0}
        statuses.update(db.execute(f'SELECT {stage},count(*) FROM tasks'+snap._where(terms)+' GROUP BY 1',args))
        total=sum(statuses.values())
        if query.get('status'):
            terms.append(f'{stage}=?')
            args.append(query['status'])
            total=statuses.get(query['status'],0)
        result=work.project(index,snap._where(terms),args,stage=stage,limit=limit,offset=offset)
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
        return dict(meta['freshness'],state='stale' if snap.is_stale(meta['freshness']) else 'ready',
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
    rows,out=_after() if feature=='售后订单' else _stock(root,orders,feature,days,floor,query.get('platform',''))
    if query.get('material_refs'):
        return dict(refs={row['key']:row['binding_ref'] for row in rows
                          if row['binding_ref'] and row['status']!='资料冲突'})
    if feature=='售后订单':
        with wms._open(orders) as index:
            stamp,tickets,_,verified=platform_after.projects(root,index)
            try:
                leads,summary=_web_after(Path(orders).absolute(),index)
            except (KeyError,TypeError,ValueError,RecursionError,OverflowError,OSError):
                leads,summary=[],dict(web_source='invalid')
            out['summary'].update(summary)
        if stamp:
            out['state']='ready'
            out['observed_at']=stamp
            out['summary'].update(platform_source='snapshot',platform_ticket_count=len(tickets),
                platform_verified_orders=len(verified),
                platform_stale=snap._now()-snap.date_time(stamp)>timedelta(hours=6),
                platform_unmatched=sum(t['match']!='已关联' for t in tickets))
        if summary.get('web_source')=='screen':
            out['state']='ready'
        rows=sorted(rows+tickets+leads,key=lambda r:(r['day'],r['key']),reverse=True)
        if query.get('source'):
            rows=[r for r in rows if r['source']==query['source']]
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
    stock_filter=None
    if feature.endswith('补货建议') and out['summary'].get('web_stock',{}).get('state')=='partial':
        visibility={'分仓导出':lambda r:'web_stock' in r,
                    '分仓数量变化':lambda r:r.get('web_stock',{}).get('changed',False)}
        for key,test in visibility.items():
            statuses[key]=sum(test(row) for row in rows)
        stock_filter=visibility.get(query.get('status'))
    warehouses=sorted({name for r in rows for name in r['warehouses'] if name})
    term=query.get('query','').strip().casefold()
    selected=[r for r in rows if (not query.get('warehouse') or query['warehouse'] in r['warehouses'])
              and (stock_filter(r) if stock_filter else (not query.get('status') or query['status']==r['status']))
              and (not term or any(term in str(r.get(k,'')).casefold() for k in (
                  'order_no','web_order_no','sku','sku_id','goods_name','spec','barcode','kind','case_id','web_sub_order_no')))]
    if feature.endswith('补货建议'):
        out['summary'].update(suggested=sum((r['suggested'] or 0)>0 for r in selected),
                              no_need=sum(r['suggested']==0 for r in selected),
                              pending=sum(r['suggested'] is None for r in selected))
    return dict(out,statuses=dict(statuses),warehouses=warehouses,total=len(selected),rows=selected[offset:offset+limit])
