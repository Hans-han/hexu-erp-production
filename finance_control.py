"""Optional maker/checker posting and monotonic period close. Caller owns transaction."""
import datetime as dt
import hashlib
import json
import sqlite3
import access

# These operations may also originate in CSV, integration or scheduled feeds.
# Persistent SQLite triggers enforce the same restrictions on every connection.
PROTECTED = {
    'ad_credit_limits', 'tr_vouchers', 'tr_payments', 'tr_refunds', 'tr_dispatch_errors',
    'ad_advances', 'ad_repayments', 'customer_deposits', 'deposit_uses',
    'deposit_adjustments', 'ad_confirmations', 'ad_metric_snapshots',
}
DATES = {
    'ad_credit_limits': 'effective_on',
    'tr_orders': 'ordered_on', 'tr_recognition': 'occurred_on',
    'tr_refunds': 'occurred_on', 'tr_dispatch_errors': 'occurred_on',
    'tr_vouchers': 'paid_on', 'tr_stock_moves': 'occurred_on',
    'ad_spend': 'date', 'ad_wallets': 'date', 'ad_advances': 'date',
    'ad_repayments': 'date', 'ad_wallet_allocations': 'effective_on',
    'ad_accounts': 'start_date', 'ad_policies': 'start_date', 'ad_metric_snapshots': 'date',
    'customer_deposits': 'received_on', 'deposit_uses': 'applied_on',
    'deposit_adjustments': 'day', 'sp_docs': 'effective_on', 'sp_balances': 'as_of',
}
EXPRS = {table: '{row}.' + column for table, column in DATES.items()}
EXPRS.update({
    # Both projections describe the same Beijing window. Protect each even
    # when a scheduled job writes one directly. Closing any part freezes it.
    'tr_groups': 'min({row}.starts_on,{row}.ends_on)',
    'tr_windows': 'substr(min({row}.starts_at,{row}.ends_at),1,10)',
    'tr_payments': '(SELECT paid_on FROM tr_vouchers WHERE ref={row}.voucher)',
    'ad_policy_criteria': '(SELECT start_date FROM ad_policies WHERE policy_id={row}.policy_id)',
    'ad_policy_terms': '(SELECT start_date FROM ad_policies WHERE policy_id={row}.policy_id)',
    'sp_links': '(SELECT effective_on FROM sp_docs WHERE id={row}.doc_id)',
    'sp_lines': '(SELECT effective_on FROM sp_docs WHERE id={row}.doc_id)',
    # Rebate business date is the period end (monthly, quarterly, contract).
    'ad_confirmations': """CASE WHEN instr({row}.month,'..') THEN substr({row}.month,-10)
        WHEN instr({row}.month,'Q') THEN date(printf('%s-%02d-01',substr({row}.month,1,4),
            3*substr({row}.month,-1)), '+1 month','-1 day')
        ELSE date({row}.month || '-01','+1 month','-1 day') END""",
})
REVIEW_PATH = '/api/reconcile/post-review'
ROUTES = {
    REVIEW_PATH, '/api/credit',
    '/api/trade/payments', '/api/trade/refunds', '/api/trade/dispatch-reversals',
    '/api/trade/retail-price',
    '/api/ads/deposits', '/api/ads/deposit-applications', '/api/ads/deposit-adjustments',
    '/api/ads/advances', '/api/ads/repayments', '/api/ads/confirmations',
}


