import full_runtime
"""Local sales worklists. Apply account/platform scope before any aggregation."""
from contextlib import closing, nullcontext
import os, sqlite3, json, hashlib, re

from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from threading import Lock
from functools import lru_cache
import finance_control, invoice_need, trade
import sales_scope, sales_desk, staff_modules, order_snapshot, jky_goods_brand, order_notes, sales_adjustments
from qa import catalog_prices, sales_exceptions, sales_clients

# Only one unscoped admin acceptance projection is retained. The file
# fingerprints are combined with the actual validated sidecar and ledger inputs.
_ADMIN_WARM=None
_ADMIN_WARM_LOCK=Lock()
_ADMIN_SEARCH=()
_PRODUCT_CACHE=None
_ADMIN_INDEX_BUILD=Lock()
_MAX_WARM_ROWS=50000

def fingerprints(path):
    stamps=[]
    for file in (path,path.parent/'catalog-references.json',path.parent/jky_goods_brand.FILE,path.parent/'quote-web.json',path.parent/'distribution-sources.json'):
        try:
            st=file.lstat()
            stamps.append((st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_size,st.st_mtime_ns,st.st_ctime_ns))
        except FileNotFoundError:
            if file==path:
                return None
            stamps.append(None)
        except OSError:
            return None
    return tuple(stamps)

def warm_get(key):
    with _ADMIN_WARM_LOCK:
        return _ADMIN_WARM[1] if _ADMIN_WARM is not None and key==_ADMIN_WARM[0] else None

def warm_put(key,buckets):
    global _ADMIN_WARM
    with _ADMIN_WARM_LOCK:
        _ADMIN_WARM=(key,buckets)

def comparison(origin, local, unit, sku_matches):
    if origin is None or local is None:
        return '缺一方价格'
    if not unit or not sku_matches:
        return '规格或单位待核'
    return '两边同价' if origin==local else '两边价差'


def current_local_price(row, entry):
    if not entry or type(entry[0]) is not int:
        return None,comparison(row['source_sale_unit_cents'],None,row.get('unit'),False)
    amount,sku,source=entry
    # source_matches permits previously unknown metadata to become known. Price
    # confirmation is stronger: both the price basis and SKU must be established.
    fields=('spec','unit','source_sale_unit_cents')
    if not order_snapshot.source_matches(source,row) or any(source.get(k)!=row.get(k) for k in fields):
        return None,'原单已变，需重新核价'
    return amount,comparison(row['source_sale_unit_cents'],amount,row.get('unit'),sku==row['sku'])


def confirm_block(row,item):
    if item.get('distribution_block'):
        return item['distribution_block']
    if row.get('gift') or row.get('status') in sales_desk.VOID+('4121',):
        return '赠品、取消或取消中的明细不能核价'
    if row.get('status')!='9090':
        return '原单尚未完成，不能确认同价'
    if not item.get('price_unit') or item.get('comparison')!='两边同价':
        return '仅能确认规格、单位一致且两个原价相同的明细'
    prices=(item.get('source_sale_unit_cents'),item.get('local_sale_unit_cents'))
    if not all(type(p) is int and p>0 for p in prices) or prices[0]!=prices[1]:
        return '需两边正数单价一致；零价不能确认同价'
    if item.get('_invoice_locked'):
        return '已进入开票流程，不能重复推进校对'
    return ''


def invoice_block(row,locked,adjusted,cutoff,stale):
    day=(row.get('ordered_at') or '')[:10]
    if not day or cutoff is None or day<=cutoff:
        return '原单所属期间已关账或不可核，不能登记开票需求'
    if adjusted:
        return '有待审或已批准跨期调整，不能登记开票需求'
    if locked:
        return '已进入开票流程，变更需求请先联系财务'
    if stale:
        return '销售快照已超过 24 小时或不可核，需重新同步后登记开票需求'
    return ''


def processing_group(row):
    """Group by next action; a local draft or note is evidence, not completion."""
    if row.get('batch_eligible'):
        return '可确认'
    if row.get('price_confirmed') and not (row.get('invoice_eligible') and not row.get('invoice_decision')):
        return '已处理'
    return '待处理'



def facet_keys(r):
    yield '全部'
    state=r['state']
    comp=r.get('comparison')
    if comp=='两边价差':yield '原单与ERP价差'
    if state=='价差':yield '原单与报价价差'
    if state=='无对应商品报价':yield '缺报价'
    if state=='客户无报价':yield '客户无报价'
    if state in ('报价待核','多份报价'):yield '报价待核'
    if r['issue']:yield '档案待核'
    if r['memo'] or r.get('price_review'):yield '已记录'
    if r.get('distribution_block'):yield '分销待核'
    elif comp=='两边同价':yield '同价'
    if r.get('invoice_eligible') and not r.get('invoice_decision'):yield '待确认开票'
    yield processing_group(r)


