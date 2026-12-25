"""Receivable work queue. Never infer a debt from spend, a sale or a wallet."""
from access import can_finance, sample_editor
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import unicodedata

import agent_read
import employee_feishu
import finance_control
import jky_financial
import live_compact_ads
import order_snapshot
import prepayments
import sales_receivables
import trade


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS cd_verified(
        item TEXT PRIMARY KEY, bill TEXT NOT NULL, company TEXT NOT NULL, client TEXT NOT NULL,
        brand TEXT NOT NULL, issued TEXT NOT NULL, principal INTEGER NOT NULL,
        snapshot TEXT NOT NULL, evidence TEXT NOT NULL, actor TEXT NOT NULL,
        registered TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS cd_events(
        id INTEGER PRIMARY KEY, item TEXT NOT NULL, kind TEXT NOT NULL,
        actor TEXT NOT NULL, employee_id INTEGER NOT NULL, day TEXT NOT NULL,
        note TEXT NOT NULL, days INTEGER, next_day TEXT);
    CREATE INDEX IF NOT EXISTS cd_events_item ON cd_events(item,id);
    CREATE TABLE IF NOT EXISTS cd_reminder_times(
        event_id INTEGER PRIMARY KEY REFERENCES cd_events(id), at_time TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS cd_assignments(
        event_id INTEGER PRIMARY KEY REFERENCES cd_events(id),
        recipient_id INTEGER NOT NULL REFERENCES erp_users(id), recipient TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS cd_proofs(
        ref TEXT PRIMARY KEY, item TEXT NOT NULL, payer TEXT NOT NULL, payee TEXT NOT NULL,
        paid_on TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
        evidence TEXT NOT NULL, actor TEXT NOT NULL, registered TEXT NOT NULL,
        controller TEXT, instruction TEXT);
    CREATE INDEX IF NOT EXISTS cd_proofs_item ON cd_proofs(item);
    CREATE TABLE IF NOT EXISTS cd_returns(
        ref TEXT PRIMARY KEY REFERENCES cd_proofs(ref), original TEXT NOT NULL REFERENCES cd_proofs(ref),
        CHECK(ref<>original));
    CREATE INDEX IF NOT EXISTS cd_returns_original ON cd_returns(original);
    CREATE TABLE IF NOT EXISTS cd_splits(
        ref TEXT NOT NULL REFERENCES cd_proofs(ref), account TEXT NOT NULL,
        company_id TEXT NOT NULL, client TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
        PRIMARY KEY(ref,account));
    """)
    # Post an ERP voucher first. Reject later reuse through the native import paths.
    for table in ('tr_vouchers', 'customer_deposits', 'ad_repayments'):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS cd_once_{table} BEFORE INSERT ON {table}
            WHEN EXISTS(SELECT 1 FROM cd_proofs WHERE ref=NEW.ref COLLATE NOCASE)
            BEGIN SELECT RAISE(ABORT,'该流水号已登记'); END""")


def _key(*parts):
    blob = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(blob.encode()).hexdigest()


def _text(data, key, label, size=100):
    value = trade.text_field(data, key, label, size)
    if not value.isprintable():
        raise ValueError(label + '包含无效字符')
    return value


def _access(who):
    role = who['role']
    if role not in ('admin','finance','viewer','editor','operations','sales') or (
            'ad_scoped' in who.keys() and who['ad_scoped']):
        raise ValueError('当前账号未开放应收工作台')
    import server
    personal = server.is_unified(who) or employee_feishu._personal(who['name'])
    if role=='sales':
        if not personal or who['name'].casefold()=='preview':
            raise PermissionError('请使用个人销售账号')
        return dict(finance=False,sales=True,source=False,ads=False,split=False)
    if not personal and who['name'].casefold() != 'preview':
        raise ValueError('请使用员工账号')
    real = os.getenv('ERP_DEMO','0') == '0'
    ads = real and agent_read.allowed(who, False)
    return dict(finance=personal and can_finance(role), sales=personal and role != 'viewer',
                source=real and (can_finance(role) or ads),
                ads=ads, split=personal and ads and (role == 'admin' or sample_editor(role)))


def _tag(raw):
    if not isinstance(raw, str):
        raise ValueError('请输入有效的应收标签')
    value = unicodedata.normalize('NFKC', raw)
    name = value.strip()
    if not 1 <= len(name) <= 16 or not value.isprintable() or any(c in name for c in '、,;'):
        raise ValueError('每个标签须为 1 至 16 字，不能包含顿号、逗号或分号')
    return name


def _tag_names(rows):
    # Share names only across the bills already visible to this employee.
    return {name.casefold():name for r in rows.values() for name in r['tags']}


def _can_tag(row, actor, access):
    return (access['sales'] and row['active'] and
            (access['finance'] or row['owner_id'] == actor['id']))


def _assignees(db):
    """Resolve recipients again on assignment, using their current effective access."""
    import business_desks
    import staff_modules
    import server
    if not server.compact_site() or db.execute("""SELECT count(*) FROM sqlite_master
            WHERE type='table' AND name IN ('portal_users','staff_ad_scopes')""").fetchone()[0] != 2:
        return []
    members = db.execute("""SELECT u.id, u.name, COALESCE(p.display_name,'') AS display_name,
        COALESCE(j.job,u.role) AS role, 0 AS ad_scoped FROM erp_users u
        LEFT JOIN erp_job_roles j ON j.user_id=u.id AND u.role='editor'
        LEFT JOIN erp_user_profiles p ON p.user_id=u.id
        WHERE NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)
        AND NOT EXISTS(SELECT 1 FROM portal_users WHERE user_id=u.id)
        AND NOT EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1)
        ORDER BY display_name,u.name""")
    recipients = []
    for member in members:
        m = server.effective_staff(member)
        if not server.is_unified(m) and (m['role'] not in ('operations','editor') or server.reserved_staff(m['name'])):
            continue
        if not business_desks.allowed(m, business_desks.COLLECTION, True):
            continue
        selected = staff_modules.selection(db, m)
        if selected is None or 'collection' in selected:
            recipients.append(dict(name=m['name'], id=m['id'], display_name=m['display_name'], role=m['role']))
    return recipients


def _tag_note(raw, row, rows):
    if not isinstance(raw, list) or len(raw) > 8:
        raise ValueError('每张应收单最多 8 个标签，清空时传入空列表')
    existing = _tag_names(rows)
    tags = {}
    for value in raw:
        name = _tag(value)
        key = name.casefold()
        if key in tags:
            raise ValueError('应收标签不能重复')
        tags[key] = existing.get(key, name)
    if set(tags.values()) == set(row['tags']):
        raise ValueError('应收标签没有变化')
    # Each event is a complete snapshot so removing a tag never edits prior events.
    return '、'.join(tags.values())


def _source(access, bill_keys):
    """Load one consistent, validated snapshot, including rows beyond page one."""
    if not access['source']:
        return {}, dict(state='restricted')
    path = os.getenv('ERP_JKY_FINANCE_FILE')
    if not path:
        return {}, dict(state='unconfigured')
    try:
        doc = jky_financial._load(Path(path))
        source = doc['sources'].get('sales')
        error = doc.get('failures', {}).get('sales')
        if not source:
            return {}, dict(state='error' if error else 'unconfigured')
        observed = source.get('observed_at') or doc['observed_at']
        stale = jky_financial._now() - jky_financial._time(observed) > timedelta(hours=24)
        state = 'error' if error else 'stale' if stale else 'ready'
        rows = {}
        for r in source['rows']:
            if r.get('bill_type') != jky_financial.SALES_PAYABLE:
                bill_keys.add(sales_receivables.norm(r['bill_no']))
            item = 'J' + _key(r['company'], r['bill_no'])
            rows[item] = None if item in rows else r
        return rows, dict(state=state, observed_at=observed, count=len(source['rows']),
                          start=source['start'], end=source['end'])
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        return {}, dict(state='error')


def _source_issue(source, saved):
    direction = source.get('bill_type')
    if direction == jky_financial.SALES_PAYABLE:
        return '原单为销售应付，暂停催收，请财务核对'
    if direction != jky_financial.SALES_RECEIVABLE:
        return '缺少原单收付方向，请财务核对后重新同步'
    # An upgrade may add the type to an otherwise unchanged, verified v1 bill.
    # Never accept this fallback for an untyped document or a payable.
    if _key(source) != saved and _key({k:v for k,v in source.items() if k!='bill_type'}) != saved:
        return '原单已变化，请复核'
    return ''


def _lines(db, access, bill_keys=None):
    rows = {}
    for line in db.execute("""SELECT l.id,l.order_no,l.line_no,l.client,l.brand,l.ordered_on,
            l.ar_cents,l.received_cents,c.occurred_on FROM tr_lines l
            LEFT JOIN tr_recognition c ON c.order_id=l.id AND c.side='ar'
            WHERE l.ar_cents!=0 OR l.received_cents!=0"""):
        item = 'T' + str(line['id'])
        rows[item] = dict(item=item, bill=f"{line['order_no']} / {line['line_no']}", company='',
                          client=line['client'], brand=line['brand'], origin='ERP',
                          issued=line['occurred_on'] or line['ordered_on'],
                          principal=line['ar_cents'], received=line['received_cents'], issue='')
    if bill_keys is None:
        bill_keys = set()
    source, info = _source(access,bill_keys)
    # Only finance or the named report reader sees raw source records. Use a
    # private comparison for operations, so a paid/changed bill cannot be chased.
    comparable, comparison = source, info
    if not access['source'] and access['sales'] and (
            db.execute('SELECT 1 FROM cd_verified LIMIT 1').fetchone()
            or db.execute("SELECT 1 FROM cd_events WHERE kind='sales_ar' LIMIT 1").fetchone()):
        comparable, comparison = _source({'source': True},bill_keys)

    info['duplicates'] = sum(r is None for r in source.values())
    for item, s in source.items():
        if s is None or s.get('bill_type') == jky_financial.SALES_PAYABLE:
            continue
        amount, wf = s['amount_cents'], s['writeoff']
        issue = ('缺少原单收付方向，请财务核对后重新同步'
                 if s.get('bill_type') != jky_financial.SALES_RECEIVABLE else
                 '快照未更新' if info['state'] != 'ready' else
                 '原单已核销' if wf == '完全核销' else
                 '金额缺失' if amount is None else '非正向原单' if amount <= 0 else
                 '未取得核销状态' if not wf else '')
        rows[item] = dict(item=item, bill=s['bill_no'], company=s['company'], client=s['unit'],
                          brand='', issued=s['date'][:10], amount=amount, writeoff=wf,
                          principal=None, received=None, origin='吉客云', issue=issue, snapshot=_key(s))
    for record in db.execute("""SELECT v.*, COALESCE(p.paid,0) AS received FROM cd_verified v
            LEFT JOIN (SELECT item,SUM(amount) AS paid FROM cd_proofs GROUP BY item) p
            ON p.item=v.item"""):
        item = record['item']
        old = rows.get(item, {})
        # Sales may follow up on a confirmed local assignment without seeing the external raw bill.
        if not access['source'] and not access['sales']:
            continue
        issue = ('原单超出当前同步范围' if item not in comparable else
                 '原单号重复' if comparable[item] is None else
                 _source_issue(comparable[item], record['snapshot']) or
                 ('快照未更新' if comparison['state'] != 'ready' else ''))
        # A current-month file deliberately omits old creation dates. Only a
        # verified bill predating the new window qualifies for fresh evidence.
        carried = item not in comparable and record['registered'] < comparison.get('start','')[:10]
        rows[item] = dict(item=item, bill=record['bill'], company=record['company'],
                          carried=carried, can_review=carried and comparison['state']=='ready',
                          client=record['client'], brand=record['brand'], issued=record['issued'],
                          principal=record['principal'], received=record['received'], origin='吉客云',
                          issue=issue, amount=old.get('amount'), writeoff=old.get('writeoff'),
                          verified_by=record['actor'],
                          partially_written=bool((comparable.get(item) or {}).get('writeoff')=='部分核销'))
    # Keep like-numbered documents visible but never pursue both sources at once.
    native = {sales_receivables.norm(r['bill'].split(' / ')[0]) for r in rows.values() if r['origin']=='ERP'}
    for r in rows.values():
        if r['origin']=='吉客云' and sales_receivables.norm(r['bill']) in native:
            r.update(issue='ERP 已有同号原单，请先排除重复', can_review=False)
    sales_receivables.add_rows(db,rows,access,bill_keys)
    today = trade.today()
    for row in rows.values():
        row.update(owner=None, owner_id=None, due=None, next_day=None, next_at=None,
                   days=None, note='', event=0, tags=[])
    for e in db.execute("""SELECT e.*,a.recipient_id,a.recipient,t.at_time FROM cd_events e
                            LEFT JOIN cd_assignments a ON a.event_id=e.id
                            LEFT JOIN cd_reminder_times t ON t.event_id=e.id ORDER BY e.id"""):
        row = rows.get(e['item'])
        if row is None:
            continue
        if e['kind'] == 'recheck' and row.get('can_review') and e['day'] == today.isoformat():
            row.update(reviewed=True, issue='', can_review=False)
        if e['kind'] == 'claim':
            row.update(owner=e['actor'], owner_id=e['employee_id'])
        if e['kind'] == 'assign':
            row.update(owner=e['recipient'], owner_id=e['recipient_id'], next_day=None, next_at=None, note='')
        if e['kind'] == 'release':
            # Follow-up reminders belong to the claimant. Keep the bill tags and audit history.
            row.update(owner=None, owner_id=None, next_day=None, next_at=None, note='')
        if e['kind'] == 'tags':
            row['tags'] = e['note'].split('、') if e['note'] else []
        if e['days'] is not None:
            row.update(days=e['days'])
        if e['kind'] == 'follow':
            row['note'] = e['note']
        if e['kind'] in ('follow','reminder','cancel_reminder'):
            when = e['next_day'] + 'T' + e['at_time'] if e['next_day'] and e['at_time'] else None
            row.update(next_day=e['next_day'], next_at=when)
        row['event'] = e['id']
    for row in rows.values():
        amount = row['principal']
        balance = None if amount is None else amount - row['received']
        if row.get('carried') and balance == 0:
            row.update(issue='', can_review=False)
        row['tracking'] = bool(row.get('carried') and row['issue'] and balance > 0 and row['owner_id'])
        due = (date.fromisoformat(row['issued']) + timedelta(days=row['days'])) if row['days'] is not None else None
        status = ('已核销' if balance is None and row.get('writeoff') == '完全核销' else
                  '待确认' if balance is None else '需复核' if row['issue'] else
                  '已收齐' if balance == 0 else '多收待核' if balance < 0 else
                  '未设账期' if due is None else '已逾期' if due < today else
                  '今日到期' if due == today else '临近到期' if due <= today + timedelta(days=3) else '未到期')
        row.setdefault('excess', max(0,-balance) if balance is not None else None)
        row.setdefault('gross_received', row['received'])
        row.setdefault('returned', 0 if amount is not None else None)
        row.update(balance=balance, due=due.isoformat() if due else None, status=status,
                   active=bool(balance and balance > 0 and not row['issue']))
        # Do not invalidate outstanding finance approvals on upgrade. A changed
        # reminder is already versioned by its immutable event ID.
        row['version'] = _key({k:v for k,v in row.items() if k not in ('next_at','partially_written')})
        row['settlement'] = _settlement(row)
        row.pop('partially_written',None)
        if not (row['active'] or row['tracking']):
            row.update(next_day=None, next_at=None)
    return rows, info


def _visible_rows(db, actor, access):
    rows, info = _lines(db,access)
    if actor['role']!='sales':
        return rows, info
    # Calculate duplicate/hold/payment state against the full ledger first,
    # then project the same permitted set for filters, counts and every write.
    import sales_scope
    eligible = {key[1:]:row for key,row in rows.items() if key.startswith('S')
                and row['origin']=='销售对账' and row['owner_id'] in (None,actor['id'])}
    visible = sales_scope.visible_ids(db,actor,list(eligible))
    return {row['item']:row for key,row in eligible.items() if key in visible},dict(state='restricted')


def _settlement(row):
    """Raw writeoff and internal receipt state are independent of collection eligibility."""
    if row['status'] in ('需复核','多收待核'):
        return 'review'
    if row['status'] in ('已收齐','已核销'):
        return 'paid'
    if row['principal'] is None:
        if row['issue']:
            return 'review'
        return {'部分核销':'partial','未核销':'unpaid'}.get(row.get('writeoff'),'review')
    return 'partial' if row['received'] > 0 or row.get('partially_written') else 'unpaid'


def _now():
    return datetime.now(trade.TZ)


def _schedule(data, today):
    value = data.get('next_at')
    try:
        at = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError('请填写提醒日期和时间') from None
    if at.tzinfo is not None or at.isoformat(timespec='minutes') != value or at.second or at.microsecond:
        raise ValueError('提醒时间请按北京时间填写到分钟')
    if value <= today + 'T' + _now().strftime('%H:%M'):
        raise ValueError('请选择晚于当前时间的提醒时间')
    return value[:10], value[11:]


def _reminder(row, actor, access):
    if (access['sales'] and (access['finance'] or row['owner_id']==actor['id'])
            and (row['active'] or row['tracking']) and row['owner_id'] and row['next_day']):
        return row['next_at'] or row['next_day']+'T00:00'
    return ''


def _details(db, row, access):
    item = row['item']
    if access['sales']:
        row['events'] = trade.rows(db, """SELECT day,kind,actor,note,next_day,days,t.at_time FROM cd_events e
            LEFT JOIN cd_reminder_times t ON t.event_id=e.id WHERE item=? ORDER BY e.id DESC LIMIT 25""", (item,))
        for event in row['events']:
            if event['kind'] == 'tags':
                event['note'] = '当前标签 ' + event['note'] if event['note'] else '已清空标签'
            elif not access['finance'] and event['kind'] in ('term','verify','recheck','sales_ar','sales_return'):
                event['note'] = ''
    if access['finance']:
        row['proofs'] = trade.rows(db, """SELECT ref,paid_on,amount,payer,payee,evidence,actor
            FROM cd_proofs WHERE item=? ORDER BY paid_on DESC,ref""", (item,))
        if row.get('returned'):
            row['returns'] = sales_receivables.return_history(db, item)
    if not access['sales']:
        row['note'] = ''


def _balances(rows):
    # Pending balances are not collectible. Keep confirmed cash movements and
    # overpayments visible without offsetting another customer's unpaid balance.
    groups = {}
    for r in rows:
        g = groups.setdefault(r['origin'], dict(origin=r['origin'], count=0, known=0, pending=0, open=0,
                              late_count=0, late_amount=0,
                              gross_received=0, returned=0, received=0, balance=0, excess=0))
        g['count'] += 1
        if r['principal'] is not None:
            g['known'] += 1
        if r['status'] in ('待确认','需复核'):
            g['pending'] += 1
        if r['active']:
            g['open'] += 1
            g['balance'] += r['balance']
            if r['status'] == '已逾期':
                g['late_count'] += 1
                g['late_amount'] += r['balance']
        for k in ('gross_received','returned','received','excess'):
            if r[k] is not None:
                g[k] += r[k]
    for g in groups.values():
        for k in ('gross_received','returned','received','excess','balance','late_amount'):
            if not g['known'] or abs(g[k]) > 2**53-1:
                g[k] = None
        if g['pending']==g['count']:
            g['balance'] = g['late_amount'] = None
    return list(groups.values())


_AGING = ('over90', 'd61', 'd31', 'd8', 'd1', 'today', 'future', 'unset')


def _age_band(row, as_of):
    if not row['active']:
        return None
    if not row['due']:
        return 'unset'
    days = (as_of - date.fromisoformat(row['due'])).days
    for threshold, key in ((90,'over90'), (60,'d61'), (30,'d31'), (7,'d8'), (0,'d1')):
        if days > threshold:
            return key
    return 'today' if days == 0 else 'future'


def _aging(rows, as_of):
    # Keep sources distinct. Multiple labels on one row never multiply its balance.
    buckets = {}
    for row in rows:
        band = _age_band(row, as_of)
        if band:
            key = (row['origin'], band)
            entry = buckets.setdefault(key, dict(origin=key[0], band=band, count=0, amount=0))
            entry['count'] += 1
            entry['amount'] += row['balance']
    for entry in buckets.values():
        if entry['amount'] > 2**53-1:
            entry['amount'] = None
    return [buckets[k] for k in sorted(buckets, key=lambda k: (k[0], _AGING.index(k[1])))]


def _queue(db, data, actor, access):
    rows, info = _visible_rows(db,actor,access)
    today = trade.today().isoformat()
    now = _now()
    minute = today + 'T' + now.strftime('%H:%M')
    next_at = None
    for row in rows.values():
        when = _reminder(row, actor, access)
        row['reminder_due'] = bool(when and when <= minute)
        if when > minute and (not next_at or when < next_at):
            next_at = when
    until_next = None
    if next_at:
        until_next = max(1, int((datetime.fromisoformat(next_at) -
                                 datetime.fromisoformat(minute)).total_seconds()) - now.second)
    if data.get('view') == 'reminders':
        return dict(due=sum(r['reminder_due'] for r in rows.values()), seconds_to_next=until_next)
    q = str(data.get('q', '')).strip().casefold()
    # Account handoff links must never mix names like sales1 and sales10.
    owner = None
    if q.startswith('负责人='):
        owner = str(data['q']).strip()[4:]
        q = ''
    exact_bill = None
    if q.startswith('应收单号='):
        exact_bill, q = q[5:], ''
    selected = _tag(data['tag']).casefold() if data.get('tag', '') != '' else ''
    age = data.get('age', '')
    as_of = date.fromisoformat(today)
    if age and age not in _AGING:
        raise ValueError('无效的逾期区间')
    status = data.get('filter', 'all')
    settlement = data.get('settlement','')
    settlement_counts = dict.fromkeys(('unpaid','partial','paid','review'),0)
    if settlement != '' and settlement not in settlement_counts:
        raise ValueError('无效的核销状态')
    filters = dict(all=lambda r: True, open=lambda r:r['active'],
                   pending=lambda r:r['status'] in ('待确认','需复核'),
                   late=lambda r:r['status'] == '已逾期',
                   near=lambda r:r['status'] in ('临近到期','今日到期'),
                   free=lambda r:r['active'] and not r['owner'],
                   mine=lambda r:(r['active'] or r['tracking']) and r['owner_id']==actor['id'],
                   follow=lambda r:r['reminder_due'],
                   closed=lambda r:r['status'] in ('已收齐','已核销'))
    term = order_snapshot.search_query(data.get('q',''),120) if q else ''
    if isinstance(term,tuple):
        q = ''
    if status not in filters or len(q)>120:
        raise ValueError('无效的应收筛选条件')
    # Count from the unpaginated, permission-scoped pool. A second tag does not
    # add a second copy of the receivable to counts, client totals or the balance.
    counts = dict.fromkeys(filters, 0)
    tag_names = _tag_names(rows)
    tag_counts = dict.fromkeys(tag_names.values(), 0)
    matches = []
    for r in rows.values():
        if exact_bill is not None and (r['origin'] != '销售对账' or r['bill'].casefold() != exact_bill):
            continue
        if owner is not None and (r['owner'] != owner or not (r['active'] or r['tracking'])):
            continue
        if age and _age_band(r, as_of) != age:
            continue
        if any(data.get(k) and data[k] != r[k] for k in ('client','brand','origin')):
            continue
        if isinstance(term,tuple) and not order_snapshot.matches_pair(r,term):
            continue
        if (q and not any(q in (r.get(k) or '').casefold() for k in ('client','brand','bill','owner','company','order_no','sku','web_order_no'))
                and not any(q in name.casefold() for name in r['tags'])):
            continue
        if filters[status](r) and (not selected or any(selected == name.casefold() for name in r['tags'])):
            settlement_counts[r['settlement']] += 1
        if settlement and r['settlement'] != settlement:
            continue
        if filters[status](r):
            for name in r['tags']:
                tag_counts[tag_names[name.casefold()]] += 1
        if selected and not any(selected == name.casefold() for name in r['tags']):
            continue
        for key, predicate in filters.items():
            if predicate(r):
                counts[key] += 1
        if filters[status](r):
            matches.append(r)
    if data.get('view') == 'balances':
        return dict(groups=_balances(matches), total=len(matches), today=today, source=info)
    order = ['已逾期','今日到期','临近到期','未设账期','未到期','需复核','待确认']
    matches.sort(key=lambda r:(order.index(r['status']) if r['status'] in order else 10,
                                r['due'] or '', r['client'], r['brand'], r['bill']))
    if status == 'follow':
        matches.sort(key=lambda r:_reminder(r,actor,access))
    offset = trade.integer(data.get('offset', 0), '起始位置', 0, 1_000_000)
    if data.get('view') == 'assistant_pool':
        from assistant_collection import pool_page
        return pool_page(matches, offset, today, info)
    shown = matches[offset:offset+25]
    summary = {}
    for r in matches:
        if r['active']:
            key = (r['origin'], r['client'], r['brand'])
            group = summary.setdefault(key, dict(origin=key[0], client=key[1], brand=key[2],
                                                 amount=0, late=0, count=0))
            group['count'] += 1
            group['amount'] += r['balance']
            if r['status'] == '已逾期':
                group['late'] += 1
    for group in summary.values():
        if group['amount'] > 2**53-1:
            group['amount'] = None
    for row in shown:
        _details(db, row, access)
        row['can_tag'] = _can_tag(row, actor, access)
        row['mine'] = row.pop('owner_id') == actor['id']
        if actor['role']=='sales':
            row['can_tag'] = False
            row.pop('verified_by',None)
            row['events'] = [e for e in row.get('events',()) if e['actor']==actor['name']
                             and e['kind'] in ('claim','release','follow','reminder','cancel_reminder')]
            row['note'] = next((e['note'] for e in row['events'] if e['kind']=='follow'), '') if row['mine'] else ''
        if not (access['finance'] or row['mine']):
            row.update(next_at=None, next_day=None)
            for event in row.get('events', []):
                event.update(next_day=None, at_time=None)
        row.pop('snapshot',None)
    tags = [dict(name=k, count=v) for k, v in sorted(tag_counts.items(), key=lambda t:(-t[1],t[0]))]
    basis = None
    if not rows and actor['role']!='sales' and (access['sales'] or access['ads']):
        # Show why the pool can be empty alongside thousands of sales. No
        # customer, amount or line detail is pulled into this unfiltered count.
        snap = order_snapshot.page(os.getenv('ERP_JKY_ORDERS_FILE'))
        basis = dict(lines=snap['total'], state=snap['state'], end=snap['end'])
        if access['sales'] and db.execute("SELECT 1 FROM sqlite_master WHERE name='sd_lines'").fetchone():
            basis['registered'] = db.execute('SELECT count(*) FROM sd_lines').fetchone()[0]
    return dict(rows=shown, total=len(matches), offset=offset, today=today, source=info, basis=basis,
                assignees=_assignees(db) if actor['role']=='admin' and access['sales'] else None,
                counts=counts, tags=tags, settlement_counts=settlement_counts,
                seconds_to_next=until_next, now=minute,
                pending=sum(r['status'] in ('待确认','需复核') for r in matches),
                clients=sorted({r['client'] for r in rows.values()}),
                brands=sorted({r['brand'] for r in rows.values() if r['brand']
                               and (not data.get('client') or r['client']==data['client'])}),
                groups=list(summary.values()), aging=_aging(matches, as_of))


def _feed(who):
    try:
        days = live_compact_ads.read(who, False)['days']
        if not days:
            return {}
        return {d: {r[0]: dict(account=r[0], name=r[1], company_id=r[2], client=r[3])
                    for r in rows if not r[5] and r[3].strip()} for d, rows in days.items()
                if d <= trade.today().isoformat()}
    except (OSError, LookupError, ValueError, TypeError):
        return {}


def _splits(db, who, data, access):
    if not access['ads']:
        raise ValueError('当前账号无权查询千川账户')
    days = _feed(who)
    day = trade.date_value(data.get('date') or max(days, default=trade.today().isoformat()), '到账日')
    account, client = data.get('account',''), data.get('client','')
    offset = trade.integer(data.get('offset',0), '起始位置', 0, 1_000_000)
    history_day = data.get('history_day','')
    if history_day:
        history_day = trade.date_value(history_day, '历史到账日')
    total = 0
    history = []
    if access['split']:
        sql = """SELECT * FROM cd_proofs WHERE item='split'"""
        conditions, args = [], []
        for key, value in (('account',account),('client',client)):
            if value:
                conditions.append(key+'=?')
                args.append(value)
        if conditions:
            sql += " AND ref IN (SELECT ref FROM cd_splits WHERE " + ' AND '.join(conditions) + ')'
        if history_day:
            sql += ' AND paid_on=?'
            args.append(history_day)
        total = db.execute('SELECT COUNT(*) FROM (' + sql + ')',args).fetchone()[0]
        sql += " ORDER BY paid_on DESC, rowid DESC LIMIT 50 OFFSET ?"
        history = trade.rows(db, sql, [*args,offset])
        for p in history:
            p['lines'] = trade.rows(db, 'SELECT * FROM cd_splits WHERE ref=? ORDER BY account', (p['ref'],))
    return dict(date=day, days=sorted(days, reverse=True), accounts=list(days.get(day, {}).values()),
                history=history, history_day=history_day, offset=offset, total=total, today=trade.today().isoformat())


def _proof(db, data, item, who, today):
    paid = trade.date_value(data.get('paid_on'), '到账日')
    if paid > today:
        raise ValueError('到账日不能晚于今天')
    finance_control.ensure_open_day(db, paid)
    ref = prepayments.checked_ref(_text(data, 'ref', '收款流水号', 80))
    prepayments.guard_collection_ref(db, ref)
    if data.get('confirmed') is not True:
        raise ValueError('请先核对收款凭证、金额和收款主体')
    return dict(ref=ref, item=item, payer=_text(data,'payer','实际付款主体',120 if item.startswith('refund:') else 100),
                payee=_text(data,'payee','我方收款主体',120), paid_on=paid,
                amount=trade.integer(data.get('amount'),'到账金额（分）',1,10**13),
                evidence=_text(data,'evidence','凭证存档编号或位置',180),
                actor=who['name'], registered=today, controller=None, instruction=None)


def _record(db, proof):
    db.execute("""INSERT INTO cd_proofs VALUES(:ref,:item,:payer,:payee,:paid_on,:amount,
               :evidence,:actor,:registered,:controller,:instruction)""", proof)


def _allocate(db, who, data, today):
    proof = _proof(db, data, 'split', who, today)
    proof.update(controller=_text(data,'controller','实控方或客户组'),
                 instruction=_text(data,'instruction','分配通知凭据',180))
    items = data.get('lines')
    if not isinstance(items, list) or not 1 <= len(items) <= 25:
        raise ValueError('一笔流水需分配至 1 至 25 个账户')
    eligible = _feed(who).get(proof['paid_on'], {})
    lines = {}
    for part in items:
        if type(part) is not dict or type(part.get('account')) is not str:
            raise ValueError('请从千川日报选择目标账户')
        aid = part['account']
        target = eligible.get(aid)
        if not target or target['company_id'] != part.get('company_id') or target['client'] != part.get('client'):
            raise ValueError('到账日账户归属缺失或已变化，请刷新核对')
        if aid in lines:
            raise ValueError('同一目标账户请合并填写')
        amount = trade.integer(part.get('amount'), '分配金额（分）', 1, 10**13)
        lines[aid] = (proof['ref'], aid, target['company_id'], target['client'], amount)
    if sum(r[-1] for r in lines.values()) != proof['amount']:
        raise ValueError('各账户分配金额合计必须等于实际到账金额')
    _record(db, proof)
    db.executemany("INSERT INTO cd_splits VALUES(?,?,?,?,?)", lines.values())
    return '已保存分账依据，未修改千川钱包或回款台账'


def _write(db, who, data, access, dual):
    today = trade.today().isoformat()
    action = data.get('action')
    if action not in ('claim','assign','release','follow','reminder','cancel_reminder','tags','term','verify','recheck','collect','split'):
        raise ValueError('未知催收操作')
    if not access['sales'] or (action in ('term','verify','recheck','collect','split') and not access['finance']):
        raise PermissionError('当前岗位未开放该操作')
    if action == 'assign' and who['role'] != 'admin':
        raise PermissionError('仅管理员可分配应收负责人')
    if data.get('_actor', who['name']) != who['name']:
        raise ValueError('经办账号已变化')
    if dual and action in ('verify','recheck','collect','split') and finance_control.approval_needed(db):
        raise ValueError('已启用双人审批，不能单人登记或核销')
    finance_control.ensure_open_day(db, today)
    if action == 'split':
        if not access['split']:
            raise ValueError('该岗位无权分配千川回款')
        return _allocate(db, who, data, today)
    item = _text(data,'item','应收单')
    rows, _ = _visible_rows(db,who,access)
    row = rows.get(item)
    if not row or row['version'] != data.get('version'):
        raise ValueError('应收版本已变化，请刷新核对账单和负责人')
    if (action not in ('verify','recheck') and not row['active']
            and not (row['tracking'] and action in ('follow','release','reminder','cancel_reminder'))):
        raise ValueError('仅可处理已确认且尚有未收余额的单据')
    note, days, next_day, at_time = '', None, None, None
    if action == 'recheck':
        if not row.get('can_review') or data.get('confirmed') is not True:
            raise ValueError('仅可复核已超出当月同步范围的历史应收，须另行核实原单')
        amount = trade.integer(data.get('amount'), '复核未收金额（分）', 1, 10**13)
        if amount != row['balance']:
            raise ValueError('外部复核金额与内部未收余额不一致，请先核对差额')
        note = f"复核时未收 {amount} 分 · " + _text(data, 'note', '当日原单及到账核对凭据', 180)
    elif action == 'claim':
        if row['owner']:
            raise ValueError('已有负责人')
    elif action == 'assign':
        if data.get('confirmed') is not True:
            raise ValueError('请确认新的跟进责任人')
        recipient = next((m for m in _assignees(db) if m['name'] == data.get('assignee')), None)
        if not recipient:
            raise ValueError('请选择已启用且有应收跟进权限的内部账号')
        if row['owner_id'] == recipient['id']:
            raise ValueError('该员工已是本单负责人')
        note = f"{row['owner'] or '待认领'} → {recipient['name']} · " + _text(data,'note','分配原因',180)
    elif action == 'tags':
        if not _can_tag(row, who, access):
            raise PermissionError('请由财务或本单认领人设置标签')
        if data.keys() - {'_actor','item','version','action','tags'}:
            raise ValueError('应收标签表单含额外字段，请刷新后重试')
        note = _tag_note(data.get('tags'), row, rows)
    elif action in ('release','follow','reminder','cancel_reminder'):
        if not row['owner'] or (row['owner_id'] != who['id'] and who['role'] != 'admin'):
            if action in ('reminder','cancel_reminder'):
                raise PermissionError('请由认领人或管理员设置提醒')
            raise ValueError('请由认领人跟进或释放')
        if action in ('reminder','cancel_reminder'):
            allowed = {'_actor','item','version','action'}
            if action=='reminder':
                allowed.add('next_at')
                next_day, at_time = _schedule(data,today)
            elif not row['next_day']:
                raise ValueError('该账单没有待处理的提醒')
            if data.keys() - allowed:
                raise ValueError('提醒表单含额外字段，请刷新后重试')
        if action == 'follow':
            note = _text(data, 'note', '跟进记录', 240)
            if data.get('next_at'):
                if data.get('next_day'):
                    raise ValueError('只能指定一个提醒时间')
                next_day, at_time = _schedule(data,today)
            elif data.get('next_day'):
                next_day = trade.date_value(data['next_day'], '下次跟进日')
                if next_day < today:
                    raise ValueError('下次跟进日不能早于今天')
    elif action in ('term','verify'):
        days = trade.integer(data.get('days'), '账期天数', 0, 3650)
        note = _text(data, 'note', '账期或核对依据', 180)
        finance_control.ensure_open_day(db, row['issued'])
        if row['issued'] > today:
            raise ValueError('单据日期不能晚于今天')
        if action == 'verify':
            if (row['origin'] != '吉客云' or row['issue'] or row['principal'] is not None or
                    data.get('confirmed') is not True):
                raise ValueError('仅可确认有效的未结清原单，须核对收款方向和未收金额')
            brand = _text(data, 'brand', '对应品牌')
            principal = trade.integer(data.get('amount'), '确认未收（分）', 1, row['amount'])
            if row['writeoff'] == '部分核销' and principal >= row['amount']:
                raise ValueError('部分核销的未收金额应小于原单金额')
            db.execute("""INSERT INTO cd_verified VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                       (item,row['bill'],row['company'],row['client'],brand,row['issued'],
                        principal,row['snapshot'],note,who['name'],today))
    elif action == 'collect':
        if row.get('needs_source_review'):
            raise ValueError('请先在销售对账单复核历史原单，再凭证核销')
        proof = _proof(db, data, item, who, today)
        if proof['paid_on'] < row['issued']:
            raise ValueError('到账日早于应收确认日，请按预收核对')
        if proof['amount'] > row['balance']:
            raise ValueError('核销额超过未收余额')
        if row['company'] and proof['payee'] != row['company']:
            raise ValueError('收款主体与原单公司不一致')
        if row['origin'] == 'ERP':
            trade.enter_payment(db, dict(side='ar', ref=proof['ref'], order_id=int(item[1:]),
                                        amount=proof['amount'], paid_on=proof['paid_on']))
        _record(db, proof)
    event = db.execute("""INSERT INTO cd_events(item,kind,actor,employee_id,day,note,days,next_day)
        VALUES(?,?,?,?,?,?,?,?)""", (item,action,who['name'],who['id'],today,note,days,next_day))
    if at_time:
        db.execute('INSERT INTO cd_reminder_times(event_id,at_time) VALUES(?,?)',(event.lastrowid,at_time))
    if action == 'assign':
        db.execute('INSERT INTO cd_assignments VALUES(?,?,?)',
                   (event.lastrowid, recipient['id'], recipient['name']))
        return '已分配给 ' + recipient['name'] + '，原标签和跟进历史已保留'
    return {'claim':'已认领，进入我的跟进','release':'已释放认领','follow':'已保存跟进记录',
            'reminder':f'将于 {next_day} {at_time} 在 ERP 内提醒（北京时间）','cancel_reminder':'已取消本单提醒',
            'tags':'已更新应收标签','term':'已更新本单账期','verify':'已加入内部催收清单，未改吉客云',
            'recheck':'历史应收已按外部凭据复核，仅当日有效',
            'collect':'已登记核销，未改吉客云'}[action]


def handle(db, who, method, data):
    access = _access(who)
    if who['role']=='sales':
        if method=='GET':
            if data.get('view','') not in ('','reminders'):
                raise PermissionError('请通过本人的销售应收清单查询')
        elif method!='POST' or data.get('action') not in ('claim','release','follow','reminder','cancel_reminder'):
            raise PermissionError('仅允许本人跟进已归属订单')
    if method == 'GET' and data.get('view') == 'reminders':
        if not access['sales']:
            raise PermissionError('当前岗位未开放跟进提醒')
        if data.keys()-{'view'}:
            raise ValueError('提醒概览不接受筛选参数')
        if not db.execute('SELECT 1 FROM cd_events WHERE next_day IS NOT NULL LIMIT 1').fetchone():
            return dict(due=0,seconds_to_next=None)
        return _queue(db,data,who,access)
    if method == 'GET' and data.get('view') in ('assistant_pool', 'assistant_split'):
        import assistant_collection
        return assistant_collection.read(db, who, data, access, _queue)
    dual = bool(db.execute('SELECT dual FROM fin_control WHERE id=1').fetchone()[0])
    if method == 'GET':
        if data.get('view') == 'candidates':
            return dict(sales_receivables.candidates(db, data, who, access), dual=dual)
        value = (_splits(db,who,data,access) if data.get('view') == 'split'
                 else _queue(db,data,who,access))
        return dict(value, access=access, dual=dual)
    if method != 'POST':
        raise ValueError('不支持的催收请求')
    db.execute('SAVEPOINT collection_write')
    try:
        note = _write(db, who, data, access, dual)
    except Exception:
        db.execute('ROLLBACK TO collection_write')
        raise
    finally:
        db.execute('RELEASE collection_write')
    return dict(ok=True, message=note)
