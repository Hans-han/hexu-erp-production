import full_runtime
"""Local sales worklists. Apply account/platform scope before any aggregation."""
from contextlib import closing, nullcontext
import os, sqlite3, json, hashlib, re

from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from threading import Lock
import finance_control, invoice_need, trade
import sales_scope, sales_desk, staff_modules, order_snapshot, jky_goods_brand, order_notes, sales_adjustments
from qa import catalog_prices, sales_exceptions, sales_clients

# Only one unscoped admin acceptance projection is retained. The file
# fingerprints are combined with the actual validated sidecar and ledger inputs.
_ADMIN_WARM=None
_ADMIN_WARM_LOCK=Lock()
_MAX_WARM_ROWS=50000

def fingerprints(path):
    stamps=[]
    for file in (path,path.parent/'catalog-references.json',path.parent/jky_goods_brand.FILE,path.parent/'quote-web.json'):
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
        allowed |= {'need_invoice','invoice_kind'}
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
    need=None
    if operation=='invoice_decision':
        yes=data.get('need_invoice')
        kind=data.get('invoice_kind','')
        if type(yes) is not bool or (yes and kind not in ('普票','专票')) or (not yes and kind):
            raise ValueError('请选择普票、专票或无需开票')
        need=invoice_need.NEEDS[kind] if yes else 'none'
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
            if need is not None:
                finance_control.ensure_open_day(db,today)
            for row,item,prior in changes:
                if need is None:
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
                    stored=sales_desk._load(db,key)
                    if not stored:raise ValueError('请先保存有效销售价格')
                    prev=invoice_need.value(stored)
                    if prev!=need:
                        version=db.execute('SELECT COALESCE(MAX(id),0) FROM sd_changes').fetchone()[0]
                        invoice_need.write(db,who,rights,dict(line_id=key,invoice_need=need,version=version,
                            invoice_token=invoice_need.invoice_token(row)),today)
            if before!=fingerprints(path):
                raise ValueError('订单或报价刚刚更新，请刷新后重试')
    except Exception:
        db.execute('ROLLBACK TO local_crosscheck_batch')
        raise
    finally:
        db.execute('RELEASE local_crosscheck_batch')
    return dict(ok=True,count=len(entries),operation=operation,invoice_line_ids=invoice_line_ids,invoice_blocks=invoice_blocks)


