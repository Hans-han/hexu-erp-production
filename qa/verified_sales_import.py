"""Reuse a verified Jackyun sales workbook to fill local review indexes only."""
import json
import os
from pathlib import Path
from hashlib import sha256

from qa import distribution_sources as ds, order_finance_hints as fh


def refresh(path, workbook):
    if os.environ.get('ERP_LOCAL_CONTEXT')!='acceptance' or os.environ.get('ERP_FULL_SUITE')=='1':
        raise PermissionError('仅限独立验收副本')
    p=ds._path(path)
    source=p.with_name(ds.FILE)
    def signature():
        return ds._fingerprint(p),ds._fingerprint(source),ds._inputs(p)
    before=signature()
    rows,_=ds._index(p)
    metadata=json.loads(fh.supplier_catalog._read(source,private=True))
    data=fh.supplier_catalog._read(Path(workbook))
    if not rows or sha256(data).hexdigest()!=metadata.get('verified') or before!=signature():
        raise ValueError('销售导出与验收批次不一致')
    # Validate both projections before creating anything. No local approvals,
    # prices, settlement status, or snapshot rows are modified.
    doc=fh._document(data)
    target=p.with_name(fh.FILE)
    if os.path.lexists(target):
        previous=json.loads(fh.supplier_catalog._read(target,private=True),object_pairs_hook=fh.local_platform_after._uniq)
        if previous!=doc:
            raise ValueError('本批次已有其他销售核对记录，请使用独立副本')
    if not metadata.get('parties') and not any(x.get('export_client') or x.get('export_entity') for x in rows.values()):
        ds.supplement(p,workbook)
        rows,_=ds._index(p)
    if signature()!=before or ds._sha(workbook)!=doc['source']:
        raise ValueError('销售导出已更新，请重新核对')
    if not os.path.lexists(target):
        fh.store(p.parent,fh.FILE,doc)
    return len(rows),sum(bool(r.get('export_client')) for r in rows.values()),len(doc['orders'])