def init(db):
    import credit, staff_scope
    credit.init(db)
    staff_scope.init(db)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS fin_control(
        id INTEGER PRIMARY KEY CHECK(id=1), dual INTEGER NOT NULL DEFAULT 0,
        closed_through TEXT NOT NULL DEFAULT '');
    INSERT OR IGNORE INTO fin_control(id) VALUES(1);
    CREATE TABLE IF NOT EXISTS fin_requests(
        id INTEGER PRIMARY KEY, path TEXT NOT NULL, payload TEXT NOT NULL,
        digest TEXT NOT NULL, maker INTEGER NOT NULL REFERENCES erp_users(id),
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, state TEXT NOT NULL DEFAULT 'pending',
        checker INTEGER REFERENCES erp_users(id), checked TEXT, reason TEXT,
        CHECK(checker IS NULL OR checker != maker));
    CREATE UNIQUE INDEX IF NOT EXISTS fin_pending ON fin_requests(digest) WHERE state='pending';
    CREATE INDEX IF NOT EXISTS fin_state ON fin_requests(state,id);
    """)
    # Completing a missing retail amount can also rewrite historic refund values.
    # Protect the whole operation, including the first UPDATE and feed imports.
    db.execute("""CREATE TRIGGER IF NOT EXISTS fin_retail_completion
        BEFORE UPDATE OF retail_cents,retail_total_cents ON tr_orders
        WHEN (SELECT dual FROM fin_control WHERE id=1)
          AND NOT EXISTS(SELECT 1 FROM fin_requests WHERE state='posting')
        BEGIN SELECT RAISE(ABORT,'须经双人审批'); END""")
    for table, expression in EXPRS.items():
        for event, aliases in [('INSERT', ['NEW']), ('UPDATE', ['OLD', 'NEW']), ('DELETE', ['OLD'])]:
            dates = [expression.format(row=a) for a in aliases]
            closed = ' OR '.join(f"({day}) <= closed_through" for day in dates)
            # Fulfilment can continue next month. Its own recognition/stock entries
            # have independent business dates, while order prices remain frozen.
            change = event
            if table == 'tr_orders' and event == 'UPDATE':
                change += (' OF ordered_on,group_code,sku,qty,retail_cents,supply_cents,cost_cents,'
                           'retail_total_cents,supply_total_cents,cost_total_cents')
            if table == 'tr_groups' and event == 'UPDATE':
                change += ' OF code,starts_on,ends_on'
            approval = ""
            if table in PROTECTED:
                approval = """SELECT RAISE(ABORT,'须经双人审批')
                    WHERE (SELECT dual FROM fin_control WHERE id=1)
                    AND NOT EXISTS(SELECT 1 FROM fin_requests WHERE state='posting');"""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS fin_{table}_{event} AFTER {change} ON {table}
                BEGIN
                  SELECT RAISE(ABORT,'会计期间已关闭') WHERE EXISTS(
                    SELECT 1 FROM fin_control WHERE id=1 AND closed_through!='' AND ({closed}));
                  {approval}
                END""")


def ensure_open_day(db, day):
    """Status-only changes on existing orders can have no dated ledger entry."""
    try:
        cutoff = db.execute("SELECT closed_through FROM fin_control WHERE id=1").fetchone()
    except sqlite3.OperationalError as error:
        # The standalone trade module can run without the ERP control schema.
        if str(error) == 'no such table: fin_control':
            return
        raise
    if not cutoff or day <= cutoff[0]:
        raise sqlite3.IntegrityError('会计期间已关闭')


# In the compact site these routes require receipt-backed submission.
FUNDS_ROUTES = frozenset((
    '/api/credit','/api/ads/advances','/api/ads/repayments','/api/ads/deposits',
    '/api/ads/deposit-applications','/api/ads/deposit-adjustments','/api/ads/confirmations',
))


def approval_needed(db):
    import desk_approval
    return bool(db.execute('SELECT dual FROM fin_control WHERE id=1').fetchone()[0]) and not desk_approval.executing(db)


def requires_review(db, path, data):
    supported = path in ROUTES or (path == '/api/jobs/import' and data.get('kind') in ('payments','refunds','retail'))
    return supported and bool(db.execute('SELECT dual FROM fin_control WHERE id=1').fetchone()[0])


