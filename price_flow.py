"""One approval and one short-lived confirmation per exact retail price revision.

The web process knows a non-secret scope and enqueues jobs. It has neither
Jackyun credentials nor an outbound price transport.
"""
from access import can_finance
from datetime import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import time

import employee_feishu
import jackyun_price_api as remote
import sku_price
import price_review
from jackyun_api import BEIJING

TTL = 90
APPROVAL_AGE = 86400
LOCKED = (price_review.PENDING,'reading','pending','approved','queued','sending','checking','review')
ACTIONS = {'price_'+v: {'key','request_id'} for v in ('approve','reject','arm','check')}
ACTIONS.update(price_request={'key'}, price_send={'key','request_id','token','confirmed'},
               price_disarm={'key','request_id','token'})


ACTIONS.update(price_review.ACTIONS)


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS price_jobs(
      id INTEGER PRIMARY KEY, retail_id INTEGER NOT NULL REFERENCES sd_retail(id),
      scope_hash TEXT NOT NULL, state TEXT NOT NULL, original INTEGER, observed INTEGER,
      requester_id INTEGER NOT NULL, requester TEXT NOT NULL, created_at INTEGER NOT NULL,
      approver_id INTEGER, approver TEXT, sender_id INTEGER, sender TEXT,
      updated_at INTEGER NOT NULL, message TEXT NOT NULL DEFAULT '',
      arm_hash TEXT, arm_until INTEGER, lease TEXT, adjustment_no TEXT, fault TEXT);
    CREATE INDEX IF NOT EXISTS price_jobs_retail ON price_jobs(retail_id,id);
    CREATE INDEX IF NOT EXISTS price_jobs_queue ON price_jobs(state,updated_at);
    CREATE TABLE IF NOT EXISTS price_trail(
      id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES price_jobs(id),
      event TEXT NOT NULL, actor TEXT NOT NULL, stamp INTEGER NOT NULL,
      detail TEXT NOT NULL);
    """)


def now():
    return int(time.time())


def policy():
    """Operator-controlled, non-secret configuration. No incoming request can set it."""
    try:
        if os.getenv('ERP_DEMO','0') != '0':
            return {}
        path = Path(os.environ['ERP_PRICE_POLICY'])
        st = path.stat()
        if not path.is_absolute() or st.st_uid != 0 or st.st_mode & 0o022 or st.st_size > 4096:
            return {}
        p = json.loads(path.read_text('utf8'))
        if (set(p) != {'scope','expires','read','write'} or p['read'] is not True
                or type(p['expires']) is not int or p['expires'] <= now()
                or type(p['write']) is not bool):
            return {}
        scope = p['scope']
        if (not {'owner_id','company_code','depart_code'} <= set(scope) <= {
                'owner_id','company_code','depart_code','group_id','price1_only'}
                or not all(isinstance(scope[k],str) and scope[k].strip()
                           for k in ('owner_id','company_code','depart_code'))):
            return {}
        if p['write'] and scope.get('price1_only') is not True:
            return {}
        return p
    except (OSError,KeyError,ValueError,TypeError,RecursionError):
        return {}


def rights(p):
    enabled = bool(p)
    return dict(enabled=enabled,write_enabled=enabled and p['write'],
                reason='尚未启用价目查询与回写。请管理员核对应用订阅及公司、部门、单位和销售范围。'
                if not p else '' if p['write'] else '仅核对原价和审批，吉客云写权限尚未启用。')


def audit(db, jid, event, actor, **details):
    db.execute("INSERT INTO price_trail(job_id,event,actor,stamp,detail) VALUES(?,?,?,?,?)",
               (jid,event,actor,now(),json.dumps(details,ensure_ascii=False)))


def latest(db, owner, sku):
    row=db.execute("""SELECT j.*,p.signature,p.owner_id,p.sku_id,p.amount AS price,p.actor AS author
        FROM price_jobs j JOIN sd_retail p ON p.id=j.retail_id
        WHERE p.owner_id=? AND p.sku_id=? ORDER BY j.id DESC LIMIT 1""",(owner,sku)).fetchone()
    return dict(row) if row else {}


def lock_price(db, owner, sku):
    if latest(db,owner,sku).get('state') in LOCKED:
        raise ValueError('该规格正在调价或等待复核，请先完成或撤回原申请')


def valid_scope(p, job):
    return p and p['scope']['owner_id']==job['owner_id'] and sku_price._digest(p['scope'])==job['scope_hash']


def project(job, row, who, p, ready):
    uid = who.get('id')
    admin=who['role']=='admin'
    key=row['key']
    same=job.get('retail_id')==row.get('retail_id') and job.get('signature')==key
    state=job.get('state','idle')
    active=state in LOCKED
    if not same and not active:
        job,state={},'idle'
    message=job.get('message','')
    compatible=bool(p and row['detail']['ownerId']==p['scope']['owner_id'])
    available=bool(uid and ready and compatible and not row['issue'] and row.get('price'))
    if p and not compatible:
        message='货主与授权范围不符'
    if available:
        try:
            remote.validate_target(row['detail'],row['price'])
        except remote.PriceError as exc:
            message=exc.message
            available=False
    fresh=bool(same and available and valid_scope(p,job) and 0<=now()-job['created_at']<APPROVAL_AGE)
    if state in ('pending','approved') and not fresh:
        message='原价核对已过期或资料变化，请撤回后重新申请'
    own=job.get('requester_id')==uid
    different=not own and who['name']!=job.get('author')
    return dict(id=job.get('id'),key=job.get('signature'),adjustment_no=job.get('adjustment_no'),state=state,price=job.get('price',row.get('price')),
        original=job.get('original'),observed=job.get('observed'),requester=job.get('requester'),
        approver=job.get('approver'),message=message,locked=active,
        updated_at=datetime.fromtimestamp(job['updated_at'],BEIJING).strftime('%Y-%m-%d %H:%M:%S') if job else '',
        can_request=available and not active and state!='verified',
        can_approve=state=='pending' and fresh and different,
        can_reject=state in ('reading','pending','approved') and (admin or own or different),
        can_arm=state=='approved' and fresh and admin and p['write'],
        can_check=bool(state in ('review','verified') and same and ready and valid_scope(p,job) and not row['issue']))


def attach(db, value, who):
    p=policy()
    value['price_gateway']=rights(p)
    for row in value['rows']:
        d=row['detail']
        job=latest(db,d['ownerId'],d['skuId'])
        row['sync']=project(job,row,who,p,value['source']['state']=='ready')
        if not p or job.get('state')==price_review.PENDING:
            local=price_review.flags(job,row,who,value['upstream']['state']=='ready',now())
            local['can_review'] &= not row['sync']['locked'] and not p
            local['can_accept'] &= not p
            if local['expired'] and row['sync']['state'] in (price_review.PENDING, price_review.APPROVED):
                row['sync']['message']='申请超过 24 小时或参考价有变，请重新核对。'
            row['sync']['internal']=local


def _digest(who, job, token):
    if not who.get('csrf') or not isinstance(token,str) or len(token)>128:
        raise ValueError('回写确认无效，请重新开启')
    return sku_price._digest([who['id'],who['csrf'],job['id'],job['retail_id'],token])


def _record(db, job, state, who, message, **values):
    actor=who['name']
    edits={**values,'updated_at':now(),'message':message,'state':state,'arm_hash':None,'arm_until':None}
    db.execute('UPDATE price_jobs SET '+','.join(k+'=?' for k in edits)+' WHERE id=?',
               (*edits.values(),job['id']))
    audit(db,job['id'],state,actor,price=job['price'],original=job['original'])


def transition(db, data, who, version):
    if (not who.get('id') or not can_finance(who['role']) or who.get('ad_scoped')
            or not (who.get('unified_admin') or employee_feishu._personal(who['name']))):
        raise PermissionError('仅限财务或管理员个人账号')
    act=data['action'][6:]
    p=policy()
    if type(data.get('key')) is not str or len(data['key'])!=64:
        raise ValueError('商品规格无效')
    if data['action'] in price_review.ACTIONS:
        return price_review.transition(db,who,data,version)
    if act!='request' and (type(data.get('request_id')) is not int or not 1<=data['request_id']<=2**53-1):
        raise ValueError('请选择有效的调价申请')
    if act=='request':
        if not p:
            raise ValueError(rights(p)['reason'])
        saved=db.execute("SELECT * FROM sd_retail WHERE signature=? ORDER BY id DESC LIMIT 1",
                         (data.get('key'),)).fetchone()
    else:
        saved=db.execute("""SELECT p.* FROM sd_retail p JOIN price_jobs j ON j.retail_id=p.id
                        WHERE j.id=? AND p.signature=?""",(data['request_id'],data.get('key'))).fetchone()
    if not saved:
        raise ValueError('商品规格不存在或尚未定价')
    pair=saved['owner_id'],saved['sku_id']
    job=latest(db,*pair)
    if data['action'] in price_review.ACTIONS:
        return price_review.transition(db,who,data,version)
    if act!='request' and job.get('id')!=data['request_id']:
        raise ValueError('调价申请已变化，请刷新')
    stamp=now()
    if act=='disarm':
        if job.get('arm_hash') and hmac.compare_digest(job['arm_hash'],_digest(who,job,data.get('token'))):
            db.execute("UPDATE price_jobs SET arm_hash=NULL,arm_until=NULL WHERE id=?",(job['id'],))
            audit(db,job['id'],'disarm',who['name'])
        return dict(ok=True,version=version)
    jid=data.get('request_id')
    if act=='reject':
        if who['role']!='admin' and who['id']!=job.get('requester_id') and who['name']==job.get('author'):
            raise PermissionError('当前员工不可驳回此申请')
        if job.get('state') not in ('reading','pending','approved'):
            raise ValueError('该调价单不可驳回')
        _record(db,job,'rejected',who,'已驳回或撤回，未调价')
    else:
        _,_,items,source=sku_price._catalog()
        row=items.get(pair)
        if (source['state']!='ready' or not row or row['key']!=data.get('key') or row['issue']
                or db.execute('SELECT MAX(id) FROM sd_retail WHERE owner_id=? AND sku_id=?',pair).fetchone()[0]!=saved['id']):
            raise ValueError('售价或库存规格已变化，请重新核对')
        row.update(price=saved['amount'],retail_id=saved['id'])
        flags=project(job,row,who,p,True)
        if not flags['can_'+('arm' if act=='send' else act)]:
            raise PermissionError('当前状态、权限或资料不允许此操作，请刷新核对')
        if act=='request':
            jid=db.execute("""INSERT INTO price_jobs(retail_id,scope_hash,state,requester_id,requester,
                          created_at,updated_at) VALUES(?,?,'reading',?,?,?,?)""",
                          (saved['id'],sku_price._digest(p['scope']),who['id'],who['name'],stamp,stamp)).lastrowid
            audit(db,jid,'request',who['name'],price=saved['amount'],retail_id=saved['id'])
        elif act=='approve':
            _record(db,job,'approved',who,'等待管理员单次确认',approver_id=who['id'],approver=who['name'])
        elif act=='arm':
            token=secrets.token_urlsafe(32)
            db.execute("UPDATE price_jobs SET arm_hash=?,arm_until=? WHERE id=?",
                       (_digest(who,job,token),stamp+TTL,job['id']))
            audit(db,job['id'],'arm',who['name'])
            return dict(ok=True,version=version,ttl=TTL,token=token)
        elif act=='send':
            if (not job['arm_hash'] or stamp>=job['arm_until'] or data.get('confirmed') is not True
                    or not hmac.compare_digest(job['arm_hash'],_digest(who,job,data.get('token')))):
                raise ValueError('回写开关已关闭或过期，请重新确认')
            _record(db,job,'queued',who,'已提交一次回写，等待吉客云核对',
                    sender_id=who['id'],sender=who['name'])
        elif act=='check':
            _record(db,job,'checking',who,'仅重新查询价目，不会重新调价',
                    fault='recheck_verified' if job['state']=='verified' else job['fault'])
        else:
            raise ValueError('未知调价操作')
    # Never retain a confirmation token in business history or audit.
    db.execute("INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)",
               (who['name'],data['action'],json.dumps({'request_id':jid})))
    return dict(ok=True,version=version+1)
