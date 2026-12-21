"""Provider-neutral invoice boundary. Preflight is read-only and never invokes a provider.

An adapter must map the seller, tax classification and rates using the provider's
contract. Persist an outbox before submit, resolve timeouts by lookup with the same
key, and reconcile issued documents through the existing finance workflow. No
network routes for submission or callbacks are registered in this release.
"""
from dataclasses import dataclass
import hashlib
import json
from typing import Literal, Protocol

import invoice_export


@dataclass(frozen=True)
class InvoiceLine:
    line_id: str
    order_no: str
    buyer: str
    buyer_tax_id: str
    kind: str
    product: str
    quantity: int
    amount_cents: int
    currency: str = 'CNY'

    @property
    def request_key(self):
        body = json.dumps(vars(self), sort_keys=True, ensure_ascii=False).encode()
        return 'invoice-v1-' + hashlib.sha256(body).hexdigest()


@dataclass(frozen=True)
class Receipt:
    request_key: str
    status: Literal['pending', 'issued', 'failed', 'unknown']
    provider_reference: str = ''
    invoice_no: str = ''
    issue_date: str = ''


class InvoiceProvider(Protocol):
    def submit(self, line: InvoiceLine) -> Receipt: ...
    def lookup(self, request_key: str) -> Receipt: ...


def prepare(db, data, rights):
    """Yield only checked rows. Raw buyer details stay inside the finance boundary."""
    import sales_desk as desk
    from collections import Counter
    if not rights.get('finance'):
        raise PermissionError('需要财务权限')
    start, end = data.get('start'), data.get('end')
    desk._period(start, end)
    q = desk._text(data, 'q', '搜索条件', False, 100).casefold()
    rows = invoice_export._pending(db, start, end, q, Counter())
    states, _, _ = desk._statuses(db, rows, rights)
    titles = {r['id']: dict(r) for r in db.execute('SELECT * FROM sd_titles')}
    issues, groups = invoice_export.review_candidates(db, rows, rights, states, titles)
    for row in rows:
        src, inv = row['source'], row['invoice']
        if src['line_id'] in issues:
            continue
        if not groups[inv['in_no'].upper()]['verified']:
            yield None
            continue
        title = inv['title']
        yield InvoiceLine(src['line_id'], str(src['order_no']), title['title'],
                          title['tax'] or '', inv['kind'], inv['name'], inv['out_qty'], inv['amount'])


def preflight(db, data, rights):
    count = total = unchecked = 0
    for line in prepare(db, data, rights):
        if line is None:
            unchecked += 1
        else:
            count += 1
            total += line.amount_cents
    if total > 2**53 - 1:
        raise ValueError('请缩小核对范围')
    return dict(provider_status='unconfigured', contract_version=1, count=count,
                total_cents=total, unchecked=unchecked)
