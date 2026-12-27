"""Read-only finance handoff workbook. No handoff or invoice is created here."""
import base64
from collections import Counter
import json

import invoice_totals
import jobs


INCOMING_COLUMNS = ('进项件数', '实际收货件数', '收货凭证号', '进项行金额（元）', '行金额差额（元）',
                    '差异票面总额（元）', '整票金额差异说明', '差异核对人', '差异核对日期')


def _incoming_details(inv, supply):
    face = inv.get('in_face') or {}
    approval = face or (inv if inv.get('in_diff_confirmed') else {})
    amount = inv.get('in_amount')
    return (inv.get('in_qty'), inv.get('receipt_qty'), inv.get('receipt_ref'), _yuan(amount),
            _yuan(amount - supply) if amount is not None and supply is not None else None,
            _yuan(face.get('amount')), face.get('reason'), approval.get('actor'), approval.get('day'))


HEADERS = (
    '客户', '购买方抬头', '购买方税号', '票种', '申请开票品名', '数量', '申请金额（元）',
    '核对 SKU', '品牌', '订单号', '下单日期', '商品行 ID', '申请日期', '申请人',
    '开票备注', '进项票号', '进项整票状态', '进项数量差异说明',
    '财务填写·销项票号', '财务填写·开票日期', '财务填写·交接流水',
    '上游供应商','进项发票品名','吉客云库存品名','销售台账品名','下游开票品名','原单品名','库存 SKU','库存规格','品名复核人','复核日期','核对依据',
    '供货额（元）', *INCOMING_COLUMNS, '网店订单号',
)


def _pending(db, start, end, q, excluded):
    import sales_desk as desk
    selected = []
    adjusted = {r[0] for r in db.execute(
        "SELECT DISTINCT line_id FROM sd_adjustments WHERE state!='rejected'")}
    sql = 'SELECT payload FROM sd_lines WHERE day BETWEEN ? AND ? ORDER BY day,line_id'
    for record in db.execute(sql, (start,end)):
        line = json.loads(record[0])
        if not desk._report_matches(line, q):
            continue
        inv = line.get('invoice')
        if not inv or inv.get('withdrawn'):
            excluded['未申请或已撤回'] += 1
        elif inv.get('issued') is not None:
            excluded['已登记实票'] += 1
        elif inv.get('handoff'):
            excluded['已交接'] += 1
        elif line['source']['line_id'] in adjusted:
            excluded['跨期调整另核'] += 1
        else:
            if len(selected) >= 20000:
                raise ValueError('待开票申请超过 20,000 行，请缩小下单日期或指定客户后再导出')
            selected.append(line)
    return selected


def review_candidates(db, selected, rights, states, titles, *, check_platform=True):
    """Provide identical line and whole-document checks for pool and workbook."""
    import sales_desk as desk
    issues = {}
    ready = []
    lookup = desk.invoice_need.agreements(db) if selected else None
    for line in selected:
        key = line['source']['line_id']
        state = states[key]
        inv = line['invoice']
        if state['closed']:
            issues[key] = '已关账'
        elif state['hold']:
            issues[key] = '待核原单'
        elif hold := desk.invoice_need.agreement_block(lookup(line['source']) if lookup else None, line):
            issues[key] = hold
        # After handoff, a feed outage must not hide an invoice awaiting back-entry.
        elif check_platform and not inv.get('handoff') and (platform_hold:=desk.invoice_need.platform_hold(line)):
            issues[key] = platform_hold
        elif (desk._invoice_flags(line, desk._totals(line))
              or inv.get('credits') or titles.get(inv['title']['id']) != inv['title']):
            issues[key] = '申请需复核'
        else:
            ready.append(line)
    # Look beyond the date and customer filters for shared incoming invoices.
    groups = {g['number']: g for g in invoice_totals.summary(db, ready, rights) if g['side']=='in'}
    for line in ready:
        group = groups.get(line['invoice']['in_no'].upper())
        if not group or group['issue'] or group['changed']:
            issues[line['source']['line_id']] = '进项整票异常'
    return issues, groups


