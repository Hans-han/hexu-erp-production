"""Local, bounded financial history for a single authorized Jackyun company.

This module is called only by the local credential bridge. Sales use creation
time, payables bill date and balances the ending month, never daily receipts.
A source bill number can refer to a settlement. It is not a sales order ID.
"""
import os
from pathlib import Path
import re
import time

import jackyun_api as api
import jky_financial as fin
import jky_settlement as settlement

HISTORY = 'finance-history.json'
LINKS = 'finance-links.json'
SETTLEMENTS = 'settlements-month.json'
CONFIG = 'finance-config.json'
# Local defaults only. 7 = 采购应付结算单, 17 = 采购应付结算单冲预付.
_OLD_PAYABLE = '2,11,12,13,21,22'
SOURCES = dict(sales='18', payable='2,7,11,12,13,17,21,22')


def _private(path):
    fin._require(not path.is_symlink() and not path.parent.is_symlink()
                 and path.stat().st_uid == os.geteuid() and not path.stat().st_mode & 0o077)


def _scope(folder, fetch, prior=None):
    path = folder / CONFIG
    if path.exists() or path.is_symlink():
        _private(path)
        scope = fin._read_json(path)
        fin._current(scope, fin._now())
        scope['companyId'] = fin._id(scope['companyId'])
        fin._require(not prior or prior.get('scope') == scope)
        return scope
    payload = fetch(api.COMPANIES, dict(pageIndex=0, pageSize=20))
    rows, total, _ = fin._batch(payload, 0, 20)
    if total != 1 or len(rows) != 1:
        raise ValueError('无法唯一确定财务主体，请先核实本机财务配置')
    scope = dict(companyId=fin._id(rows[0].get('companyId')), **SOURCES)
    if prior and prior.get('scope') != scope:
        # Only the previous automatic, empty snapshot can be replaced. A
        # changed company, custom scope or any existing rows require review.
        fin._require(prior.get('scope') == dict(scope, payable=_OLD_PAYABLE)
                     and not any(source['rows'] for source in prior['sources'].values()))
    return scope


def _reference(value):
    # Multi-reference cells cannot be safely expanded. Keep the financial
    # record intact even if the optional link is missing or ambiguous.
    return type(value) is str and re.fullmatch(r'[\w./-]{1,120}', value) is not None


def _sales_key(doc):
    return fin._digest([doc['scope'], doc['sources']['sales']])


def load_links(folder):
    """Return validated sales bill -> source bill evidence for the current file."""
    folder = Path(folder)
    try:
        for path in (folder, folder / HISTORY, folder / LINKS):
            _private(path)
        doc = fin._load(folder / HISTORY)
        if 'sales' in doc['failures']:
            return []
        data = fin._read_json(folder / LINKS)
        fin._require(type(data) is dict and data['sales_digest'] == _sales_key(doc))
        rows = data['rows']
        bills = {row['bill_no'] for row in doc['sources']['sales']['rows']}
        fin._require(type(rows) is list and len(rows) <= len(bills))
        for row in rows:
            fin._require(type(row) is dict and set(row) == {'bill_no', 'source_bill_no'}
                         and _reference(row['source_bill_no']) and row['bill_no'] in bills)
            bills.remove(row['bill_no'])
        return rows
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return []


def _settlements(folder, company, start, end, fetch):
    """Read both current and archived settlement streams before publishing."""
    bounded = fin._bounded_fetch(fetch)

    def build(old):
        prior = fin._read_json(old) if old else None
        if prior is not None:
            fin._require(prior['company'] == company)
        begin, cutoff = fin._time(start), fin._time(end)
        found = {}
        while begin <= cutoff:
            stop = min(cutoff, begin + settlement.WEEK - settlement.SECOND)
            for history in (0, 1):
                settlement._segment(bounded, company, begin.strftime(fin.TIME), stop.strftime(fin.TIME),
                                    history, found)
            begin = stop + settlement.SECOND
        if prior is not None:
            for row in prior['rows']:
                if start <= row['created_at'] <= end:
                    fin._require(row['settle_no'] in found)
        rows = sorted(found.values(), key=lambda r: (r['created_at'], r['settle_no']), reverse=True)
        return dict(company=company, start=start, end=end, rows=rows)

    try:
        return len(fin._write(folder / SETTLEMENTS, build, mode=0o600)['rows'])
    except fin.BudgetReached:
        return 'pending'
    except OSError:
        return 'upstream'
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return 'validation'


