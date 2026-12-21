"""Independent review of group assignments and physical return evidence; no inventory writes."""
import hashlib
import json

import finance_control

DECISION = {'line_id','request_id','decision','evidence','confirmed'}
ACTIONS = {
    'group_submit': {'line_id','token','evidence','confirmed'},
    'group_decide': DECISION,
    'group_release': {'line_id','request_id','evidence','confirmed'},
    'return_submit': {'line_id','ticket','warehouse','received_on','qty','reference','tracking','confirmed'},
    'return_decide': DECISION,
}
MASK = ('id','line_id','day','maker','proposal','state','checker','decided')


def init(db):
    # New evidence streams are independent of priced order payloads and their historic hashes.
    for table in ('sd_group_links','sd_return_evidence'):
        db.executescript(f"""
            CREATE TABLE IF NOT EXISTS {table} (
                id INTEGER PRIMARY KEY, line_id TEXT NOT NULL REFERENCES sd_lines(line_id),
                day TEXT NOT NULL, maker_id INTEGER NOT NULL, maker TEXT NOT NULL,
                item_key TEXT NOT NULL, proposal TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                checker_id INTEGER, checker TEXT, decided TEXT, evidence TEXT,
                released TEXT, released_by TEXT, release_reason TEXT, active_ref TEXT UNIQUE);
            CREATE INDEX IF NOT EXISTS {table}_item ON {table}(line_id,item_key,state);
            CREATE UNIQUE INDEX IF NOT EXISTS {table}_once ON {table}(line_id,item_key) WHERE state='pending';
        """)


def digest(value):
    import sales_desk as desk
    return hashlib.sha256(desk._json(value).encode()).hexdigest()


def _current(db, table, keys):
    keys = list(keys)
    for offset in range(0,len(keys),500):
        batch = keys[offset:offset+500]
        marks = ','.join('?' for _ in batch)
        yield from db.execute(f"""SELECT * FROM {table} WHERE line_id IN ({marks})
                              AND state IN ('pending','approved') ORDER BY id""",batch)


def assignments(db, lines):
    return {r['line_id']: r for r in _current(db,'sd_group_links',(l['source']['line_id'] for l in lines))}


def counts(db, lines):
    by_key = {line['source']['line_id']: line for line in lines}
    for line in lines:
        active = [t for t in line['tickets'] if t['state']=='已确认']
        expected = sum(t['qty'] for t in active if t['kind'] in ('退货退款','换货'))
        line.update(expected_return=expected, verified_return=0, unverified_return=expected,
                    intercepted=sum(t['qty'] for t in active if t['kind']=='拦截'))
    for record in _current(db,'sd_return_evidence',by_key):
        if record['state']!='approved':
            continue
        line = by_key[record['line_id']]
        entry = json.loads(record['proposal'])
        ticket = line['tickets'][entry['ticket']-1:entry['ticket']]
        if ticket and digest(ticket[0])==entry['ticket_hash']:
            line['verified_return'] += entry['qty']
            line['unverified_return'] -= entry['qty']


def history(db,key,who,rights):
    def read(table):
        result = []
        for row in db.execute(f'SELECT * FROM {table} WHERE line_id=? ORDER BY id DESC',(key,)):
            entry={k: row[k] for k in MASK}
            entry.update(proposal=json.loads(row['proposal']),released=row['released'],released_by=row['released_by'])
            if rights['finance']:
                entry.update(evidence=row['evidence'],release_reason=row['release_reason'],
                             can_decide=row['state']=='pending' and row['maker_id']!=who.get('id'))
            result.append(entry)
        return result
    return dict(group_history=read('sd_group_links'),return_history=read('sd_return_evidence'))


def _proposal(db, line, token):
    import group_sales
    group_sales.attach(db,[line])
    if line['group_match'].get('code'):
        raise ValueError('已有唯一归团，请先复核当前排期或解除人工归团')
    choice=next((m for m in line.get('group_choices',[]) if m['token']==token),None)
    if not choice:
        raise ValueError('排期、商品或库存绑定已变化，请重新核对候选团次')
    return choice


def _ticket(line, n):
    ticket=line['tickets'][n-1]
    if ticket['state']!='已确认' or ticket['kind'] not in ('退货退款','换货') or not ticket['tracking']:
        raise ValueError('仅支持已确认且有退回物流的退货退款或换货工单')
    return ticket


def require_maker(db,record):
    import business_desks
    import employee_feishu
    maker=employee_feishu._employee(db,record['maker_id'],business=True)
    if (not maker or maker['name']!=record['maker'] or
            not business_desks.allowed(maker,business_desks.SALES,True)):
        raise ValueError('提交人已停用或权限已变化，请驳回后重新提交')


