"""Stage monthly JKY sales, customer offers and refund warnings. Offline, no ledger writes.

Run python3 -B -m qa.month_web_evidence --help. The target must be a disposable
private order snapshot in the local temporary directory. Existing files are never replaced.
"""
import argparse
from collections import Counter
from contextlib import closing, ExitStack
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from zipfile import BadZipFile

import order_snapshot as snap
from jky_local_catalog import ROOT
from qa import invoice_source_review as review, invoice_web_screen as screen, local_wms, month_export, quote_export
from sales_amounts import _parse_cents


FIELDS = '订单编号 网店订单号 订单状态 客户编号 销售渠道 货品编号 规格 数量 单价 赠品'.split()
KEY = 'order_no web_order_no ordered_at sku goods_name spec qty gift source_sale_unit_cents sale_cents'.split()


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _stamp(path):
    st = path.lstat()
    _require(not path.is_symlink() and path.is_file() and st.st_uid == os.geteuid(), '仅允许本机原始工作簿')
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _snapshot(path, start, end, digest, *, previous=False):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        meta, = db.execute('SELECT format,start,end,size FROM snapshot LIMIT 2')
        _require(0 < meta[3] <= 600000 and db.execute('SELECT count(*) FROM lines').fetchone()[0] == meta[3],
                 '订单快照行数异常')
        _require(previous or (meta[1] <= start and end <= meta[2]), '月表超出已采集范围')
        # Bind the complete selected workbook, including customer codes and channels.
        # A copied snapshot of the same export can never count as a second source.
        found = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='imported_days'").fetchone()
        _require(previous or found, '目标不是已完成月度核对的隔离快照')
        if found:
            days = db.execute("""SELECT count(*),count(DISTINCT day),sum(digest=?)
                                 FROM imported_days WHERE day BETWEEN ? AND ?""",
                              (digest, start[:10], end[:10])).fetchone()
            if previous:
                _require(not days[2], '相同月表不能当作历史原单')
            else:
                count = (date.fromisoformat(end[:10])-date.fromisoformat(start[:10])).days + 1
                _require(days == (count, count, count), '销售月表与隔离快照导入记录不一致')
        columns = snap.line_columns(meta[0])
        rows = db.execute(f"""SELECT line_id,status,{','.join(KEY)} FROM (SELECT {columns} FROM lines)
                              WHERE ordered_at BETWEEN ? AND ?""", (start, end))
        return {r[0]: (r[1], r[2:]) for r in rows}


def _orders(path, sales, baseline, start, end, orders, lines):
    digest = hashlib.sha256(Path(sales).read_bytes()).hexdigest()
    current = _snapshot(path, start, end, digest)
    prior = _snapshot(baseline, start, end, digest, previous=True) if baseline else {}
    _require(len(current) == lines and len({key[0] for _,key in current.values()}) == orders,
             '订单快照与预期单量或行数不符')
    pending = Counter(current.values())
    unverified = set()
    changes = 0
    for line, (status, key) in current.items():
        old = prior.get(line)
        if not old or old[1] != key:
            unverified.add(key)
        elif old[0] != status:
            changes += 1
    rows = []
    for row in quote_export.read(sales, FIELDS + ['下单时间','金额','货品名称']):
        status = month_export.STATUS.get(row['订单状态'].replace('-', ''))
        key = (snap._text(row['订单编号']), snap._single_number(row['网店订单号']),
               month_export.serial(row['下单时间']), snap._label(row['货品编号']),
               snap._label(row['货品名称']), snap._label(row['规格']), screen._integer(row['数量']),
               {'是':1, '否':0}.get(row['赠品']), _parse_cents(row['单价']), _parse_cents(row['金额']))
        _require(status and key[0] and key[6] and key[7] is not None and pending[status, key] > 0,
                 '销售明细与快照不符，请核对双单号、状态、时间、商品、数量和金额')
        pending[status, key] -= 1
        entry = {k:row[k] for k in FIELDS}
        # A sale loaded from this workbook is not its own corroborating evidence.
        if key in unverified:
            entry['same_source'] = True
        rows.append(entry)
    _require(len(rows) == lines and not any(pending.values()), '销售明细行数不足')
    return rows, changes


def _remove_new(target, stat):
    if target.exists() and os.path.samestat(target.lstat(), stat):
        target.unlink()