def pending_postings(db, day):
    """Index active approval IDs by account for the reconciliation screen."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fin_requests'").fetchone():
        return {}
    result = {}
    for rid, payload in db.execute(
            "SELECT id,payload FROM fin_requests WHERE state='pending' AND path=?", (REVIEW_PATH,)):
        review = json.loads(payload)
        if review['day'] == day:
            result[review['advertiser_id']] = rid
    return result


def audit(db, who, message):
    db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
               (who['id'], message))


def submit(db, path, data, who):
    if not requires_review(db, path, data) or not access.permits(who['role'], path, data):
        raise ValueError('当前岗位或操作不支持送审')
    if path == '/api/credit' and not data.get('_funds_proof'):
        import credit
        credit.validate(db, dict(data, _actor=who['name']))
    payload = json.dumps(dict(data, _actor=who['name']), ensure_ascii=False, sort_keys=True, allow_nan=False)
    digest = hashlib.sha256((path + payload).encode()).hexdigest()
    row = db.execute("SELECT id FROM fin_requests WHERE digest=? AND state='pending'", (digest,)).fetchone()
    if row:
        return {'pending_approval': row[0], 'duplicate': True}
    # Digest handles an exact retry. A changed amount or a different
    # submitting account must not create a second open request for the
    # same unique document. Do not conflate partial applications.
    field={'/api/ads/deposits':'ref','/api/ads/advances':'ref',
           '/api/ads/repayments':'ref','/api/trade/payments':'ref',
           '/api/trade/refunds':'source_id'}.get(path)
    if field and isinstance(data.get(field),str) and data[field].strip():
        for pending_id,body in db.execute("SELECT id,payload FROM fin_requests WHERE path=? AND state='pending'",(path,)):
            prior=json.loads(body).get(field)
            if isinstance(prior,str) and prior.strip()==data[field].strip():
                raise ValueError(f'该单号已有待审批记录 #{pending_id}，请先处理')
    if path == REVIEW_PATH:
        import reconciliation
        reconciliation.validate_review(db, dict(data, _actor=who['name']), submitting=True)
        pending = pending_postings(db, data['day']).get(data['advertiser_id'])
        if pending:
            raise ValueError(f'该账户当日已有待审批过账 #{pending}，请先处理')
    rid = db.execute('INSERT INTO fin_requests(path,payload,digest,maker) VALUES(?,?,?,?)',
                     (path,payload,digest,who['id'])).lastrowid
    audit(db,who,f'财务送审 #{rid} {path}')
    return {'pending_approval': rid, 'duplicate': False}


def _reviewers(db):
    """Resolve live rights, never a browser role or an account's preset job alone."""
    import server
    if server.compact_site():
        import desk_approval
        import staff_modules
        result = {}
        for uid, name in db.execute('SELECT id,name FROM erp_users'):
            current = desk_approval.employee(db, uid)
            if current and staff_modules.permits(staff_modules.selection(db, current), '/api/finance-control', {}, {}):
                result[uid] = name.casefold()
        return result
    return {uid:name.casefold() for uid, name in db.execute("""SELECT u.id,u.name FROM erp_users u
        LEFT JOIN erp_job_roles j ON j.user_id=u.id
        WHERE COALESCE(j.job,u.role) IN ('admin','finance')
        AND NOT EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1)
        AND NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)""")}


def reviewer_ids(db):
    return set(_reviewers(db))


def ensure_can_remove_reviewer(db, uid):
    """Run before restricting an existing reviewer, inside the same transaction."""
    if db.execute('SELECT dual FROM fin_control WHERE id=1').fetchone()[0]:
        members = _reviewers(db)
        if uid in members and len({name for key,name in members.items() if key!=uid}) < 2:
            raise ValueError('已开启双人审批，请先保留两位可复核的财务或管理员')


