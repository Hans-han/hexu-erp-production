"""Month-end checks for recorded sales, receipts and cash evidence only.

Do not infer missing sales or bank movements from external snapshot counts.
"""
import hashlib
import json

import invoice_totals
import sales_adjustments


# Ordered by a stable local key. The approval lock must also cover changes that
# leave the row count or net total unchanged.
DATED = {
    'sd_group_links': 'day', 'sd_return_evidence': 'day',
    'cd_verified': 'issued', 'cd_proofs': 'paid_on', 'sd_adjustments': 'day',
    'sd_adjustment_events': 'day', 'ad_credit_limits': 'effective_on',
    'customer_deposits': 'received_on', 'deposit_uses': 'applied_on',
    'deposit_adjustments': 'day', 'ad_advances': 'date', 'ad_repayments': 'date',
    'tr_vouchers': 'paid_on', 'tr_refunds': 'occurred_on',
}


def check(db, report, previous):
    day = report['through']
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'sd_lines' not in tables:
        # Standalone ledger deployments have no operational desks.
        return
    fingerprint = hashlib.sha256(report['preflight_hash'].encode())
    def include(name, values):
        fingerprint.update(json.dumps([name, *values], ensure_ascii=False,
                                       separators=(',', ':')).encode())
    summary = dict(lines=0, pending_adjustments=sales_adjustments.blockers(db, day),
                   blocked_sales=0, issues=[], unverified_invoices=0, proofs=0, verified=0, funds=0)
    invoices = []
    for key, payload in db.execute("""SELECT line_id,payload FROM sd_lines WHERE day>? AND day<=?
                                      ORDER BY line_id""", (previous, day)):
        include('sd_lines', (key, payload))
        summary['lines'] += 1
        line = json.loads(payload)
        reason = sales_adjustments._unresolved(line)
        if line.get('invoice'):
            invoices.append(line)
            if not line['invoice'].get('issued'):
                reason = reason or '开票申请尚未回录实票或撤回'
        if reason:
            summary['blocked_sales'] += 1
            if len(summary['issues']) < 20:
                summary['issues'].append(dict(order=line['source']['order_no'], sku=line['sku'], reason=reason))
    if 'sd_adjustment_events' in tables:
        invoices.extend(line for line in sales_adjustments.period_lines(db, previous, day) if line.get('invoice'))
    for group in invoice_totals.summary(db, invoices, {'finance': True}):
        include('invoice', (group['side'], group['number'], group['fingerprint'], group['verified']))
        if not group['verified']:
            summary['unverified_invoices'] += 1
            if len(summary['issues']) < 20:
                summary['issues'].append(dict(order=group['number'], sku='', reason=group['issue'] or '整票金额未核对'))
    # Confirmations use period end (month, quarter or explicit range) exactly
    # as in the ledger's immutable-period trigger.
    if 'ad_confirmations' in tables:
        import finance_control
        end_expr = finance_control.EXPRS['ad_confirmations'].format(row='a')
        for row in db.execute(f'''SELECT a.policy_id,a.month,a.amount,
                (SELECT MAX(h.revision) FROM ad_confirmation_history h
                  WHERE h.policy_id=a.policy_id AND h.month=a.month)
                FROM ad_confirmations a WHERE ({end_expr})>? AND ({end_expr})<=?
                ORDER BY a.policy_id,a.month''',(previous,day)):
            include('ad_confirmations',row)
            summary['funds'] += 1
    for table, field in DATED.items():
        if table not in tables:
            continue
        for row in db.execute(f'SELECT * FROM {table} WHERE {field}>? AND {field}<=? ORDER BY rowid',
                              (previous, day)):
            include(table, row)
            if table == 'cd_verified':
                summary['verified'] += 1
            elif table == 'cd_proofs':
                summary['proofs'] += 1
            elif table.startswith(('ad_', 'deposit_', 'customer_')):
                summary['funds'] += 1
    summary['blocked'] = bool(summary['blocked_sales'] or summary['pending_adjustments'] or
                              summary['unverified_invoices'])
    report['desk'] = summary
    report['preflight_hash'] = fingerprint.hexdigest()
