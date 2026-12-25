"""Local acceptance only. A task never changes an order or sends a notification."""
from contextlib import closing
import json
import server, invoice_meta,invoice_need,sales_desk
from qa import local_wms
import jackyun_api as api

def waiting(db):
 if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_price_tasks'").fetchone():return {}
 return {(k,v) for k,v in db.execute('SELECT line,identity FROM local_price_tasks WHERE finished IS NULL')}

def update(path,auth,payload,verify):
 user,scope=auth
 create=payload.get('batch')=='handoff'
 if (create and (not scope or user['role']!='sales')) or (not create and user['role']!='admin'):
  raise server.ResponseError(403,'当前角色不能执行此操作')
 if set(payload)!={'batch','ids','observed','version'}:raise server.ResponseError(400,'请重新选择')
 ids=payload['ids']
 if not isinstance(ids,list) or not 1<=len(ids)<=50 or not all(isinstance(k,str) for k in ids) or len(set(ids))!=len(ids):
  raise server.ResponseError(400,'单次最多 50 行且不能重复')
 stamp=local_wms._identity(path)
 with closing(server.connect()) as db,db:
  db.execute('BEGIN IMMEDIATE')
  window={}
  src=sales_desk._sources(ids,window=window)
  rows=[v['row'] for v in src.values()]
  if len(rows)!=len(ids) or (scope and set(scope.visible(db,rows))!=set(ids)):
   raise server.ResponseError(403,'明细已不在授权范围内')
  if window['observed_at']!=payload['observed'] or payload['version']!=db.execute('SELECT coalesce(max(id),0) FROM sd_changes').fetchone()[0]:
   raise server.ResponseError(409,'明细已更新，请重新核对')
  if create:
   meta=invoice_meta.read(db,user,sales_desk._rights(user),{'ids':json.dumps(ids)})
   if len(meta['unpriced'])!=len(ids) or any(r['need_lock'] for r in meta['unpriced']):
    raise server.ResponseError(409,'仅可转办未锁定的待核价行')
  db.execute('CREATE TABLE IF NOT EXISTS local_price_tasks(line TEXT,identity TEXT,actor TEXT,created TEXT,finished TEXT,reviewer TEXT)')
  db.execute('CREATE UNIQUE INDEX IF NOT EXISTS task_active ON local_price_tasks(line,identity) WHERE finished IS NULL')
  now=api.datetime.now(api.BEIJING).isoformat()
  count=0
  for r in rows:
   key=(r['line_id'],invoice_need._identity(r))
   if create:
    count+=db.execute('INSERT OR IGNORE INTO local_price_tasks VALUES(?,?,?,?,NULL,NULL)',(*key,user['name'],now)).rowcount
   else:
    count+=db.execute('UPDATE local_price_tasks SET finished=?,reviewer=? WHERE line=? AND identity=? AND finished IS NULL',(now,user['name'],*key)).rowcount
  if stamp!=local_wms._identity(path):raise server.ResponseError(409,'快照已更新')
  verify()
  return dict(count=count)
