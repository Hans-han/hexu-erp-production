"""Apply the compact site's finance roles at entry, import and approval."""
JOURNALS = frozenset({
    '/api/trade/payments', '/api/trade/refunds',
    '/api/trade/retail-price', '/api/trade/dispatch-reversals',
})
IMPORTS = ('payments', 'refunds', 'retail')


def permits(db, uid, path, data):
    if path not in JOURNALS and not (path == '/api/jobs/import' and data.get('kind') in IMPORTS):
        return True
    import server
    import desk_approval
    return not server.compact_site() or bool(desk_approval.employee(db, uid))
