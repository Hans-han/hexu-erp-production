"""Local Jackyun evidence reader for a fixed completed-order cohort.

Run with python3 -B -m qa.jky_reconcile PRIVATE_FOLDER. The immutable sales
snapshot defines which orders may be queried. No ERP or Jackyun writes.
"""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import date,datetime,timedelta
from hashlib import sha256
from pathlib import Path
from time import sleep
import argparse,fcntl,json,os,sqlite3
from decimal import Decimal
from qa import auto_customers,auto_inbound,auto_owners

import full_runtime
import jackyun_api as api
import jky_order_audit as audit
from jky_local_catalog import ROOT,store
import order_snapshot as snap
from qa import auto_purchases, jky_budget, jky_catalog_read as catalog, local_wms

FILE=auto_purchases.FILE
PAGE=50
EXTRA=('goodsDetail.goodsSeller','tradeType','customerAccount','agentShopName')
TRADE_FIELDS=set(audit.HEAD+['seller','customerCode','customerAccount','shopId','tradeType'])
GOODS_FIELDS=set(audit.LINE+['goodsSeller'])
def require(value):
    if not value:raise ValueError('订单、数量、权限或来源不一致，保留上次完整校对')

def digest(obj):
    return sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

def cohort(path):
    path=Path(path).absolute()
    before=local_wms._private_file(path)
    require(not any(os.path.lexists(str(path)+ext) for ext in ('-wal','-shm','-journal')))
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        meta,=db.execute('SELECT * FROM snapshot LIMIT 2')
        end=snap.coverage_info(db,meta)['coverage_end']
        first=max(meta['start'][:10],str(date.fromisoformat(end[:10])-timedelta(days=29)))
        groups=defaultdict(list)
        for row in db.execute("""SELECT * FROM lines WHERE ordered_at>=? AND ordered_at<=?
                AND status='9090' AND coalesce(gift,0)=0 ORDER BY order_no,line_id""",(first,end)):
            groups[row['order_no']].append(dict(row))
    require(groups and before==local_wms._private_file(path))
    return groups,meta['observed_at'],digest([meta['observed_at'],groups])

def _project(obj,fields):
    return {k:obj[k] for k in fields if k in obj and isinstance(obj[k],(str,int,bool))}

def sales_page(read,nums):
    require(1<=len(nums)<=PAGE and len(nums)==len(set(nums)) and all(audit.CODE.fullmatch(n) for n in nums))
    p=audit.orders_request(nums[:5])
    p.update(tradeNo=','.join(nums),pageSize=len(nums)+1)
    p['fields']+=','+','.join(EXTRA)
    response=read(api.SALES,p)
    doc=audit._data(response)
    trades=doc.get('trades') or []
    require(isinstance(trades,list) and len(trades)==len(nums) and
            set(t['tradeNo'] for t in trades)==set(nums) and
            not any(str(d.get('hasNext')).lower() in ('1','true') for d in (response['result'],doc)))
    result={}
    for trade in trades:
        lines=trade['goodsDetail']
        require(isinstance(lines,list) and lines)
        result[trade['tradeNo']]=dict(_project(trade,TRADE_FIELDS),
            goodsDetail=[_project(row,GOODS_FIELDS) for row in lines])
    return result

def _part(stage,name,load):
    file=stage/name
    if os.path.lexists(file):
        doc=auto_purchases._private_doc(file,8*1024*1024)
        require(digest(doc['data'])==doc['digest'])
        return doc['data']
    data=load()
    store(stage,name,dict(data=data,digest=digest(data)))
    return data