def build(db, data, rights):
    """Use the same period and keyword as the ledger, independent of the displayed page."""
    import sales_desk as desk
    if not rights.get('finance'):
        raise PermissionError('请由财务或管理员导出待开票明细')
    start, end = data.get('start'), data.get('end')
    desk._period(start, end)
    q = desk.snapshot.search_query(data.get('q',''))
    excluded = Counter()
    selected = _pending(db, start, end, q, excluded)
    states, _, _ = desk._statuses(db, selected, rights)
    titles = {row['id']: dict(row) for row in db.execute('SELECT * FROM sd_titles')}
    issues, groups = review_candidates(db, selected, rights, states, titles)
    excluded.update(issues.values())
    rows = []
    total = unchecked = 0
    for line in selected:
        source, inv = line['source'], line['invoice']
        if source['line_id'] in issues:
            continue
        group = groups[inv['in_no'].upper()]
        checked = group['verified']
        unchecked += int(not checked)
        total += inv['amount']
        if total > 2**53-1:
            raise ValueError('金额合计过大，请缩小导出范围')
        title = inv['title']
        saved = line.get('incoming_invoice') or {}
        mapping = inv.get('name_map') or saved
        product = mapping.get('product') or {}
        applicant = inv.get('request') or inv
        supply = desk._totals(line)['supply_total']
        rows.append((line['client'], title['title'], title['tax'] or '', inv['kind'], inv['name'],
                     inv['out_qty'], inv['amount']/100, str(line['sku']), line['brand'],
                     str(source['order_no']), source['ordered_at'][:10], source['line_id'],
                     applicant.get('day',''), applicant.get('actor',''), inv.get('note',''), inv['in_no'],
                     '已核对' if checked else '待财务核对', inv.get('in_diff_reason',''), '', '', '',
                     mapping.get('supplier',''), inv['incoming'], product.get('name',''),
                     mapping.get('ledger',source['goods_name']), inv['name'], source['goods_name'],
                     product.get('sku',''),product.get('spec',''),mapping.get('actor',''),
                     mapping.get('day',''),mapping.get('reason',''), _yuan(supply),
                     *_incoming_details(saved or inv, supply), source.get('web_order_no','')))
    rows.sort(key=lambda row: (row[:4], row[9], row[11]))
    # jobs.xlsx stores all IDs as inline strings, preserving leading zeros.
    content = base64.b64encode(jobs.xlsx(HEADERS, rows)).decode('ascii') if rows else ''
    return dict(content=content, filename=f'财务待开票明细_{start}_{end}.xlsx',
                count=len(rows), total_cents=total, excluded=dict(excluded), unchecked=unchecked)


# The sales statement is an internal finance report. It includes the current
# collection status but does not disclose tax IDs or raw bank evidence.
STATEMENT_HEADERS = (
    '下单日', '订单号', '商品行 ID', '吉客云状态码', '客户', '品牌', '平台', '销售负责人',
    '原 SKU', '核对 SKU', '原单品名', '件数', '商品原销售额', '价格来源', '供货单价', '对下单价',
    '供货额', '对下销售额', '平台费率 %', '手续费估算', '行运费', '行包装费', '其他成本',
    '投放分摊（核对用）', '确认退款', '售后净额', '售后净件数', '未结工单', '工单状态与物流',
    '实物应退件数', '回库凭证已核件数', '回库凭证未核件数', '拦截件数', '换出件数',
    '应收明细号', '应收状态', '应收到期日', '催收负责人', '已收金额', '凭证退回', '净收金额',
    '未收金额', '超收金额', '应收复核原因', '票种', '开票核对状态', '进项票号', '进项整票状态',
    '销项票号', '销项整票状态', '销项实开金额', '冲减后销项净额', '上游供应商', '进项票品名',
    '吉客云库存品名', '内部台账品名', '下游销项品名', '库存规格', '映射审核人', '关联团次', '归团状态',
    '原单核对方式', '手工复核日期', '下单月状态', '跨期调整说明', '备注', '进项数量差异说明', *INCOMING_COLUMNS,
    '进项登记人', '进项登记日期', '进项品名核对依据', '进项更正原因',
)


def _yuan(cents):
    return cents / 100 if cents is not None else None