def transition(db,line,who,rights,action,data,today,hold):
    import sales_desk as desk
    import sales_receivables
    grouped=action.startswith('group_')
    if not action.endswith('_submit') and not rights['finance']:
        raise PermissionError('需要财务或管理员复核')
    if data.get('confirmed') is not True:
        raise ValueError('请先核对并确认凭据')
    key=line['source']['line_id']
    table='sd_group_links' if grouped else 'sd_return_evidence'
    if grouped:
        finance_control.ensure_open_day(db,line['source']['ordered_at'][:10])
    if hold and data.get('decision')!='rejected' and action!='group_release':
        raise ValueError(hold)
    if action.endswith('_submit'):
        ref=None
        if grouped:
            proposal=_proposal(db,line,desk._text(data,'token','团次'))
            proposal=dict(proposal,evidence=desk._text(data,'evidence','归团依据',size=180))
            item='group'
        else:
            n=desk._num(data,'ticket','售后工单',1,len(line['tickets']))
            ticket=_ticket(line,n)
            item=str(n)
            tracking=desk._text(data,'tracking','退回物流号',size=80)
            qty=desk._num(data,'qty','回库件数',1,ticket['qty'])
            if tracking!=ticket['tracking'] or qty!=ticket['qty']:
                raise ValueError('请核对实收物流号与工单件数，部分回库请待收齐后核对')
            day=desk._day(data.get('received_on'))
            finance_control.ensure_open_day(db,day)
            if not ticket['day']<=day<=today:
                raise ValueError('回库日期须在售后日和今天之间')
            reference=desk._text(data,'reference','回库凭证明细号',size=80)
            ref=sales_receivables.norm(reference)
            proposal=dict(ticket=n,ticket_hash=digest(ticket),tracking=tracking,carrier=ticket['carrier'],
                          warehouse=desk._text(data,'warehouse','实收仓库'),received_on=day,reference=reference,qty=qty)
            if db.execute('SELECT 1 FROM sd_return_evidence WHERE active_ref=?',(ref,)).fetchone():
                raise ValueError('该回库凭证明细号已登记，不能重复使用')
        if db.execute(f"""SELECT 1 FROM {table} WHERE line_id=? AND item_key=?
                          AND state IN ('pending','approved')""",(key,item)).fetchone():
            raise ValueError('已有待复核或已核准的凭据，请勿重复登记')
        db.execute(f"""INSERT INTO {table}(line_id,day,maker_id,maker,item_key,proposal,active_ref)
                   VALUES(?,?,?,?,?,?,?)""",(key,today,who['id'],who['name'],item,desk._json(proposal),ref))
        return
    rid=desk._num(data,'request_id','申请编号',1)
    record=db.execute(f'SELECT * FROM {table} WHERE id=? AND line_id=?',(rid,key)).fetchone()
    evidence=desk._text(data,'evidence','复核依据或原因',size=180)
    if action=='group_release':
        if not record or record['state']!='approved':
            raise ValueError('未找到可解除的人工归团')
        db.execute("""UPDATE sd_group_links SET state='released',released=?,released_by=?,release_reason=?
                      WHERE id=?""",(today,who['name'],evidence,rid))
        return
    state=data.get('decision')
    if not record or record['state']!='pending' or state not in ('approved','rejected'):
        raise ValueError('未找到待复核凭据，请刷新核对')
    if record['maker_id']==who['id']:
        raise PermissionError('须由另一位财务或管理员复核')
    if state=='approved':
        require_maker(db,record)
        proposal=json.loads(record['proposal'])
        if grouped:
            _proposal(db,line,proposal['token'])
        else:
            finance_control.ensure_open_day(db,proposal['received_on'])
            if proposal['ticket_hash']!=digest(_ticket(line,proposal['ticket'])):
                raise ValueError('售后工单已变化，请驳回后重提')
    if not db.execute(f"""UPDATE {table} SET state=?,checker_id=?,checker=?,decided=?,evidence=?,active_ref=?
           WHERE id=? AND state='pending'""",(state,who['id'],who['name'],today,evidence,
              record['active_ref'] if state=='approved' else None,rid)).rowcount:
        raise ValueError('该申请已处理，请刷新')


def queue(db):
    counts = 0
    items = []
    for row in db.execute("""SELECT p.*, l.payload FROM (
                SELECT id,line_id,day,maker,'归团' AS kind FROM sd_group_links WHERE state='pending'
                UNION ALL
                SELECT id,line_id,day,maker,'回库' AS kind FROM sd_return_evidence WHERE state='pending'
            ) p JOIN sd_lines l ON l.line_id=p.line_id ORDER BY p.day,p.id,p.kind"""):
        counts += 1
        if len(items)<50:
            item = dict(row)
            line = json.loads(item.pop('payload'))
            item.update(client=line['client'],sku=line['sku'],source=line['source'])
            items.append(item)
    return dict(count=counts,items=items)
