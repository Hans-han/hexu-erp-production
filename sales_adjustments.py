"""Current-period after-sales against closed orders. Keep the closed sales row immutable."""
from copy import deepcopy
import hashlib
import json

import finance_control
import trade

DECISION = {'line_id', 'request_id', 'decision', 'evidence', 'confirmed'}
FOLLOW_UP = {'receivable', 'receipt_return', 'invoice_correct', 'invoice_review',
             'invoice_withdraw', 'invoice_handoff', 'invoice', 'invoice_issued'}


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sd_adjustments (
            id INTEGER PRIMARY KEY, line_id TEXT NOT NULL REFERENCES sd_lines(line_id),
            day TEXT NOT NULL, maker_id INTEGER NOT NULL, maker TEXT NOT NULL,
            ticket TEXT NOT NULL, before_hash TEXT NOT NULL, net_before INTEGER NOT NULL,
            net_after INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
            decided TEXT, checker_id INTEGER, checker TEXT, evidence TEXT);
        CREATE INDEX IF NOT EXISTS sd_adj_line ON sd_adjustments(line_id,state,id);
        CREATE UNIQUE INDEX IF NOT EXISTS sd_adj_once ON sd_adjustments(line_id) WHERE state='pending';
        CREATE TABLE IF NOT EXISTS sd_adjustment_events (
            id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES sd_adjustments(id),
            line_id TEXT NOT NULL REFERENCES sd_lines(line_id), day TEXT NOT NULL,
            action TEXT NOT NULL, actor TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS sd_adj_latest ON sd_adjustment_events(line_id,id);
    """)


def effective_sql():
    # Use the journal only for today's operational state. Historical sales still read sd_lines.
    return """SELECT s.line_id,s.day,COALESCE((SELECT e.payload FROM sd_adjustment_events e
              WHERE e.line_id=s.line_id ORDER BY e.id DESC LIMIT 1),s.payload) AS payload
              FROM sd_lines s"""


def _digest(line):
    import sales_desk as desk
    return hashlib.sha256(desk._json(line).encode()).hexdigest()


def invoice_issue(line):
    import sales_desk as desk
    totals = desk._totals(line)
    if line.get('invoice') and desk._invoice_flags(line, totals):
        return '待核对原票或登记红字'
    if any(i.get('issued') for i in line.get('invoice_history', [])) and not (line.get('invoice') or {}).get('issued') and totals['net']:
        return '待补开并回录实票'
    return ''


def _unresolved(line):
    import sales_desk as desk
    totals = desk._totals(line)
    if totals['pending']:
        return '先处理未结售后'
    issue = invoice_issue(line)
    if issue:
        return issue
    if line.get('receivable') and line['receivable']['net'] != totals['net']:
        return '待复核应收及退款凭证'
    return ''


def period_lines(db, previous, day):
    return [json.loads(r[0]) for r in db.execute(f"""SELECT payload FROM ({effective_sql()})
                 WHERE line_id IN (SELECT line_id FROM sd_adjustment_events WHERE day>? AND day<=?)""",
                 (previous or '', day))]


def blockers(db, day):
    """A pending application or unresolved evidence must be visible to the month-end check."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='sd_adjustments'").fetchone():
        return 0
    blocked = {r[0] for r in db.execute(
        "SELECT line_id FROM sd_adjustments WHERE state='pending' AND day<=?", (day,))}
    for key, payload in db.execute(f"""SELECT line_id,payload FROM ({effective_sql()})
              WHERE line_id IN (SELECT line_id FROM sd_adjustments WHERE state='approved' AND decided<=?)""",
              (day,)):
        if _unresolved(json.loads(payload)):
            blocked.add(key)
    blocked.update(r[0] for r in db.execute("""SELECT a.line_id FROM sd_group_links a
                 JOIN sd_lines l ON a.line_id=l.line_id WHERE a.state='pending' AND l.day<=?""",(day,)))
    blocked.update(r[0] for r in db.execute(
        "SELECT line_id FROM sd_return_evidence WHERE state='pending' AND day<=?",(day,)))
    return len(blocked)


def pending(db, key):
    return db.execute("SELECT * FROM sd_adjustments WHERE line_id=? AND state='pending'", (key,)).fetchone()


def latest(db, key):
    return db.execute("""SELECT id,decided FROM sd_adjustments WHERE line_id=? AND state='approved'
                         ORDER BY id DESC LIMIT 1""", (key,)).fetchone()


def _public(row, who, rights):
    result = {k: row[k] for k in ('id','line_id','day','maker','net_before','net_after','state','decided','checker')}
    result['ticket'] = json.loads(row['ticket'])
    if rights['finance']:
        result['evidence'] = row['evidence']
        result['can_decide'] = row['state']=='pending' and row['maker_id']!=who.get('id')
    return result