def facet_index(cursor, decorate, needle=''):
    # Store ID references, not every signed line payload. Visible pages are
    # hydrated directly from the same immutable source; quote and ledger keys
    # in the cache identity prevent stale finance or third-party data reuse.
    keys=('全部','原单与ERP价差','原单与报价价差','缺报价','客户无报价','报价待核',
          '档案待核','已记录','分销待核','同价','待确认开票','待处理','可确认','已处理')
    total={k:[] for k in keys}
    indexed={}
    orders=defaultdict(set)
    notes={}
    for row in cursor:
        item=decorate(dict(row),sign=False)
        if needle and not _matches(item,needle):
            continue
        brand=item.get('brand') or '品牌待核'
        if brand not in indexed:indexed[brand]={k:[] for k in keys}
        orders[brand].add(item['order_no'])
        line=item['line_id']
        if item['memo']:notes[line]=(item['order_no'],item['memo'].casefold())
        for key in facet_keys(item):
            total[key].append(line)
            indexed[brand][key].append(line)
    brands=[dict(name=b,orders=len(values),lines=len(indexed[b]['全部'])) for b,values in orders.items()]
    brands.sort(key=lambda r:(-r['orders'],r['name']))
    return dict(ids_v1=True,total=total,by_brand=indexed,brands=brands,notes=notes)


def indexed_page(src,base,buckets,data,brand,decorate,refs):
    by=buckets['by_brand'].get(brand,{}) if brand else buckets['total']
    facet='原单与ERP价差' if data.get('filter')=='价差' else data.get('filter')
    rows=by.get(facet,by.get('全部',[]))
    off=max(0,int(data.get('offset',0)))
    focus=data.get('line','')
    # The focused line is stably promoted to the front (as in the original
    # route); do not clone or reorder an entire bucket for a one-page read.
    pos=rows.index(focus) if focus and focus in rows else -1
    page=rows[off:off+30] if pos<0 or off>pos else [
        focus if i==0 else rows[i-1 if i<=pos else i]
        for i in range(off,min(len(rows),off+30))]
    details={}
    if page:
        marks=','.join('?' for _ in page)
        for raw in src.execute(base+' WHERE line_id IN ('+marks+')',page):
            item=decorate(dict(raw))
            details[item['line_id']]=item
        if len(details)!=len(page):raise ValueError('订单快照已变化，请重试')
    return dict(rows=[details[i] for i in page],total=len(rows),
                counts={k:len(by.get(k,())) for k in buckets['total']},
                brands=deepcopy(buckets['brands']),stats=deepcopy(refs.get('webCounts')))


def review_price(db,who,row,item,data):
    import re
    operation=data.get('operation')
    if operation not in ('confirm','draft') or set(data)-{
        '_actor','action','operation','request_id','line_id','signature','origin_cents','sales_cents','reason'}:
        raise ValueError('不支持的校对操作')
    rid=data.get('request_id')
    if not isinstance(rid,str) or not re.fullmatch('[a-zA-Z0-9_-]{16,80}',rid):
        raise ValueError('提交编号无效')
    if row['gift'] or row['status'] in sales_desk.VOID+('4121',):
        raise ValueError('赠品、取消或取消中的明细不能核价')
    if operation=='confirm':
        reason=confirm_block(row,item)
        if reason or any(k in data for k in ('origin_cents','sales_cents','reason')):
            raise ValueError(reason or '确认同价不能同时提交调价内容')
        a,b=item['source_sale_unit_cents'],item['local_sale_unit_cents']
        reason='同价已核'
    else:
        a,b=data.get('origin_cents'),data.get('sales_cents')
        reason=data.get('reason')
        if (not all(v is None or type(v) is int and 0<=v<=100000000 for v in (a,b)) or a is b is None
                or not isinstance(reason,str) or not reason.strip() or len(reason)>180 or not reason.isprintable()):
            raise ValueError('至少填写一边建议价和调价理由')
        if not item['price_unit']:
            raise ValueError('原单单位未核，不能提出调价')
        reason=reason.strip()
    args=(row['line_id'],item['signature'],operation,a,b,reason)
    previous=db.execute("""SELECT line,signature,operation,origin_value,sales_value,reason FROM
                           local_price_review_events WHERE actor=? AND request_id=?""",(who['id'],rid)).fetchone()
    if previous:
        if tuple(previous)!=args:raise ValueError('提交编号已使用，请刷新后重试')
        return dict(ok=True,duplicate=True,operation=operation)
    db.execute("""INSERT INTO local_price_review_events
                  (actor,line,signature,operation,origin_value,sales_value,reason,request_id)
                  VALUES(?,?,?,?,?,?,?,?)""",(who['id'],*args,rid))
    return dict(ok=True,operation=operation)


