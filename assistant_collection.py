"""Small, read-only employee views. Never return documents, notes or shareable cards."""
import re

import staff_modules
import trade


PAGE = 8


def _amount(value):
    return value if abs(value) < 2**53 else None


def pool_page(rows, offset, today, source):
    """Use the same filtered, sorted pool as the desk, before proof enrichment."""
    keys = ('origin', 'client', 'brand', 'bill', 'owner', 'due', 'status', 'active')
    page = []
    for row in rows[offset:offset+PAGE]:
        item = {key: row.get(key) for key in keys}
        item['outstanding'] = _amount(row['balance']) if row['active'] else None
        page.append(item)
    known = any(r['principal'] is not None and not r['issue'] for r in rows)
    due = sum(r['balance'] for r in rows if r['active'])
    return dict(view='assistant_pool', today=today, source=source['state'],
                total=len(rows), offset=offset, limit=PAGE, rows=page,
                amount=_amount(due) if known else None,
                pending=sum(r['status'] in ('待确认', '需复核') for r in rows),
                late=sum(r['status'] == '已逾期' for r in rows))


def _split_page(db, data, q):
    """Filter allocations, not entire receipts. An allocation counts only once."""
    offset = trade.integer(data.get('offset', 0), '起始位置', 0, 1_000_000)
    where = " FROM cd_splits s JOIN cd_proofs p ON s.ref=p.ref WHERE p.item='split'"
    args = []
    if data.get('day'):
        where += " AND p.paid_on=?"
        args.append(trade.date_value(data['day'], '到账日'))
    if q:
        where += " AND (instr(lower(s.client),lower(?)) OR s.account=? OR lower(s.ref)=lower(?))"
        args.extend([q, q, q])
    # Sum integer cents without letting large cross-period totals overflow SQLite.
    total = amount = 0
    for value, in db.execute('SELECT s.amount' + where, args):
        total += 1
        amount += value
    page = trade.rows(db, 'SELECT p.paid_on,s.ref,s.client,s.account,s.amount' + where +
                      ' ORDER BY p.paid_on DESC,p.rowid DESC,s.account LIMIT ? OFFSET ?',
                      (*args, PAGE, offset))
    return dict(view='assistant_split', total=total, offset=offset, limit=PAGE,
                rows=page, amount=_amount(amount) if total else None)


def read(db, who, data, access, queue):
    split = data['view'] == 'assistant_split'
    if not access['sales'] or (split and not access['split']):
        raise PermissionError
    modules = staff_modules.selection(db, who)
    required = {'collection', 'assistant'} | ({'ads'} if split else set())
    if modules is not None and not required.issubset(modules):
        raise PermissionError
    if data.keys() - {'view', 'q', 'offset', 'day' if split else 'filter'}:
        raise ValueError('助手仅支持按指定条件查阅')
    q = data.get('q', '').strip()
    if len(q) > 120 or (q and not q.isprintable()) or re.search(r'(?:sk-|AIza)[\w-]{12,}', q):
        raise ValueError('请输入不含密钥的查询条件，最多 120 字')
    if split:
        return _split_page(db, data, q)
    return queue(db, data, who, access)