def _statement_row(line, groups):
    def checked(side, number):
        if not number:
            return ''
        group = groups.get((side, number.upper()), {})
        return group.get('issue') or ('整票金额一致' if group.get('verified') else
                                      '明细变化需复核' if group.get('changed') else '待核对')

    src = line['source']
    inv = line.get('invoice') or {}
    saved = line.get('incoming_invoice') or {}
    receipt = saved or inv
    issued = inv.get('issued') or {}
    ar = line.get('receivable') or {}
    cash = line.get('collection') or {}
    attribution = line.get('attribution') or {}
    mapping = inv.get('name_map') or line.get('name_map') or {}
    product = mapping.get('product') or {}
    match = line.get('group_match') or {}
    tickets = ' | '.join(' '.join(filter(None, (t['day'], t['kind'], t['state'], str(t['qty'])+'件',
                        f"{t['refund']/100:.2f}元", t.get('carrier'), t.get('tracking'), t.get('replacement'),
                        t.get('reference'), t.get('note')))) for t in line['tickets'])
    if len(tickets) > 32767:
        raise ValueError('单行售后记录超出 Excel 单元格长度，请分批导出 CSV 并核对')
    return (
        src['ordered_at'][:10], src['order_no'], src['line_id'], src['status'],
        line['client'], line['brand'], line['platform'], attribution.get('owner'),
        src['sku'], line['sku'], src['goods_name'], src['qty'], _yuan(src['sale_cents']), line['price_source'],
        _yuan(line['supply']), _yuan(line['sale']), _yuan(line['supply_total']), _yuan(line['gross']),
        _yuan(line['bps']), _yuan(line['fee']), _yuan(line['freight']), _yuan(line['packing']), _yuan(line['other']),
        _yuan(attribution.get('spend')), _yuan(line['refund']), _yuan(line['net']), line['invoice_qty'],
        line['pending'], tickets, line['expected_return'], line['verified_return'], line['unverified_return'],
        line['intercepted'], line['out_qty'], ar.get('bill'), cash.get('status') or ('待复核' if ar else '未核定'),
        cash.get('due'), cash.get('owner'), _yuan(cash.get('gross_received')), _yuan(cash.get('returned')),
        _yuan(cash.get('received')), _yuan(cash.get('balance')), _yuan(cash.get('excess')), cash.get('issue'),
        '无需开票' if line.get('invoice_need') == 'none' else line['invoice_kind'] or '未选',
        line['invoice_status'], receipt.get('in_no'), checked('in', receipt.get('in_no')),
        issued.get('out_no'), checked('out', issued.get('out_no')), _yuan(issued.get('amount')),
        _yuan((inv.get('effective') or issued).get('amount')), saved.get('supplier') or mapping.get('supplier'),
        receipt.get('incoming') or mapping.get('incoming'), product.get('name'), mapping.get('ledger') or src['goods_name'],
        inv.get('name') or mapping.get('outgoing'), product.get('spec'), mapping.get('actor'),
        match.get('code'), match.get('status'), '历史原单凭据复核' if line['reviewed_today'] else '吉客云同步核对',
        (line.get('last_check') or {}).get('day') if line['reviewed_today'] else '',
        '已关账' if line['closed'] else '未关账', '按原月金额列示，另核跨期调整' if line.get('has_adjustment') else '',
        line.get('note'), receipt.get('in_diff_reason'), *_incoming_details(receipt, line['supply_total']),
        saved.get('actor'), saved.get('day'), saved.get('reason'), saved.get('correction_reason'),
    )


def statement(db, data, report):
    """Export the same checked ledger as the report without combining multiple reads."""
    import group_sales
    selected = [line for line in report['rows'] if not line['hold']]
    group_sales.attach(db, selected)
    groups = {(g['side'], g['number']): g for g in report['invoice_groups']}
    import sales_workspace
    fields = STATEMENT_HEADERS
    if db.execute("SELECT 1 FROM sd_display_history WHERE subject<>'files' LIMIT 1").fetchone() or any(
            r['source'].get('web_order_no') for r in selected):
        fields += ('商品名称', '规格', '条码', '网店订单号')
    def values():
        for r in selected:
            row = _statement_row(r, groups)
            if fields != STATEMENT_HEADERS:
                display = sales_workspace.label(db,r['source'])
                row += (display['name'],display['spec'],display['barcode'],r['source'].get('web_order_no',''))
            yield row
    content = base64.b64encode(jobs.xlsx(fields, values())).decode('ascii') if selected else ''
    return dict(content=content, filename=f"销售与售后对账单_{data['start']}_{data['end']}_全部批次.xlsx",
                count=len(selected), matched=report['matched'], held=report['held'],
                total_cents=report['summary'].get('net'), page_check=report['page_check'])
