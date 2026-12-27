"""Internal, versioned sales reconciliation. No postings or changes to Jackyun."""
from access import can_finance
from contextlib import closing
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import unicodedata

import agent_read
import finance_control
import order_snapshot as snapshot
import trade
import invoice_totals
import invoice_requests
import invoice_names
import invoice_aliases
import incoming_invoice
import invoice_need
import invoice_corrections
import sales_receivables
import sales_adjustments
import sales_proofs
import sku_price
import sales_batch
import sales_groups
import sales_pricing
import price_flow
import sales_workspace
import source_calibration
import sales_scope

API = '/api/sales-desk'
LIMIT = 10**13
VOID = ('5010', '5020', '5030', '4122')
RETURNS = ('仅退款', '退货退款', '拦截', '换货')
COSTS = ('freight', 'packing', 'other')
INVOICE_KINDS = ('普票', '专票')
REPORT_BATCH = 1000
REPORT_MAX = 20000


def init(db):
    import full_runtime
    if full_runtime.available():
        from qa import sales_catalog
        sales_catalog.init(db)
    sales_workspace.init(db)
    source_calibration.init(db)
    sales_scope.init(db)
    sku_price.init(db)
    price_flow.init(db)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sd_rules (
        client TEXT NOT NULL, sku TEXT NOT NULL, starts TEXT NOT NULL, ends TEXT NOT NULL,
        supply INTEGER NOT NULL, sale INTEGER NOT NULL, note TEXT NOT NULL,
        PRIMARY KEY(client,sku,starts));
    CREATE TABLE IF NOT EXISTS sd_rates (platform TEXT PRIMARY KEY, bps INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS sd_lines (
        line_id TEXT PRIMARY KEY, day TEXT NOT NULL, payload TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS sd_period ON sd_lines(day,line_id);
    CREATE TABLE IF NOT EXISTS sd_rechecks (
        line_id TEXT NOT NULL REFERENCES sd_lines(line_id), day TEXT NOT NULL,
        source_hash TEXT NOT NULL, order_no TEXT NOT NULL, evidence TEXT NOT NULL,
        actor TEXT NOT NULL, window_end TEXT NOT NULL, observed_at TEXT NOT NULL,
        PRIMARY KEY(line_id,day));
    CREATE TABLE IF NOT EXISTS sd_titles (
        id INTEGER PRIMARY KEY, client TEXT NOT NULL, title TEXT NOT NULL, tax TEXT NOT NULL,
        UNIQUE(client,title,tax));
    CREATE TABLE IF NOT EXISTS sd_changes (
        id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
        payload TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    """)
    sales_adjustments.init(db)
    sales_proofs.init(db)
    sales_batch.init(db)
    sales_pricing.init(db)
    invoice_names.init(db)
    invoice_aliases.init(db)
    invoice_need.init(db)
    incoming_invoice.init(db)


def _denied():
    raise PermissionError('当前账号无此销售工作台权限')


def _rights(who):
    role, name = who['role'], who['name']
    if role not in ('admin', 'finance', 'editor', 'operations', 'viewer', 'sales') or who.get('ad_scoped'):
        _denied()
    edit = role != 'viewer' and (name.casefold() != 'preview' or who.get('unified_admin') is True)
    source = os.getenv('ERP_DEMO', '0') == '0' and (edit or agent_read.allowed(who, False))
    if not source:
        _denied()
    return dict(edit=edit, source=source, finance=edit and can_finance(role))


def _text(data, key, label, required=True, size=120):
    value = data.get(key, '')
    if not isinstance(value, str) or not value.isprintable() or len(value) > size or (required and not value.strip()):
        raise ValueError(f'{label}请填写有效内容，最多 {size} 字')
    return value.strip()


def _num(data, key, label, lower=0, upper=LIMIT, optional=False):
    n = data.get(key)
    if n is None and optional:
        return None
    if type(n) is not int or not lower <= n <= upper:
        raise ValueError(f'{label}超出范围或格式错误')
    return n


def _day(raw):
    if isinstance(raw, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', raw):
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            pass
    raise ValueError('请填写有效日期')


def _period(starts, ends):
    if _day(starts) > _day(ends):
        raise ValueError('结束日期不能早于开始日期')


def _id(data):
    key = data.get('line_id')
    if not isinstance(key, str) or not re.fullmatch('JKY-[0-9a-f]{64}', key):
        raise ValueError('请先选择吉客云商品行')
    return key


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def _sources(ids, *, window=None, orders=()):
    """Check an entire report against one immutable window, even during a file rotation."""
    path = os.getenv('ERP_JKY_ORDERS_FILE')
    if not path or not ids:
        return {}
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        return {}
    try:
        with closing(sqlite3.connect(p.absolute().as_uri() + '?mode=ro&immutable=1', uri=True)) as src:
            src.execute('PRAGMA trusted_schema=OFF')
            src.row_factory = sqlite3.Row
            meta, = src.execute('SELECT * FROM snapshot LIMIT 2').fetchall()
            if not meta or not 0 <= meta['size'] <= snapshot.MAX_LINES or not 0 <= meta['excluded'] <= snapshot.MAX_ORDERS:
                raise ValueError
            snapshot._window(meta['start'], meta['end'], meta['observed_at'])
            if src.execute('SELECT COUNT(*) FROM lines').fetchone()[0] != meta['size']:
                raise ValueError
            columns = snapshot.line_columns(meta['format'])
            freshness = snapshot.coverage_info(src, meta)
            stale = snapshot.is_stale(freshness)
            matches = {}
            for offset in range(0, len(ids), 500):
                batch = ids[offset:offset+500]
                marks = ','.join('?' for _ in batch)
                for result in src.execute(f'SELECT {columns} FROM lines WHERE line_id IN ({marks})', batch):
                    row = snapshot._checked_row(dict(result))
                    if row['line_id'] in matches:
                        raise ValueError
                    matches[row['line_id']] = dict(freshness, row=row, observed_at=meta['observed_at'], stale=stale,
                        signature=snapshot.source_signature(row))
            if window is not None:
                # A changed order can lose its original SKU/line ID. Do not label it archived.
                visible = set()
                for offset in range(0, len(orders), 500):
                    batch = orders[offset:offset+500]
                    marks = ','.join('?' for _ in batch)
                    visible.update(r[0] for r in src.execute(
                        f'SELECT DISTINCT order_no FROM lines WHERE order_no IN ({marks})', batch))
                window.update(freshness, start=meta['start'], end=meta['end'], observed_at=meta['observed_at'],
                              stale=stale, visible=visible)
            return matches
    except (OSError, sqlite3.Error, TypeError, ValueError, OverflowError, IndexError):
        raise ValueError('销售快照异常，请先核实同步状态') from None



def _source(line_id):
    return _sources([line_id]).get(line_id)


def _stale_reason(source, action='需重新同步'):
    reason = {'missing_tail': '销售快照截止日尚未采集', 'invalid': '销售快照采集范围无效'}
    return reason.get(source.get('coverage_state'), '销售快照已超过 24 小时') + '，' + action


def _hold(line, current):
    if line['source']['status'] == '4121' or (current and current['row']['status'] == '4121'):
        return '销售原单取消中，请等待吉客云确认'
    if not current:
        return '原单已超出当前同步窗口或快照缺失，需重新取得原单'
    if not snapshot.source_matches(line['source'],current['row']):
        return ('销售原单有变，现已取消' if current['row']['status'] in VOID else
                '销售原单有变，请核对最新明细')
    if current['stale']:
        return _stale_reason(current)
    return ''


def _statuses(db, lines, rights):
    """Require a current healthy window even for manual, same-day archival checks."""
    originals = [line['source'] for line in lines]
    ids = [r['line_id'] for r in originals]
    orders = list({r['order_no'] for r in originals})
    window, checks, error = {}, {}, ''
    try:
        current = _sources(ids, window=window, orders=orders)
    except ValueError as exc:
        current, error = {}, str(exc)
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    today = trade.today().isoformat()
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset+500]
        marks = ','.join('?' for _ in batch)
        for check in db.execute(f"""SELECT c.* FROM sd_rechecks c WHERE c.line_id IN ({marks})
                    AND c.day=(SELECT MAX(day) FROM sd_rechecks WHERE line_id=c.line_id)""", batch):
            checks[check['line_id']] = dict(check)
    result = {}
    for line in lines:
        row = line['source']
        key = row['line_id']
        live, check = current.get(key), checks.get(key)
        digest = snapshot.source_signature(row)
        closed = not cutoff or row['ordered_at'][:10] <= cutoff[0]
        reason = error or _hold(line, live)
        archived = approved = False
        if window and not live:
            if window['stale']:
                reason = _stale_reason(window)
            elif row['status'] in VOID or row['status'] == '4121' or row['order_no'] in window['visible']:
                reason = '发现取消或同单商品行变化，请先核对原单'
            elif (row['ordered_at'] >= window['start'] or line['observed_at'] >= window['observed_at']
                  or (check and check['window_end'] > window['end'])):
                reason = '当前快照无法确认该行已滚出同步窗口，请核实同步记录'
            else:
                archived = True
                approved = bool(check and check['day'] == today and check['source_hash'] == digest
                                and check['order_no'] == row['order_no'])
                reason = '' if approved else '原单已超出同步窗口，请财务核对原单并登记今日复核凭据'
        result[key] = dict(hold=reason, closed=closed, reviewed_today=approved,
                           reviewable=rights['finance'] and archived and not approved,
                           source_hash=digest if rights['finance'] else None,
                           last_check=({k:check[k] for k in ('day','actor','evidence')}
                                       if rights['finance'] and check else None))
    return result, current, window


def _recheck(db, who, data, rights, today):
    key = _id(data)
    line = _load(db, key)
    if not line or line['source']['line_id'] != key:
        raise ValueError('未找到已登记商品行')
    if _day(data.get('day')) != today or data.get('confirmed') is not True:
        raise ValueError('请按北京时间确认今日核对结果')
    number = _text(data, 'order_no', '原单号')
    if number != line['source']['order_no']:
        raise ValueError('原单号与已登记订单不一致')
    evidence = _text(data, 'evidence', '复核凭据引用', True, 180)
    states, _, window = _statuses(db, [line], rights)
    state = states[key]
    if not state['reviewable']:
        raise ValueError(state['hold'] or '今日已复核或原单仍在同步窗口内')
    if state['source_hash'] != data.get('source_hash'):
        raise ValueError('原单签名不一致，请刷新核实')
    # This is evidence about the original, not a mutation to the sale or a closed month.
    db.execute('INSERT INTO sd_rechecks VALUES(?,?,?,?,?,?,?,?)',
               (key, today, state['source_hash'], number, evidence, who['name'],
                window['end'], window['observed_at']))


def _project(line, state, rights):
    # Mutate the response copy only. Do not discard historical evidence.
    line.update(state)
    line['invoice_need'] = invoice_need.value(line)
    invoice = line['invoice']
    totals = _totals(line)
    if not rights['finance']:
        if line.get('receivable'):
            line['receivable']={'bill':line['receivable']['bill']}
        line['invoice'] = None
        line.pop('name_map', None)
        line.pop('incoming_invoice', None)
        line.pop('price_check', None)
        line.pop('cost_check', None)
        line.pop('invoice_kind', None)
        line.pop('invoice_history', None)
        if line.get('attribution'):
            line['attribution'].pop('evidence', None)
        return totals
    line['invoice_qty'] = _invoice_qty(line, totals)
    line['invoice_kind'] = line.get('invoice_kind', '') or (invoice or {}).get('kind', '')
    if not invoice:
        request = line.get('invoice_request') or {}
        if invoice_requests.pending(line):
            line['invoice_status'] = ('需复核' if state['hold'] or state['closed'] or
                                      invoice_requests.problem(line, totals) else '待审核')
        elif line['invoice_need']=='none':
            line['invoice_status'] = '无需开票'
        elif request.get('status') == 'returned':
            line['invoice_status'] = '已退回'
        else:
            line['invoice_status'] = '待申请' if line['invoice_kind'] else '未选票种'
    else:
        if invoice.get('issued'):
            invoice['effective'] = invoice_corrections.effective(invoice)
            invoice['reversed'] = invoice_corrections.reversed_in_full(invoice)
        invoice['flags'] = _invoice_flags(line, totals)
        if line['hold']:
            invoice['flags'].append(line['hold'])
        elif not (invoice.get('issued') or invoice.get('handoff') or invoice.get('withdrawn')):
            # This is a transient projection. Do not change the ledger's hold,
            # which would also block independent receivables and corrections.
            platform_issue = invoice_need.platform_hold(line)
            if platform_issue:
                line['platform_invoice_hold'] = platform_issue
                invoice['flags'].append(platform_issue)
        invoice['review'] = bool(invoice['flags'])
        if invoice.get('reversed') and not line['hold'] and not totals['pending'] and totals['net']:
            line['invoice_status'] = '冲销后待重开'
        elif invoice['review']:
            line['invoice_status'] = '需复核'
        elif not invoice.get('issued'):
            line['invoice_status'] = '已交接待回票' if invoice.get('handoff') else '待核对销项票'
        elif invoice.get('credits'):
            line['invoice_status'] = '已全额冲销' if invoice['reversed'] else '已核红字差额'
        else:
            name_diff = (line.get('incoming_invoice') and
                         invoice.get('incoming') != line['source']['goods_name'])
            line['invoice_status'] = '已核差异' if name_diff or invoice.get('in_diff_confirmed') or invoice.get('in_face') else '三方一致'
    return totals


def _rule(db, data):
    client, sku = _text(data, 'client', '客户'), _text(data, 'sku', 'SKU')
    starts, ends = data.get('starts', ''), data.get('ends', '')
    if starts != '' or ends != '':
        _period(starts, ends)
        finance_control.ensure_open_day(db, starts)
        if db.execute("""SELECT 1 FROM sd_rules WHERE client=? AND sku=? AND starts!=''
                       AND starts!=? AND ends>=? AND starts<=?""", (client, sku, starts, starts, ends)).fetchone():
            raise ValueError('该客户与 SKU 的活动档期重叠，请调整日期')
    args = (client, sku, starts, ends, _num(data, 'supply', '供货单价'), _num(data, 'sale', '对下销售单价'),
            _text(data, 'note', '备注', False, 200))
    db.execute("""INSERT INTO sd_rules VALUES(?,?,?,?,?,?,?) ON CONFLICT(client,sku,starts) DO UPDATE
                  SET ends=excluded.ends, supply=excluded.supply, sale=excluded.sale, note=excluded.note""", args)


def _match(db, client, sku, day):
    row = db.execute("""SELECT * FROM sd_rules WHERE client=? AND sku=? AND
                      (starts='' OR ? BETWEEN starts AND ends) ORDER BY starts DESC LIMIT 1""",
                     (client, sku, day)).fetchone()
    return dict(row) if row else None


def _load(db, line_id):
    stored = db.execute(f'SELECT payload FROM ({sales_adjustments.effective_sql()}) WHERE line_id=?', (line_id,)).fetchone()
    return json.loads(stored[0]) if stored else None


def _save_line(db, data, current, rights, *, actor, batch_source=None):
    """Freeze confirmed price, mapped SKU, fee and the original snapshot for historical reports."""
    new = current is None
    if not new:
        if current.get('incoming_invoice'):
            raise ValueError('此行已登记进项发票，不能再改价或更换商品')
        if sales_proofs.assignments(db,[current]):
            raise ValueError('已提交或核准人工归团，请先核实归属后再调整核价')
        row = current['source']
        newest = _source(row['line_id'])
        if newest and not snapshot.source_matches(row,newest['row']):
            raise ValueError('原单已有更新，请先核对销售快照，暂不可改价')
        reason = _hold(current, newest)
        if reason:
            raise ValueError(reason)
        if invoice_requests.pending(current):
            raise ValueError('本行开票需求待审核，请先由财务退回再改价')
        if (current['tickets'] or current['invoice'] or current.get('receivable')
                or any(i.get('issued') for i in current.get('invoice_history', []))):
            raise ValueError('此行已有售后、应收或开票申请，不能再改价')
    else:
        if not rights['source']:
            _denied()
        latest = batch_source if batch_source is not None else _source(_id(data))
        if not latest or latest['signature'] != data.get('signature'):
            raise ValueError('订单已经更新或超出快照，请刷新后重新核实')
        if 'prefill_signature' in data:
            hint = sales_batch.suggestions(db,[latest['row']]).get(latest['row']['line_id'])
            if not hint or data['prefill_signature'] != hint['signature']:
                raise ValueError('吉客云预填资料已变化，请刷新后重新核实')
        if latest['stale'] and data.get('stale_ok') is not True:
            raise ValueError(_stale_reason(latest, '请先确认原单'))
        row = latest['row']
        current = dict(source=row, observed_at=latest['observed_at'], tickets=[], invoice=None)
    if row['status'] == '4121':
        raise ValueError('该行取消中，不能登记为销售')
    if row['status'] in VOID:
        raise ValueError('该行已取消，不能登记为销售')
    client = _text(data, 'client', '客户')
    sku = _text(data, 'sku', 'SKU')
    platform = _text(data, 'platform', '销售平台')
    day = row['ordered_at'][:10]
    finance_control.ensure_open_day(db, day)
    match = _match(db, client, sku, day)
    source = '单行手填'
    supply, sale = _num(data, 'supply', '供货单价'), _num(data, 'sale', '对下销售单价')
    if match and (match['supply'], match['sale']) == (supply, sale):
        source = ('活动价 ' + match['starts'] + ' 至 ' + match['ends']) if match['starts'] else '基础价'
    note = _text(data, 'note', '备注', False, 200)
    costs = {k: _num(data, k, '费用', optional=True) for k in COSTS}
    brand = _text(data, 'brand', '品牌')
    if current.get('name_map') and (client,brand,sku)!=(current['client'],current['brand'],current['sku']):
        raise ValueError('请先解除本行四方品名映射，再调整客户、品牌或 SKU')
    if current.get('attribution') and any(current.get(k) != v for k,v in
            [('client',client),('sku',sku),('brand',brand),('platform',platform)]):
        raise ValueError('请先清空原销售归属，再更改客户、货号、品牌或平台')
    if not rights['finance'] and (data.get('apply_costs') or data.get('confirm_variance')):
        _denied()
    if not rights['finance'] and new:
        if (sku != row['sku'] or not match or source == '单行手填'
                or any(v is not None for v in costs.values()) or latest['stale']):
            _denied()
    elif not rights['finance']:
        # Staff may annotate an approved line, never reprice or move it between subjects.
        changes = dict(client=client, brand=brand, sku=sku, platform=platform,
                       supply=supply, sale=sale, **costs)
        if any(current.get(k) != v for k, v in changes.items()):
            _denied()
        current['note'] = note
        return current
    if (sku != row['sku'] or (match and source == '单行手填')) and not note:
        raise ValueError('修正 SKU 或覆盖已有价格时请备注原因')
    if max(supply, sale) * row['qty'] > LIMIT:
        raise ValueError('单行金额超限')
    rate = db.execute('SELECT bps FROM sd_rates WHERE platform=?', (platform,)).fetchone()
    bps = rate[0] if rate else None
    if platform == current.get('platform') and current.get('bps') is not None:
        bps = current['bps']
    if (client, sku, supply, sale) == tuple(current.get(k) for k in ('client','sku','supply','sale')):
        source = current['price_source']
    review = invoice_need.check_pricing(db, row, data, client, sku, sale, note,
                                        rights['finance'] and batch_source is None)
    relationship_changed = (current.get('distribution_review') or {}).get('token') != (review or {}).get('token')
    if not new and relationship_changed:
        current['reselect_title'] = True
    if (client, sku) != (current.get('client'), current.get('sku')) or relationship_changed:
        # Even an explicit exemption belongs to this customer and product only.
        current.pop('invoice_need', None)
        current.pop('invoice_kind', None)
        current.pop('invoice_request', None)
    values = dict(client=client, brand=brand, sku=sku, platform=platform, bps=bps,
                  supply=supply, sale=sale, price_source=source, note=note)
    sales_pricing.apply(db, data, current, rights, values, match, costs, actor, batch_source is not None)
    if not match and source=='单行手填' and (current.get('price_check') or {}).get('contract'):
        contract = current['price_check']['contract']
        if (contract['supply'],contract['sale'])==(supply,sale):
            values['price_source'] = '合同价'
    if not new:
        sales_pricing.record_change(db,current,values,actor)
    if review:
        current['distribution_review'] = review
    else:
        current.pop('distribution_review', None)
    current.update(**values, **costs)
    if new:
        sales_batch.verify_assignment(db,current,latest)
        invoice_need.bind(db,current)
    return current


def _ticket(data, line, today):
    kind = data.get('kind')
    if kind not in RETURNS:
        raise ValueError('售后类型无效')
    old = line['tickets']
    n = _num(data, 'ticket', '工单号', 0, len(old))
    if n and old[n-1]['state'] != '处理中':
        raise ValueError('只能更新处理中的售后工单')
    stage = data.get('state')
    if stage not in ('处理中', '已确认', '已取消') or (not n and stage == '已取消'):
        raise ValueError('请确认售后状态')
    day = _day(data.get('day'))
    if not line['source']['ordered_at'][:10] <= day <= today:
        raise ValueError('售后日期应在下单日与今天之间')
    qty = _num(data, 'qty', '涉及件数', 1, line['source']['qty'])
    refund = _num(data, 'refund', '售后退款金额')
    if kind == '换货' and refund:
        raise ValueError('换货不直接退款，请单独登记退款')
    carrier = _text(data, 'carrier', '物流公司', False, 50)
    tracking = _text(data, 'tracking', '物流单号', False, 80)
    replacement = _text(data, 'replacement', '换出单号', False, 80)
    if kind != '仅退款' and stage == '已确认' and (not carrier or not tracking or (kind == '换货' and not replacement)):
        raise ValueError('确认前请补齐退回或拦截物流，换货还需换出单号')
    ref = _text(data, 'reference', '售后凭据号', False, 80)
    ticket = dict(kind=kind, state=stage, day=day, qty=qty, refund=refund, carrier=carrier, reference=ref,
                  tracking=tracking, replacement=replacement, note=_text(data, 'note', '售后说明', True, 200))
    if n:
        old[n-1] = ticket
    else:
        old.append(ticket)
    effective = [t for t in old if t['state'] != '已取消']
    if sum(t['qty'] for t in effective if t['kind'] != '仅退款') > line['source']['qty']:
        raise ValueError('累计涉及实物件数超出原单')
    if sum(t['refund'] for t in effective) > line['sale'] * line['source']['qty']:
        raise ValueError('累计退款超出对下销售总额')
    def norm(text):
        return ''.join(unicodedata.normalize('NFKC', text).casefold().split())
    if stage != '已取消':
        for other in effective:
            if other is ticket:
                continue
            if (ref and norm(other.get('reference','')) == norm(ref)) or (
                    tracking and norm(other['tracking']) == norm(tracking)):
                raise ValueError('本行已有相同售后凭据或物流单号，请更新原工单')
            if (not ref and kind == '仅退款' and other['kind'] == kind
                    and other['refund'] == refund and other['qty'] == qty):
                raise ValueError('已有同额同件数的仅退款工单，确属另一笔请补充唯一售后凭据号')
        if line['invoice']:
            line['invoice']['review'] = True


def _totals(line):
    qty = line['source']['qty']
    committed = [t for t in line['tickets'] if t['state'] == '已确认']
    gross = qty * line['sale']
    refund = sum(t['refund'] for t in committed)
    net = gross - refund
    fee = (gross * line['bps'] + 5000)//10000 if line['bps'] is not None else None
    supply = qty * line['supply']
    costs = [line[k] for k in COSTS] + [fee]
    return dict(gross=gross, refund=refund, net=net, supply_total=supply, fee=fee,
                pending=sum(t['state'] == '处理中' for t in line['tickets']),
                in_qty=sum(t['qty'] for t in committed if t['kind'] != '仅退款'),
                out_qty=sum(t['qty'] for t in committed if t['kind'] == '换货'),
                margin=None if None in costs or any(t['state'] != '已取消' for t in line['tickets'])
                else gross-supply-sum(costs))


def _invoice_qty(line, totals):
    # Returns and interceptions remove goods. Exchanges put them back, refunds alone do not.
    return line['source']['qty'] - totals['in_qty'] + totals['out_qty']


def _invoice_number(data, key, label):
    number = _text(data, key, label, size=64)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_/-]{0,63}', number):
        raise ValueError(f'{label}格式不符，请核对票号')
    return number


def _check_application(data, line, totals, title, *, face=None):
    kind = data.get('kind')
    if kind not in INVOICE_KINDS or title.get('client') != line['client'] or not title.get('title'):
        raise ValueError('请选择该客户的发票抬头和票种')
    if kind == '专票' and not title.get('tax'):
        raise ValueError('专票需填写企业税号')
    if line['source']['status'] != '9090':
        raise ValueError('订单未确认完成，暂不能申请开票')
    if totals['pending']:
        raise ValueError('请先处理未完成售后')
    locked = line.get('invoice_kind') or (line.get('invoice') or {}).get('kind')
    if locked and locked != kind:
        raise ValueError('票种与销售对账单不一致，请核对')
    amount = _num(data, 'amount', '开票金额', 1)
    if amount != totals['net']:
        raise ValueError('申请金额应与本行退款后净额一致')
    out_qty = _num(data, 'out_qty', '销票申请数量', 1, 999999999)
    if out_qty != _invoice_qty(line, totals):
        raise ValueError('销票申请数量应与本行售后净件数一致')
    name = _text(data, 'name', '开票品名')
    invoice_aliases.verify(line, _text(data, 'incoming', '上游发票品名'), name)
    inbound = incoming_invoice.detail(data, line, totals, face)
    incoming_invoice.check_application(line, inbound)
    return dict(title=title, kind=kind, amount=amount, name=name, out_qty=out_qty, **inbound,
                note=_text(data, 'note', '开票备注', False, 200))


def _check_issued(data, invoice):
    number = _invoice_number(data, 'out_no', '销票号码')
    if number.casefold() == invoice['in_no'].casefold():
        raise ValueError('进票号码和销票号码相同，请核对')
    if data.get('confirmed') is not True:
        raise ValueError('请核对实际销项票并确认')
    if _num(data, 'title_id', '发票抬头', 1) != invoice['title']['id']:
        raise ValueError('实际销票抬头与申请不一致')
    if data.get('kind') != invoice['kind']:
        raise ValueError('实际销票票种与申请不一致')
    if _text(data, 'name', '实际销票品名') != invoice['name']:
        raise ValueError('实际销票品名与台账不一致')
    if _num(data, 'qty', '实际销票数量', 1, 999999999) != invoice['out_qty']:
        raise ValueError('实际销票数量与售后净件数不一致')
    if _num(data, 'amount', '实际销票金额', 1) != invoice['amount']:
        raise ValueError('实际销票金额与退款后净额不一致')
    return dict(out_no=number, title_id=data['title_id'], kind=data['kind'], name=invoice['name'],
                qty=data['qty'], amount=data['amount'], confirmed=True)


def _invoice_flags(line, totals):
    """Recheck against today's ledger. Legacy requests never count as issued invoices."""
    inv = line['invoice']
    flags = list(inv.get('flags', []))
    if inv.get('review'):
        flags.append('售后已变化，请复核开票明细')
    if not inv.get('in_no') or inv.get('out_qty') is None:
        flags.append('历史申请缺进票号码或销票数量，请补齐后重新申请')
        return flags
    try:
        baseline = totals
        if inv.get('credits'):
            invoice_corrections.verify_net(line, inv, totals)
            baseline = dict(totals, net=inv['amount'], in_qty=line['source']['qty']-inv['out_qty'], out_qty=0)
        checked = _check_application(inv, line, baseline, inv['title'], face=inv.get('in_face'))
        _num(checked['title'], 'id', '发票抬头', 1)
        if inv.get('in_face') and not invoice_totals.face_supplier_matches(line, inv['in_face']):
            flags.append('整票抵差缺少同一供应商的确认依据，需重新核对')
        if checked['in_diff_confirmed']:
            _text(inv, 'actor', '差异确认人')
            _day(inv.get('day'))
        if inv.get('issued') is not None:
            issued = inv['issued']
            _check_issued(issued, checked)
            _text(issued, 'actor', '销票登记人')
            _day(issued.get('day'))
    except ValueError as exc:
        flags.append(str(exc))
    except (KeyError, AttributeError, TypeError):
        flags.append('开票记录不完整，请复核')
    return flags


def _check_invoice_group(db, invoice, number):
    """One sales invoice can cover several lines, but only under the same header."""
    for other in invoice_corrections.matching(db, number):
        for prior in invoice_corrections.records(other):
            if prior.get('in_no', '').upper() == number.upper():
                raise ValueError('该号码已用作进项票，请核对销项票号')
            if not prior.get('issued'):
                continue
            if any(c['credit_no'].upper() == number.upper() for c in prior.get('credits', [])):
                raise ValueError('该号码已用作红字发票')
            issued = prior['issued']
            if issued['out_no'].upper() != number.upper():
                continue
            if prior.get('credits'):
                raise ValueError('已冲减的销项票号不可再用，请核对新票号')
            if (other['client'] != invoice['title']['client'] or prior.get('title') != invoice['title']
                    or issued.get('title_id') != invoice['title']['id'] or issued.get('kind') != invoice['kind']):
                raise ValueError('该销票号码已用于其他客户、抬头或票种，请核对整张发票')


def _invoice(db, action, data, line, actor, today, *, face=None, live=None, inventory=None):
    inv = line['invoice']
    invoice_need.guard(line, action)
    if action in ('invoice','invoice_handoff','invoice_issued') or (action == 'invoice_kind' and data.get('kind')):
        invoice_need.require_current(db, line)
    invoice_totals.check_face_action(db, action, line)
    if action in invoice_corrections.ACTIONS:
        return invoice_corrections.transition(db, action, line, data, actor, today)
    if action == 'invoice_kind':
        if invoice_requests.pending(line):
            raise ValueError('销售申请待审核，变更票种请先退回')
        if inv:
            raise ValueError('已有开票申请，票种已锁定')
        if data.get('kind') not in (*INVOICE_KINDS, ''):
            raise ValueError('请选择普票或专票')
        line['invoice_kind'] = data['kind']
        return
    reissue = action == 'invoice' and invoice_corrections.reversed_in_full(inv)
    if inv and inv.get('issued') is not None and not reissue:
        raise ValueError('已登记实际销项票，不能重复登记或覆盖原申请')
    if action == 'invoice' and inv and inv.get('handoff') and not reissue:
        raise ValueError('请先核实外部未开票并撤回原交接申请')
    totals = _totals(line)
    if action == 'invoice_issued' and (not inv or _invoice_flags(line, totals)):
        raise ValueError('请先完成并复核有效的开票申请')
    if action == 'invoice_issued' and not inv.get('handoff'):
        raise ValueError('请先登记财务交接，再回录下游实票')
    if action == 'invoice' and inv and not _invoice_flags(line, totals):
        raise ValueError('本行已有开票申请，避免重复申报')
    title = db.execute('SELECT * FROM sd_titles WHERE client=? AND id=?',
                       (line['client'], _num(data, 'title_id', '发票抬头', 1))).fetchone()
    if not title:
        raise ValueError('请选择该客户的发票抬头')
    if action == 'invoice_issued':
        if dict(title) != inv['title']:
            raise ValueError('实际销票抬头或税号与申请不一致')
        issued = _check_issued(data, inv)
        invoice_corrections.check_incoming(db, inv['in_no'])
        _check_invoice_group(db, inv, issued['out_no'])
        inv['issued'] = dict(issued, actor=actor, day=today)
    else:
        mapped = line.get('name_map')
        if mapped:
            stock = inventory or invoice_aliases.Inventory(invoice_names._products())
            invoice_aliases.check_product(stock,(live or {}).get('row') or line['source'],line['sku'],mapped['product'])
        if inv and inv.get('in_face'):
            # Reissuing an outgoing invoice must preserve the original incoming evidence.
            if not reissue:
                raise ValueError('请先撤回同票明细，再整票复核')
            data = dict(data)
            for field in ('in_no','incoming','in_amount','in_qty','receipt_qty','receipt_ref',
                          'in_diff_confirmed','in_diff_reason'):
                if field in data and data[field] != inv.get(field):
                    raise ValueError('重开销票须沿用已核对的整票进项资料')
                if field in inv:
                    data[field] = inv[field]
            face = inv['in_face']
        checked = _check_application(data, line, totals, dict(title), face=face)
        if not (inv and inv.get('in_face')):
            invoice_totals.ensure_unsealed(db, checked['in_no'], face, line=line)
        if mapped:
            checked['name_map'] = mapped
        invoice_requests.approve(line, checked, totals)
        line.pop('reselect_title', None)
        invoice_corrections.check_incoming(db, checked['in_no'])
        if inv:
            line.setdefault('invoice_history', []).append(inv)
        line['invoice_kind'] = checked['kind']
        line['invoice'] = dict(checked, flags=[], review=False, issued=None, actor=actor, day=today)
        incoming_invoice.remove_draft(db, line['source'])


def _report_matches(line, q, finance=True):
    row = line['source']
    if isinstance(q,tuple):
        return snapshot.matches_pair(row,q)
    if finance and q.startswith('销项票号='):
        return any(q[5:] == record['issued']['out_no'].casefold()
                   for record in invoice_corrections.issued_records(line))
    if finance and q and any(q in record['issued']['out_no'].casefold()
                             for record in invoice_corrections.issued_records(line)):
        return True
    receipt = line.get('incoming_invoice') if finance else None
    if q and receipt and any(q in receipt[k].casefold() for k in ('supplier', 'incoming', 'in_no')):
        return True
    m = line.get('name_map') if finance else None
    if q and m and any(q in v.casefold() for v in (m['incoming'],m['ledger'],m['outgoing'],m['supplier'],m['product']['name'])):
        return True
    return not q or any(q in v.casefold() for v in (line['client'], line['brand'],
                         line['platform'], line['sku'], row['order_no'], row.get('web_order_no',''), row['goods_name']))


def _period_summary(db, data, rights):
    """One original-order snapshot for all matched batches. No invoice or client details."""
    start, end = data.get('start'), data.get('end')
    _period(start, end)
    q = snapshot.search_query(data.get('q',''))
    lines = []
    sql = 'SELECT payload FROM sd_lines WHERE day BETWEEN ? AND ?'
    for record in db.execute(sql, (start, end)):
        line = json.loads(record[0])
        if not _report_matches(line, q, rights['finance']):
            continue
        if len(lines) >= REPORT_MAX:
            raise ValueError('全期汇总最多 20,000 行，请缩小日期范围或补充关键词')
        totals = _totals(line)
        lines.append(dict(source=line['source'], observed_at=line['observed_at'],
                          totals={k:totals[k] for k in ('gross','refund','net','supply_total')}))
    states, _, _ = _statuses(db, lines, rights)
    sums = dict(gross=0, refund=0, net=0, supply_total=0)
    included = 0
    for line in lines:
        if states[line['source']['line_id']]['hold']:
            continue
        included += 1
        for key, value in line['totals'].items():
            sums[key] += value
            if abs(sums[key]) > 2**53-1:
                raise ValueError('金额合计过大，请缩小日期范围')
    return dict(matched=len(lines), held=len(lines)-included, included=included,
                summary=sums if included else None)


def _report_check(rows):
    """Catch cancellations, monthly closes and payments not tracked by sd_changes."""
    facts = [[r['source']['line_id'], r['hold'], r['closed'], r['reviewed_today'],
              r.get('collection')] for r in rows]
    return hashlib.sha256(_json(facts).encode()).hexdigest()


def _read_report(db, data, rights, who, *, all_batches=False):
    start, end = data.get('start'), data.get('end')
    _period(start, end)
    q = snapshot.search_query(data.get('q',''))
    rows = []
    segment = trade.integer(data.get('segment',0),'对账批次',0,1_000_000)
    if all_batches and not rights['finance']:
        _denied()
    size = REPORT_MAX if all_batches else REPORT_BATCH
    offset, matched = 0 if all_batches else segment * size, 0
    summary = {k: 0 for k in ('gross', 'supply_total', 'refund', 'net', 'pending', 'in_qty', 'out_qty',
                              'freight', 'packing', 'other', 'fee')}
    sql = 'SELECT payload FROM sd_lines WHERE day BETWEEN ? AND ? ORDER BY day DESC,line_id'
    if not q:
        matched = db.execute('SELECT COUNT(*) FROM sd_lines WHERE day BETWEEN ? AND ?', (start,end)).fetchone()[0]
        if all_batches and matched > REPORT_MAX:
            raise ValueError('全期对账单最多 20,000 行，请缩小日期范围或补充关键词')
        rows = [json.loads(r[0]) for r in db.execute(sql+' LIMIT ? OFFSET ?', (start,end,size,offset))]
    else:
        for record in db.execute(sql,(start,end)):
            line = json.loads(record[0])
            if not _report_matches(line, q, rights['finance']):
                continue
            if all_batches and matched >= REPORT_MAX:
                raise ValueError('全期对账单最多 20,000 行，请缩小日期范围或补充关键词')
            if offset <= matched < offset + size:
                rows.append(line)
            matched += 1
    if segment and segment * REPORT_BATCH >= matched:
        raise ValueError('对账批次已变化，请重新核对期间')
    states, _, _ = _statuses(db, rows, rights)
    held = 0
    for line in rows:
        totals = _project(line, states[line['source']['line_id']], rights)
        line.pop('distribution_review', None)
        line.update(totals)
        if line['hold']:
            held += 1
            continue
        for k, amount in summary.items():
            value = line[k] if k in COSTS else totals[k]
            summary[k] = None if amount is None or value is None else amount + value
            if summary[k] is not None and abs(summary[k]) > 2**53-1:
                raise ValueError('金额合计过大，请缩小日期范围')
    sales_receivables.report_rows(db,rows,who)
    sales_proofs.counts(db,rows)
    # Keep the closed period's prices, quantities and sales totals intact.
    adjusted = {r[0] for r in db.execute("SELECT DISTINCT line_id FROM sd_adjustments WHERE state!='rejected'")}
    for line in rows:
        if line['source']['line_id'] in adjusted:
            line['has_adjustment'] = True
    first = segment * REPORT_BATCH if all_batches else 0
    return dict(rows=rows, held=held, matched=matched, segment=segment, batch_size=size,
                page_check=_report_check(rows[first:first+REPORT_BATCH]) if rights['finance'] else None,
                summary=summary if len(rows) > held else {},
                invoice_groups=invoice_totals.summary(db,rows,rights))


_ALLOWED = {
    'incoming_invoice': incoming_invoice.FIELDS,
    'incoming_draft': incoming_invoice.DRAFT_FIELDS,
    'incoming_draft_clear': incoming_invoice.DRAFT_KEY,
    'invoice_need': {'line_id','invoice_need','invoice_token'},
    'distribution_rebind': {'line_id','review_key','confirmed','reason'},
    **invoice_requests.ACTIONS,
    'invoice_batch': {'entries'},
    'invoice_handoff_batch': {'entries'},
    'invoice_issued_batch': {'entries'},
    'attribution': {'line_id','owner','spend','evidence'},
    **sales_proofs.ACTIONS,
    **price_flow.ACTIONS,
    **sales_batch.ACTIONS,
    **source_calibration.ACTIONS,
    **sales_groups.ACTIONS,
    **sales_pricing.ACTIONS,
    'retail': sku_price.FIELDS,
    'invoice_total': invoice_totals.FIELDS,
    'receivable': sales_receivables.FIELDS,
    'receipt_return': sales_receivables.RETURN_FIELDS,
    'recheck': {'line_id', 'source_hash', 'order_no', 'day', 'evidence', 'confirmed'},
    'rate': {'platform', 'bps'},
    'rule': {'client', 'sku', 'starts', 'ends', 'supply', 'sale', 'note'},
    'line': {'line_id', 'client', 'sku', 'supply', 'sale', 'note', 'brand', 'platform', 'signature',
             'prefill_signature', 'stale_ok', 'distribution_token', 'confirm_distribution', *COSTS, *sales_pricing.LINE_FIELDS},
    'title': {'line_id', 'title', 'tax'},
    'after': {'line_id', 'kind', 'state', 'ticket', 'day', 'qty', 'refund', 'carrier', 'tracking', 'replacement', 'reference', 'note'},
    'adjustment_decide': sales_adjustments.DECISION,
    'alias_review': {'line_id','product','supplier','incoming','ledger','outgoing','reason','confirmed'},
    'alias_remove': {'line_id','confirmed'},
    'invoice_kind': {'line_id', 'kind'},
    'invoice': {'line_id', 'kind', 'title_id', 'name', 'amount', 'out_qty', 'incoming', 'in_qty',
                'in_amount', 'in_no', 'in_diff_reason', 'in_diff_confirmed', 'receipt_qty', 'receipt_ref', 'note'},
    **invoice_corrections.ACTIONS,
    'invoice_issued': {'line_id', 'out_no', 'kind', 'title_id', 'name', 'qty', 'amount', 'confirmed'},
}

_ALLOWED['adjustment_submit'] = _ALLOWED['after']


@invoice_need.distribution_scope
def handle(db, who, method, data):
    who = dict(who)
    rights = _rights(who)
    if data.get('pricing') and not rights['finance']:
        _denied()
    if (data.get('review') or data.get('pricing')=='review') and (method!='GET' or data.get('view')!='source'):
        raise ValueError('待核对筛选仅适用于订单明细')
    if (method=='GET' and data.get('view') in ('my_clients','my_quotes','repurchase')) or (data.get('view') if method=='GET' else data.get('action'))=='sales_follow':
        from qa import sales_follow
        return sales_follow.handle(db,who,method,data)
    if (data.get('view') if method=='GET' else data.get('action')) in ('my_products','crosscheck'):
        from qa import sales_catalog
        result=sales_catalog.handle(db,who,method,data)
        if method=='GET' and data.get('view')=='crosscheck' and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance':
            from qa import distribution
            distribution.decorate(db,who,result,'crosscheck')
        return result
    limited = who['role'] == 'sales'
    if limited:
        if method == 'GET':
            if data.get('view') not in sales_workspace.SALES_READS:
                _denied()
        elif method == 'POST':
            if data.get('action') not in sales_workspace.SALES_WRITES:
                _denied()
            if data['action']=='after' and data.get('state') not in ('处理中','已取消'):
                _denied()
        else:
            _denied()
    scope = sales_scope.for_user(db,who,orders=data.get('view')!='performance')
    if limited and (method=='POST' or data['view'] not in ('source','orders_excel','performance')):
        with sales_scope.checked_lines(db,scope,method,data):
            if (method=='GET' and data['view']=='order_notes') or (method=='POST' and data['action']=='order_note'):
                import order_notes
                return order_notes.handle(db,who,method,data)
            return _handle(db,who,method,data,rights,scope)
    return _handle(db,who,method,data,rights,scope)


def _handle(db,who,method,data,rights,scope):
    limited = scope is not None
    version = db.execute('SELECT COALESCE(MAX(id),0) FROM sd_changes').fetchone()[0]
    if method == 'GET':
        view = data.get('view', 'rules')
        out = dict(rights=rights, version=version)
        if view == 'name_alignment':
            if not rights['finance'] or limited:
                _denied()
            import name_queue
            out['snapshot'] = name_queue.read(db, data)
        elif view == 'performance':
            if not rights['edit']:
                _denied()
            import sales_performance
            out.update(sales_performance.read(db,data,scope=scope))
        elif view == 'maintenance':
            if not rights['finance']:
                _denied()
            out.update(sales_workspace.read(db,data,who=who))
        elif view == 'orders_excel':
            if not rights['edit']:
                _denied()
            out.update(sales_workspace.orders_excel(db,data,version,scope=scope))
        elif limited and view == 'line':
            out.update(sales_workspace.sales_line(db,data,rights,scope))
        elif view == 'price_groups':
            if not rights['finance'] or limited:
                _denied()
            out.update(sales_groups.preview(db, data))
        elif view == 'batch':
            if not rights['finance']:
                _denied()
            summary_only = data.get('summary') == '1'
            batch = sales_batch.read(db, data, summary_only=summary_only, admin=who['role']=='admin' and not who.get('ad_scoped'))
            if summary_only:
                page = batch['snapshot']
                out.update(state=page['state'], total=page['total'], limit=page['limit'],
                           ids=[r['line_id'] for r in page['rows'] if not r['block']])
            else:
                out.update(batch)
        elif view == 'retail':
            if not rights['finance']:
                _denied()
            out.update(sku_price.read(db,data))
            price_flow.attach(db,out,who)
        elif view == 'source':
            if not rights['source']:
                _denied()
            out['snapshot'] = snapshot.page(os.getenv('ERP_JKY_ORDERS_FILE'), q=data.get('q', ''),
                                            offset=data.get('offset', 0), until=data.get('until'),
                                            client=data.get('client',''), ledger=db, scope=scope,
                                            pricing=data.get('pricing',''), review=data.get('review',''), audit=data.get('audit'))
            rows = out['snapshot']['rows']
            if source_calibration.enabled():
                import jky_goods_brand
                jky_goods_brand.decorate(rows)
                source_calibration.list_costs(db,who,rows)
            issues = {}
            if rights['finance'] and out['snapshot']['state']=='ready':
                hints = sales_batch.suggestions(db,rows)
                for row in rows:
                    if row['line_id'] in hints:
                        row['suggestion'] = hints[row['line_id']]
                        issues[row['line_id']] = row['suggestion']['review_issues']
            if out['snapshot']['state']=='ready' and (not rights['finance'] or data.get('review')):
                issues = sales_batch.raw_issues(db, rows)
            for row in rows:
                row['review_issues'] = issues.get(row['line_id'],[])
        elif view == 'adjustments':
            if not rights['edit']:
                _denied()
            out.update(sales_adjustments.read(db,data,who,rights))
        elif view == 'invoice_meta':
            import invoice_meta
            meta = invoice_meta.read(db,who,rights,data)
            out.update(sales_workspace.safe_meta(meta) if limited else meta)
            items = out['items'] + out['unpriced']
            sources = _sources([i['line_id'] for i in items]) if items else {}
            for item in items:
                live = sources.get(item['line_id'])
                if live:
                    item['display'] = sales_workspace.label(db,live['row'])
        elif view in ('invoice_pool','invoice_summary'):
            if not rights['finance']:
                _denied()
            out.update(invoice_requests.read(db, data, rights))
        elif view == 'invoice_preflight':
            import invoice_provider
            out.update(invoice_provider.preflight(db, data, rights))
        elif view == 'invoice_excel':
            if not rights['finance']:
                _denied()
            import invoice_export
            out.update(invoice_export.build(db,data,rights))
        elif view == 'period_excel':
            if not rights['finance']:
                _denied()
            import invoice_export
            report = _read_report(db, data, rights, who, all_batches=True)
            out.update(invoice_export.statement(db, data, report))
        elif view == 'period_summary':
            if not rights['edit']:
                _denied()
            out.update(_period_summary(db, data, rights))
        elif view == 'report':
            if not rights['edit']:
                _denied()
            out.update(_read_report(db, data, rights, who))
            out['filenames'] = sales_workspace.filenames(db)
            for line in out['rows']:
                line['display'] = sales_workspace.label(db,line['source'])
            if rights['finance']:
                out['proof_queue'] = sales_proofs.queue(db)
                clients = {r['client'] for r in out['rows'] if not r.get('hold')}
                out['invoice_titles'] = [dict(t) for t in db.execute(
                    'SELECT id,client,title,tax FROM sd_titles ORDER BY client,id') if t['client'] in clients]
        elif view in ('rules', 'line'):
            if rights['edit']:
                out['rules'] = [dict(r) for r in db.execute('SELECT * FROM sd_rules ORDER BY client,sku,starts DESC')]
                out['rates'] = [dict(r) for r in db.execute('SELECT * FROM sd_rates ORDER BY platform')]
                if rights['finance']:
                    out.update(sales_pricing.read(db))
            if view == 'line':
                key = _id(data)
                stored = _load(db, key)
                has_invoice = bool(stored and stored['invoice'])
                if rights['finance']:
                    out['dual'] = bool(dict(db.execute('SELECT * FROM fin_control WHERE id=1').fetchone()).get('dual'))
                if stored and rights['edit']:
                    states, current, _ = _statuses(db, [stored], rights)
                    out.update(sales_proofs.history(db,key,who,rights))
                    if states[key]['closed']:
                        out['adjustments'] = sales_adjustments.history(db,key,who,rights)
                        out['pending_adjustment'] = any(r['state']=='pending' for r in out['adjustments'])
                        out['adjusted'] = any(r['state']=='approved' for r in out['adjustments'])
                        if rights['finance'] and out['adjusted']:
                            out['follow_up'] = sales_adjustments._unresolved(stored)
                            out['invoice_follow_up'] = not out['pending_adjustment'] and bool(sales_adjustments.invoice_issue(stored))
                            out['invoice_groups'] = invoice_totals.summary(db,[stored],rights)
                    if rights['finance'] and stored.get('incoming_invoice') and 'invoice_groups' not in out:
                        out['invoice_groups'] = invoice_totals.summary(db,[stored],rights)
                    totals = _project(stored, states[key], rights)
                    sales_proofs.counts(db,[stored])
                    live = current.get(key)
                else:
                    live = _source(key)
                if rights['source']:
                    out['live'] = live
                if rights['finance']:
                    if stored:
                        out['price_history'] = sales_pricing.changes(db,key)
                    out.update(incoming_invoice.read_draft(db, live, stored))
                    if not stored and live and not live.get('stale') and not out.get('draft_lock'):
                        out['alias_options'] = invoice_aliases.draft_options(db,live['row'])
                if rights['finance'] and not stored and live and not live.get('stale'):
                    assignment = db.execute(
                        'SELECT client,brand,platform,sku,source_hash FROM sd_reviewed_assignments WHERE line_id=?',
                        (key,)).fetchone()
                    if assignment and snapshot.assignment_matches(live['row'], assignment['source_hash']):
                        out['assignment'] = {k:assignment[k] for k in ('client','brand','platform','sku')}
                    hint = sales_batch.suggestions(db,[live['row']]).get(key)
                    if hint:
                        out['suggestion'] = hint
                if rights['source'] and out['live']:
                    out['checks'] = dict(registered=bool(stored), invoice=has_invoice,
                                         missing_fee=not stored or stored['bps'] is None,
                                         missing_cost=not stored or any(stored[k] is None for k in COSTS))
                if rights['edit']:
                    out['line'] = stored
                    if out['line']:
                        out['totals'] = totals
                        if rights['finance']:
                            if not stored.get('invoice') and not stored.get('closed') and not stored.get('hold'):
                                out['alias_options'] = invoice_aliases.options(db,stored,live)
                            item=sales_receivables._item(stored)
                            out['received']=(sales_receivables._receipts(db,item) if stored.get('receivable')
                                             else sales_receivables.received_preview(db,item))
                            if stored.get('receivable'):
                                out['return_locked']=out['dual']
                                out['cash_receipts']=sales_receivables.receipts(db,item)
                                out['cash_returns']=sales_receivables.return_history(db,item)
                                if stored['receivable']['net'] != totals['net']:
                                    out['adjustment']=sales_receivables.adjustment(stored,totals,out['received'])
                                term=db.execute("SELECT days FROM cd_events WHERE item=? AND days IS NOT NULL ORDER BY id DESC LIMIT 1",(item,)).fetchone()
                                out['term_days']=term[0] if term else None
                            out['titles'] = [dict(t) for t in db.execute(
                                'SELECT * FROM sd_titles WHERE client=? ORDER BY id', (stored['client'],))]
        else:
            raise ValueError('未知查询')
        if view == 'source':
            for row in out['snapshot']['rows']:
                row['invoice_token'] = invoice_need.invoice_token(row, invoice_need.agreement(db, row))
        if view == 'line':
            if out.get('live'):
                raw_row = out['live']['row']
                out['live']['invoice_token'] = invoice_need.invoice_token(raw_row, invoice_need.agreement(db, raw_row))
                if source_calibration.enabled():
                    import jky_goods_brand
                    jky_goods_brand.decorate([out['live']['row']])
            original = (out.get('live') or {}).get('row') or (out.get('line') or {}).get('source')
            if original:
                terms = invoice_need.agreement(db, original)
                out['distribution_hold'] = invoice_need.agreement_block(terms, out.get('line'))
                if out.get('line'):
                    if rights['finance'] and not out['line'].get('closed') and not out['line'].get('hold'):
                        review_key = invoice_need.review_key(db, who, out['line'], out.get('live'), terms)
                        if review_key:
                            out['distribution_rebind'] = review_key
                    out['line'].pop('distribution_review', None)
                out['display'] = sales_workspace.label(db,original)
                out['promo_gift_note'] = sales_pricing.promotional_gift_note(original)
                if rights['finance']:
                    if source_calibration.enabled() and not limited:
                        out['source_calibration'] = source_calibration.project(
                            db,original,admin=who['role']=='admin' and not who.get('ad_scoped'),
                            purchase_flow=True,formal=stored.get('incoming_invoice')
                            if stored and snapshot.source_matches(stored['source'],original) else None)
                    out['review_issues'] = out.get('suggestion',{}).get('review_issues',[])
                    out['variance_issues'] = sales_pricing.source_issues((out.get('line') or {}).get('source') or original)
                elif out.get('live') and not out['live']['stale'] and not out.get('line'):
                    out['review_issues'] = sales_batch.raw_issues(db,[original]).get(original['line_id'],[])
                else:
                    out['review_issues'] = []
        company = os.getenv('ERP_JKY_CUSTOMER_COMPANY_ID')
        if (company and view in ('line','rules','batch') and data.get('summary')!='1'
                and rights['finance'] and who['role'] in ('admin','finance')):
            import jky_financial, staff_modules
            modules = staff_modules.selection(db,who)
            if modules is None or {'sales','finance'}.issubset(modules):
                out['customer_directory'] = jky_financial.customer_directory(os.getenv('ERP_JKY_FINANCE_FILE'),company)
        if view in ('invoice_excel','period_excel'):
            kind = 'invoice' if view == 'invoice_excel' else 'statement'
            suffix = f"_{data['start']}_{data['end']}" + ('_全部批次' if kind=='statement' else '') + '.xlsx'
            out['filename'] = sales_workspace.filename(db,kind,suffix,out['filename'])
        if view in ('source','line') and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance':
            from qa import distribution
            distribution.decorate(db,who,out,view)
        if view == 'line' and out.get('distribution_hold') and not out.get('distribution'):
            out['distribution_lock'] = bool(invoice_need.agreement(db, original))
        return out
    if not rights['edit'] or method != 'POST':
        _denied()
    if data.get('action') == 'tax_arrange':
        import tax_arrange
        return tax_arrange.preview(db, data, rights, version)
    if data.get('action') == 'tax_export':
        import tax_export
        return tax_export.export(db, data, rights, version)
    if data.get('action') == 'bank_check':
        import bank_reconcile
        return bank_reconcile.check(db,who,data,rights,version)
    if data.get('action') in ('price_sheet_preview','price_sheet_template'):
        if not rights['finance']:
            _denied()
        import sales_price_sheet
        result = sales_price_sheet.review(db,data,version)
        if data.get('action')=='price_sheet_template':
            result['filename'] = sales_workspace.filenames(db)['price'] + '.xlsx'
        return result
    if data.get('action') in ('issued_preview','issued_template'):
        if not rights['finance']:
            _denied()
        import invoice_import
        result = invoice_import.issued_preview(data)
        if data['action'] == 'issued_preview':
            import base64, finance_files
            finance_files.record(db, who, 'issued', 'issued.' + data['format'], '',
                                 base64.b64decode(data['content'], validate=True))
        return result
    if data.get('action') in ('names_list','names_match','names_save','names_revoke','names_template','names_sources','names_history'):
        if not rights['finance']:
            _denied()
        return invoice_names.run(db,data,who)
    if _num(data, 'version', '记录版本') != version:
        raise ValueError('版本已变化，请刷新后重新核对')
    action = data.get('action')
    if action == 'maintenance_source_fill':
        if not rights['finance'] or limited:
            _denied()
        return sales_workspace.write_source(db,who,data)
    if action in ('file_labels','product_label'):
        if not rights['finance']:
            _denied()
        return sales_workspace.write(db,who,data)
    if not isinstance(action, str) or action not in _ALLOWED:
        raise ValueError('不支持的操作')
    from_book = action == 'line' and 'price_book_revision' in data
    if from_book:
        if (os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or who['role']!='admin'
                or limited or not rights['finance'] or who.get('ad_scoped')):
            _denied()
        import staff_modules
        if staff_modules.selection(db,who) is not None:
            _denied()
    extra = {'price_book_revision'} if from_book else set()
    if data.keys() - {'action', 'version', '_actor'} - _ALLOWED[action] - extra:
        raise ValueError('表单含额外字段，请刷新后重试')
    today = trade.today().isoformat()
    finance_control.ensure_open_day(db, today)
    if action in source_calibration.ACTIONS:
        return source_calibration.write(db,who,data,version)
    if action == 'attribution':
        import sales_attribution
        return sales_attribution.save(db,who,data,version)
    if action in ('distribution_rebind','incoming_invoice','adjustment_decide','retail','receivable','receipt_return','invoice_total','rule', 'rate', 'title', 'invoice', 'invoice_kind', 'invoice_issued', 'alias_review','alias_remove', 'recheck', *invoice_corrections.ACTIONS) and not rights['finance']:
        _denied()
    if action in ('incoming_draft', 'incoming_draft_clear'):
        if not rights['finance']:
            _denied()
        return incoming_invoice.write_draft(db,who,data,today)
    if action == 'invoice_need':
        return invoice_need.write(db,who,rights,data,today)
    if action in invoice_requests.ACTIONS:
        return invoice_requests.write(db, who, rights, data, today)
    if action in ('invoice_batch', 'invoice_handoff_batch', 'invoice_issued_batch'):
        if not rights['finance']:
            _denied()
        import invoice_batch
        return invoice_batch.submit(db,who,data,version)
    if action in price_flow.ACTIONS:
        if not rights['finance']:
            _denied()
        return price_flow.transition(db,data,who,version)
    if action in sales_proofs.ACTIONS:
        key = _id(data)
        line = _load(db,key)
        if not line:
            raise ValueError('请先核价保存商品行')
        states, _, _ = _statuses(db,[line],rights)
        sales_proofs.transition(db,line,who,rights,action,data,today,states[key]['hold'])
    elif action in sales_pricing.ACTIONS:
        sales_pricing.write(db,data,rights)
    elif action in sales_groups.ACTIONS:
        if not rights['finance'] or limited:
            _denied()
        return sales_groups.submit(db, data, rights, who, version)
    elif action in sales_batch.ACTIONS:
        sales_batch.write(db,data,rights,who,today)
    elif action == 'retail':
        sku_price.write(db,data,who,today)
    elif action == 'invoice_total':
        invoice_totals.verify(db,data,rights)
    elif action == 'recheck':
        _recheck(db, who, data, rights, today)
    elif action in ('rule', 'rate'):
        if action == 'rule':
            _rule(db, data)
        else:
            db.execute('INSERT INTO sd_rates VALUES(?,?) ON CONFLICT(platform) DO UPDATE SET bps=excluded.bps',
                       (_text(data, 'platform', '销售平台'), _num(data, 'bps', '手续费率', 0, 10000)))
    elif action in ('distribution_rebind','incoming_invoice','adjustment_submit', 'adjustment_decide', 'line', 'title', 'receivable', 'receipt_return', 'after', 'invoice', 'invoice_kind', 'invoice_issued', 'alias_review','alias_remove', *invoice_corrections.ACTIONS):
        key = _id(data)
        line = _load(db, key)
        adjustment = None
        if action == 'line':
            if from_book and line:
                raise ValueError('只有新核价明细能引用客户价格档案')
            line = _save_line(db, data, line, rights, actor=who['name'])
            if from_book:
                # Same transaction as the line write. A revoked preview cannot be reused.
                from qa import customer_price_book
                customer_price_book.verify_sale(db,line,data)
        elif not line:
            raise ValueError('请先核价并保存订单行')
        elif action == 'title':
            invoice_need.require_current(db, line)
            finance_control.ensure_open_day(db, line['source']['ordered_at'][:10])
            tax = _text(data, 'tax', '税号', False, 24).upper()
            if tax and not re.fullmatch('[A-Z0-9]{8,24}', tax):
                raise ValueError('请核对税号')
            try:
                db.execute('INSERT INTO sd_titles(client,title,tax) VALUES (?,?,?)',
                           (line['client'], _text(data, 'title', '抬头'), tax))
            except sqlite3.IntegrityError:
                raise ValueError('该抬头已登记') from None
        else:
            # A distribution edit need not advance the sales ledger version.
            # Recheck in this transaction, even when reopening a previously priced line.
            if action in ('incoming_invoice', 'receivable', 'receipt_return', 'alias_review'):
                invoice_need.require_current(db, line)
            states, verified_sources, _ = _statuses(db, [line], rights)
            reason = states[key]['hold']
            cross_period = action in ('adjustment_submit','adjustment_decide')
            if cross_period:
                if not states[key]['closed']:
                    raise ValueError('原单尚未关账，请直接办理售后')
            elif states[key]['closed']:
                adjustment = sales_adjustments.latest(db,key)
                if (not adjustment or action not in sales_adjustments.FOLLOW_UP or
                        sales_adjustments.pending(db,key) or not sales_adjustments._unresolved(line)):
                    finance_control.ensure_open_day(db, line['source']['ordered_at'][:10])
                if action not in ('receivable','receipt_return') and not sales_adjustments.invoice_issue(line):
                    raise ValueError('本行没有未结的跨期发票差异')
                if action in ('receivable','receipt_return') and sales_adjustments.invoice_issue(line):
                    raise ValueError('请先办结本次跨期调整的发票更正')
                if action in ('receivable','receipt_return') and not line.get('receivable'):
                    raise ValueError('原单未建应收，不可通过跨期调整新增')
            if action == 'adjustment_decide':
                sales_adjustments.decide(db,data,line,who,today,reason)
            elif reason:
                raise ValueError(reason)
            elif action == 'adjustment_submit':
                sales_adjustments.submit(db,data,line,who,today)
            elif action == 'distribution_rebind':
                data = invoice_need.reconfirm(db, who, line, verified_sources.get(key), data, today)
            elif action == 'incoming_invoice':
                incoming_invoice.save(db,line,data,who['name'],today)
            elif action in ('alias_review','alias_remove'):
                invoice_aliases.review(db,line,data,who['name'],today,verified_sources.get(key))
            elif action == 'receivable':
                sales_receivables.admit(db,line,_totals(line),data,who,today,adjusted=bool(adjustment))
            elif action == 'receipt_return':
                sales_receivables.return_receipt(db,line,_totals(line),data,who,today,adjusted=bool(adjustment))
            elif action == 'after':
                finance_control.ensure_open_day(db, _day(data.get('day')))
                _ticket(data, line, today)
            else:
                # A second application can change a previously checked incoming
                # invoice after handoff, including on a different order or month.
                if not adjustment and ((action == 'invoice_handoff' and line.get('invoice')) or
                                       (action == 'invoice_issued' and (line.get('invoice') or {}).get('handoff'))):
                    import invoice_export
                    titles = {row['id']: dict(row) for row in db.execute(
                        'SELECT * FROM sd_titles WHERE client=?', (line['client'],))}
                    # A handed-off invoice may already exist. Loss of a fresh platform
                    # after-sales feed cannot prevent recording that actual document.
                    # All face, source, amount and posted-refund checks still apply.
                    issues, _ = invoice_export.review_candidates(db, [line], rights, states, titles,
                                                                 check_platform=action == 'invoice_handoff')
                    if key in issues:
                        raise ValueError(issues[key] + '，请先复核')
                _invoice(db, action, data, line, who['name'], today, live=verified_sources.get(key))
        if adjustment:
            sales_adjustments.append(db,adjustment['id'],line,action,who,today)
        elif action not in ('title','receipt_return','adjustment_submit','adjustment_decide'):
            db.execute('INSERT INTO sd_lines VALUES(?,?,?) ON CONFLICT(line_id) DO UPDATE SET payload=excluded.payload',
                       (key, line['source']['ordered_at'][:10], _json(line)))
            if action == 'line':
                sales_batch.remember(db,line)
    else:
        raise ValueError('不支持的操作')
    db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)',
               (who['name'], action, _json({k: v for k, v in data.items() if k != '_actor'})))
    return dict(ok=True, version=version + 1)