def batch_action(db,who,rights,scope,path,project,read_sources,data,before):
    operation=data['operation']
    allowed={'_actor','action','operation','request_id','entries'}
    if operation=='invoice_decision':
        allowed |= {'need_invoice','invoice_kind','decisions'}
    entries=data.get('entries')
    rid=data.get('request_id')
    if (set(data)-allowed or not isinstance(entries,list) or not 1<=len(entries)<=50
        or not isinstance(rid,str) or not re.fullmatch('[a-zA-Z0-9_-]{16,80}',rid)):
        raise ValueError('请选择 1 至 50 条有效校对明细')
    wanted={}
    for x in entries:
        if (not isinstance(x,dict) or set(x)!={'line_id','signature'}
            or not isinstance(x['signature'],str) or not re.fullmatch('[a-f0-9]{64}',x['signature'])):
            raise ValueError('校对明细已变化，请刷新')
        key=sales_desk._id(x)
        if key in wanted:raise ValueError('校对明细不能重复')
        wanted[key]=x['signature']
    needs=None
    if operation=='invoice_decision':
        if 'decisions' in data:
            choices=data['decisions']
            if ('need_invoice' in data or 'invoice_kind' in data or not isinstance(choices,dict)
                or choices.keys()!=wanted.keys() or any(v not in ('普票','专票','无需开票') for v in choices.values())):
                raise ValueError('每条明细都需选择普票、专票或无需开票')
            needs={k:invoice_need.NEEDS.get(v,'none') for k,v in choices.items()}
        else:
            yes=data.get('need_invoice')
            kind=data.get('invoice_kind','')
            if type(yes) is not bool or (yes and kind not in ('普票','专票')) or (not yes and kind):
                raise ValueError('请选择普票、专票或无需开票')
            needs=dict.fromkeys(wanted,invoice_need.NEEDS[kind] if yes else 'none')
    if before is None or before!=fingerprints(path):raise ValueError('订单快照不可用')
    today=trade.today().isoformat()
    invoice_line_ids=[]
    invoice_blocks={}
    db.execute('SAVEPOINT local_crosscheck_batch')
    try:
        # Reuse the existing multi-line visibility check before inspecting or modifying any row.
        scope_guard=(sales_scope.checked_lines(db,scope,'POST',dict(action='invoice_request',entries=entries))
                     if scope is not None else nullcontext())
        with scope_guard:
            current=read_sources(list(wanted))
            if len(current)!=len(wanted):raise ValueError('有订单明细已变化，请刷新')
            changes=[]
            for index,(key, signature) in enumerate(wanted.items(),1):
                row=current[key]
                item=project(row)
                prior=item.get('price_review') or {}
                if item['signature']!=signature:
                    raise ValueError(f'第 {index} 行已变化，请刷新并单独核对')
                blocked=confirm_block(row,item)
                if blocked:
                    raise ValueError(f'第 {index} 行：{blocked}')
                if operation=='invoice_decision' and prior.get('operation')!='confirm':
                    raise ValueError(f'第 {index} 行请先校对价格，再确认开票需求')
                if operation=='invoice_decision' and item['invoice_block_reason']:
                    raise ValueError(f'第 {index} 行：{item["invoice_block_reason"]}')
                changes.append((row,item,prior))
            if needs is not None:
                finance_control.ensure_open_day(db,today)
            for row,item,prior in changes:
                if needs is None:
                    if not item['invoice_decision']:
                        if item['invoice_block_reason']:
                            invoice_blocks[row['line_id']]=item['invoice_block_reason']
                        else:
                            invoice_line_ids.append(row['line_id'])
                    if prior.get('operation')!='confirm':
                        key=item['line_id']
                        token=hashlib.sha256((rid+':'+key).encode()).hexdigest()
                        review_price(db,who,row,item,dict(operation='confirm',request_id=token))
                else:
                    key=row['line_id']
                    need=needs[key]
                    stored=sales_desk._load(db,key)
                    if not stored:raise ValueError('请先保存有效销售价格')
                    prev=invoice_need.value(stored)
                    if prev!=need:
                        version=db.execute('SELECT COALESCE(MAX(id),0) FROM sd_changes').fetchone()[0]
                        invoice_need.write(db,who,rights,dict(line_id=key,invoice_need=need,version=version,
                            invoice_token=invoice_need.invoice_token(row,invoice_need.agreement(db,row))),today)
            if before!=fingerprints(path):
                raise ValueError('订单或报价刚刚更新，请刷新后重试')
    except Exception:
        db.execute('ROLLBACK TO local_crosscheck_batch')
        raise
    finally:
        db.execute('RELEASE local_crosscheck_batch')
    return dict(ok=True,count=len(entries),operation=operation,invoice_line_ids=invoice_line_ids,invoice_blocks=invoice_blocks)


@lru_cache(maxsize=1)
def _read_inputs(path,history,stamps):
    refs=catalog_prices.read(path)
    api_quotes=web_orders=web_quotes=None
    if history:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as origin:
            raw=origin.execute('SELECT payload FROM offers').fetchone()
            if raw:
                api_quotes=sales_clients.api_prices(json.loads(raw[0]))
            else:
                web_orders,web_quotes=sales_clients.source(path,(
                    {'order_no':number} for number, in origin.execute('SELECT DISTINCT order_no FROM lines')))
    return refs,api_quotes,web_orders,web_quotes


