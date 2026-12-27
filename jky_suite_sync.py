"""Read-only stock and settlement jobs for an existing single-company installation.

No background threads on import. The web process only calls mirror_settlement;
only the explicit command-line collector reads the systemd app credential.
"""
import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import stat
import tempfile

import inventory_catalog as inventory
import jackyun_api as api
import jackyun_report as reports
import jky_financial as finance
import jky_settlement as settlement

STOCK_PAGE_LIMIT = 5
STOCK_MAX_CALLS = 10


def _require(ok):
    if not ok:
        raise ValueError('只读快照不完整、账套不一致或已变化')


def _stamp(path, *, private=False):
    s = path.lstat()
    _require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_size > 0 and
             not s.st_mode & (0o077 if private else 0o027))
    if private:
        _require(s.st_uid == os.geteuid())
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _initial(path, *, private=False):
    try:
        return _stamp(path, private=private)
    except FileNotFoundError:
        return None


def _read(path, limit=finance.MAX_BYTES, *, private=False):
    version = _stamp(path, private=private)
    _require(version[2] <= limit)
    with os.fdopen(os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),'rb') as f:
        data = f.read(limit+1)
        _require(len(data) == version[2] and version == _stamp(path,private=private))
    return json.loads(data, object_pairs_hook=api._unique, parse_constant=api._reject_constant)


# One installation per process. Include the file identities in the cache so
# replacement of the ledger, its finance scope, or the destination invalidates it.
_last = None


def mirror_settlement(src, dest, finance_file):
    """Project the latest 31 calendar days for the suite's monthly matching view."""
    global _last
    src, dest, finance_file = map(Path, (src,dest,finance_file))
    parent = dest.parent.lstat()
    _require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.geteuid()
             and not parent.st_mode & 0o077 and dest not in (src,finance_file))
    def state():
        return (src, _stamp(src), finance_file, _stamp(finance_file,private=True),
                dest, _initial(dest,private=True))
    before = state()
    if _last == before:
        return False
    try:
        full = settlement._validate(_read(src))
        ledger = finance._validate(_read(finance_file,private=True))
        _require(ledger['format'] == finance.LIVE and
                 finance._id(ledger['scope']['companyId']) == full['company'])
        source = full['source']
        _require(full['failure'] is None and source is not None)
        end = source['end']
        start = (finance._time(end).replace(hour=0, minute=0, second=0)
                 - timedelta(days=30)).strftime(finance.TIME)
        finance._window('sales',start,end,finance._now())
        projection = dict(company=full['company'], start=start, end=end,
                          rows=[r for r in source['rows'] if r['created_at'] >= start])

        if before[-1]:
            prior = _read(dest,private=True)
            _require(prior['company'] == projection['company'] and prior['end'] <= end)
            ids = {r['settle_no'] for r in projection['rows']}
            _require(all(r['created_at'] < start or r['settle_no'] in ids for r in prior['rows']))
            if prior == projection:
                _require(state() == before)
                _last = before
                return False

        def build(old):
            _require(state() == before)
            return projection
        finance._write(dest,build,mode=0o600)
        # Never treat a source changed during publication as already processed.
        _last = (*before[:-1], _stamp(dest,private=True))
        return True
    except (KeyError, AttributeError, TypeError, RecursionError, OverflowError) as exc:
        raise ValueError('销售结算快照格式异常') from exc


def update_stock(path, fetch):
    """Update an initialized inventory. Publish only after the active SKU pass."""
    path = Path(path)
    with inventory.snapshot_lock(path,updating=True):
        before = _stamp(path)
        prev = inventory.validate_catalog(reports.load_report(path))
        progress = path.with_name('.'+path.name+'.pending')
        _require(not progress.is_symlink())
        try:
            result = inventory.refresh(prev,fetch,progress=progress,page_limit=STOCK_PAGE_LIMIT)
        except inventory.Pending:
            raise
        except ValueError:
            # Do not replay a broken offset or mismatched prefix next round.
            progress.unlink(missing_ok=True)
            raise
        if result['end'] == prev['end']:
            return 'recent'
        # The optional zero-stock lookup normally suppresses a failed request.
        # This job must not publish a new snapshot after such an error.
        completed = True
        def verify(params):
            nonlocal completed
            completed = False
            reply = fetch(params)
            inventory._hot_page(reply,params['skuBarcode'].split(','))
            completed = True
            return reply
        checked = inventory.hot_refresh(result,verify,previous=prev,retain_on_error=False,fill_missing=True)
        _require(completed and checked['hot_check']['state'] in ('complete','partial') and _stamp(path)==before)
        _require(reports.publish(path,checked,group_read=True))
        progress.unlink(missing_ok=True)
        return checked['hot_check']['state']


def update_settlement(path, config, fetch, max_calls):
    """Validate all archive/live windows and preserve the previous file on error."""
    path = Path(path)
    _require(type(max_calls) is int and 12 <= max_calls <= finance.MAX_CALLS)
    previous = _initial(path)
    with tempfile.TemporaryDirectory(dir=path.parent,prefix='.settlement-') as td:
        candidate = Path(td)/'settlement.json'
        if previous:
            prior = settlement._validate(_read(path))
            finance._write(candidate,lambda _: prior,mode=0o600)
        count = settlement.refresh(candidate,config,fetch,max_calls=max_calls)
        _require(type(count) is int)
        doc = settlement._validate(_read(candidate))
        _require(doc['failure'] is None and doc['source'] and len(doc['source']['rows']) == count)
        _require(not previous or not prior['source'] or prior['source']['end'] <= doc['source']['end'])
        def build(old):
            _require(previous == _initial(path))
            return doc
        finance._write(path,build)
    return count


def run(args):
    expiry = finance._time(args.until)
    _require(args.kind in ('stock','settlement'))
    if finance._now() > expiry:
        return 'expired'
    app = None
    stock_calls = 0
    def request(method, params):
        nonlocal app, stock_calls
        _require(method == (inventory.METHOD if args.kind=='stock' else api.SETTLEMENT))
        _require(finance._now() <= expiry)
        if args.kind == 'stock':
            # Count attempts, including failed calls, across deltas, checkpoint
            # anchors, active barcode reads and optional zero-stock lookups.
            _require(stock_calls < STOCK_MAX_CALLS)
            stock_calls += 1
        if app is None:
            credential = Path(os.environ['CREDENTIALS_DIRECTORY'])/'app.json'
            app = _read(credential,limit=65536)
        return api.call(method,params,app,timeout=35)

    if args.kind == 'stock':
        _require(not args.config and not args.max_calls)
        return update_stock(args.output,lambda params: request(inventory.METHOD,params))
    _require(args.config and args.max_calls)
    config = _read(Path(args.config),limit=65536)
    return update_settlement(args.output,config,request,args.max_calls)


def main(argv=None):
    parser = argparse.ArgumentParser(description='按现有授权只读更新库存或销售结算快照')
    parser.add_argument('kind',choices=('stock','settlement'))
    parser.add_argument('--config')
    parser.add_argument('--max-calls',type=int,choices=range(12,finance.MAX_CALLS+1))
    parser.add_argument('--output',required=True)
    parser.add_argument('--until',required=True)
    args=parser.parse_args(argv)
    try:
        result = run(args)
    except inventory.Pending:
        print('库存已保留断点，下轮继续，线上快照保持不变')
        return 0
    except Exception as exc:
        print('只读同步未发布，请核对任务配置、授权、预算和数据完整性',type(exc).__name__)
        return 1
    print(args.kind, result)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
