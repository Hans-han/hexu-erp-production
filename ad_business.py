"""Read-only daily comparison, with no claim of attributed conversions or ROAS."""
import json

import ad_monitor
import agent_feed
import qc_spend
import sales_adjustments
import sales_desk
import sales_performance


def compare(db, daily, agency, day, company, now):
    head = dict(day=day, company_id=company)
    def hold(reason):
        return dict(head, reason=reason)

    today = now.date().isoformat()
    if day >= today:
        return hold('当日尚未结束，请选已完成的下单日')
    reported = [r for r in daily if r['company_id'] == company]
    if not reported:
        return hold('该客户当日无投放记录')
    client = reported[0]['customer'].strip()
    if (not client or any(r['mismatch'] or r['customer'].strip()!=client for r in reported)
            or any(r['company_id']!=company and r['customer'].strip()==client for r in daily)):
        return hold('广告客户同名或归属冲突，请先核对')
    # A matching display name alone is not an account-to-ERP relationship.
    bound = {r[0] for r in db.execute(
        'SELECT account_id FROM ad_accounts WHERE client=? AND start_date<=?', (client,day))}
    if not bound:
        return hold('当日广告账户未绑定分销客户')
    if bound != {r['advertiser_id'] for r in reported}:
        return hold('当日投放账户与客户已绑定账户不一致')

    splits = ad_monitor._current_items(db, agency, day, day)
    paid = {}
    for r in reported:
        aid = r['advertiser_id']
        values = ad_monitor._details(r, splits.get((day,aid,'split')), day, now)
        if (values['obsolete'] or values['roi2_split_issue'] or values.get('standard_split_issue')
                or not all(qc_spend.cents(values[k]) for k in ('standard_non_grant_cents','non_grant_cents'))):
            return hold('标准或全域推广的非赠款消耗待核')
        paid[aid] = values['standard_non_grant_cents'] + values['non_grant_cents']
    paid_total = ad_monitor._total(paid.values())

    rows, window = sales_performance._records(db, day, today)
    if window['state']!='ready' or not window['complete'] or window['unmatched']:
        return hold('吉客云当日销售快照缺失、过期或未覆盖整天')
    if any(not r['void'] and not r['client'] for r in rows):
        return hold('当日仍有销售单未确定客户归属')
    relevant = [r for r in rows if not r['void'] and client in (r['client'], r['_original'].get('source_client'))]
    if not relevant:
        return hold('分销没有该客户当日有效订单')
    if any(r['client']!=client or (r['_original'].get('source_client') or client)!=client
           or r['state']=='原单变更' for r in relevant):
        return hold('原单或客户归属已变更，需重新核对')
    missing = sum(r['net'] is None for r in relevant)
    if missing:
        return hold(f'还有 {missing} 行待核价，暂不合计收益')
    if any(r['pending'] for r in relevant):
        return hold('当日订单尚有未决售后或调整')

    # Use the same adjusted line version and cost rules as the sales desk.
    # Do not infer a fee, manufacture a zero cost, or subtract spend twice.
    expected = {r['line_id']:r for r in relevant}
    net = margin = 0
    for key, payload in db.execute(f'SELECT line_id,payload FROM ({sales_adjustments.effective_sql()}) WHERE day=?', (day,)):
        if key not in expected:
            continue
        line = json.loads(payload)
        row = expected.pop(key)
        totals = sales_desk._totals(line)
        if line['client']!=client or row['net']!=totals['net']:
            return hold('核价记录已更新，请重新核对')
        if totals['margin'] is None:
            return hold('有订单成本、平台费或售后金额未核清')
        price = line.get('price_check') or {}
        if price.get('issues') and not price.get('confirmed'):
            return hold('有销售价格差异未确认')
        net += totals['net']
        margin += totals['margin']
    if expected or max(abs(net), abs(margin)) > agent_feed.MAX_SAFE_INT:
        return hold('当日金额或订单范围待核')
    return dict(head, accounts=paid, paid=paid_total, net=net, margin=margin,
                orders=len({r['order_no'] for r in relevant}), lines=len(relevant))