def collect(app, folder, start, end):
    """Collect up to 31 days, without logging credentials, contact data or IDs."""
    folder = Path(folder)
    _private(folder)
    fin._window('sales', start, end, fin._now())
    links = []
    calls = 0
    diagnostics = {}

    def read(method, params):
        nonlocal calls
        if calls:
            time.sleep(0.35)
        calls += 1
        payload = api.call(method, params, app, timeout=25)
        if method == api.SETTLEMENT:
            result = payload['result']
            metadata = [payload, result, result['data']]
            rows = result['data']['tradeSettleOrderDtoList']
            fin._require(type(rows) is list and all(type(obj) is dict for obj in metadata + rows))
        else:
            if method == api.CONTACTS:
                # Capture only field *presence*, never a contact or account identifier.
                obj=payload.get('result',{}).get('data')
                if isinstance(obj,dict):
                    obj=next((obj[k] for k in ('records','rows','list') if k in obj),obj)
                fields=('id','role','companyInfoList','companyId','companyld','unitId')
                sample=obj[0] if isinstance(obj,list) and obj else obj
                diag = diagnostics['contacts'+params['role']]=dict(shape=type(obj).__name__,
                    count=len(obj) if isinstance(obj,list) else None,
                    fields=[k for k in fields if isinstance(sample,dict) and k in sample])
                # Some directory versions send an explicit null in place of
                # optional paging metadata for a direct array. Do not remove
                # other metadata or skip any role/company/pagination checks.
                result=payload.get('result',{})
                if type(result.get('data')) is list and result.get('pageInfo',{}) is None:
                    diag['null_page_info']=True
                    payload=dict(payload,result={k:v for k,v in result.items() if k!='pageInfo'})
                if type(obj) is list and all(type(row) is dict for row in obj):
                    diag['role_mismatches']=sum(str(row.get('role'))!=params['role'] for row in obj)
                    diag['missing_affiliations']=sum(not row.get('companyInfoList') for row in obj)
            rows, metadata, _ = fin._response_rows(payload)
        fin._require(not any(obj.get('noPrivilegeItem') or obj.get('desensitizationItem')
                             for obj in metadata + rows))
        if method == fin.METHODS['sales']:
            links.extend(dict(bill_no=row.get('billNum'), source_bill_no=row['sourceBillNum'])
                         for row in rows if _reference(row.get('sourceBillNum')))
        return payload

    fetch = fin._bounded_fetch(read)

    def build(old):
        prior = fin._load(old) if old else None
        scope = _scope(folder, fetch, prior)
        upgrading = prior is not None and prior['scope'] != scope
        options = {k: dict(start=start[:7], end=end[:7]) if k in fin.DIMENSIONS else
                   dict(start=start, end=end, billSource=scope[k]) for k in fin.METHODS}
        company, plans = fin._requests(dict(companyId=scope['companyId'], sources=options), fin._now())
        sources = dict(prior['sources']) if prior else {}
        attempts, failures = {}, {}
        unsubscribed = False
        queue = ['sales', 'customer_balance', 'payable', 'supplier_balance']
        if prior:
            queue.sort(key=lambda k: prior['failures'].get(k) != 'pending')
        for i, key in enumerate(queue):
            attempts[key] = fin._now().strftime(fin.TIME)
            try:
                if key in fin.DIMENSIONS and unsubscribed:
                    raise api.UnitsUnsubscribedError()
                # Leave one first page for each remaining bill query and two
                # for each remaining balance (contacts + account balances).
                reserve = sum(2 if k in fin.DIMENSIONS else 1 for k in queue[i + 1:])
                budget = fetch.remaining - reserve
                if budget <= 0:
                    raise fin.BudgetReached()
                limited = fin._bounded_fetch(fetch, budget)
                if key in fin.DIMENSIONS:
                    source = fin._unit_balances(limited, company, key, plans[key])
                else:
                    source = fin._collect_one(key, company, plans[key], limited)
                source['observed_at'] = attempts[key]
                candidate = dict(sources, **{key: source})
                fin._require(len(fin._encode(candidate)) <= fin.MAX_BYTES - 4096)
                sources = candidate
            except fin.BudgetReached:
                failures[key] = 'pending'
            except api.UnitsUnsubscribedError:
                failures[key] = 'units_unsubscribed' if key in fin.DIMENSIONS else 'upstream'
                unsubscribed |= key in fin.DIMENSIONS
            except api.UpstreamNullError:
                failures[key] = 'upstream_null'
            except OSError:
                failures[key] = 'upstream'
            except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
                trace=exc.__traceback__
                locations=[]
                while trace:
                    locations.append([Path(trace.tb_frame.f_code.co_filename).name,trace.tb_lineno])
                    trace=trace.tb_next
                diagnostics[key]=locations
                failures[key] = 'validation'
        # Abort before atomic publication. Never mark an old empty response
        # as covering the new codes, or lose a previously successful source.
        if upgrading and ('payable' in failures or failures.keys() - prior['failures'].keys()):
            raise ValueError('应付范围升级未完成，已保留原财务快照，请重试')
        return fin._validate(dict(format=fin.LIVE, scope=scope, sources=sources, attempts=attempts,
                                  attempted_at=fin._now().strftime(fin.TIME), failures=failures))

    doc = fin._write(folder / HISTORY, build, mode=0o600)
    fin._write(folder / 'finance-check.json', lambda _: diagnostics, mode=0o600)
    if 'sales' not in doc['failures']:
        evidence = dict(sales_digest=_sales_key(doc), rows=links)
        fin._write(folder / LINKS, lambda _: evidence, mode=0o600)
    result = {k: doc['failures'][k] if k in doc['failures'] else len(doc['sources'][k]['rows'])
              for k in fin.METHODS}
    finance_calls = calls
    settlements = _settlements(folder, doc['scope']['companyId'], start, end, read)
    return dict(result, calls=finance_calls, links=0 if 'sales' in doc['failures'] else len(links),
                settlements=settlements, settlement_calls=calls - finance_calls)