def _matches(row,needle):
    return any(needle in (row.get(k) or '').casefold() for k in
               ('order_no','web_order_no','sku','spec','goods_name','barcode','brand','memo'))


def _search_index(src,cols,index,needle):
    # Intersect ordered ID lists. A brand match must also retain products
    # from other brands whose name, SKU, barcode or order matches.
    fields=('sku','order_no','web_order_no','goods_name','spec','barcode')
    if re.fullmatch('[一-鿿0-9]+',needle):
        where=' OR '.join('instr('+k+',?1)' for k in fields)
        args=(needle,)
    else:
        src.create_function('contains_text',6,lambda *vs:any(needle in (v or '').casefold() for v in vs))
        where='contains_text('+','.join(fields)+')'
        args=()
    hits=dict(src.execute('SELECT line_id,order_no FROM (SELECT '+cols+' FROM lines) WHERE '+where,args))
    hits.update((line,order) for line,(order,note) in index.get('notes',{}).items() if needle in note)
    brands=[]
    groups={}
    def subset(group):
        return {k:[line for line in ids if line in hits] for k,ids in group.items()}
    for info in index['brands']:
        name=info['name']
        group=index['by_brand'][name]
        if needle in name.casefold():
            groups[name]=group
            brands.append(info)
            hits.update(dict.fromkeys(group['全部']))
        else:
            part=subset(group)
            ids=part['全部']
            if ids:
                groups[name]=part
                brands.append(dict(name=name,lines=len(ids),orders=len({hits[i] for i in ids})))
    brands.sort(key=lambda r:(-r['orders'],r['name']))
    return dict(ids_v1=True,total=subset(index['total']),by_brand=groups,brands=brands)


