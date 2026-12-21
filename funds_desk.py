"""Receipt-backed entries. Only the reviewer's transaction changes the local ledger."""
import json
import ads
import collection_desk
import credit
import desk_approval
import finance_control as fc
import prepayments
import statements

# Kind -> journal route, economic date, handler, extra fields.
ACTIONS = {
    'advance': ('/api/ads/advances', 'date', ads.add_advance, {'due','owner','account_id'}),
    'repay': ('/api/ads/repayments', 'date', ads.repay, {'advance_ref'}),
    'deposit': ('/api/ads/deposits', 'received_on', prepayments.register, {'account_id'}),
    'apply': ('/api/ads/deposit-applications', 'applied_on', prepayments.apply, {'target','deposit_ref'}),
    'rebate': ('/api/ads/confirmations','date',ads.confirm_rebate,
               {'policy_id','month','period','expected_version','reason','statement_hash'}),
    'credit': ('/api/credit', 'effective_on', credit.save, {'reason','expected_version'}),
}
# Keep the journal and the dual-approval flow identical. The side is explicit
# so a platform receipt cannot silently become a customer settlement.
REBATE_LAYERS = {'rebate': 'agency', 'customer_rebate': 'customer'}
ACTIONS['customer_rebate'] = ACTIONS['rebate']


def _clients(db, who):
    versions = dict(db.execute("SELECT client,max(version) FROM ad_credit_limits GROUP BY client"))
    clients = {name: dict(client=name, version=versions.get(name,0), accounts=[])
               for name, in db.execute('SELECT client FROM ad_clients')}
    for client, account in db.execute('SELECT client,account_id FROM ad_accounts ORDER BY account_id'):
        clients[client]['accounts'].append(account)
    # Never create an ad account or infer a wallet from an agent report. A
    # personal administrator may nominate a unique observed customer for review.
    if who['role'] == 'admin':
        days = collection_desk._feed(who)
        current = days[max(days)] if days else {}
        ids = {}
        for r in current.values():
            ids.setdefault(r['client'], set()).add(r['company_id'])
        for name, companies in ids.items():
            if len(companies)==1 and next(iter(companies)):
                clients.setdefault(name, dict(client=name, version=0, accounts=[], source_id=next(iter(companies))))
    return clients


def options(db, who):
    if not desk_approval.employee(db, who['id']):
        raise ValueError('请使用有权登记的个人财务账号')
    dual, through = db.execute('SELECT dual,closed_through FROM fin_control WHERE id=1').fetchone()
    clients = _clients(db, who)
    return dict(dual=bool(dual), through=through, reviewer=desk_approval.has_checker(db,who),
                clients=[clients[k] for k in sorted(clients)])


def _run(db, entry, who):
    kind = entry['kind']
    proof = ads.required(entry,'_funds_proof','凭证索引')
    if not proof.isprintable() or not any(c.isalnum() for c in proof):
        raise ValueError('请填写可追查的凭证索引')
    if kind!='credit' and kind not in REBATE_LAYERS:
        if prepayments.checked_ref(entry.get('ref','')) != entry['ref']:
            raise ValueError('请重新核对单据或流水编号')
    path, field, handler, _ = ACTIONS[kind]
    client, day = entry['client'], entry[field]
    fc.ensure_open_day(db,day)
    if day > ads.today().isoformat():
        raise ValueError('业务日期不能晚于今天')
    current = _clients(db,who).get(client)
    if not current or current.get('source_id') != entry.get('source_id'):
        raise ValueError('客户档案或主体已变化，请重新核对')
    if current.get('source_id'):
        db.execute('INSERT INTO ad_clients(client) VALUES(?)', (client,))
    if entry.get('account_id') and not db.execute(
            'SELECT 1 FROM ad_accounts WHERE client=? AND account_id=? AND start_date<=?',
            (client,entry['account_id'],day)).fetchone():
        raise ValueError('该业务日期没有对应客户的有效广告账户')
    if kind in REBATE_LAYERS:
        doc=statements.api(db,'GET',{},dict(client=client,month=entry['month']),who)
        policy=next((p for p in doc['statement']['rebates']['rows']
                     if p['policy_id']==entry['policy_id'] and p['period']==entry['period']),None)
        if (doc['digest']!=entry['statement_hash'] or not policy or policy['layer']!=REBATE_LAYERS[kind]
                or policy['status'] not in ('待实结','计入') or policy['period_end']!=day
                or day[:7]!=entry['month'] or day>=ads.today().isoformat()
                or policy['version']!=entry['expected_version'] or policy['estimated'] is None):
            raise ValueError('请核对客户、返点方向、账单版本和结算日，仅可登记已结束且资料齐全的政策')
    if kind in ('repay','apply'):
        ref = entry['target'] if kind=='apply' else entry['advance_ref']
        if not db.execute('SELECT 1 FROM ad_advances WHERE ref=? AND client=?',(ref,client)).fetchone():
            raise ValueError('垫款单与客户不符')
    if kind=='advance':
        limit = db.execute('''SELECT limit_cents FROM ad_credit_limits WHERE client=? AND effective_on<=?
                              ORDER BY effective_on DESC,version DESC LIMIT 1''',(client,day)).fetchone()
        if not limit:
            raise ValueError('垫款日前尚无生效的授信，请先提交授信依据并复核')
    if handler(db,entry).get('duplicate'):
        raise ValueError('该单据已入账，不能重复登记')
    if kind=='credit':
        credit.check_advance(db,client,day)


