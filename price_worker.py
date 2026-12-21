"""Run one approved price operation outside the HTTP process, with no write retries."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import sqlite3

import employee_feishu
import finance_control
import jackyun_price_api as remote
import price_flow as flow
import sku_price
import trade


@contextmanager
def _transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _valid_employee(db, uid, name, *, admin=False):
    row=db.execute("""SELECT u.name,CASE WHEN u.role='editor' THEN COALESCE(j.job,u.role) ELSE u.role END
        FROM erp_users u LEFT JOIN erp_job_roles j ON u.id=j.user_id
        WHERE u.id=? AND u.id NOT IN (SELECT user_id FROM erp_disabled_users)
        AND u.id NOT IN (SELECT user_id FROM staff_ad_scopes WHERE restricted=1)
        AND u.id NOT IN (SELECT user_id FROM portal_users)""", (uid,)).fetchone()
    if row and row[0]==name:
        import server
        if server.unified_staff(dict(name=name,role=row[1],ad_scoped=False)):
            return True
    return (row and row[0]==name and employee_feishu._personal(name) and
            (row[1]=='admin' or (not admin and row[1]=='finance')))


def _guard(db, job, write):
    p=flow.policy()
    if not flow.valid_scope(p,job):
        raise remote.PriceError('scope')
    if write:
        if (not p['write'] or not p['scope'].get('price1_only') or
                not 0<=flow.now()-job['created_at']<flow.APPROVAL_AGE or
                not 0<=flow.now()-job['queued_at']<120 or
                job['requester_id']==job['approver_id'] or job['approver']==job['author'] or
                not _valid_employee(db,job['requester_id'],job['requester']) or
                not _valid_employee(db,job['approver_id'],job['approver']) or
                not _valid_employee(db,job['sender_id'],job['sender'],admin=True)):
            raise remote.PriceError('unauthorized')
        finance_control.ensure_open_day(db,trade.today().isoformat())
    if job['task']=='reading' and not _valid_employee(db,job['requester_id'],job['requester']):
        raise remote.PriceError('unauthorized')
    live=flow.latest(db,job['owner_id'],job['sku_id'])
    if (live.get('lease')!=job['lease'] or live['state']!=job['state']
            or live['id']!=job['id'] or live['retail_id']!=job['retail_id']
            or live['original']!=job['original'] or live['price']!=job['price']):
        raise remote.PriceError('conflict')
    latest=db.execute("SELECT MAX(id) FROM sd_retail WHERE owner_id=? AND sku_id=?",
                      (job['owner_id'],job['sku_id'])).fetchone()[0]
    _,_,items,src=sku_price._catalog()
    row=items.get((job['owner_id'],job['sku_id']))
    if (latest!=job['retail_id'] or src['state']!='ready' or not row or row['issue']
            or row['key']!=job['signature']):
        raise remote.PriceError('identity')
    return p['scope'],row['detail']


def _claim(db):
    with _transaction(db):
        stamp=flow.now()
        # Never re-send after an interrupted write, even if the remote accepted it
        # just before this process crashed. A human may request a fresh read only.
        for old in db.execute("""SELECT id,state FROM price_jobs WHERE lease IS NOT NULL
                AND updated_at<=?""",(stamp-180,)).fetchall():
            state='blocked' if old['state']=='reading' else 'review'
            db.execute("""UPDATE price_jobs SET state=?,updated_at=?,lease=NULL,
                message='任务中断，未自动重试。请核对最新价目。' WHERE id=?""",
                (state,stamp,old['id']))
            flow.audit(db,old['id'],'interrupted','system')
        row=db.execute("""SELECT p.owner_id,p.sku_id,j.id FROM price_jobs j
             JOIN sd_retail p ON p.id=j.retail_id WHERE j.state IN ('reading','queued','checking')
             AND j.lease IS NULL ORDER BY j.updated_at,j.id LIMIT 1""").fetchone()
        if not row:
            return None
        job=flow.latest(db,row[0],row[1])
        if job.get('id')!=row['id']:
            raise ValueError('发现被替代的任务，暂停处理')
        job.update(lease=secrets.token_hex(16),queued_at=job['updated_at'],task=job['state'])
        if job['state']=='queued':
            job['state']='sending'
        db.execute("UPDATE price_jobs SET lease=?,updated_at=?,state=? WHERE id=?",
                   (job['lease'],stamp,job['state'],job['id']))
        flow.audit(db,job['id'],'start_'+job['task'],'system')
        return job


def process_one(db, app):
    job=_claim(db)
    if not job:
        return False
    writing=job['task']=='queued'
    checking=job['task']=='checking'
    original,observed,number=job['original'],None,job['adjustment_no']
    fault=job['fault']
    state,message='blocked','请核对调价通道配置与授权'
    attempted=False

    def before_write():
        nonlocal attempted
        _guard(db,job,True)
        attempted=True

    try:
        scope,detail=_guard(db,job,writing)
        if writing:
            result=remote.sync_price(app,scope,detail,original,job['price'],
                                     authorized=True,before_write=before_write)
            observed,number=result['after'],result['adjustment_no']
            fault=result['code']
            if result['status'] in ('verified','unchanged') and observed==job['price']:
                state,message='verified','已回读一致' if number else '核对时已是目标价，未写入'
            else:
                state,message='review',result['message']+'。请先复核，切勿重复调价'
        else:
            observed=remote.read_price(app,scope,detail)
            if not checking:
                original=observed
            if checking and fault=='other_prices':
                state,message='review','其他价位有变动，请在吉客云逐项复核'
            elif observed==job['price']:
                state,message='verified','当前价目与目标一致，仅回读核实'
            elif checking and fault=='recheck_verified':
                state,message='stale','上次核对后吉客云价格已变化，请重新核价和审批'
            elif checking:
                state,message='review','回读仍与目标不同，未重发，请核对调价单'
            else:
                state,message='pending','请另一位财务或管理员审批'
    except remote.PriceError as exc:
        state='review' if checking or attempted else 'stale' if exc.code=='conflict' else 'blocked'
        message=exc.message
    except Exception:
        state='review' if checking or attempted else 'blocked'
        message='回写状态待核对，未重发' if state=='review' else '本次调价任务未执行，请检查配置和权限'
    with _transaction(db):
        updated=db.execute("""UPDATE price_jobs SET state=?,original=?,observed=?,adjustment_no=?,
            fault=?,message=?,lease=NULL,updated_at=? WHERE id=? AND lease=? AND state=?""",
            (state,original,observed,number,fault,message,flow.now(),job['id'],job['lease'],job['state']))
        if updated.rowcount:
            flow.audit(db,job['id'],state,'system',original=original,observed=observed,
                       adjustment_no=number,message=message)
    return True


def main():
    if not flow.policy():
        return
    app=json.loads((Path(os.environ['CREDENTIALS_DIRECTORY'])/'app.json').read_text('utf8'))
    with closing(sqlite3.connect(Path(os.environ['ERP_DB']).resolve().as_uri()+'?mode=rw',
                                 uri=True,timeout=8)) as db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        process_one(db,app)


if __name__=='__main__':
    try:
        main()
    except Exception:
        raise SystemExit('价目任务未完成，请检查通道及单据进度') from None
