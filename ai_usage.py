"""Employee model usage, independent of the result of the enclosing business operation."""
from contextlib import contextmanager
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
    """)


def _week(now):
    day = datetime.fromtimestamp(now,CN).date()
    return (day-timedelta(days=day.weekday())).isoformat()


def _limits(db, uid):
    row=db.execute('SELECT budget,revision FROM employee_ai_budgets WHERE user_id=?',(uid,)).fetchone()
    return tuple(row) if row else (None,0)


def _start(db, uid, purpose, provider):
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
        return db.execute("""INSERT INTO employee_ai_usage(user_id,week,started,purpose,provider,state)
            VALUES(?,?,?,?,?,'pending')""",(uid,week,now,purpose,provider)).lastrowid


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
