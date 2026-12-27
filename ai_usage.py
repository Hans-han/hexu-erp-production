"""Employee model usage, independent of the result of the enclosing business operation."""
from contextlib import closing, contextmanager
from decimal import Decimal
import json
import re
from datetime import datetime, timezone, timedelta
import time

CN = timezone(timedelta(hours=8))


def init(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS employee_ai_usage(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES erp_users(id) ON DELETE CASCADE,
        week TEXT NOT NULL, started INTEGER NOT NULL, purpose TEXT NOT NULL, provider TEXT NOT NULL,
        state TEXT NOT NULL, input_count INTEGER, output_count INTEGER, cached INTEGER);
      CREATE INDEX IF NOT EXISTS employee_ai_period ON employee_ai_usage(week,user_id,state);
      CREATE TABLE IF NOT EXISTS employee_ai_budgets(
        user_id INTEGER PRIMARY KEY REFERENCES erp_users(id) ON DELETE CASCADE,
        budget INTEGER, revision INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS agent_prices(
        model TEXT NOT NULL, revision INTEGER NOT NULL, editor INTEGER NOT NULL,
        created INTEGER NOT NULL, uncached TEXT, cached TEXT, output TEXT,
        PRIMARY KEY(model,revision));
      CREATE TABLE IF NOT EXISTS agent_usage_price(
        entry INTEGER PRIMARY KEY REFERENCES employee_ai_usage(id) ON DELETE CASCADE,
        model TEXT NOT NULL, revision INTEGER NOT NULL);
    """)


def _week(now):
    day = datetime.fromtimestamp(now,CN).date()
    return (day-timedelta(days=day.weekday())).isoformat()


def _limits(db, uid):
    row=db.execute('SELECT budget,revision FROM employee_ai_budgets WHERE user_id=?',(uid,)).fetchone()
    return tuple(row) if row else (None,0)


def _start(db, uid, purpose, provider, model=None):
    import llm_provider
    if db.in_transaction:
        raise llm_provider.ProviderError('请完成当前操作再发起云端请求')
    now=int(time.time())
    week=_week(now)
    with db:
        db.execute('BEGIN IMMEDIATE')
        budget,_=_limits(db,uid)
        if budget is not None:
            used,pending=db.execute("""SELECT coalesce(sum(input_count+output_count),0),
                count(CASE WHEN state='pending' AND started>? THEN 1 END)
                FROM employee_ai_usage WHERE user_id=? AND week=?""",(now-300,uid,week)).fetchone()
            if used>=budget:
                raise llm_provider.ProviderError('本周 AI 额度已用完，仍可使用本地功能')
            if pending:
                raise llm_provider.ProviderError('该账号有正在处理的模型请求，请稍后再试')
        entry=db.execute("""INSERT INTO employee_ai_usage(user_id,week,started,purpose,provider,state)
            VALUES(?,?,?,?,?,'pending')""",(uid,week,now,purpose,provider)).lastrowid
        if model:
            db.execute("""INSERT INTO agent_usage_price
                         SELECT ?,?,coalesce(max(revision),0) FROM agent_prices WHERE model=?""",
                       (entry,model,model))
        return entry


@contextmanager
def tracking(db,who,path,data):
    import llm_provider
    if path=='/api/assistant':
        purpose='analysis' if 'confirm_analysis' in data else 'assistant'
    else:
        purpose='names' if data.get('action')=='names_ai' else 'wechat'

    @contextmanager
    def record(provider):
        entry=_start(db,who['id'],purpose,provider)
        try:
            yield
        finally:
            counts=llm_provider.last_usage.get()
            with db:
                db.execute("""UPDATE employee_ai_usage SET state=?,input_count=?,output_count=?,cached=?
                           WHERE id=?""",('reported' if counts else 'unknown',*(counts or (None,None,None)),entry))
    token=llm_provider.meter.set(record)
    try:
        yield
    finally:
        llm_provider.meter.reset(token)


def _people(db,who):
    if who['role']!='admin':
        return {who['id']: who['name']}
    import employee_feishu
    import server
    unified = server.is_unified(who)
    # Keep personal usage history. Include the active shared desk for every
    # unified administrator so the weekly ledger is independent of the caller.
    people={uid:name for uid,name,active in db.execute('''SELECT u.id,u.name,
              NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)
              FROM erp_users u
              WHERE NOT EXISTS(SELECT 1 FROM portal_users WHERE user_id=u.id)
                AND NOT EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1)
              ORDER BY u.name''') if employee_feishu._personal(name)
              or (unified and active and name.casefold()=='preview' and employee_feishu.human_identity(name))}
    people[who['id']]=who['name']
    return people


def report(db,who):
    now=int(time.time())
    week=_week(now)
    members=_people(db,who)
    items={}
    for uid,name in members.items():
        budget,revision=_limits(db,uid)
        items[uid]=dict(user_id=uid,name=name,budget=budget,revision=revision,
                        total=0,inputs=0,outputs=0,cached=0,calls=0,unknown=0,pending=0,details=[])
    for row in db.execute("""SELECT user_id,provider,purpose,count(*),coalesce(sum(input_count),0),
            coalesce(sum(output_count),0),coalesce(sum(cached),0),
            count(CASE WHEN state='pending' AND started>? THEN 1 END),
            count(CASE WHEN state='unknown' OR (state='pending' AND started<=?) THEN 1 END)
            FROM employee_ai_usage WHERE week=? AND (? OR user_id=?)
            GROUP BY user_id,provider,purpose ORDER BY user_id,provider,purpose""",
            (now-300,now-300,week,int(who['role']=='admin'),who['id'])):
        uid,provider,purpose,calls,inputs,outputs,cached,pending,unknown=row
        if uid not in items:
            continue
        item=items[uid]
        detail=dict(calls=calls,inputs=inputs,outputs=outputs,cached=cached,pending=pending,
                    unknown=unknown,total=inputs+outputs)
        for k,v in detail.items():
            item[k]+=v
        item['details'].append(dict(detail,provider=provider,purpose=purpose))
    for item in items.values():
        item['remaining']=None if item['budget'] is None else max(0,item['budget']-item['total'])
    return dict(week=week,renew=(datetime.fromisoformat(week).date()+timedelta(days=7)).isoformat(),
                me=who['id'],admin=who['role']=='admin',members=list(items.values()))


def set_budget(db, who, data):
    uid,limit=data.get('user_id'),data.get('budget')
    if (who['role']!='admin' or set(data)-{'_actor'}!={'action','user_id','budget','revision'}
            or type(uid)!=int or uid not in _people(db,who) or type(data.get('revision'))!=int
            or limit is not None and (type(limit)!=int or not 0<=limit<=10**9)):
        raise ValueError('请选择员工，周额度须为 0 至 10 亿的整数或留空')
    _,rev=_limits(db,uid)
    if rev!=data['revision']:
        raise ValueError('额度版本已变化，请刷新后重试')
    db.execute("""INSERT INTO employee_ai_budgets VALUES(?,?,1) ON CONFLICT(user_id)
        DO UPDATE SET budget=excluded.budget,revision=revision+1""",(uid,limit))
    return dict(ok=True,revision=rev+1)


def stream_usage(raw):
    """Extract only numeric counters. Streaming output counts are cumulative."""
    usage={}
    for line in raw.splitlines():
        if not line.startswith(b'data:'):
            continue
        if line[5:].strip()==b'[DONE]':
            return usage
        try:
            data=json.loads(line[5:])
        except ValueError:
            continue
        if not isinstance(data,dict):
            continue
        if data.get('type')=='message_start':
            msg=data.get('message')
            values=msg.get('usage') if isinstance(msg,dict) else None
        elif data.get('type')=='message_delta':
            values=data.get('usage')
        elif data.get('type')=='message_stop':
            return usage
        else:
            continue
        if isinstance(values,dict):
            usage.update(values)
    return {}


def _counts(usage):
    def valid(n):
        return type(n) is int and 0<=n<=10**9
    if not isinstance(usage,dict):
        return None
    inp,out=usage.get('input_tokens'),usage.get('output_tokens')
    read=usage.get('cache_read_input_tokens',0)
    write=usage.get('cache_creation_input_tokens',0)
    if not all(map(valid,(inp,out,read,write))):
        return None
    # Messages API reports uncached input separately from cache reads/writes.
    return inp+read+write,out,read if 'cache_read_input_tokens' in usage else None


@contextmanager
def agent_request(uid,purpose,model):
    """One upstream HTTP request per entry, including each Harness turn."""
    if uid is None:  # detached synthetic harness
        yield lambda usage:None
        return
    import server
    with closing(server.connect()) as db:
        entry=_start(db,uid,purpose,'deepseek',model)
        counts=None
        def accept(usage):
            nonlocal counts
            counts=_counts(usage)
        try:
            yield accept
        finally:
            with db:
                db.execute("""UPDATE employee_ai_usage SET state=?,input_count=?,output_count=?,cached=?
                              WHERE id=?""",('reported' if counts else 'unknown',
                                             *(counts or (None,None,None)),entry))


_RATE_KEYS=('uncached','cached','output')


def _prices(db,model):
    row=db.execute("""SELECT revision,uncached,cached,output FROM agent_prices
                      WHERE model=? ORDER BY revision DESC LIMIT 1""",(model,)).fetchone()
    return dict(zip(('revision',*_RATE_KEYS),row or (0,None,None,None)))


def agent_report(db,who,model):
    """Estimates apply prospectively to this model only. Never reprice old calls."""
    result=report(db,who)
    members={u['user_id']:u for u in result['members']}
    sums={uid:Decimal(0) for uid in members}
    for u in members.values():
        u.update(priced=0,unpriced=0,deepseek_calls=0,deepseek_tokens=0)
    rows=db.execute("""SELECT e.user_id,e.state,e.input_count,e.output_count,e.cached,
                             p.uncached,p.cached,p.output
                      FROM employee_ai_usage e JOIN agent_usage_price a ON e.id=a.entry
                      LEFT JOIN agent_prices p ON p.model=a.model AND p.revision=a.revision
                      WHERE week=? AND a.model=? AND (? OR e.user_id=?)""",
                    (result['week'],model,int(result['admin']),who['id']))
    for uid,state,inp,out,hit,base,cache,output in rows:
        if uid not in members:continue
        m=members[uid]
        m['deepseek_calls']+=1
        if state!='reported':continue
        m['deepseek_tokens']+=inp+out
        if None in (base,cache,output) or (hit is None and inp and Decimal(base)!=Decimal(cache)):
            m['unpriced']+=1
            continue
        hit=hit or 0
        sums[uid]+=((inp-hit)*Decimal(base)+hit*Decimal(cache)+out*Decimal(output))/1000000
        m['priced']+=1
    for uid,u in members.items():
        u['estimate']=format(sums[uid],'f') if u['priced'] else None
    result.update(model=model,prices=_prices(db,model))
    return result


def agent_prices(db,who,model,data):
    import server
    if who['role']!='admin':
        raise server.ResponseError(403,'仅管理员可维护 AI 费率')
    rates=[data.get(k) for k in _RATE_KEYS]
    if (set(data)!={'usage','revision',*_RATE_KEYS} or type(data.get('revision')) is not int
        or (rates!=[None]*3 and not all(isinstance(n,str) and re.fullmatch(
            r'(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?',n) for n in rates))):
        raise ValueError('请填写三项人民币费率，最多六位小数，或全部清空。')
    rev=_prices(db,model)['revision']
    if rev!=data['revision']:
        raise server.ResponseError(409,'费率已变更，请重新打开用量面板核对。')
    db.execute('INSERT INTO agent_prices VALUES(?,?,?,?,?,?,?)',
               (model,rev+1,who['id'],int(time.time()),*rates))
