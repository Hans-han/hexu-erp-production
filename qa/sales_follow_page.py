"""Page the permitted follow-up queue without materializing every invoice or task."""
from threading import Lock

import sales_desk
import trade
from qa import sales_clients, sales_exceptions, sales_follow


_quote_lock=Lock()
_pool_quotes=None
_summary_lock=Lock()
_pool_home=None


def _limit(data,key,default,maximum):
    raw=str(data.get(key,default))
    if not raw.isascii() or not raw.isdigit() or len(raw)>7 or not 1<=int(raw)<=maximum:
        raise ValueError('请核对跟进页码和每页行数')
    return int(raw)


def _rules(check):
    review="status IN ('1010','1020')"
    returned="NOT void AND stage='returned'"
    issues=[review,returned]
    if check:
        issues.append("NOT void AND quote IN ('价差','无对应商品报价','报价待核','多份报价')")
    return {
        '全部':'1','订单异常':' OR '.join(issues),'审批待处理':review,
        '到期跟进':'done=0 AND due<=:today','跟进中':'done=0','已跟进':'done=1',
        '待审核':"status='1010'",'审核中':"status='1020'",
        '待发货':"status IN ('4110','4111','4112','4113','4130')",
        '发货在途':"status='6000'",'已完成':"status='9090'",'已取消':'void',
        '待确认票种':"NOT void AND NOT coalesce(gift,0) AND need='pending' AND stage IN ('none','unpriced')",
        '已退回':returned,'开票中':"NOT void AND stage IN ('ready','pending','handoff')",
        '已开票':"stage='issued'",
        **({'价格差异':"quote='价差'",'缺报价':"quote='无对应商品报价'",
            '客户无报价':"quote='客户无报价'",'报价待核':"quote IN ('报价待核','多份报价')"} if check else {})
    }


def _source_rows(src,keys):
    keys=list(keys)
    for start in range(0,len(keys),400):
        part=keys[start:start+400]
        marks=','.join('?' for _ in part)
        yield [dict(r) for r in src.execute(f'SELECT * FROM originals WHERE line_id IN ({marks})',part)]


def _permission(db,who,scope,src,cols,history,tasks,params,*,titles=None,readonly=False):
    # Only saved assignments can override a source seller. A platform restriction
    # always needs a confirmed local assignment (Scope.allows), never a raw shop.
    raw='SELECT '+cols+' FROM lines'
    if history and src.execute('SELECT 1 FROM lines WHERE line_id NOT IN (SELECT line_id FROM crm) LIMIT 1').fetchone():
        raw+=' WHERE line_id IN (SELECT line_id FROM crm)'
    src.execute('CREATE TEMP VIEW originals AS '+raw)
    touched={r[0] for r in db.execute('SELECT line_id FROM sd_lines')}
    if titles is None:
        touched.update(r[0] for r in db.execute('SELECT line_id FROM sd_invoice_needs'))
    keys=touched | {key for key,token in tasks}
    if scope.platforms:
        keys.update(r[0] for r in db.execute('SELECT line_id FROM sd_reviewed_assignments'))
    base='1' if scope.pooled and not scope.platforms else '0' if scope.platforms else 'source_salesperson=:owner'
    params['owner']=scope.owner
    if not keys:
        return ("SELECT *,source_client AS client,'pending' AS need,'unpriced' AS stage,"
                f"NULL AS done,NULL AS due,NULL AS note FROM originals WHERE {base}")
    src.execute('''CREATE TEMP TABLE changes(line_id TEXT PRIMARY KEY,allowed INTEGER,client TEXT,
                need TEXT,stage TEXT,done INTEGER,due TEXT,note TEXT) WITHOUT ROWID''')
    for rows in _source_rows(src,keys):
        visible=set(scope.visible(db,rows))
        items=[sales_follow._item(r,tasks,{},False,history) for r in rows if r['line_id'] in visible]
        if not readonly:
            sales_follow._billing(db,who,[r for r in items if r['line_id'] in touched],clients=titles is not None)
        for item in items:
            if titles is not None and item.get('titles'):
                titles[item['line_id']]=item['titles']
            task=item['task'] or {}
            src.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?,?)',
                        (item['line_id'],1,item.get('client'),item.get('need'),item.get('stage'),
                         task.get('done'),task.get('due'),task.get('note')))
        src.executemany('INSERT INTO changes(line_id,allowed) VALUES(?,0)',
                        ((r['line_id'],) for r in rows if r['line_id'] not in visible))
    # A task alone can never add visibility. Preserve the indexed owner predicate.
    permit=f'coalesce(allowed,({base}))' if touched or scope.platforms else base
    return f"""SELECT originals.*,coalesce(client,source_client) AS client,
        coalesce(need,'pending') AS need,
        CASE WHEN need='none' THEN 'exempt' ELSE coalesce(stage,'unpriced') END AS stage,done,due,note
        FROM originals LEFT JOIN changes USING(line_id) WHERE {permit}"""