def _write_new(target, doc, limit, stack):
    raw = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    _require(len(raw) < limit, '本机资料过大，请分期处理')
    with open(target,'xb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as f:
        stack.callback(_remove_new, target, os.fstat(f.fileno()))
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def build(orders, sales, quotes, after, *, baseline=None, start='2026-11-26', end='2026-12-25',
          order_count=18882, line_count=23020, sheets=33, active=17, active_rows=121, cases=1222):
    """Reconcile counts and identities first. Return only aggregate metrics."""
    _require(os.getenv('ERP_LOCAL_CONTEXT') == 'acceptance' and os.getenv('ERP_FULL_SUITE') != '1',
             '仅限本机验收账套')
    path = Path(orders).absolute()
    folder = path.parent.resolve()
    _require(Path(tempfile.gettempdir()).resolve() in folder.parents and folder != ROOT.resolve(),
             '请使用临时隔离目录，禁止更改原账套')
    identity = local_wms._identity(path)
    web, warning = path.with_name('quote-web.json'), path.with_name(screen.FILE)
    _require(not any(os.path.lexists(p) for p in (web, warning)), '已存在报价或售后资料，请使用全新隔离目录')
    _require(0 <= (date.fromisoformat(end)-date.fromisoformat(start)).days < 30, '下单时间须为 1 到 30 天')
    files = tuple(map(Path,(sales,quotes,after)))
    stamps = tuple(map(_stamp,files))
    for f in files:
        screen._original(f)
    if baseline:
        baseline = Path(baseline).absolute()
        old = local_wms._private_file(baseline)
        _require(old[1:3] != identity[1:3] and old[4] < stamps[0][3], '历史快照必须独立且早于本次销售导出')
    offers = list(quote_export.read(quotes,screen.QUOTES))
    prices = [r for r in offers if r['状态']=='已生效' and not r['作废时间']]
    headers = {}
    for row in offers:
        ref = row['客户报价单号']
        head = tuple(row[k] for k in screen.QUOTES[1:7])
        _require(ref and headers.setdefault(ref,head)==head, '报价单头重复冲突或单号缺失')
    _require(prices and len(headers)==sheets and len({r['客户报价单号'] for r in prices})==active
             and len(prices)==active_rows and not list(quote_export.read(quotes,['阶梯报价'],2)),
             '请核对报价总单量、生效单量、明细行数及阶梯价')
    refunds = screen._cases(quote_export.read(after,screen.AFTER))
    _require(refunds and len(refunds)==cases,'售后单量与预期不符')
    rows, changed = _orders(path,sales,baseline,start+' 00:00:00',snap.checked_until(end),order_count,line_count)
    same = sum(bool(r.get('same_source')) for r in rows)
    with ExitStack() as cleanup:
        _write_new(web,dict(orders=rows,quotes=prices),64000000,cleanup)
        data = screen._warnings(path,screen._bound(path),offers,prices,refunds)
        _require(len(data['matches']) <= 50000,'售后关联过多，请分期处理')
        data['order_through'] = end
        _write_new(warning,data,16000000,cleanup)
        result = review.read(path,start,end)
        checked = result.get('web_screen')
        _require(checked and not checked.get('unavailable') and checked['cases']==cases
                 and checked['active']==active and checked['active_rows']==active_rows,
                 '售后或报价档案未能重新载入')
        _require(identity == local_wms._identity(path) and stamps == tuple(map(_stamp,files))
                 and (not baseline or old==local_wms._private_file(baseline))
                 and screen._bound(path)==data['bound'], '核对过程中原始数据变化，请重试')
        summary = dict(start=start,end=end,order_count=order_count,line_count=line_count,same_source=same,
                       status_changed=changed,quote_sheets=sheets,active=active,active_rows=active_rows,
                       preflight={k:v for k,v in result.items() if type(v) is int},
                       web_refunds={k:v for k,v in checked.items() if type(v) is int})
        cleanup.pop_all()
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('orders','sales','quotes','after','baseline'):
        parser.add_argument('--'+name,type=Path,required=name!='baseline')
    parser.add_argument('--start',default='2026-11-26')
    parser.add_argument('--end',default='2026-12-25')
    for name,default in [('order-count',18882),('line-count',23020),('sheets',33),
                         ('active',17),('active-rows',121),('cases',1222)]:
        parser.add_argument('--'+name,type=int,default=default)
    args = parser.parse_args()
    os.environ.setdefault('ERP_LOCAL_CONTEXT','acceptance')
    try:
        print(json.dumps(build(**vars(args)),ensure_ascii=False))
    except (OSError, ValueError, KeyError, ArithmeticError, sqlite3.Error, BadZipFile, month_export.E.ParseError):
        parser.exit(1,'未生成资料，请核对隔离目录、快照、月表和预期总数。\n')


if __name__=='__main__':
    main()