def submit(db, data, who):
    maker = desk_approval.employee(db,who['id'])
    if not db.in_transaction or not maker or maker['name']!=who['name'] or not desk_approval.has_checker(db,who):
        raise ValueError('需两名不同的在职财务或管理员')
    kind = data.get('kind')
    if not isinstance(kind,str) or kind not in ACTIONS or data.get('confirmed') is not True:
        raise ValueError('请核对资金用途并确认凭证')
    path, field, _, extras = ACTIONS[kind]
    if not fc.requires_review(db,path,data):
        raise ValueError('须先由管理员启用双人复核')
    if data.keys()-extras-{'action','kind','day','amount','proof','client','confirmed','_actor'}-({'ref'} if kind!='credit' and kind not in REBATE_LAYERS else set()):
        raise ValueError('提交字段有误，请重新核对')
    client = ads.required(data,'client','客户')
    item = _clients(db,maker).get(client)
    if not item:
        raise ValueError('请选择本账套的已核实客户')
    proof = ads.required(data,'proof','凭证索引')
    entry = dict(kind=kind, client=client, _actor=maker['name'], _funds_proof=proof)
    if 'source_id' in item:
        entry['source_id'] = item['source_id']
    entry[field] = ads.asday(data.get('day')).isoformat()
    if kind in REBATE_LAYERS:
        entry['amount']=ads.cents(data.get('amount'),'实结金额')
    elif kind=='credit':
        entry['limit_cents'] = ads.cents(data.get('amount'),'授信额度')
    else:
        entry['amount'] = ads.cents(data.get('amount'),'金额',1)
        entry['ref'] = prepayments.checked_ref(ads.required(data,'ref','单据或流水编号'))
    if kind=='apply':
        entry['target_type']='advance'
    for key in extras:
        if key=='expected_version':
            entry[key]=ads.cents(data.get(key),'版本号')
        elif key!='account_id' or data.get(key):
            entry[key]=ads.required(data,key,'业务明细')
    for rid, raw in db.execute("SELECT id,payload FROM fin_requests WHERE state='pending'"):
        pending=json.loads(raw)
        if not pending.get('_funds_proof'):
            continue
        if pending==entry:
            return dict(pending_approval=rid,duplicate=True)
        if ((kind in REBATE_LAYERS and entry['policy_id']==pending.get('policy_id') and entry['period']==pending.get('period'))
                or (kind=='credit' and pending.get('kind')=='credit' and pending.get('client')==client)
                or ('ref' in entry and entry['ref']==pending.get('ref'))):
            raise ValueError(f'该笔业务已在复核队列 #{rid}，请先处理')
    db.execute('SAVEPOINT preview_funds')
    try:
        rid = fc.submit(db,path,entry,maker)['pending_approval']
        db.execute("UPDATE fin_requests SET state='posting' WHERE id=? AND state='pending'", (rid,))
        _run(db,entry,maker)
    finally:
        db.execute('ROLLBACK TO preview_funds')
        db.execute('RELEASE preview_funds')
    return fc.submit(db,path,entry,maker)


def post(db, row, modules, checker):
    entry=json.loads(row['payload'])
    maker=desk_approval.employee(db,row['maker'])
    if (not maker or maker['name']!=entry['_actor'] or not desk_approval.employee(db,checker['id'])
            or row['maker']==checker['id'] or maker['name'].casefold()==checker['name'].casefold()
            or row['path']!=ACTIONS[entry['kind']][0]):
        raise ValueError('制单或复核岗位已变化，请驳回重提')
    _run(db,entry,maker)
