"""One offline pass over atomic ERP mirrors. No user sessions or external calls."""
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import time

import full_runtime as runtime
import jky_financial as fin
import order_snapshot as snap
from qa import local_match, local_wms, local_qc_reports
from qa.local_jky_finance import HISTORY, LINKS, SETTLEMENTS
from qa.local_wms_history import HISTORY_FILE

MATCH = '/api/local-match'
WMS = '/api/local-wms'
BRANDS = '/api/local-brand-spend'
# Only the common first pages of these unrestricted-admin readers.
# Filters, ledger edits, user-scoped data and AI never use this store.
DEFAULTS = {
    'brands': (BRANDS, {}),
    'match': (MATCH, dict(offset='0', limit='25', keyword='', status='all')),
    'receiving': (MATCH, dict(offset='0', limit='10', keyword='', status='all', scope='receiving')),
    'wms': (WMS, dict(offset='0', limit='50', query='', audit='', logistics='', warehouse='', evidence='')),
}
TTL = 600
MAX_BYTES = 4 * 1024 * 1024
ERRORS = (ValueError, TypeError, KeyError, OSError, sqlite3.Error, OverflowError, RecursionError, AttributeError)


def _variant(route, args):
    if route == BRANDS:
        return 'brands' if not args else None
    for key, (url, default) in DEFAULTS.items():
        if route != url or args.get('scope') != default.get('scope'):
            continue
        if args.get('limit', '50' if route == WMS else '25') != default['limit']:
            continue
        if all(k in default and default[k] == v for k, v in args.items()):
            return key
    return None


def _revision(source, key):
    paths = [source, source.with_name(HISTORY_FILE)]
    if key == 'brands':
        paths = [source.with_name(n) for n in ('daily.json','ads.json','qc-daily-mapping.json','brand-spend.xlsx')]
    elif key != 'wms':
        paths.extend(source.with_name(name) for name in (HISTORY, LINKS, SETTLEMENTS, 'erp-observation.json'))
    marks = [2, key, source.name, fin._now().date().isoformat()]
    if key in ('match','receiving'):
        marks.append(runtime.revision((HISTORY, LINKS, SETTLEMENTS)))
    if key == 'brands':
        if not runtime.readable('ads.json'):
            raise ValueError('广告来源未启用')
        marks.append(runtime.revision(('ads.json',)))
        external = os.environ.get('ERP_QC_DAILY_MAPPING','').strip()
        marks.extend([os.getenv('ERP_REBATE_AGENT_ID'), external])
        if external:
            st = Path(external).lstat()
            if not Path(external).is_file() or Path(external).is_symlink() or st.st_mode & 0o022:
                raise ValueError('广告归属配置无效')
            marks.append(runtime._stamp(st))
    for path in paths:
        try:
            marks.append(local_wms._private_file(path)[1:])
        except FileNotFoundError:
            if path == source:
                raise
            marks.append(None)
    return hashlib.sha256(repr(marks).encode()).hexdigest()


def _target(source, key):
    if source.parent != runtime.folder() or source.name not in ('orders.sqlite3', 'orders-partial.sqlite3'):
        raise ValueError('报表来源无效')
    return source.with_name('.'+source.stem+'-'+key+'.cache')


def _valid(doc, key):
    if key == 'brands':
        return doc.get('state') == 'ready' and isinstance(doc.get('rows'),list)
    if not isinstance(doc.get('rows'), list) or type(doc.get('total')) is not int:
        return False
    if key == 'wms':
        return doc['state'] == ('stale' if snap.is_stale(doc) else 'ready')
    # A clock boundary can invalidate a previous exact match without any
    # change to the input files. Never reuse it beyond that instant.
    for src in doc['sources'].values():
        if src.get('state') == 'ready' and src.get('observed_at') and local_match._state(src['observed_at']) != 'ready':
            return False
    return True


def cached(source, route, args):
    """Caller must already have authenticated an unrestricted admin GET."""
    if not runtime.enabled():
        return None
    key = _variant(route, args)
    if not key:
        return None
    try:
        path = _target(source, key)
        if not runtime._copy_stamp(path) or path.stat().st_size > MAX_BYTES:
            return None
        version = _revision(source, key)
        with open(path, 'rb', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW)) as f:
            item = json.loads(f.read(MAX_BYTES+1))
        doc = item['report']
        if (item['version'] == version and 0 <= time.time()-item['computed'] < TTL
                and _valid(doc, key) and version == _revision(source, key)):
            return doc
    except ERRORS:
        pass
    return None


def prepare(source, key):
    version = _revision(source, key)
    route, args = DEFAULTS[key]
    if route == BRANDS:
        doc = local_qc_reports.brand_spend(source.parent)
        if doc.get('state') == 'missing' and doc.get('account_source',{}).get('state') == 'out_of_range':
            return None
    else:
        reader = local_wms.read if route == WMS else local_match.read
        doc = reader(source, dict(args))
    doc['prepared_at'] = fin._now().strftime(fin.TIME)
    if version != _revision(source, key) or not _valid(doc, key):
        raise ValueError('报表计算期间来源发生变化')
    payload = dict(version=version, computed=time.time(), report=doc)
    if len(fin._encode(payload)) > MAX_BYTES:
        raise ValueError('报表首页超过缓存限制')
    fin._write(_target(source, key), lambda _: payload, mode=0o600)
    return len(doc['days']) if route == BRANDS else doc['total']


def run():
    if not runtime.enabled():
        raise ValueError('仅用于已配置的正式账套')
    root = runtime.private_folder()
    with os.fdopen(os.open(root/'.reports.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), 'r+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(state='busy')
        os.environ.setdefault('ERP_SUITE_SOURCE', os.getenv('ERP_JKY_ORDERS_FILE',''))
        failed = runtime.refresh(scheduled=True)
        current = root/'orders.sqlite3'
        rows = {}
        old = os.getenv('ERP_JKY_ORDERS_FILE')
        os.environ['ERP_JKY_ORDERS_FILE'] = str(current)
        try:
            for source in (current, root/'orders-partial.sqlite3'):
                if source != current and not source.exists():
                    continue
                for key in DEFAULTS:
                    if key == 'brands':
                        if source != current or not runtime.readable('ads.json'):
                            continue
                    elif source == current and 'orders.sqlite3' in failed:
                        continue
                    name = source.stem+'-'+key
                    try:
                        rows[name] = prepare(source, key)
                    except ERRORS as exc:
                        logging.warning('Report %s skipped (%s)', name, type(exc).__name__)
                        failed.append(name)
        finally:
            if old is None:
                os.environ.pop('ERP_JKY_ORDERS_FILE',None)
            else:
                os.environ['ERP_JKY_ORDERS_FILE'] = old
        return dict(state='partial' if failed else 'ready', rows=rows, failed=failed)


if __name__ == '__main__':
    try:
        summary = run()
    except ERRORS as exc:
        logging.error('Snapshot pass unavailable (%s)', type(exc).__name__)
        raise SystemExit(1)
    print(json.dumps(summary, sort_keys=True))
    raise SystemExit(int(summary['state'] == 'partial'))

