"""Local, offline UI acceptance. These routes never grant access by themselves.

server.application still enforces the original session, CSRF, module and business
checks. A new route or a new sales action remains closed until reviewed here.
"""
import contextlib
import os
import tempfile
from unittest.mock import patch

USER = 'localadmin'
READ = {
    '/api/trade/orders', '/api/trade/groups', '/api/trade/settlements', '/api/trade/stock',
    '/api/trade/stock-plan', '/api/credit', '/api/ads/deposits', '/api/ads/advances',
    '/api/collection-desk', '/api/finance-control', '/api/agency-statements', '/api/assistant',
    '/api/staff', '/api/staff/ad-scope', '/api/integrations', '/api/employee/feishu',
    '/api/products/list', '/api/products/catalog', '/api/products/detail', '/api/products/asset',
    '/api/ui-preview/data/ads', '/api/ad-monitor', '/api/rebate-contracts', '/api/report-delivery',
    '/api/dashboard', '/api/trace', '/api/my-ads',
}
WRITE = {
    '/api/trade/groups', '/api/trade/window', '/api/trade/items', '/api/trade/stock-plan',
    '/api/finance-control', '/api/collection-desk', '/api/agency-statements',
    '/api/staff', '/api/staff/credentials', '/api/staff/status', '/api/staff/modules',
    '/api/staff/ad-scope', '/api/local-archive', '/api/products/list', '/api/products/notes',
    '/api/products/links', '/api/products/assets', '/api/products/drafts', '/api/assistant',
    '/api/rebate-contracts', '/api/ads/profit-preview',
}
# Includes local finance approval, invoice handoff and recording. No remote price queue,
# AI matching, messaging, real issuing, posting to Jackyun, or spend synchronization.
SALES_EDITS = {
    'distribution_rebind',
    'my_products','crosscheck','sales_follow','adjustment_decide', 'adjustment_submit', 'after', 'attribution',
    'group_decide', 'group_release', 'group_submit', 'invoice', 'invoice_batch', 'invoice_correct',
    'invoice_handoff', 'invoice_handoff_batch', 'invoice_issued', 'invoice_issued_batch',
    'invoice_kind', 'invoice_request', 'invoice_ack', 'invoice_return', 'invoice_review', 'invoice_total',
    'invoice_withdraw', 'receipt_return', 'receivable', 'recheck', 'retail',
    'return_decide', 'return_submit', 'title', 'tax_arrange', 'tax_export', 'bank_check',
    'price_sheet_preview', 'price_sheet_template', 'issued_preview', 'issued_template',
    'names_list', 'names_match', 'names_save', 'names_revoke', 'names_template',
    'names_sources', 'names_history', 'file_labels', 'platform_fees', 'maintenance_source_fill',
    'price_review', 'price_accept', 'price_cancel',
}


def local_assistant(data):
    """No API keys, model calls, URLs or new model actions in this ledger."""
    fields = set(data)
    return (fields == {'agent', 'query'}
            or (fields == {'agent', 'model', 'messages'} and data['model'] == 'builtin')
            or (fields == {'action', 'user_id', 'revision', 'budget'} and data['action'] == 'set_ai_budget'))


@contextlib.contextmanager
def offline(folder):
    import agent_read
    import live_sources
    real_status = live_sources.status

    def status(*args, **kwargs):
        rows = real_status(*args, **kwargs)
        for row in rows:
            if row['channel'] == 'qianchuan_spend':
                row.update(ok=False, state='本机未导入广告日报', as_of=None, count=None)
        return rows

    # The UI expects advertising access and a valid feed even to render an empty
    # board. Keep the production non-empty feed validator unchanged and bind this
    # process to a zero-day ledger with no customer names or invented amounts.
    with tempfile.NamedTemporaryFile(dir=folder, prefix='.empty-ads-') as report:
        # The built-in assistant checks file identity before reading a report.
        report.write(b'{"version":1,"days":{}}')
        report.flush()
        with patch.dict(os.environ, ERP_AGENT_FILE=report.name), \
                patch.object(agent_read, 'load', lambda: {'version': 1, 'days': {}}), \
                patch.object(live_sources, 'status', status):
            yield