def _search_cursor(src,base,order,term,catalog,saved):
    # Broad candidate filter only. Exact brand rules, scoped visibility,
    # signatures and memo validity are still checked on the resulting rows.
    needle=term.casefold()
    brands={sku for sku,v in catalog.items() if needle in (v.get('brand') or '').casefold()}
    notes={line for (line,_),value in saved.items() if needle in (value or '').casefold()}
    def matches(line,sku,*values):
        return int(line in notes or sku in brands or any(needle in (v or '').casefold() for v in (sku,*values)))
    src.create_function('candidate',8,matches)
    return src.execute('SELECT * FROM ('+base+') WHERE candidate(line_id,sku,order_no,web_order_no,goods_name,spec,barcode,source_brand)'+order)


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS local_sales_checks(
        actor INTEGER, line TEXT, signature TEXT, feature TEXT, value TEXT, changed TEXT,
        PRIMARY KEY(actor,line,feature))""")
    db.execute("""CREATE TABLE IF NOT EXISTS local_price_review_events(
            id INTEGER PRIMARY KEY, actor INTEGER NOT NULL, line TEXT NOT NULL, signature TEXT NOT NULL,
            operation TEXT NOT NULL, origin_value INTEGER, sales_value INTEGER, reason TEXT NOT NULL,
            request_id TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(actor,request_id))""")


def handle(db,who,method,data):
    feature=data.get('view') if method=='GET' else data.get('action')
    if (not full_runtime.available() or who.get('ad_scoped')
        or who['role'] not in ('sales','admin') or method not in ('GET','POST')
        or (who['role']=='sales' and feature not in (staff_modules.selection(db,who) or []))):
        raise PermissionError
    scope=sales_scope.for_user(db,who,orders=True)
    # Older local databases created outside the normal server bootstrap.
    if db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('local_sales_checks','local_price_review_events')").fetchone()[0]!=2:
        init(db)
    prices={}
    bindings={}
    lookup=invoice_need.agreements(db) if feature=='crosscheck' else None
    reviews={}
    invoice_states={}
    cutoff=None
    adjusted=set()
    stale=True
    if feature=='crosscheck':
        tables={name for name, in db.execute("SELECT name FROM sqlite_master WHERE name IN ('fin_control','sd_adjustments')")}
        if 'fin_control' in tables:
            close=db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
            if close is not None:
                cutoff=close[0]
        if 'sd_adjustments' in tables:
            adjusted={line for line, in db.execute("SELECT DISTINCT line_id FROM sd_adjustments WHERE state IN ('pending','approved')")}
        for line,payload in db.execute("SELECT line_id,payload FROM ("+sales_adjustments.effective_sql()+")"):
            v=json.loads(payload)
            prices[line]=(v.get('sale'),v.get('sku'),v.get('source'))
            if lookup or v.get('distribution_review'):
                bindings[line]={k:v.get(k) for k in ('distribution_review','client','sale','sku','source')}
            locked=bool(v.get('invoice') or (v.get('invoice_request') or {}).get('status')=='pending')
            invoice_states[line]=(invoice_need.value(v),locked)
        for rec in db.execute("""SELECT line,signature,operation,origin_value,sales_value,reason FROM
                                  local_price_review_events ORDER BY id"""):
            reviews[rec[0],rec[1]]=dict(operation=rec[2],origin_cents=rec[3],sales_cents=rec[4],reason=rec[5])
    path=Path(os.environ['ERP_JKY_ORDERS_FILE']).absolute()
    selected_brand=data.get('brand','')
    if not isinstance(selected_brand,str) or len(selected_brand)>180 or any(not c.isprintable() for c in selected_brand):
        raise ValueError('品牌筛选无效')
    if path.is_symlink() or not path.is_file():raise ValueError('订单快照不可用')
    warm=method=='GET' and feature=='crosscheck' and scope is None and who['role']=='admin'
    # Authentication may already have opened a transaction during GET. The
    # index key includes the actual ledger inputs read below, not a shared
    # version counter. A rollback or a later write cannot reuse other inputs.
    ledger_identity=db.execute('PRAGMA database_list').fetchone()[2] if warm else ''
    before=fingerprints(path) if warm or method=='POST' else None
    if feature=='crosscheck':
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as source:
            source.row_factory=sqlite3.Row
            snapshot=source.execute('SELECT * FROM snapshot').fetchone()
            if snapshot and 'end' in snapshot.keys():
                try:
                    stale=order_snapshot.is_stale(order_snapshot.coverage_info(source,snapshot))
                except (ValueError,TypeError):
                    pass
    # Cache only validated read inputs. Recheck the goods catalogue separately
    # on every request because its eligibility depends on the current time.
    catalog=jky_goods_brand.cache(path.parent)
    history=feature=='crosscheck' and path.name in ('orders-six.sqlite3','orders-partial.sqlite3')
    stamps=fingerprints(path)
    if method=='GET' and stamps and history:
        refs,api_quotes,web_orders,web_quotes=_read_inputs(path,history,stamps)
        if fingerprints(path)!=stamps:
            raise ValueError('订单快照已更新，请重试')
    else:
        refs,api_quotes,web_orders,web_quotes=_read_inputs.__wrapped__(path,history,stamps)

    def project(row,sign=True):
        brand,_,issue=jky_goods_brand.project(row,catalog)
        ref=refs.get('lines',{}).get(row['line_id'],{})
        price,offer=sales_exceptions.quote_comparison(row,refs.get('lines',{}),web_orders,web_quotes,api_quotes) if feature=='crosscheck' else (ref.get('quoteState','未核对'),None)
        offer=offer or {}
        item={k:row[k] for k in ('line_id','order_no','web_order_no','sku','spec','goods_name','ordered_at','source_sale_unit_cents','barcode')}
        item.update(brand=brand,issue=bool(issue or not brand or ref.get('nameAlert') or ref.get('exception')),
                    state=price,quote=offer['cents']/100 if 'cents' in offer else None,quote_cents=offer.get('cents'),
                    quote_unit=offer.get('unit'),sheet=offer.get('sheet'),quote_source=offer.get('source'))
        if feature=='my_products':
            sku_key=json.dumps([item[k] for k in ('sku','goods_name','spec','barcode','brand')])
            item['signature']=hashlib.sha256(sku_key.encode()).hexdigest()
            return item
        item['local_sale_unit_cents'],item['comparison']=current_local_price(row,prices.get(row['line_id']))
        item['price_unit']=row.get('unit') or ''
        terms=lookup(row) if lookup else None
        hold=invoice_need.agreement_block(terms,bindings.get(row['line_id']))
        if hold:
            item['distribution_block']=hold
        item_review=None
        if sign:
            legacy=hashlib.sha256(json.dumps(item,sort_keys=True).encode()).hexdigest()
            evidence=[item,row.get('qty'),row.get('status'),row.get('gift'),invoice_need.invoice_token(row,terms)]
            item['signature']=hashlib.sha256(json.dumps(evidence,sort_keys=True).encode()).hexdigest()
            item_review=reviews.get((row['line_id'],item['signature']))
            if not item_review and not terms:
                old=reviews.get((row['line_id'],legacy))
                if old and old['operation']=='draft':item_review=old
            if not terms:item['_legacy_signature']=legacy
        item['price_review']=item_review
        need,locked=invoice_states.get(row['line_id'],('pending',False))
        item['_invoice_locked']=locked
        block=confirm_block(row,item)
        item['price_confirmed']=(item_review or {}).get('operation')=='confirm' and not confirm_block(row,dict(item,_invoice_locked=False))
        item['batch_eligible']=not block and not item['price_confirmed']
        item['confirm_block_reason']=block
        blocked_invoice=hold or invoice_block(row,locked,row['line_id'] in adjusted,cutoff,stale)
        item['invoice_block_reason']=blocked_invoice
        item['invoice_eligible']=item['price_confirmed'] and not blocked_invoice
        item['invoice_decision']='无需开票' if need=='none' else invoice_need.KINDS.get(need)
        return item

    def read_sources(keys):
        live=sales_desk._sources(keys)
        rows={k:v['row'] for k,v in live.items()}
        if rows and history and api_quotes is not None:
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as origin:
                marks=','.join('?' for _ in rows)
                for line, code, channel in origin.execute('SELECT line_id,code,channel FROM crm WHERE line_id IN ('+marks+')',tuple(rows)):
                    rows[line]=dict(rows[line],api_code=code if code!='0' else '',api_channel=channel if channel!='0' else '')
        return rows

    if method=='POST':
        rights=sales_desk._rights(who)
        if not rights['edit']:raise PermissionError
        if feature=='crosscheck' and data.get('operation') in ('batch_confirm','invoice_decision'):
            return batch_action(db,who,rights,scope,path,project,read_sources,data,before)
        line=sales_desk._id(data)
        with sales_scope.checked_lines(db,scope,method,data) if scope else nullcontext():
            row=read_sources([line]).get(line)
            if not row:raise ValueError('订单或报价已变化，请重新核对')
            item=project(row)
            if item['signature']!=data.get('signature'):raise ValueError('订单或报价已变化，请重新核对')
            if feature=='crosscheck' and 'operation' in data:
                return review_price(db,who,row,item,data)
            value=data.get('value')
            if not isinstance(value,str) or not value.isprintable() or not value.strip() or len(value)>180:
                raise ValueError('请填写 1 至 180 字')
            if feature=='crosscheck':
                order_notes.handle(db,who,method,dict(action='order_note',line_id=line,order_no=row['order_no'],
                    note='【销售校对】'+value.strip(),request_id=data.get('request_id')))
            db.execute('INSERT OR REPLACE INTO local_sales_checks VALUES(?,?,?,?,?,CURRENT_TIMESTAMP)',
                       (who['id'],line if feature=='crosscheck' else 'product',data['signature'],feature,value.strip()))
            return {'ok':True}
    saved={(k,s):v for k,s,v in db.execute('SELECT line,signature,value FROM local_sales_checks WHERE feature=? AND actor=?',(feature,who['id']))}
    if scope is None and feature=='crosscheck':
        saved={(k,s):v for k,s,v in db.execute('SELECT line,signature,value FROM local_sales_checks WHERE feature=? ORDER BY changed,rowid',(feature,))}
    # An amended or revoked agreement must invalidate every warmed facet, even
    # when neither the order file nor the sales ledger has changed.
    rule_stamp=()
    if before is not None and lookup:
        rule_stamp=(tuple(tuple(x) for x in db.execute(
            'SELECT id,shop,details FROM local_distribution WHERE ended_at IS NULL ORDER BY id')),
            tuple(tuple(x) for x in db.execute('SELECT line_id,client,sku,source_hash FROM sd_reviewed_assignments ORDER BY line_id')))
    key=(str(path),ledger_identity,'unscoped-admin',rule_stamp,bindings,before,refs,catalog,web_orders,web_quotes,api_quotes,prices,reviews,saved,invoice_states,cutoff,adjusted,stale) if before is not None and before==fingerprints(path) else None
    global _ADMIN_SEARCH
    term=data.get('q','').strip()
    buckets=warm_get(key) if key is not None and not term else None
    if key is not None and term:
        with _ADMIN_WARM_LOCK:
            if _ADMIN_SEARCH and _ADMIN_SEARCH[0]==key:
                buckets=_ADMIN_SEARCH[1].get(term)
    if key is not None and (buckets is None or buckets.get('ids_v1')):
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
            src.row_factory=sqlite3.Row
            meta=src.execute('SELECT * FROM snapshot').fetchone()
            size=meta['size'] if 'size' in meta.keys() else src.execute('SELECT count(*) FROM lines').fetchone()[0]
            if _MAX_WARM_ROWS<size<=600000:
                protected={line for line,_ in saved}|{line for line,_ in reviews}
                web_numbers={k[0] for k in web_orders} if web_orders is not None and not buckets else None
                @lru_cache(maxsize=8192)
                def brand_info(sku,name,spec,barcode,own,role,kind):
                    return jky_goods_brand.project(dict(sku=sku,goods_name=name,spec=spec,
                        barcode=barcode,source_brand=own,combo_role=role,goods_type=kind),catalog)

                def decorate(row,sign=True):
                    line=row['line_id']
                    if not sign and line not in protected and line not in prices:
                        # No local price or review can qualify for confirmation.
                        # Only the visible page needs invoice/signed evidence.
                        brand,_,issue=brand_info(row['sku'],row['goods_name'],row['spec'],row['barcode'],
                            row['source_brand'],row['combo_role'],row['goods_type'])
                        ref=refs.get('lines',{}).get(line,{})
                        if web_numbers is not None and api_quotes is None and row['order_no'] not in web_numbers:
                            state=None if row['status'] in ('4121','9000') or row['gift'] else '未核对'
                        else:
                            state,_=sales_exceptions.quote_comparison(row,refs.get('lines',{}),web_orders,web_quotes,api_quotes)
                        row.update(brand=brand,issue=issue or not brand or ref.get('nameAlert') or ref.get('exception'),
                                   state=state,memo='')
                        if lookup and (hold:=invoice_need.agreement_block(lookup(row))):
                            row['distribution_block']=hold
                        return row
                    item=project(row,sign or row['line_id'] in protected)
                    item['memo']=saved.get((item['line_id'],item.get('signature')),saved.get((item['line_id'],item.get('_legacy_signature')),''))
                    item.pop('_legacy_signature',None)
                    item.pop('_invoice_locked',None)
                    return item
                cols=order_snapshot.line_columns(meta['format'])
                history_columns=",CASE WHEN code='0' THEN '' ELSE code END AS api_code,CASE WHEN channel='0' THEN '' ELSE channel END AS api_channel"
                base='SELECT '+cols+(history_columns+' FROM lines JOIN crm USING(line_id)' if history else ' FROM lines')
                if term and buckets is None:
                    # A broad keyword may cover most of the snapshot. Sign only
                    # protected lines and the displayed page, just like browsing.
                    order=' ORDER BY ordered_at DESC,line_id'
                    exact=src.execute(base+' WHERE order_no=? COLLATE NOCASE OR web_order_no=? COLLATE NOCASE'+order,(term,term))
                    first=exact.fetchone()
                    index=warm_get(key)
                    if first is not None:
                        from itertools import chain
                        hits=chain((first,),exact)
                    elif index and index.get('ids_v1') and term.casefold() not in '品牌待核':
                        buckets=_search_index(src,cols,index,term.casefold())
                    else:
                        hits=_search_cursor(src,base,order,term,catalog,saved)
                    if buckets is None:buckets=facet_index(hits,decorate,term.casefold())
                    if before!=fingerprints(path):raise ValueError('订单快照已变化，请重试')
                    # Keep only two queries for one actor/snapshot, with a
                    # combined line budget. A precise ID should not flush a
                    # broad product search when opening and closing a detail.
                    if first is None:
                        with _ADMIN_WARM_LOCK:
                            recent=_ADMIN_SEARCH[1] if _ADMIN_SEARCH and _ADMIN_SEARCH[0]==key else {}
                            recent[term]=buckets
                            while len(recent)>2 or (len(recent)>1 and sum(len(b['total']['全部']) for b in recent.values())>250000):
                                del recent[next(iter(recent))]
                            _ADMIN_SEARCH=(key,recent)
                elif buckets is None:
                    with _ADMIN_INDEX_BUILD:
                        buckets=warm_get(key)
                        if buckets is None:
                            # Without booked prices or audit records, facets do
                            # not use the full source identity of every line.
                            # Hydrating a page always uses the full projection.
                            facet_sql=base
                            if not prices and not protected:
                                fields=('line_id,order_no,web_order_no,sku,spec,goods_name,ordered_at,'
                                        'source_sale_unit_cents,barcode,source_brand,combo_role,goods_type,qty,unit,status,gift')
                                if history:fields+=',api_code,api_channel'
                                facet_sql='SELECT '+fields+' FROM ('+base+')'
                            buckets=facet_index(src.execute(facet_sql+' ORDER BY ordered_at DESC,line_id'),decorate)
                            if before!=fingerprints(path):raise ValueError('订单快照已变化，请重试')
                            warm_put(key,buckets)
                result=indexed_page(src,base,buckets,data,selected_brand,decorate,refs)
                if before!=fingerprints(path):raise ValueError('订单快照已变化，请重试')
                return result
    global _PRODUCT_CACHE
    product_key=None
    if method=='GET' and feature=='my_products' and scope is None and stamps and who['role']=='admin' and fingerprints(path)==stamps:
        product_key=(str(path),stamps,catalog,refs)
        with _ADMIN_WARM_LOCK:
            product_hit=_PRODUCT_CACHE[1] if _PRODUCT_CACHE and product_key==_PRODUCT_CACHE[0] else None
    else:
        product_hit=None
    if db.in_transaction or term:
        key=buckets=None
    if buckets is None:
        result=[]
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
            src.row_factory=sqlite3.Row
            meta=src.execute('SELECT * FROM snapshot').fetchone()
            cols=order_snapshot.line_columns(meta['format'])
            history_columns=",CASE WHEN code='0' THEN '' ELSE code END AS api_code,CASE WHEN channel='0' THEN '' ELSE channel END AS api_channel"
            base='SELECT '+cols+(history_columns+' FROM lines JOIN crm USING(line_id)' if history else ' FROM lines')
            if (isinstance(scope,sales_scope.Scope) and meta['format']==order_snapshot.FORMAT
                    and scope.source_owner_only(db)):
                # Keep visible() as the final line-by-line authorization check.
                src.create_function('scope_owner',0,lambda:scope.owner,deterministic=True)
                base='SELECT * FROM (SELECT * FROM ('+base+') WHERE source_salesperson=scope_owner())'
            order=' ORDER BY ordered_at DESC,line_id'
            # Exact order IDs take precedence; retain existing fuzzy search when no
            # authorized exact match exists. Project aliases/notes/brands only after
            # restricting the candidates if we have a precise key.
            term=data.get('q','').strip()
            exact=[]
            if feature=='crosscheck' and term:
                exact=[dict(r) for r in src.execute(base+" WHERE order_no=? COLLATE NOCASE OR web_order_no=? COLLATE NOCASE"+order,(term,term))]
                if scope and exact:
                    visible={line for i in range(0,len(exact),400) for line in scope.visible(db,exact[i:i+400])}
                    exact=[r for r in exact if r['line_id'] in visible]
            products={}
            variants={}
            if product_hit is not None or exact:
                cursor=None
            elif term and feature=='crosscheck':
                cursor=_search_cursor(src,base,order,term,catalog,saved)
            elif feature=='my_products' and scope is None:
                cursor=src.execute('SELECT line_id,order_no,web_order_no,sku,spec,goods_name,ordered_at,source_sale_unit_cents,barcode,source_brand,goods_type,combo_role FROM ('+base+')'+order)
            else:
                cursor=src.execute(base+order)
            while True:
                rows=exact if cursor is None else [dict(r) for r in cursor.fetchmany(400)]
                if not rows:break
                visible=set(scope.visible(db,rows)) if scope and cursor is not None else None
                for row in rows:
                    if visible is not None and row['line_id'] not in visible:continue
                    if feature=='my_products':
                        # Retain the first authorized representative in snapshot
                        # order, including after different raw brands resolve alike.
                        variant=tuple(row.get(k) for k in ('sku','goods_name','spec','barcode','source_brand','goods_type','combo_role'))
                        if variant in variants:
                            variants[variant]['count']+=1
                            continue
                    item=project(row)
                    memo_key=item['line_id'] if feature=='crosscheck' else 'product'
                    item['memo']=saved.get((memo_key,item['signature']),saved.get((memo_key,item.get('_legacy_signature')),''))
                    item.pop('_legacy_signature',None)
                    item.pop('_invoice_locked',None)
                    if feature=='my_products':
                        representative=products.setdefault(item['signature'],dict(item,count=0))
                        representative['count']+=1
                        variants[variant]=representative
                    else:
                        result.append(item)
                if cursor is None:break
        if feature=='my_products':
            if product_hit is not None:
                result=[dict(r,memo=saved.get(('product',r['signature']),'')) for r in product_hit]
            else:
                result=list(products.values())
                if product_key and len(result)<=12000 and fingerprints(path)==stamps:
                    with _ADMIN_WARM_LOCK:
                        _PRODUCT_CACHE=(product_key,[dict(r,memo='') for r in result])
        term=data.get('q','').strip().casefold()
        if term:
            result=[r for r in result if _matches(r,term)]
        filters={'全部':lambda r:True,'原单与ERP价差':lambda r:r.get('comparison')=='两边价差','原单与报价价差':lambda r:r['state']=='价差','缺报价':lambda r:r['state']=='无对应商品报价','客户无报价':lambda r:r['state']=='客户无报价','报价待核':lambda r:r['state'] in ('报价待核','多份报价'),
                 '档案待核':lambda r:r['issue'],'已记录':lambda r:bool(r['memo'] or r.get('price_review')),'分销待核':lambda r:r.get('distribution_block'),'同价':lambda r:r.get('comparison')=='两边同价' and not r.get('distribution_block'),'待确认开票':lambda r:r.get('invoice_eligible') and not r.get('invoice_decision')}
        buckets={k:[r for r in result if fn(r)] for k,fn in filters.items()}
        if feature=='crosscheck':
            groups={name:[] for name in ('待处理','可确认','已处理')}
            for item in result:
                groups[processing_group(item)].append(item)
            buckets.update(groups)
        if key is not None and len(result)<=_MAX_WARM_ROWS and before==fingerprints(path):
            warm_put(key,buckets)
    brands=[]
    if feature=='crosscheck':
        groups=defaultdict(lambda: [set(),0])
        for row in buckets['全部']:
            name=row.get('brand') or '品牌待核'
            groups[name][0].add(row['order_no'])
            groups[name][1]+=1
        brands=[dict(name=name,orders=len(orders),lines=n) for name,(orders,n) in groups.items()]
        brands.sort(key=lambda r:(-r['orders'],r['name']))
        if selected_brand:
            buckets={k:[r for r in value if (r.get('brand') or '品牌待核')==selected_brand]
                     for k,value in buckets.items()}
    counts={k:len(b) for k,b in buckets.items()}
    rows=buckets.get('原单与ERP价差' if data.get('filter')=='价差' else data.get('filter'),buckets['全部'])
    line=data.get('line','')
    if line:
        rows=sorted(rows,key=lambda row: row['line_id']!=line)
    offset=max(0,int(data.get('offset',0)))
    report=dict(rows=deepcopy(rows[offset:offset+30]),total=len(rows),counts=counts,brands=brands,
                stats=deepcopy(refs.get('webCounts')) if not scope and feature=='crosscheck' else None)
    if scope is not None:
        report['order_pool']=scope.pooled
    return report