def fetch_sales(groups,read,stage):
    numbers=list(groups)
    output={}
    for i in range(0,len(numbers),PAGE):
        chunk=numbers[i:i+PAGE]
        def load():
            return dict(trades=sales_page(read,chunk),observed=str(snap._now()))
        page=_part(stage,'sale-'+str(i)+'.json',load)
        require(set(chunk)==set(page['trades']))
        output.update(page['trades'])
        if not i or (i//PAGE+1)%5==0 or len(output)==len(numbers):
            print('销售单已核对',len(output),'/',len(numbers),flush=True)
    return output

class Reader:
    def __init__(self,maximum):
        self.maximum=maximum
        self.count=0
        self._request=None
    def __call__(self,method,params):
        require(method in (api.SALES,catalog.CRM,catalog.RECEIPTS,catalog.INBOUND,audit.PURCHASE))
        if self.count>=self.maximum:raise jky_budget.Exhausted('本轮查询已达上限')
        if not self._request:
            if not jky_budget.budget(ROOT)['available']:
                self.maximum=0
                raise jky_budget.Exhausted('当日采集预算不足')
            with closing(api.gateway(40)) as gw:gw.connect()
            self._request=catalog.connect()
        for attempt in range(2):
            if self.count>=self.maximum:raise jky_budget.Exhausted('本轮查询已达上限')
            self.count+=1
            try:
                reply=self._request(method,params)
                if str(reply.get('code'))!='200':
                    print('读取未完成',method,'状态',str(reply.get('subCode') or '')[:12],flush=True)
                return reply
            except jky_budget.Exhausted:
                self.maximum=0
                raise
            except (OSError,TimeoutError):
                if attempt:raise
                sleep(1)

def prepare(folder):
    require(not full_runtime.enabled() and folder.resolve()==folder and folder.is_relative_to(ROOT)
            and not folder.stat().st_mode & 0o077 and folder.stat().st_uid==os.geteuid())
    groups,observed,key=cohort(folder/'orders-partial.sqlite3')
    stage=folder/'pending'/('orders-'+key)
    for p in (stage.parent,stage):
        p.mkdir(mode=0o700,exist_ok=True)
        require(p.resolve()==p and p.stat().st_uid==os.geteuid() and not p.stat().st_mode & 0o077)
    return groups,observed,key,stage

RECEIPT_FIELDS=('goodsdocNo,billNo,sourceBillNo,goodsNo,skuName,skuBarcode,warehouseCode,quantity,'
                'unitName,transHasTaxPrice,transHasTaxAmount,baceCurrencyWithTaxPrice,'
                'baceCurrencyWithTaxAmount,baceCurrencyCostPrice,currencyCode,inouttypeName,vendCode,skuId')
def _bound_book(folder,file):
    from qa import pending_receipts as pr,supplier_catalog
    metadata=auto_purchases._private_doc(folder/pr.FILE,pr.MAX_ARCHIVE)
    pr.validate(metadata)
    data=supplier_catalog._read(file)
    require(sha256(data).hexdigest()==metadata['detail_sha256'])
    return data,metadata

def documents(folder,groups,file):
    from qa import pending_receipts as pr
    raw,meta=_bound_book(folder,file)
    refs=defaultdict(list)
    for row in pr._table(raw,pr.DETAILS):
        if row[5] in groups:
            require(audit.CODE.fullmatch(row[0]))
            refs[row[0]].append(row)
    return dict(refs),meta

def fetch_receipts(refs,read,stage,*,pending=None):
    nums=sorted(refs)
    rows=[]
    for i in range(0,len(nums),PAGE):
        chunk=nums[i:i+PAGE]
        def load():
            params=dict(inouttypes='101',goodsDocNos=','.join(chunk),pageSize=100,pageIndex=0,cols=RECEIPT_FIELDS)
            reply=read(catalog.INBOUND,params)
            if reply.get('subCode')=='0250000004' and reply.get('msg')=='操作成功':
                reply=dict(reply,subCode='')
            data=audit._data(reply) or []
            require(type(data) is list and len(data)<100 and
                    not any(str(v.get('hasNext')).lower() in ('true','1') for v in (reply['result'],reply['result'].get('pageInfo') or {}))
                    and all(d['goodsdocNo'] in chunk for d in data))
            return [_project(d,RECEIPT_FIELDS.split(',')) for d in data]
        try:
            page=_part(stage,'receipt-'+digest(chunk)+'.json',load)
        except jky_budget.Exhausted:
            if pending is None:raise
            pending['receipt_pending']+=len(chunk)
            continue
        require(all(r.get('goodsdocNo') in chunk for r in page))
        rows.extend(page)
        if i%(5*PAGE)==0 or i+PAGE>=len(nums):
            print('入库单回查',min(i+PAGE,len(nums)),'/',len(nums),flush=True)
    return rows

def fetch_purchases(refs,read,stage,*,pending=None):
    numbers=sorted({r[23] for lines in refs.values() for r in lines if r[23] and audit.CODE.fullmatch(r[23])})
    rows=[]
    for i in range(0,len(numbers),10):
        chunk=numbers[i:i+10]
        def load():
            reply=read(audit.PURCHASE,dict(orderNums=','.join(chunk),revwStatus='2,20',pageIndex=0,pageSize=50))
            orders=audit._data(reply).get('purchOrder') or []
            require(len(orders)<50 and all(r.get('orderNum') in chunk for r in orders))
            columns='id orderNum skuId skuBarcode unitName goodsNo currencyCode vendCode isGift revwStatus quantity taxPrice'.split()
            return [_project(d,columns) for d in orders]
        try:
            rows.extend(_part(stage,'purchase-'+digest(chunk)+'.json',load))
        except jky_budget.Exhausted:
            if pending is None:raise
            pending['po_pending']+=len(chunk)
    return rows

def _crm(read,account):
    payload=dict(customerAccount=account,pageSize=50,hasTotal=1)
    reply=read(catalog.CRM,payload)
    data=audit._data(reply)
    rows=data.get('customers') or []
    require(type(rows) is list)
    if (int(data.get('totalResults',len(rows)))!=len(rows) or len(rows)>=50
            or any(str(d.get('hasNext')).lower() in ('1','true') for d in (reply['result'],data))):
        return {'partial':True,'matches':[]}
    matches=[]
    for record in rows:
        sources=record.get('customerSourceArr') or []
        if isinstance(sources,dict):sources=[sources]
        for s in sources:
            if s.get('customerAccount')!=account:continue
            if str(s.get('isDelete','0')).lower() not in ('0','false') or str(s.get('isSensitiveData','0')).lower() not in ('0','false') or str(s.get('hasDesensitization','0'))!='0':
                continue
            matches.append(dict(channel=str(s.get('channelId') or ''),tid=str(s.get('tid') or ''),
                        code=str(record.get('customerCode') or ''),owner=s.get('salesmanName') or '',
                        manager=record.get('customerManagerName') or ''))
    return {'partial':False,'matches':matches}

def fetch_crm(trades,read,stage,*,pending=None):
    from qa.auto_customers import _code
    groups=Counter(t.get('customerAccount') for t in trades.values()
                if not _code(t.get('customerCode')) and str(t.get('tradeType')) in ('2','5','9'))
    evidence={}
    for account,n in groups.most_common():
        if not (isinstance(account,str) and account.isprintable() and 0<len(account)<=128
                and account==account.strip() and not any(c in account for c in '*%?,，|')):continue
        try:
            evidence[account]=_part(stage,'crm-'+digest(account)+'.json',lambda:_crm(read,account))
        except jky_budget.Exhausted:
            if pending is None:raise
            pending['crm_pending']+=1
            pending['pending_orders']+=n
            continue
        if len(evidence)%10==0:print('已查客户账号',len(evidence),flush=True)
    return evidence


def _customer(trade,crm):
    """Only the order itself or an exact CRM account in the very same shop."""
    direct=auto_customers._code(trade.get('customerCode'))
    found=crm.get(trade.get('customerAccount'))
    checked=bool(found and not found['partial'])
    shop=audit._one_code(trade.get('shopId'))
    web=audit._one_code(trade.get('onlineTradeNo'))
    same=[m for m in found['matches'] if shop and m['channel']==shop
          and (not m['tid'] or web and m['tid']==web)] if checked else []
    ids={auto_customers._code(m['code']) for m in same}
    if direct:ids.add(direct)
    conflict=len(ids)>1 or '' in ids
    code=next(iter(ids)) if ids and not conflict else ''
    source=trade.get('seller')
    staff=[i.get('goodsSeller') for i in trade['goodsDetail']]
    hints={m['owner'] for m in same if auto_owners.valid_owner(m['owner'])}
    if staff and all(auto_owners.valid_owner(s) for s in staff):
        hints.update(staff)
    hint=next(iter(hints)) if len(hints)==1 and not conflict and not auto_owners.valid_owner(source) else ''
    return dict(code=code, conflict=conflict, direct=bool(direct), checked=checked and not direct,
                seller=source if auto_owners.valid_owner(source) else '', hint=hint)

def _chunks(groups):
    current=[]
    lines=0
    for number,rows in groups.items():
        require(1<=len(rows)<=15)
        if len(current)==5 or lines+len(rows)>15:
            yield current
            current=[]
            lines=0
        current.append(number)
        lines+=len(rows)
    if current:yield current

def _same(row,live):
    return (live['line_key']==row['line_id'] and live['order_no']==row['order_no']
            and live['web_order_no']==row['web_order_no'] and live['sub_no']==row['web_sub_order_no']
            and live['sku']==row['sku'] and live['ordered_at']==row['ordered_at']
            and live['status']=='已完成' and row['status']=='9090'
            and live['qty'] and Decimal(live['qty'])==row['qty']
            and live['sale'] and Decimal(live['sale'])*100==row['source_sale_unit_cents']
            and live['total'] and Decimal(live['total'])*100==row['sale_cents'])

def assemble(groups,stamp,trades,crm,refs,meta,inbound,purchases,pending,observed):
    require(set(trades)==set(groups))
    movements={}
    allocations,results=auto_inbound.match(groups,trades,refs,inbound,purchases,details=movements)
    customers={n:_customer(t,crm) for n,t in trades.items()}
    batches=[]
    for nums in _chunks(groups):
        sample=[row for n in nums for row in groups[n]]
        selected={r['line_id']:allocations[r['line_id']] for r in sample if r['line_id'] in allocations}
        needed={p['orderNum'] for p in selected.values()}
        evidence=dict(time=observed,trades=[trades[n] for n in nums],
                      purchases=[p for p in purchases if p['orderNum'] in needed])
        batch=audit.verify(dict(rows=sample,time=stamp),evidence,selected)
        batch['via']='local-api'
        require(len(sample)==len(batch['rows']))
        for row,live in zip(sample,batch['rows']):
            require(_same(row,live))
            info=customers[row['order_no']]
            live['reconcile']=dict(customer_code=info['code'],conflict=info['conflict'],
                                   seller=info['seller'],hint=info['hint'],movement=movements.get(row['line_id']),
                                   **results[row['order_no']])
        list(auto_purchases._batch(batch,'local-api',stamp))
        batches.append(batch)
    require(1<=len(batches)<=auto_purchases.MAX_BATCHES)
    rows=[row for b in batches for row in b['rows']]
    require(len({r['line_key'] for r in rows})==len(rows))
    received=sum(v['receipt'] for v in results.values())
    priced=sum(v['unit_price'] for v in results.values())
    complete=sum(all(r['line_id'] in allocations for r in rows) for rows in groups.values())
    missing=sum(not v['direct'] for v in customers.values())
    checked=sum(v['checked'] for v in customers.values())
    summary=dict(observed=observed,checked=len(groups),batches=(len(groups)+PAGE-1)//PAGE,
        crm_checked=checked,crm_accounts=len(crm),crm_added=sum(bool(v['code']) and not v['direct'] for v in customers.values()),
        crm_conflicts=sum(v['conflict'] for v in customers.values()),
        crm_pending=pending['crm_pending'],masked=missing-checked-pending['pending_orders'],
        sales_candidates=sum(bool(v['hint']) for v in customers.values()),
        direct_sellers=sum(bool(v['seller']) for v in customers.values()),
        purchase_refs=sum(v['has_po'] for v in results.values()),
        receipt_docs=len({r['goodsdocNo'] for r in inbound}),receipt_pending=pending['receipt_pending'],
        receipts=received,priced_receipts=priced,receipt_unpriced=received-priced,
        verified_supply=complete,po_pending=pending['po_pending'])
    if meta and meta['headers']==meta['requires_costing']:
        summary['uncosted']=received
    return dict(format=1,source='direct',via='local-api',batches=batches,summary=summary)

def run(folder,detail,limit):
    groups,stamp,key,stage=prepare(folder)
    read=Reader(limit)
    pending=Counter()
    flags=os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK
    with os.fdopen(os.open(stage.parent/'reconcile.lock',flags,0o600),'w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        refs,meta=documents(folder,groups,detail) if detail.exists() else ({},{})
        if not meta:
            print('未找到绑定的入库明细表，本轮不读取入库单。',flush=True)
        trades=fetch_sales(groups,read,stage)
        inbound=fetch_receipts(refs,read,stage,pending=pending)
        purchases=fetch_purchases(refs,read,stage,pending=pending)
        crm=fetch_crm(trades,read,stage,pending=pending)
        # Never refresh the age of an observation on an offline restart.
        observed=max(datetime.fromtimestamp(p.stat().st_mtime,auto_purchases.flow.BEIJING)
                     .strftime('%Y-%m-%d %H:%M:%S') for p in stage.glob('*.json'))
        data=assemble(groups,stamp,trades,crm,refs,meta,inbound,purchases,pending,observed)
        data['snapshot']=key
        if meta:
            data['detail_sha256']=meta['detail_sha256']
            data['header_sha256']=meta['header_sha256']
        data['checksum']=digest(data)
        require(cohort(folder/'orders-partial.sqlite3')[2]==key)
        if meta:
            from qa import pending_receipts as pr
            require(auto_purchases._private_doc(folder/pr.FILE,pr.MAX_ARCHIVE)==meta)
        target=folder/FILE
        prior=None
        if target.exists():
            prior=auto_purchases._private_doc(target,auto_purchases.MAX_BYTES)
            if prior.get('snapshot')==key:
                require(meta or not prior['summary']['receipt_docs'])
                require(all(data['summary'][k]>=prior['summary'][k] for k in ('crm_accounts','receipt_docs')))
        require(len(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode())<=auto_purchases.MAX_BYTES)
        if prior!=data:
            store(folder,FILE,data)
        print('本轮请求',read.count,'商品行',sum(map(len,groups.values())),data['summary'],flush=True)
        if pending:
            print('保存已完成的分页。额度恢复后再次运行将续查缺项。',flush=True)
        return data['summary']

def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--detail',type=Path,default=Path.home()/'Downloads'/'采购待结算货品详情.xlsx')
    parser.add_argument('--limit',type=int,default=120,help='0 仅使用已核实的本机缓存')
    opts=parser.parse_args()
    require(0<=opts.limit<=180)
    try:
        run(opts.folder.absolute(),opts.detail,opts.limit)
    except jky_budget.Exhausted:
        raise SystemExit('原单尚未取齐，保留原结果。额度恢复后重跑将自动续采。')

if __name__=='__main__':
    main()
