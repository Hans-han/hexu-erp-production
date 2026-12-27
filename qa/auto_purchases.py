"""Read one local collection of bounded, direct Jackyun audits.

This is an index of evidence, not a price list. The caller still requires
real_finance_evidence._purchase for each current sales line before matching.
"""
from collections import Counter
from itertools import chain
from datetime import datetime
import json
import os
from pathlib import Path
import re

import purchase_flow_evidence as flow
import source_calibration as calibration
from qa import local_wms

FILE = 'order_audit_bulk.json'
MAX_BYTES = 64 * 1024 * 1024
MAX_BATCHES = 2500
SAMPLE_BYTES = 250000
_ORDER = re.compile(r'[a-zA-Z0-9._+-]{1,120}')
_INVALID = (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError, OverflowError)


def _check(ok):
    if not ok:
        raise ValueError('采购原始凭证不完整或范围有变化')


def _private_doc(path, limit):
    before = local_wms._private_file(path)
    _check(before[3] <= limit)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as fp:
        _check(flow._stamp(os.fstat(fp.fileno())) == before[1:])
        raw = fp.read(limit + 1)
        _check(len(raw) == before[3] and flow._stamp(os.fstat(fp.fileno())) == before[1:])
    _check(before == local_wms._private_file(path))
    return json.loads(raw, object_pairs_hook=flow._unique)


def _batch(batch, via, sample_time):
    _check(batch['source'] == 'direct' and batch['via'] == via and
           batch['sample_time'] == sample_time and flow._timestamp(batch['time'])
           and sample_time <= batch['time'] <= datetime.now(flow.BEIJING).strftime('%Y-%m-%d %H:%M:%S'))
    records = batch['rows']
    _check(isinstance(records, list) and 1 <= len(records) <= 15 and
           len({r['order_no'] for r in records}) <= 5)
    _check(len(json.dumps(batch, ensure_ascii=False, separators=(',', ':'),
                          allow_nan=False).encode()) <= SAMPLE_BYTES)
    for r in records:
        _check(_ORDER.fullmatch(r['order_no']) and flow.SALE_KEY.fullmatch(r['line_key']))
        if r.get('purchase_link'):
            _check(calibration._quantity(r.get('sale')) is not None and
                   calibration._quantity(r.get('total')) is not None)
            link = r['purchase_link']
            _check(isinstance(link, dict) and all(calibration._clean(link.get(k)) for k in flow.PURCHASE))
        yield dict(r, audit_at=batch['time'])


def _supplement(folder, via, sample_time, fresh):
    # A refreshed order replaces its entire old sample, even if a link was
    # removed. Never import another snapshot's, source's or tenant's claims.
    try:
        sample = _private_doc(folder / 'order_audit.json', SAMPLE_BYTES)
        prior = list(_batch(sample, via, sample_time))
    except _INVALID:
        return []
    seen = {r['order_no'] for r in fresh}
    return [r for r in prior if r['order_no'] not in seen]


def _index(rows):
    # Count every claim, including ones that will subsequently be rejected.
    # One purchase cannot validate two sales under different vendor labels.
    claimed = Counter(calibration._purchase_key(r) for r in rows if r.get('purchase_link'))
    sales = Counter(r['line_key'] for r in rows)
    result = {}
    for row in rows:
        key = row['line_key']
        if sales[key] != 1:
            continue
        if row.get('purchase_link') and claimed[calibration._purchase_key(row)] != 1:
            row['_shared_purchase'] = True
        result[key] = row
    return result


_NUMBERS = ('checked batches sales_candidates crm_accounts crm_checked crm_added masked purchase_refs '
            'receipt_docs receipts priced_receipts receipt_unpriced uncosted verified_supply crm_pending '
            'receipt_pending direct_sellers crm_conflicts po_pending').split()

def report_rows(folder, *, sample_time=None, summary=None, snapshot_path=None):
    """Read in the same private folder as the old audit, with no writes.

    An invalid new collection must not silently reactivate an old price.
    Replacing an invalid collection requires a new, complete direct export.
    """
    folder = Path(folder).absolute()
    if folder != Path(calibration.ROOT).absolute():
        return {}
    path = folder / FILE
    try:
        try:
            path.lstat()
        except FileNotFoundError:
            local_wms._private_file(folder / 'order_audit.json')
            return calibration.report_rows()
        doc = _private_doc(path, MAX_BYTES)
        _check(isinstance(doc, dict) and type(doc['format']) is int and doc['format'] == 1
               and doc['source'] == 'direct' and doc['via'] in ('local-api', 'local-cli'))
        batches = doc['batches']
        _check(isinstance(batches, list) and 1 <= len(batches) <= MAX_BATCHES)
        stamp = batches[0]['sample_time']
        _check(flow._timestamp(stamp) and (sample_time is None or sample_time == stamp))
        fresh = list(chain.from_iterable(_batch(b, doc['via'], stamp) for b in batches))
        public={}
        if any(k in doc for k in ('summary','checksum','snapshot')) or any('reconcile' in r for r in fresh):
            from qa.jky_reconcile import digest,cohort
            checksum=doc.pop('checksum')
            _check(digest(doc)==checksum)
            path=Path(snapshot_path or folder/'orders-partial.sqlite3').absolute()
            _check(path.parent==folder)
            groups,observed,key=cohort(path)
            _check(key==doc['snapshot'] and stamp==observed)
            if 'detail_sha256' in doc or 'header_sha256' in doc:
                from qa import pending_receipts
                receipts=_private_doc(folder/pending_receipts.FILE, pending_receipts.MAX_ARCHIVE)
                _check(all(receipts[k]==doc[k] for k in ('detail_sha256','header_sha256')))
            _check(Counter(r['line_key'] for r in fresh)==Counter(r['line_id'] for rows in groups.values() for r in rows))
            stats=doc['summary']
            _check(stats['checked']==len(groups) and flow._timestamp(stats['observed'])
                   and all(b['time']==stats['observed'] for b in batches))
            public={k:stats[k] for k in _NUMBERS if k in stats}
            _check(all(type(n) is int and n>=0 for n in public.values()))
            public['observed']=stats['observed']
        fresh.extend(_supplement(folder, doc['via'], stamp, fresh))
        result=_index(fresh)
        if summary is not None:summary.update(public)
        return result
    except _INVALID:
        return {}