def handle(db,who,method,data):
    feature=data.get('view') if method=='GET' else data.get('action')
    if (not full_runtime.available() or who.get('ad_scoped')
        or who['role'] not in ('sales','admin') or method not in ('GET','POST')
        or (who['role']=='sales' and feature not in (staff_modules.selection(db,who) or []))):
        raise PermissionError
    scope=sales_scope.for_user(db,who,orders=True)
    db.execute("""CREATE TABLE IF NOT EXISTS local_sales_checks(
        actor INTEGER, line TEXT, signature TEXT, feature TEXT, value TEXT, changed TEXT,
        PRIMARY KEY(actor,line,feature))""")
    prices={}
    reviews={}
    invoice_states={}
    cutoff=None
    adjusted=set()
    stale=True
    if feature=='crosscheck':
        db.execute("""CREATE TABLE IF NOT EXISTS local_price_review_events(
            id INTEGER PRIMARY KEY, actor INTEGER NOT NULL, line TEXT NOT NULL, signature TEXT NOT NULL,
            operation TEXT NOT NULL, origin_value INTEGER, sales_value INTEGER, reason TEXT NOT NULL,
            request_id TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(actor,request_id))""")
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
    warm=method=='GET' and feature=='crosscheck' and scope is None and who['role']=='admin' and not data.get('q','').strip() and not db.in_transaction
    before=fingerprints(path) if warm or method=='POST' else None
    if feature=='crosscheck':
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as source:
            source.row_factory=sqlite3.Row
            snapshot=source.execute('SELECT * FROM snapshot').fetchone()
            if snapshot and 'end' in snapshot.keys():
                try:
                    stale=(order_snapshot._now()-order_snapshot.date_time(snapshot['end'])>order_snapshot.STALE_AFTER)
                except (ValueError,TypeError):
                    pass
    refs=catalog_prices.read(path)
    catalog=jky_goods_brand.cache(path.parent)
    # The six-month snapshot has a different fingerprint. Never borrow a
    # sidecar bound to the one-month snapshot; use exact source evidence instead.
    history=feature=='crosscheck' and path.name in ('orders-six.sqlite3','orders-partial.sqlite3')
    api_quotes=web_orders=web_quotes=None
    if history:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as origin:
            raw=origin.execute('SELECT payload FROM offers').fetchone()
            if raw:
                api_quotes=sales_clients.api_prices(json.loads(raw[0]))
            else:
                web_orders,web_quotes=sales_clients.source(path,(
                    {'order_no':number} for number, in origin.execute('SELECT DISTINCT order_no FROM lines')))

    def project(row):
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
        legacy=hashlib.sha256(json.dumps(item,sort_keys=True).encode()).hexdigest()
        evidence=[item,row.get('qty'),row.get('status'),row.get('gift'),invoice_need.invoice_token(row)]
        item['signature']=hashlib.sha256(json.dumps(evidence,sort_keys=True).encode()).hexdigest()
        item['price_review']=reviews.get((row['line_id'],item['signature']))
        if not item['price_review']:
            old=reviews.get((row['line_id'],legacy))
            if old and old['operation']=='draft':
                item['price_review']=old
        item['_legacy_signature']=legacy
        need,locked=invoice_states.get(row['line_id'],('pending',False))
        item['_invoice_locked']=locked
        block=confirm_block(row,item)
        item['price_confirmed']=not confirm_block(row,dict(item,_invoice_locked=False)) and (item['price_review'] or {}).get('operation')=='confirm'
        item['batch_eligible']=not block and not item['price_confirmed']
        item['confirm_block_reason']=block
        blocked_invoice=invoice_block(row,locked,row['line_id'] in adjusted,cutoff,stale)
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
    key=(str(path),who['id'],before,refs,catalog,web_orders,web_quotes,api_quotes,prices,reviews,saved,invoice_states,cutoff,adjusted,stale) if before is not None and before==fingerprints(path) else None
    buckets=warm_get(key) if key is not None else None
    if buckets is None:
        result=[]
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
            src.row_factory=sqlite3.Row
            meta=src.execute('SELECT * FROM snapshot').fetchone()
            cols=order_snapshot.line_columns(meta['format'])
            history_columns=",CASE WHEN code='0' THEN '' ELSE code END AS api_code,CASE WHEN channel='0' THEN '' ELSE channel END AS api_channel"
            base='SELECT '+cols+(history_columns+' FROM lines JOIN crm USING(line_id)' if history else ' FROM lines')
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
            cursor=src.execute(base+order) if not exact else None
            while True:
                rows=exact if cursor is None else [dict(r) for r in cursor.fetchmany(400)]
                if not rows:break
                visible=set(scope.visible(db,rows)) if scope and cursor is not None else None
                for row in rows:
                    if visible is not None and row['line_id'] not in visible:continue
                    item=project(row)
                    memo_key=item['line_id'] if feature=='crosscheck' else 'product'
                    item['memo']=saved.get((memo_key,item['signature']),saved.get((memo_key,item.get('_legacy_signature')),''))
                    item.pop('_legacy_signature',None)
                    item.pop('_invoice_locked',None)
                    result.append(item)
                if cursor is None:break
        if feature=='my_products':
            groups={}
            for r in result:
                product=groups.setdefault(r['signature'],dict(r,count=0))
                product['count']+=1
            result=list(groups.values())
        term=data.get('q','').strip().casefold()
        if term:
            result=[r for r in result if any(term in (r.get(k) or '').casefold() for k in
                    ('order_no','web_order_no','sku','spec','goods_name','barcode','brand','memo'))]
        filters={'全部':lambda r:True,'原单与ERP价差':lambda r:r.get('comparison')=='两边价差','原单与报价价差':lambda r:r['state']=='价差','缺报价':lambda r:r['state']=='无对应商品报价','客户无报价':lambda r:r['state']=='客户无报价','报价待核':lambda r:r['state'] in ('报价待核','多份报价'),
                 '档案待核':lambda r:r['issue'],'已记录':lambda r:bool(r['memo'] or r.get('price_review')),'同价':lambda r:r.get('comparison')=='两边同价','待确认开票':lambda r:r.get('invoice_eligible') and not r.get('invoice_decision')}
        buckets={k:[r for r in result if fn(r)] for k,fn in filters.items()}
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
    return dict(rows=deepcopy(rows[offset:offset+30]),total=len(rows),counts=counts,brands=brands,
                stats=deepcopy(refs.get('webCounts')) if not scope and feature=='crosscheck' else None)