def client_rows(db,who,scope,src,cols,history,tasks,*,follow,readonly):
    # Count unresolved customers inside the permitted set, before constructing
    # product identities. A missing customer is never a global "anonymous" client.
    params,titles={},{}
    allowed=_permission(db,who,scope,src,cols,history,{},params,titles=titles,readonly=readonly)
    voids=','.join("'"+s+"'" for s in (*sales_desk.VOID,'4121'))
    eligible=f"status NOT IN ({voids}) AND NOT coalesce(gift,0) AND qty>0"
    missing=src.execute(f"SELECT count(*) FROM ({allowed}) WHERE {eligible} AND coalesce(client,'')=''",params).fetchone()[0]
    fields=('line_id,order_no,web_order_no,goods_name,sku,spec,qty,ordered_at,status_name,'
            'source_sale_unit_cents,client,source_client,status,barcode,unit,gift')
    if follow:
        import order_snapshot
        fields+=',source_shop_key,'+','.join(k for k in order_snapshot.DETAIL_IDENTITY if k!='unit')
    if history:fields+=',code,channel'
    table=f'({allowed}) a'+(' JOIN crm USING(line_id)' if history else '')
    sql=f"SELECT {fields} FROM {table} WHERE {eligible} AND client<>'' ORDER BY ordered_at DESC,line_id"
    result=[]
    for row in src.execute(sql,params):
        item=dict(row)
        item['titles']=titles.get(item['line_id'],[])
        if history:
            item.update(api_code=item['code'] if item['code']!='0' else '',
                        api_channel=item['channel'] if item['channel']!='0' else '')
        if follow:
            token=sales_follow.signature(item)
            item.update(signature=token,task=tasks.get((item['line_id'],token)))
        item['void']=False
        result.append(item)
    return result,missing


def _quotes(src,path,history,refs,docs,allowed,params):
    # Query only visible lines which can possibly match a quote. Missing source
    # evidence is "未核对", never a price difference or a confirmed missing price.
    web,prices,index=None,None,None
    if history and docs:
        index=sales_clients.api_prices(docs)
        candidates="line_id IN (SELECT line_id FROM crm WHERE code NOT IN ('','0'))"
    elif history:
        web,prices=sales_clients.source(path,src.execute('SELECT DISTINCT order_no FROM ('+allowed+')',params))
        if not web:return {}
        src.execute('CREATE TEMP TABLE web_numbers(number TEXT PRIMARY KEY) WITHOUT ROWID')
        src.executemany('INSERT OR IGNORE INTO web_numbers VALUES(?)',((key[0],) for key in web))
        candidates='order_no IN (SELECT number FROM web_numbers)'
    elif refs:
        src.execute('CREATE TEMP TABLE reference_ids(id TEXT PRIMARY KEY) WITHOUT ROWID')
        src.executemany('INSERT INTO reference_ids VALUES(?)',((key,) for key in refs))
        candidates='line_id IN (SELECT id FROM reference_ids)'
    else:
        return {}
    sql="SELECT line_id,order_no,sku,web_order_no,qty,status,spec,gift,unit,ordered_at,barcode,source_sale_unit_cents"
    if history:sql+=",nullif(code,'0') AS api_code,nullif(channel,'0') AS api_channel"
    sql+=' FROM ('+allowed+')'+(' JOIN crm USING(line_id)' if history else '')+' WHERE '+candidates
    result={}
    for row in src.execute(sql,params):
        if row['status'] in sales_desk.VOID or row['status']=='4121':continue
        state=sales_exceptions.quote_state(dict(row),refs,web,prices,index)
        if state and state!='未核对':result[row['line_id']]=state
    return result


def _quote_states(db,scope,src,path,history,refs,docs,allowed,params,stamp):
    # Only the unrestricted, unassigned historical pool has a scope determined
    # entirely by the immutable snapshot. Hold at most one index of line -> label.
    # Tasks, invoice decisions, amounts and client details are never cached.
    if (not history or not scope.pooled or scope.platforms or not stamp or
            db.execute('SELECT 1 FROM sd_lines LIMIT 1').fetchone()):
        return _quotes(src,path,history,refs,docs,allowed,params)
    global _pool_quotes
    with _quote_lock:
        key=(path,stamp)
        if _pool_quotes and _pool_quotes[0]==key:
            return _pool_quotes[1]
        states=_quotes(src,path,history,refs,docs,allowed,params)
        if len(states)<=60000:
            _pool_quotes=(key,states)
        return states


