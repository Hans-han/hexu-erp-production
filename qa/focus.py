"""Local-only work queue. Assigning follow-up never expands sales visibility."""
import json,sqlite3,re,hashlib,time
from contextlib import closing
from datetime import datetime,timedelta
import server,order_snapshot as snap,trade,sales_scope,sales_desk,invoice_meta,sales_adjustments
from qa import local_wms,assistant_history,agent_brief,focus_worker


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS focus_claims(
      ticket TEXT PRIMARY KEY, holder INTEGER, rev INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS focus_numbers(ticket TEXT PRIMARY KEY,number TEXT);
    CREATE TABLE IF NOT EXISTS focus_pin(owner TEXT,token TEXT,PRIMARY KEY(owner,token),
      FOREIGN KEY(token) REFERENCES assistant_history(token) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS focus_log(
      ticket TEXT,rev INTEGER,actor INTEGER,previous INTEGER,holder INTEGER,at TEXT DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY(ticket,rev));
    CREATE TABLE IF NOT EXISTS focus_watch(
      owner TEXT, token TEXT, clock TEXT, minimum INTEGER, last_day TEXT DEFAULT '',
      seen INTEGER DEFAULT 0, PRIMARY KEY(owner,token),
      FOREIGN KEY(token) REFERENCES assistant_history(token) ON DELETE CASCADE);
    """)
    focus_worker.initialize(db)


def watches(db,auth,data,path,check=None):
    owner=assistant_history.identity(auth)
    op=data['focus']
    ref=data.get('ref','')
    if not isinstance(ref,str):raise ValueError('请重新选择报表')
    if op in ('schedule','pin'):
        clock=data.get('clock','') if op=='schedule' else '00:00'
        threshold=data.get('minimum',0)
        if not isinstance(clock,str) or not re.fullmatch('(?:[01][0-9]|2[0-3]):[0-5][0-9]',clock) or type(threshold)!=int or not 0<=threshold<=10000000:
            raise ValueError('请检查时间和订单数')
        if op=='schedule':channel,binding=focus_worker.choice(db,auth,data)
        db.execute('BEGIN IMMEDIATE')
        entry=assistant_history.history(auth,'get',ref)
        if 'plan' not in entry or entry['plan'].get('invoice'):raise ValueError('请先生成订单报表')
        db.execute('UPDATE assistant_history SET starred=1 WHERE owner=? AND token=?',(owner,ref))
        if op=='pin':db.execute('INSERT OR IGNORE INTO focus_pin VALUES(?,?)',(owner,ref))
        else:
            # Preserve today's receipt, even if only the reminder time changed.
            if not db.execute('''INSERT INTO focus_watch(owner,token,clock,minimum,channel,binding,auto_archive)
                       VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(owner,token) DO UPDATE SET clock=excluded.clock,
                          minimum=excluded.minimum,channel=excluded.channel,binding=excluded.binding,
                          auto_archive=COALESCE(?,focus_watch.auto_archive),archive_failures=0,
                          lease=0,attempt=''
                       WHERE focus_watch.attempt='' OR focus_watch.lease<=?''',
                       (owner,ref,clock,threshold,channel,binding,data.get('autoArchive',False),
                        data.get('autoArchive'),int(time.time()))).rowcount:
                raise server.ResponseError(409,'报告正在处理，请稍后再调整订阅')
    if op=='unpin':db.execute('DELETE FROM focus_pin WHERE owner=? AND token=?',(owner,ref))
    if op=='stop':
        db.execute('DELETE FROM focus_watch WHERE owner=? AND token=?',(owner,ref))
    if op=='seen':
        db.execute('UPDATE focus_watch SET seen=1 WHERE owner=? AND token=?',(owner,ref))
    if db.in_transaction and check:check()
    db.commit()
    if op=='tick':
        focus_worker.process(db,path,datetime.now(trade.TZ),auth)
    sql=focus_worker.SQL+' WHERE owner=? ORDER BY last_day,clock,token'
    pins=[dict(ref=t,text=q) for t,q in db.execute('SELECT token,question FROM focus_pin JOIN assistant_history USING(owner,token) WHERE owner=? ORDER BY seq DESC',(owner,))]
    return dict(**focus_worker.options(db,auth),pins=pins,watches=[dict(ref=r['token'],clock=r['clock'],minimum=r['minimum'],day=r['last_day'],
                        feishu=r['channel']=='feishu',rehearsal=r['channel']=='preview',
                        autoArchive=bool(r['auto_archive']),archiveNote=r['archive_note'],
                        state=r['state'],checkedAt=r['checked'],note=r['note'],preview=r['preview'],
                        unread=bool(r['checked'] and not r['seen']),text=r['question']) for r in db.execute(sql,(owner,))])


def staff(db,rows):
    out={}
    for u in server.staff_list(db):
        if u['role']!='sales' or not u['enabled'] or u['reserved'] or u['ad_scoped']:continue
        if u.get('modules') is not None and not {'sales','order_assistant'}.issubset(u['modules']):continue
        scope=sales_scope.for_user(db,dict(id=u['user_id'],name=u['name'],role='sales'),orders=True)
        if len(list(scope.visible(db,rows)))==len(rows):
            out[u['user_id']]=u['name']
    return out


def ticket(rows):
    parts=sorted((r['line_id'],r['order_no'],r['web_order_no'],r['ordered_at'],r['source_client'],r['sku'],r['goods_name'],r['spec']) for r in rows)
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def claim(db,user,rows,body):
    key=ticket(rows)
    members=staff(db,rows)
    record=db.execute('SELECT holder,rev FROM focus_claims WHERE ticket=?',(key,)).fetchone()
    holder,rev=record or (None,0)
    admin=user['role']=='admin'
    own=holder==user['id']
    if body['focus']=='assign':
        target=body.get('target')
        if body.get('rev')!=rev or body.get('ticket')!=key:raise server.ResponseError(409,'订单或负责人已变化，请重新打开')
        if not admin and not (own or (holder is None and target==user['id'])):
            raise server.ResponseError(403,'只有跟进人或管理员可转交')
        if target is not None and (type(target)!=int or target not in members):
            raise server.ResponseError(403,'对方无该订单权限')
        if target==holder:raise ValueError('负责人没有变化')
        db.execute('INSERT INTO focus_log(ticket,rev,actor,previous,holder) VALUES(?,?,?,?,?)',(key,rev+1,user['id'],holder,target))
        db.execute('INSERT OR REPLACE INTO focus_claims VALUES(?,?,?)',(key,target,rev+1))
        db.execute('INSERT OR REPLACE INTO focus_numbers VALUES(?,?)',(key,rows[0]['order_no']))
        holder,rev=target,rev+1
        own=holder==user['id']
    return dict(ticket=key,rev=rev,holder=members.get(holder,'待重新分配' if holder else ''),mine=own,
        choices=[dict(id=k,name=v) for k,v in members.items() if k!=holder and (admin or own or (not holder and k==user['id']))],
        changes=[dict(at=r[0]+'Z',name=members.get(r[1],'原跟进人' if r[1] else '已释放')) for r in
            db.execute('SELECT at,holder FROM focus_log WHERE ticket=? ORDER BY rev DESC LIMIT 6',(key,))])


def detail(db,src,auth,data,path,meta):
    user,scope=auth
    number=data.get('order')
    if not isinstance(number,str) or not number or len(number)>180:raise ValueError('请选择订单')
    rows=[dict(r) for r in src.execute('SELECT '+snap.line_columns(meta['format'])+' FROM lines WHERE order_no=? ORDER BY line_id LIMIT 401',(number,))]
    if not rows or len(rows)>400 or (scope and len(list(scope.visible(db,rows)))!=len(rows)):
        raise server.ResponseError(403,'无法查看完整订单，请从授权销售单按行核对')
    if data['focus']=='assign' and data.get('target') is not None and any(r['status'] in sales_desk.VOID for r in rows):
        raise ValueError('已取消的订单不可分配')
    out=claim(db,user,rows,data)
    fields='line_id order_no web_order_no goods_name qty ordered_at status status_name source_client source_brand sku spec sale_cents warehouse_name'.split()
    items=[{k:r.get(k) for k in fields} for r in rows]
    try:local_wms.decorate(path,items,meta['observed_at'])
    except (ValueError,sqlite3.Error,OSError):pass
    for i in range(0,len(items),40):
        batch=items[i:i+40]
        ids=[r['line_id'] for r in batch]
        info=invoice_meta.read(db,user,dict(edit=True,finance=not scope),dict(ids=json.dumps(ids)))
        index={r['line_id']:r for r in info['items']+info['unpriced']}
        marks=','.join('?'*len(ids))
        saved={k:json.loads(v) for k,v in db.execute('SELECT line_id,payload FROM ('+sales_adjustments.effective_sql()+') WHERE line_id IN ('+marks+')',ids)}
        for item in batch:
            k=item['line_id']
            line=saved.get(k,{})
            status=index.get(k,{})
            payment=status.get('payment') or {}
            item.update(priced=bool(line),invoice=status.get('status') or ('none' if line else 'unpriced'),need=status.get('invoice_need'),
                      after=len(line.get('tickets') or []),cash='已确认' if line.get('receivable') else '待确认')
            if not scope:
                item['cash']=payment.get('status') or item['cash']
                item['nameCheck']=status.get('name_status','待核对')
    return dict(out,rows=items,observed=meta['observed_at'])


def handle(auth,data,path,check):
    user,scope=auth
    op=data.get('focus')
    if op not in ('pin','unpin','tick','schedule','seen','stop','list','detail','assign','queue'):raise ValueError('未知操作')
    with closing(server.connect()) as db,db:
        if op in ('pin','unpin','tick','schedule','seen','stop','list'):return watches(db,auth,data,path,check)
        db.execute('BEGIN IMMEDIATE' if op=='assign' else 'BEGIN')
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
            src.row_factory=sqlite3.Row
            meta=src.execute('SELECT * FROM snapshot').fetchone()
            snap._window(meta['start'],meta['end'],meta['observed_at'])
            if op!='queue':
                result=detail(db,src,auth,data,path,meta)
                check()
                return result
            q=data.get('q','')
            offset=data.get('offset',0)
            if type(offset)!=int or not 0<=offset<=1000000 or not isinstance(q,str) or len(q)>100:raise ValueError('请检查查询条件')
            terms=[];args=[]
            if q:
                terms.append('(order_no=? OR web_order_no=? OR instr(goods_name,?)>0 OR instr(source_client,?)>0 OR sku=?)')
                args.extend([q]*5)
            else:
                end=datetime.fromisoformat(meta['end'][:10])
                args.append((end.date()-timedelta(days=29)).isoformat())
                terms.append('ordered_at>=? AND ordered_at<?')
                args.append((end.date()+timedelta(days=1)).isoformat())
            sql=' WHERE '+' AND '.join(terms)
            if scope and not (scope.pooled and not scope.platforms):
                src.execute('CREATE TEMP TABLE visible(id TEXT PRIMARY KEY)')
                src.executemany('INSERT INTO visible VALUES(?)',scope.page_keys(db,src,snap.line_columns(meta['format']),sql,args))
                sql+=' AND line_id IN (SELECT id FROM visible)'
            src.execute('CREATE TEMP TABLE priced(id TEXT PRIMARY KEY)')
            src.executemany('INSERT INTO priced VALUES(?)',db.execute('SELECT line_id FROM sd_lines'))
            src.execute('CREATE TEMP TABLE mine(number TEXT PRIMARY KEY)')
            for key,number in db.execute('SELECT ticket,number FROM focus_claims JOIN focus_numbers USING(ticket) WHERE holder=?',(user['id'],)):
                rows=[dict(r) for r in src.execute('SELECT '+snap.line_columns(meta['format'])+' FROM lines WHERE order_no=?',(number,))]
                if rows and ticket(rows)==key and (not scope or len(list(scope.visible(db,rows)))==len(rows)):
                    src.execute('INSERT OR IGNORE INTO mine VALUES(?)',(number,))
            query="""SELECT order_no,order_no IN (SELECT number FROM mine) AS owned,max(ordered_at) AS day,count(*) AS n,
                max(status='1010') AS pending,max(status='1020') AS auditing,
                max(status='9090' AND gift=0 AND line_id NOT IN (SELECT id FROM priced)) AS pricing,
                max(status='6000') AS transit,
                max(status NOT IN ('5010','5020','5030','4122','4121','9999') AND (sku='' OR goods_name='' OR sale_cents IS NULL)) AS missing
                FROM lines"""+sql+' GROUP BY order_no'
            src.execute('CREATE TEMP TABLE orders AS '+query,args)
            # A signature supersedes an older shipped status on the same snapshot.
            try:
                with local_wms._open(path) as index:
                    if index.summary['observed_at']==meta['observed_at']:
                        signed=index.db.execute("SELECT order_no,ordered_at FROM tasks WHERE status='6000' AND signed_at<>''")
                        src.execute('CREATE TEMP TABLE signed(number TEXT,at TEXT,PRIMARY KEY(number,at))')
                        src.executemany('INSERT OR IGNORE INTO signed VALUES(?,?)',signed)
                        src.execute('UPDATE orders SET transit=0 WHERE transit AND (order_no,day) IN (SELECT number,at FROM signed)')
            except (ValueError,sqlite3.Error,OSError):
                pass
            filters={'全部':'1','待审核':'pending','审核中':'auditing','待核价':'pricing','资料缺失':'missing','发货在途':'transit'}
            if scope:
                filters.pop('待核价')
                filters['我认领的']='owned'
            counts={k:src.execute('SELECT count(*) FROM orders WHERE '+v).fetchone()[0] for k,v in filters.items()}
            clause=filters.get(data.get('filter','全部'))
            if not clause:raise ValueError('请选择授权分类')
            rows=[dict(order=r['order_no'],day=r['day'],count=r['n'],labels=[k for k,v in filters.items() if k!='全部' and r[v]]) for r in src.execute('SELECT * FROM orders WHERE '+clause+' ORDER BY day DESC,order_no LIMIT 12 OFFSET ?',(offset,))]
            return dict(counts=counts,rows=rows,observed=meta['observed_at'],through=meta['end'][:10])