def _post(db, row, modules, checker):
    data = json.loads(row['payload'])
    path = row['path']
    import desk_approval
    if path in desk_approval.ACTIONS:
        return desk_approval.post(db, row)
    import compact_finance_guard
    if not compact_finance_guard.permits(db,row['maker'],path,data):
        raise ValueError('送审人已无财务权限，请驳回重提')
    import server
    if server.compact_site():
        # Re-evaluate the maker at posting time, including scope and any role rollback.
        import staff_modules
        author = desk_approval.employee(db, row['maker'])
        if (not author or author['name'] != data.get('_actor')
                or author['name'].casefold() == checker['name'].casefold()
                or not staff_modules.permits(staff_modules.selection(db, author), path, {}, data)):
            raise ValueError('送审人已停用或岗位权限已失效，请驳回后重提')
        role = author['role']
    else:
        author = db.execute("""SELECT COALESCE(j.job,u.role) FROM erp_users u
            LEFT JOIN erp_job_roles j ON j.user_id=u.id WHERE u.id=? AND
            NOT EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1) AND
            NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)""",(row['maker'],)).fetchone()
        role = author[0] if author else None
    if not role or not access.permits(role,path,data) or not requires_review(db,path,data):
        raise ValueError('送审人已停用或岗位权限已失效，请驳回后重提')
    if data.get('_funds_proof') and path in ('/api/credit','/api/ads/advances','/api/ads/repayments',
                                            '/api/ads/deposits','/api/ads/deposit-applications','/api/ads/confirmations'):
        import funds_desk
        return funds_desk.post(db, row, modules, checker)
    if path == REVIEW_PATH:
        import reconciliation
        reconciliation.post_review(db, dict(data, _actor=checker['name']))
        return
    if path == '/api/credit':
        import credit
        credit.save(db, data)
        return
    _,_,module,action = path.split('/',3)
    modules[module].api(db,'POST','/'+action,data,{})


def _close_day(raw):
    try:
        end = dt.date.fromisoformat(raw)
    except (TypeError, ValueError):
        raise ValueError('请指定关账月末日期') from None
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    if end >= today or (end + dt.timedelta(days=1)).day != 1:
        raise ValueError('只能关闭已结束的自然月')
    return end.isoformat()


def _preflight_coverage(db, day, previous):
    start = (dt.date.fromisoformat(previous) + dt.timedelta(days=1)).isoformat() if previous else None
    # Each (account_id, date) is unique, including reported zeroes. The first
    # uncovered day is the start or the day after a row with no successor.
    # Use the account/date index instead of expanding an account x calendar grid.
    coverage = db.execute("""
        WITH active AS (
            SELECT client,account_id,product,MAX(start_date,:start) AS first_day
            FROM ad_accounts WHERE start_date<=:end
        )
        SELECT a.client,a.account_id,a.product,a.first_day,
               CAST(julianday(:end)-julianday(a.first_day) AS INTEGER)+1-COUNT(s.date) AS missing_days,
               CASE WHEN MIN(s.date) IS NULL OR MIN(s.date)>a.first_day THEN a.first_day
                    ELSE MIN(CASE WHEN s.date<:end AND n.date IS NULL THEN date(s.date,'+1 day') END)
               END AS first_missing,
               COALESCE((SELECT SUM(v.version) FROM ad_record_versions v
                         WHERE v.kind='spend' AND v.record_key=a.account_id
                           AND v.date BETWEEN a.first_day AND :end),0) AS spend_versions
        FROM active a
        LEFT JOIN ad_spend s ON s.account_id=a.account_id AND s.date BETWEEN a.first_day AND :end
        LEFT JOIN ad_spend n ON n.account_id=s.account_id AND n.date=date(s.date,'+1 day')
        GROUP BY a.account_id ORDER BY a.client,a.account_id
    """, {'start': start or '', 'end': day})
    digest = hashlib.sha256(json.dumps([previous, day], ensure_ascii=False, separators=(',', ':')).encode())
    missing = []
    account_count = 0
    for client, key, product, first, count, gap, versions in coverage:
        digest.update(json.dumps([client, key, product, first, count, gap, versions],
                                 ensure_ascii=False, separators=(',', ':')).encode())
        account_count += 1
        if not previous and (not start or first < start):
            start = first
        if count:
            missing.append(dict(client=client, account_id=key, product=product, start=first,
                                missing_days=count, first_missing=gap))
    return dict(start=start, through=day, account_count=account_count, missing_accounts=missing,
                missing_days=sum(item['missing_days'] for item in missing),
                preflight_hash=digest.hexdigest())


