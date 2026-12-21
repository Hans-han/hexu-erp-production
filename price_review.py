"""Internal two-person review, deliberately isolated from remote execution."""
import json
import sku_price
from retail_reference import annotate

ACTIONS = {'price_review':{'key','original'},'price_accept':{'key','request_id'},'price_cancel':{'key','request_id'}}
PENDING='internal_pending'
APPROVED='internal_approved'


def flags(job,row,who,live,stamp):
    uid=who.get('id')
    pending=job.get('state')==PENDING
    original=row.get('remote_price')
    valid=(live and uid and not row['issue'] and not row.get('remote_issue')
           and type(original) is int and row.get('price') and original!=row['price'])
    current=bool(valid and job.get('original')==original and job.get('signature')==row['key']
                 and job.get('retail_id')==row.get('retail_id') and 0<=stamp-job['created_at']<86400)
    other=job.get('requester_id')!=uid and job.get('author')!=who['name']
    return dict(can_review=bool(valid and not pending and not (current and job.get('state')==APPROVED)),
                can_accept=pending and current and other,
                can_cancel=pending and (who['role']=='admin' or uid==job.get('requester_id') or other),
                expired=job.get('state') in (PENDING,APPROVED) and not current)


def transition(db,who,data,version):
    import price_flow as flow
    if flow.policy():
        # A pending internal review may be withdrawn after the integration changes.
        if data['action']!='price_cancel':
            raise ValueError('调价通道有变化，请刷新后按新流程核对')
    actor,uid,act=who['name'],who['id'],data['action']
    key=data['key']
    stamp=flow.now()
    if act=='price_review':
        saved=db.execute("SELECT * FROM sd_retail WHERE signature=? ORDER BY id DESC LIMIT 1",(key,)).fetchone()
    else:
        if type(data.get('request_id')) is not int or not 0<data['request_id']<2**53:
            raise ValueError('申请编号无效')
        saved=db.execute("""SELECT p.* FROM sd_retail p JOIN price_jobs j ON p.id=j.retail_id
                            WHERE j.id=? AND p.signature=?""",(data['request_id'],key)).fetchone()
    if not saved:
        raise ValueError('未找到本次调价的定价记录')
    pair=saved['owner_id'],saved['sku_id']
    job=flow.latest(db,*pair)
    if act!='price_review' and (job.get('state')!=PENDING or job.get('id')!=data['request_id']):
        raise ValueError('调价状态已变化，请重新读取')
    if act=='price_cancel':
        if not flags(job,dict(key=key),who,False,stamp)['can_cancel']:
            raise PermissionError()
        jid=job['id']
        flow._record(db,job,'rejected',who,'已撤回或驳回内部申请')
    else:
        path,_,items,source=sku_price._catalog()
        row=items.get(pair)
        if (not row or row['key']!=key or row['issue'] or source['state']!='ready'
            or db.execute("SELECT MAX(id) FROM sd_retail WHERE owner_id=? AND sku_id=?",pair).fetchone()[0]!=saved['id']):
            raise ValueError('规格或目标价已变化，请重新核对')
        row.update(price=saved['amount'],retail_id=saved['id'])
        ref=annotate(path,[row],[row],source['state'])
        rights=flags(job,row,who,ref['state']=='ready',stamp)
        if act=='price_review':
            flow.lock_price(db,*pair)
            if not rights['can_review'] or type(data.get('original')) is not int or data['original']!=row['remote_price']:
                raise ValueError('当前原价缺失、已变化、无需调价或已有审批')
            jid=db.execute("""INSERT INTO price_jobs(retail_id,scope_hash,state,original,requester_id,requester,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?)""",(saved['id'],'internal',PENDING,row['remote_price'],uid,actor,stamp,stamp)).lastrowid
            flow.audit(db,jid,PENDING,actor,original=row['remote_price'],price=row['price'],as_of=ref['observed_at'])
        else:
            if not rights['can_accept']:
                raise PermissionError('须由另一位财务或管理员核实有效原价')
            jid=job['id']
            flow._record(db,job,APPROVED,who,'ERP 内部审批通过，未改动吉客云。正式回写须重新核对原价并审批。',approver_id=uid,approver=actor)
    db.execute("INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)",
               (actor,act,json.dumps({'request_id':jid})))
    return dict(ok=True,version=version+1)