def _summary(src,allowed,params,quotes,rules,tab,page,size):
    client,q=params['client'],params['q']
    if quotes:
        src.execute('CREATE TEMP TABLE comparisons(line_id TEXT PRIMARY KEY,quote TEXT) WITHOUT ROWID')
        src.executemany('INSERT INTO comparisons VALUES(?,?)',quotes.items())
    clients=[r[0] for r in src.execute('SELECT DISTINCT client FROM ('+allowed+')',params) if r[0]]
    all_orders=src.execute('SELECT count(DISTINCT order_no) FROM ('+allowed+')',params).fetchone()[0]
    where=[]
    if client:where.append("coalesce(client,'')=''" if client=='?' else 'client=:client')
    if q:
        fields=('client','order_no','web_order_no','goods_name','sku','spec','source_brand','note')
        if any(c.lower()!=c.upper() and not c.isascii() for c in q):
            src.create_function('contains_term',len(fields),lambda *vals:any(q in (v or '').lower() for v in vals))
            where.append('contains_term('+','.join(fields)+')')
        else:
            fields="||char(0)||".join("coalesce("+key+",'')" for key in fields)
            where.append('instr(lower('+fields+'),:q)>0')
    voids=','.join("'"+s+"'" for s in (*sales_desk.VOID,'4121'))
    joined=f"SELECT a.*,coalesce(gift,0) AS is_gift,status IN ({voids}) AS void,"
    joined+=("quote FROM ("+allowed+") a LEFT JOIN comparisons USING(line_id)" if quotes else
             "NULL AS quote FROM ("+allowed+") a")
    if where:joined+=' WHERE '+' AND '.join(where)
    # Aggregate once per distinct status/need/task/quote combination. The same
    # predicates select the actual page, so mixed orders cannot skew the counts.
    grouped=('SELECT status,is_gift AS gift,void,need,stage,quote,done,due,count(*) AS n FROM ('+
             joined+') GROUP BY status,is_gift,need,stage,quote,done,due')
    sums=','.join('coalesce(sum(n) FILTER (WHERE '+rule+'),0)' for rule in rules.values())
    counts=dict(zip(rules,src.execute('SELECT '+sums+' FROM ('+grouped+')',params).fetchone()))
    total=counts[tab]
    if (page-1)*size>=total:page=1
    matching=' FROM ('+joined+') WHERE ('+rules[tab]+')'
    sort=" ORDER BY CASE WHEN done=0 THEN due ELSE '9999' END,ordered_at DESC,line_id"
    offset=(page-1)*size
    if total<=1000:
        # Sparse queues (typically exceptions) can count distinct orders and
        # locate the page in one scan without loading any business details.
        hits=src.execute('SELECT line_id,order_no'+matching+sort,params).fetchall() if total else []
        orders=len({r[1] for r in hits})
        ids=[r[0] for r in hits[offset:offset+size]]
    else:
        orders=(all_orders if tab=='全部' and not where else
                src.execute('SELECT count(DISTINCT order_no)'+matching,params).fetchone()[0])
        params.update(limit=size,offset=offset)
        ids=[r[0] for r in src.execute('SELECT line_id'+matching+sort+' LIMIT :limit OFFSET :offset',params)]
    return clients,all_orders,counts,total,orders,ids,page


def _home(key,compute):
    # Coalesce concurrent first opens. Only aggregate counts, picker names and
    # public-to-the-pool line IDs are reusable. Every row's visibility, edit
    # token and invoice blocker is checked in the current user's transaction.
    global _pool_home
    with _summary_lock:
        if not _pool_home or _pool_home[0]!=key:
            _pool_home=(key,compute())
        return _pool_home[1]


def read(db,who,scope,src,cols,path,history,meta,data,tasks,check,refs,quote_rows,stamp):
    from qa import sales_catalog
    rules=_rules(check)
    tab=data.get('tab','全部')
    q=data.get('q','').strip().lower()
    client=data.get('client','')
    if tab not in rules or len(q)>180 or len(client)>240:
        raise ValueError('请核对跟进筛选条件')
    page=_limit(data,'page',1,1000000)
    size=_limit(data,'size',15,50)
    params=dict(today=trade.today().isoformat(),q=q,client=client)
    allowed=_permission(db,who,scope,src,cols,history,tasks,params)
    quotes=_quote_states(db,scope,src,path,history,refs,quote_rows,allowed,params,stamp) if check else {}
    def compute():
        return _summary(src,allowed,params,quotes,rules,tab,page,size)
    if (history and scope.pooled and not scope.platforms and stamp and not tasks
            and page==1 and not client and not q and tab in ('全部','订单异常')
            and not db.execute('SELECT 1 FROM sd_lines LIMIT 1').fetchone()
            and not db.execute('SELECT 1 FROM sd_invoice_needs LIMIT 1').fetchone()):
        summary=_home((path,stamp,check,tab,size),compute)
    else:
        summary=compute()
    clients,all_orders,counts,total,orders,ids,page=summary
    lookup={r['line_id']:r for batch in _source_rows(src,ids) for r in batch}
    if set(scope.visible(db,list(lookup.values())))!=set(ids):
        raise ValueError('订单范围已变化，请刷新后重试')
    rows=[]
    for key in ids:
        item=sales_follow._item(lookup[key],tasks,{},False,history)
        if check:
            state=None if item['void'] or item['gift'] or item['status']=='9000' else quotes.get(key,'未核对')
            item.update(quote_state=state,variance=state=='价差')
        rows.append(item)
    sales_follow._billing(db,who,rows)
    if stamp and stamp!=sales_catalog.fingerprints(path):
        raise ValueError('订单或报价已更新，请刷新后重试')
    version=db.execute('SELECT coalesce(max(id),0) FROM sd_changes').fetchone()[0]
    return dict(rows=rows,observed=meta['observed_at'],version=version,order_pool=scope.pooled,
                page=page,size=size,total=total,orders=orders,all_orders=all_orders,counts=counts,clients=clients)