def close_preflight(db, through, previous):
    """Read the ledger and unposted observations without creating records or filling gaps."""
    import reconciliation
    day = _close_day(through)
    if day <= previous:
        raise ValueError('不能重复关账或回退关账日期')
    result = _preflight_coverage(db, day, previous)
    result['pending_review'] = reconciliation.pending_review(db, day, previous)
    result['closed_review'] = reconciliation.pending_review(db, previous) if previous else []
    import desk_closing
    desk_closing.check(db, result, previous)
    return result


def api(db, method, data, who, modules):
    import desk_approval
    import server
    compact = server.compact_site()
    if not access.can_finance(who['role']):
        raise ValueError('仅财务和管理员可复核')
    if compact:
        current = desk_approval.employee(db, who['id'], writing=method == 'POST')
        if not current or (who['name'], who['role']) != (current['name'], current['role']):
            raise server.ResponseError(403, '请使用有权复核的个人财务或管理员账号')
    if method == 'GET':
        result = dict(db.execute('SELECT dual,closed_through FROM fin_control WHERE id=1').fetchone())
        result['today'] = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        columns = """SELECT r.id,r.digest AS version,r.path,r.state,r.created,u.name AS maker,r.reason,r.checked,
            c.name AS checker FROM fin_requests r JOIN erp_users u ON u.id=r.maker
            LEFT JOIN erp_users c ON c.id=r.checker"""
        if 'id' in data:
            row = db.execute('SELECT path,payload,digest,state FROM fin_requests WHERE id=?',(data['id'],)).fetchone()
            if not row:
                raise ValueError('审批编号不存在')
            payload = json.loads(row['payload'])
            if row['path'] in desk_approval.ACTIONS:
                if not desk_approval.employee(db, who['id'], row['path'], split=payload['action']=='split', writing=False):
                    raise server.ResponseError(403, '当前岗位不能读取此单据')
            return dict(payload=payload, version=row['digest'], state=row['state'])
        result['pending'] = [dict(r) for r in db.execute(columns + " WHERE r.state='pending' ORDER BY r.id")]
        result['history'] = [dict(r) for r in db.execute(columns + " WHERE r.state!='pending' ORDER BY r.checked DESC,r.id DESC LIMIT 50")]
        if 'through' in data:
            result['preflight'] = close_preflight(db, data['through'], result['closed_through'])
        return result
    if method != 'POST' or not db.in_transaction:
        raise ValueError('请在写事务中提交审批')
    action = data.get('action')
    reason = data.get('reason')
    if not isinstance(reason,str) or not 1 <= len(reason.strip()) <= 200:
        raise ValueError('请填写 1 到 200 字的操作原因')
    if action in ('enable','close'):
        if who['role'] != 'admin':
            raise ValueError('仅管理员可启用复核或关账')
        if action == 'enable':
            reviewers = _reviewers(db)
            if not any(uid != who['id'] and name != who['name'].casefold()
                       for uid, name in reviewers.items()):
                raise ValueError('请先配置另一位有复核权限的财务或管理员')
            db.execute('UPDATE fin_control SET dual=1 WHERE id=1')
            audit(db,who,'启用双人审批 '+reason)
        else:
            day = _close_day(data.get('through'))
            previous = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()[0]
            if day <= previous:
                raise ValueError('不能重复关账或回退关账日期')
            if db.execute("SELECT 1 FROM fin_requests WHERE state='pending'").fetchone():
                raise ValueError('请先处理待审批单据')
            # Previously closed periods are immutable, including late observations.
            import reconciliation
            pending = reconciliation.pending_review(db, day, previous, first_only=True)
            if pending:
                item = pending[0]
                raise ValueError(f"千川日耗未复核，无法关账。请核对 {item['day']} 账户尾号 "
                                 f"{item['advertiser_id'][-4:]} 的入账金额及差额")
            # Recompute inside the write transaction. Do not trust a checked
            # box, a cached account count or a client-supplied balance.
            import desk_closing
            report = _preflight_coverage(db, day, previous)
            desk_closing.check(db, report, previous)
            desk = report.get('desk', {})
            if desk.get('blocked'):
                raise ValueError('销售、开票、应收或跨期调整尚未复核，请先处理月结检查中的差异')
            if 'preflight_hash' in data and data['preflight_hash'] != report['preflight_hash']:
                raise ValueError('预检后销售、资金或消耗记录已更新，请重新检查' if compact else '预检后账户或日耗已变化，请重新检查')
            if compact and (report['account_count'] or any(desk.get(k) for k in ('lines', 'proofs', 'verified', 'funds'))):
                if 'preflight_hash' not in data:
                    raise ValueError('请先进行月结检查，并提交本次预检版本')
                if report['missing_days'] and data.get('accept_gaps') is not True:
                    raise ValueError('需确认缺报日期，关账后不能再补录当期消耗')
            if not db.execute("UPDATE fin_control SET closed_through=? WHERE id=1 AND closed_through<?",(day,day)).rowcount:
                raise ValueError('不能重复关账或回退关账日期')
            audit(db,who,'关账至 '+day+' '+reason)
        return {'ok': True}
    rid = data.get('id')
    if action not in ('approve','reject') or type(rid)!=int or not 0 < rid < 2**63:
        raise ValueError('请指定审批编号和处理方式')
    row = db.execute("SELECT * FROM fin_requests WHERE id=? AND state='pending'",(rid,)).fetchone()
    if (not row or row['maker']==who['id'] or db.execute('SELECT name FROM erp_users WHERE id=?',
            (row['maker'],)).fetchone()[0].casefold()==who['name'].casefold()):
        raise ValueError('单据已处理或不能自审')
    if compact and row['path'] in FUNDS_ROUTES:
        if action == 'approve' and (row['path']=='/api/ads/deposit-adjustments'
                                    or not json.loads(row['payload']).get('_funds_proof')):
            raise ValueError('旧资金单缺少独立凭证或复核依据，请驳回后从客户资金重新登记')
        if data.get('version') != row['digest']:
            raise ValueError('审批版本已变化，请重新核对')
    if row['path'] in desk_approval.ACTIONS:
        desk_approval.check(db, row, who, data)
    elif ('version' in data and data.get('version') != row['digest']) or (
            hashlib.sha256((row['path'] + row['payload']).encode()).hexdigest() != row['digest']):
        raise ValueError('审批版本已变化，请重新核对')
    db.execute('SAVEPOINT finance_review')
    try:
        if action == 'approve':
            if not db.execute("UPDATE fin_requests SET state='posting' WHERE id=? AND state='pending'",(rid,)).rowcount:
                raise ValueError('单据已处理')
            _post(db,row,modules,who)
        state = 'approved' if action=='approve' else 'rejected'
        db.execute("""UPDATE fin_requests SET state=?,checker=?,checked=CURRENT_TIMESTAMP,reason=?
                      WHERE id=?""",(state,who['id'],reason,rid))
        audit(db,who,f'财务复核 #{rid} {state} {row["path"]} {reason}')
    except Exception:
        db.execute('ROLLBACK TO finance_review')
        raise
    finally:
        db.execute('RELEASE finance_review')
    return {'id':rid,'state':state}