def history(db, key, who, rights):
    return [_public(r, who, rights) for r in db.execute(
        'SELECT * FROM sd_adjustments WHERE line_id=? ORDER BY id DESC', (key,))]


def read(db, data, who, rights):
    import sales_desk as desk
    start, end = data.get('start'), data.get('end')
    desk._period(start, end)
    q = desk._text(data, 'q', '搜索条件', False, 100).casefold()
    segment = trade.integer(data.get('segment',0), '调整批次', 0, 1_000_000)
    size = 100
    rows = []
    matched = approved = reduction = waiting = 0
    for row in db.execute(f"""SELECT a.*,e.payload FROM sd_adjustments a JOIN ({effective_sql()}) e
                ON e.line_id=a.line_id WHERE COALESCE(a.decided,a.day) BETWEEN ? AND ?
                ORDER BY (a.state='pending') DESC,a.id DESC""", (start,end)):
        line = json.loads(row['payload'])
        source = line['source']
        if q and not any(q in v.casefold() for v in (line['client'], line['brand'], line['sku'],
                                                       source['order_no'],source['goods_name'])):
            continue
        if row['state'] == 'approved':
            reduction += row['net_before'] - row['net_after']
            approved += 1
        elif row['state'] == 'pending':
            waiting += 1
        if size * segment <= matched < size * (segment+1):
            entry = _public(row, who, rights)
            entry.update(source=source, client=line['client'], brand=line['brand'], sku=line['sku'])
            if rights['finance'] and row['state']=='approved':
                entry['follow_up'] = _unresolved(line)
            rows.append(entry)
        matched += 1
    if reduction > 2**53 - 1:
        raise ValueError('调整合计过大，请缩小范围')
    return dict(rows=rows, matched=matched, segment=segment, batch_size=size, approved=approved,
                waiting=waiting, reduction=reduction)


def submit(db, data, line, who, today):
    import sales_desk as desk
    key = line['source']['line_id']
    if pending(db, key):
        raise ValueError('本行已有待核准的跨期售后，请先复核')
    if data.get('state') != '已确认' or data.get('ticket') != 0:
        raise ValueError('跨期调整仅受理新发生且已确认的售后')
    desk._text(data,'reference','售后凭据号',size=80)
    finance_control.ensure_open_day(db, desk._day(data.get('day')))
    if line['source']['status'] != '9090' or _unresolved(line):
        raise ValueError('请先核对已完成的原单，并办结已有的售后、发票和应收差异')
    proposal = deepcopy(line)
    desk._ticket(data, proposal, today)
    if data['kind']=='仅退款' and not data['refund']:
        raise ValueError('仅退款金额须大于零')
    db.execute("""INSERT INTO sd_adjustments(line_id,day,maker_id,maker,ticket,before_hash,net_before,net_after)
                  VALUES(?,?,?,?,?,?,?,?)""", (key, today, who['id'], who['name'],
        desk._json(proposal['tickets'][-1]), _digest(line), desk._totals(line)['net'], desk._totals(proposal)['net']))


def decide(db, data, line, who, today, hold):
    import sales_desk as desk
    key = line['source']['line_id']
    req = pending(db, key)
    if not req or desk._num(data,'request_id','调整单号',1)!=req['id']:
        raise ValueError('调整单状态已变化，请刷新核对')
    if who['id']==req['maker_id']:
        raise PermissionError('须由其他财务或管理员复核')
    state = data.get('decision')
    if state not in ('approved','rejected') or data.get('confirmed') is not True:
        raise ValueError('请确认核准或驳回')
    evidence = desk._text(data,'evidence','财务复核凭据或驳回原因',size=180)
    if state == 'approved':
        import sales_proofs
        sales_proofs.require_maker(db, req)
        if hold:
            raise ValueError(hold)
        if _digest(line) != req['before_hash']:
            raise ValueError('原单已变化，请驳回后重新申请')
        ticket = json.loads(req['ticket'])
        finance_control.ensure_open_day(db,ticket['day'])
        desk._ticket(dict(ticket,ticket=0),line,today)
        if desk._totals(line)['net'] != req['net_after']:
            raise ValueError('净额已变化，请驳回后重提')
        append(db,req['id'],line,'adjustment_decide',who,today)
    if not db.execute("""UPDATE sd_adjustments SET state=?,decided=?,checker_id=?,checker=?,evidence=?
                      WHERE id=? AND state='pending'""",
                      (state,today,who['id'],who['name'],evidence,req['id'])).rowcount:
        raise ValueError('调整已处理，请勿重复核准')


def append(db, request_id, line, action, who, today):
    import sales_desk as desk
    db.execute("""INSERT INTO sd_adjustment_events(request_id,line_id,day,action,actor,payload)
                  VALUES(?,?,?,?,?,?)""",
               (request_id,line['source']['line_id'],today,action,who['name'],desk._json(line)))
