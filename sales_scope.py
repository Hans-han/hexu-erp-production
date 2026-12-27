"""Restrict dedicated sales users to their own order lines, before counting or paging."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os

import order_snapshot
import sales_adjustments


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS staff_order_pool(
        user_id INTEGER PRIMARY KEY REFERENCES erp_users(id) ON DELETE CASCADE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS staff_sales_scopes(
        user_id INTEGER PRIMARY KEY REFERENCES erp_users(id) ON DELETE CASCADE,
        owner TEXT NOT NULL, platforms TEXT NOT NULL, revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS staff_sales_changes(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, actor INTEGER NOT NULL,
        owner TEXT NOT NULL, platforms TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")


def attach(db, members):
    pooled={r[0] for r in db.execute("SELECT user_id FROM staff_order_pool")}
    settings = {r[0]:r[1:] for r in db.execute('SELECT user_id,owner,platforms,revision FROM staff_sales_scopes')}
    for member in members:
        if member['role']=='sales':
            owner, platforms, revision = settings.get(member['user_id'], (member['name'],'[]',0))
            if member['user_id'] in pooled and not revision:
                member['order_pool']=True
            member['sales_scope'] = dict(owner=owner,platforms=json.loads(platforms),revision=revision)


def change_job(db, uid, role, name):
    # Switching out of sales retires any previous assignment. A new account cannot
    # silently acquire someone else's already assigned external salesperson name.
    if role != 'sales':
        db.execute('DELETE FROM staff_order_pool WHERE user_id=?',(uid,))
        db.execute('DELETE FROM staff_sales_scopes WHERE user_id=?',(uid,))
    elif db.execute('SELECT 1 FROM staff_sales_scopes WHERE owner=? AND user_id<>?',(name,uid)).fetchone():
        raise ValueError('此登录名已被其他账号用作销售负责人，请先核对销售范围')


def save(db,data,actor,members):
    import server
    target = next((r for r in members if r['name']==data.get('username')),None)
    if (not target or target['role']!='sales' or target['reserved'] or not target['enabled']
            or target['ad_scoped'] or target['user_id']==actor['id'] or actor['role']!='admin'):
        raise server.ResponseError(403,'请选择启用的个人销售账号')
    if data.get('version') != target['version']:
        raise ValueError('账号已变化，请重新打开销售范围')
    values = data.get('sales_scope')
    if (set(data)-{'_actor','username','version','sales_scope'} or not isinstance(values,dict)
            or set(values) != {'owner','platforms'}):
        raise ValueError('请核对销售范围')
    owner, platforms = values['owner'],values['platforms']
    def valid(text):
        return isinstance(text,str) and text==text.strip() and text.isprintable() and 1<=len(text)<=120
    if (not valid(owner) or not isinstance(platforms,list) or len(platforms)>30
            or not all(valid(p) for p in platforms) or len(set(platforms))!=len(platforms)):
        raise ValueError('请填写负责人及最多 30 个不重复的平台名')
    uid = target['user_id']
    if any(owner in (other['name'],other.get('sales_scope',{}).get('owner'))
           for other in members if other['user_id']!=uid):
        raise ValueError('该负责人已对应其他账号，请先核对登录名和销售范围')
    current=target['sales_scope']
    if not target.get('order_pool') and owner==current['owner'] and set(platforms)==set(current['platforms']):
        raise ValueError('销售范围未变化')
    db.execute("DELETE FROM staff_order_pool WHERE user_id=?",(uid,))
    payload=json.dumps(platforms,ensure_ascii=False)
    db.execute("""INSERT INTO staff_sales_scopes VALUES(?,?,?,1) ON CONFLICT(user_id)
               DO UPDATE SET owner=excluded.owner,platforms=excluded.platforms,revision=revision+1""",
               (uid,owner,payload))
    db.execute('INSERT INTO staff_sales_changes(user_id,actor,owner,platforms) VALUES (?,?,?,?)',
               (uid,actor['id'],owner,payload))
    db.execute('DELETE FROM erp_sessions WHERE user_id=?',(uid,))
    db.execute('INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)',
               (actor['id'],'调整销售范围 '+target['name']))
    return dict(ok=True)


@dataclass(frozen=True)
class Scope:
    owner: str
    platforms: frozenset
    pooled: bool = False

    def allows(self, src, line=None, review=None):
        if not src:
            return False
        if line and not order_snapshot.source_matches(line.get('source'), src):
            return False
        if self.pooled and not self.platforms:
            return True
        if review and not order_snapshot.assignment_matches(src, review['source_hash']):
            review=None
        record = line or review or {}
        # A confirmed ERP attribution wins over the upstream salesperson. A
        # platform grant only narrows access, and never grants an unowned order.
        owner = (record.get('attribution') or {}).get('owner') or src.get('source_salesperson')
        return bool(owner and owner == self.owner and (
            not self.platforms or record.get('platform') in self.platforms))

    def visible(self,db,rows):
        if not rows:
            return
        marks=','.join('?' for _ in rows)
        keys=[row['line_id'] for row in rows]
        saved={k:json.loads(payload) for k,payload in db.execute(
            f'SELECT line_id,payload FROM ({sales_adjustments.effective_sql()}) WHERE line_id IN ({marks})',keys)}
        reviews={r['line_id']:dict(r) for r in db.execute(
            f'SELECT line_id,platform,source_hash FROM sd_reviewed_assignments WHERE line_id IN ({marks})',keys)}
        for row in rows:
            key=row['line_id']
            if self.allows(row,saved.get(key),reviews.get(key)):
                yield key

    def source_owner_only(self,ledger):
        # A local pricing record can reassign even an originally foreign row.
        # Narrow SQL candidates only if that exception is impossible.
        return (not self.pooled and ledger.in_transaction and
                not ledger.execute('SELECT 1 FROM sd_lines LIMIT 1').fetchone())

    def page_keys(self,ledger,source,columns,clause,params):
        # One immutable source connection for selection, visible clients,
        # search results and export. Never return global totals to a salesperson.
        if columns==order_snapshot.line_columns(order_snapshot.FORMAT) and self.source_owner_only(ledger):
            clause+=(' AND ' if clause else ' WHERE ')+'source_salesperson=?'
            params=(*params,self.owner)
        cursor=source.execute('SELECT '+columns+' FROM lines'+clause,params)
        while True:
            rows=[dict(r) for r in cursor.fetchmany(400)]
            if not rows:
                return
            for key in self.visible(ledger,rows):
                yield (key,)


def for_user(db,who,*,orders=False):
    if who['role']!='sales':
        return None
    owner=who['name']
    if not owner or not owner.strip():
        raise PermissionError
    row=db.execute('SELECT owner,platforms FROM staff_sales_scopes WHERE user_id=?',(dict(who).get('id'),)).fetchone()
    if orders and not row and db.execute("SELECT 1 FROM staff_order_pool WHERE user_id=?",(dict(who).get("id"),)).fetchone():
        return Scope("共享订单池",frozenset(),True)
    return Scope(row[0],frozenset(json.loads(row[1]))) if row else Scope(owner,frozenset())


def visible_ids(db,who,ids):
    """Authorized internal receivables, including saved orders outside the rolling window."""
    import sales_desk as desk
    scope=for_user(db,who)
    keys=list(set(ids))
    if scope is None:
        return set(keys)
    current=desk._sources(keys)
    allowed=set()
    for first in range(0,len(keys),400):
        batch=keys[first:first+400]
        marks=','.join('?' for _ in batch)
        for key,payload in db.execute(
                f'SELECT line_id,payload FROM ({sales_adjustments.effective_sql()}) WHERE line_id IN ({marks})',batch):
            line=json.loads(payload)
            # An open receivable outlives the source sync window. Only an
            # already priced ledger line can carry this authority forward.
            src=current[key]['row'] if key in current else line.get('source')
            if src and src.get('line_id')==key and scope.allows(src,line):
                allowed.add(key)
    return allowed


def _keys(method,data):
    import sales_desk as desk
    if method=='GET' and data.get('view')=='invoice_meta':
        raw=data.get('ids')
        if not isinstance(raw,str) or len(raw)>4096:
            raise ValueError('请选择销售明细')
        try:
            ids=json.loads(raw)
        except (ValueError,RecursionError):
            raise ValueError('请选择销售明细') from None
        if not isinstance(ids,list) or not 1<=len(ids)<=50:
            raise ValueError('一次可查看 1 至 50 行')
        return [desk._id(dict(line_id=key)) for key in ids]
    if method=='POST' and data.get('action')=='invoice_request':
        entries=data.get('entries')
        if not isinstance(entries,list) or not 1<=len(entries)<=50 or not all(isinstance(r,dict) for r in entries):
            raise ValueError('一次可申请 1 至 50 行')
        return [desk._id(entry) for entry in entries]
    return [desk._id(data)]


def _stamp():
    try:
        st=os.stat(os.environ['ERP_JKY_ORDERS_FILE'], follow_symlinks=False)
        return st.st_dev,st.st_ino,st.st_mtime_ns,st.st_size
    except (KeyError,OSError):
        raise PermissionError from None


@contextmanager
def checked_lines(db,scope,method,data):
    """Validate all requested lines before exposing metadata or attempting any write."""
    import sales_desk as desk
    keys=set(_keys(method,data))
    before=_stamp()
    current=desk._sources(list(keys))
    rows=[entry['row'] for entry in current.values()]
    if keys!=set(scope.visible(db,rows)):
        raise PermissionError
    yield
    # Other handlers re-open the source. Do not commit changes or return data
    # if a snapshot was atomically replaced during the request.
    if before!=_stamp():
        raise ValueError('销售快照刚刚更新，请刷新订单后重试')
