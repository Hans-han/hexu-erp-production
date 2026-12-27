"""Bounded, read-only Jackyun sales feed. No raw responses, credential files or ledger imports."""
import argparse
import hashlib
import itertools
import re
import tempfile
import jackyun_api
import jky_packages
import jky_channels
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import order_snapshot as snap
import sales_delivery


MAX_CALLS = 20
PAGE_SIZE = 200
SECOND = timedelta(seconds=1)


class _Pause(Exception):
    """No more requests in this invocation. The incomplete segment is discarded."""


def _write_state(file, header, orders, rows, deliveries):
    """Stream projected rows to keep the bounded worker below its memory limit."""
    checksum = hashlib.sha256()
    fd, name = tempfile.mkstemp(dir=file.parent, prefix='.sales-resume-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            for value in itertools.chain([header], orders, rows, deliveries):
                line = (json.dumps(value, ensure_ascii=False, separators=(',', ':'))+'\n').encode()
                stream.write(line)
                checksum.update(line)
            stream.write(checksum.hexdigest().encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, file)
    finally:
        Path(name).unlink(missing_ok=True)


def _read_state(file, scope, lower, end, hours):
    # Never resume after a change of application, published snapshot or duration.
    if file.is_symlink() or not file.is_file() or file.stat().st_mode & 0o077:
        raise ValueError('销售单续采文件权限异常')
    checksum = hashlib.sha256()
    with file.open('rb') as stream:
        def take():
            # The v5 projection includes combination and trade names, warehouse
            # labels and both units. Keep room for full-length UTF-8 text fields.
            line = stream.readline(32768)
            if not line.endswith(b'\n'):
                raise ValueError('销售单续采记录不完整')
            checksum.update(line)
            return json.loads(line)
        h = take()
        if not isinstance(h, dict) or set(h) != {'scope','until','next','width','excluded','orders','rows'}:
            raise ValueError('销售单续采格式异常')
        if h['scope'] != scope:
            return None
        anchor = snap.date_time(h['until'])
        upper = snap.date_time(h['next'])
        start = anchor - timedelta(hours=hours) + SECOND
        if not start <= upper <= anchor <= end or anchor < lower:
            return None
        for k, limit in (('width', hours*3600),('orders',snap.MAX_ORDERS),
                         ('excluded',snap.MAX_ORDERS),('rows',snap.MAX_LINES)):
            if type(h[k]) is not int or not 0 <= h[k] <= limit:
                raise ValueError('销售单续采范围异常')
        orders = set()
        for _ in range(h['orders']):
            key = take()
            if not isinstance(key,str) or not re.fullmatch(r'JKY-[0-9a-f]{64}',key):
                raise ValueError('销售单续采标记异常')
            orders.add(key)
        rows = [snap._checked_row(take()) for _ in range(h['rows'])]
        if len(orders)!=h['orders'] or not h['width'] or not 0 <= len(orders)-h['excluded'] <= len(rows):
            raise ValueError('销售单续采校验失败')
        deliveries = [sales_delivery.checked(take()) for _ in range(len(orders)-h['excluded'])]
        sales_delivery.verify_orders(deliveries, rows)
        if stream.read(65) != checksum.hexdigest().encode():
            raise ValueError('销售单续采校验失败')
    return start, anchor, upper, h['width'], h['excluded'], orders, rows, deliveries


def refresh(path, fetch, end, hours=24, *, application='', segment_hours=None, history=None, package_fetch=None, channel_fetch=None, group_read=True, require_rows=False):
    if type(hours) is not int or not 1 <= hours <= 168:
        raise ValueError('销售单同步小时数无效')
    target = Path(path)
    if target.is_symlink() or not str(path).strip():
        raise ValueError('销售单快照路径无效')
    target.parent.mkdir(parents=True, exist_ok=True)
    file = target.with_name(target.name + '.resume')
    if history:
        if Path(history).resolve() in (file.resolve(),target.resolve()) or not application:
            raise ValueError('历史档案需独立路径和已确认的应用')
        import jky_history
    prior = snap.page(path)
    scope = hashlib.sha256(json.dumps([snap.FORMAT, 'delivery-v1', application, hours, prior['end'],
                                      prior['observed_at'], prior['total']]).encode()).hexdigest()
    end = end.replace(microsecond=0)
    start = end - timedelta(hours=hours) + SECOND
    # Read newest segments first. A cursor is never carried between runs.
    if segment_hours is None:
        segment_hours = hours
    if type(segment_hours) is not int or not 1 <= segment_hours <= 168:
        raise ValueError('销售单分段小时数无效')
    maximum = min(hours,segment_hours)*3600
    upper, width, excluded, orders, rows, deliveries = end, maximum, 0, set(), [], []
    if file.exists() or file.is_symlink():
        try:
            # At 20k orders, eight six-hourly invocations may be required
            # after subdivision. Publications still use the original cut-off.
            state = _read_state(file, scope, end-timedelta(hours=48), end, hours)
        except (ValueError, TypeError, RecursionError, OverflowError):
            if not file.is_symlink() and file.is_file():
                file.unlink()
            raise ValueError('销售单续采校验失败，保留原快照') from None
        if state:
            start, end, upper, width, excluded, orders, rows, deliveries = state
        else:
            file.unlink()
    if prior['end'] and prior['end'] > end.strftime(snap.TIME_FORMAT):
        raise ValueError('不允许回退到更早的销售单快照')

    def checkpoint():
        header = dict(scope=scope, until=end.strftime(snap.TIME_FORMAT), next=upper.strftime(snap.TIME_FORMAT),
                      width=width, excluded=excluded, orders=len(orders), rows=len(rows))
        _write_state(file, header, orders, rows, deliveries)

    class Split(Exception):
        pass

    calls = 0
    def lookup(reader, params):
        nonlocal calls
        # Preserve the original per-run ceiling, including unsuccessful catalogue lookups.
        if calls >= MAX_CALLS:
            return None
        calls += 1
        return reader(params)
    packages = jky_packages.Lookup(lambda p: lookup(package_fetch,p)) if package_fetch else None
    channels = jky_channels.Lookup(lambda p: lookup(channel_fetch,p)) if channel_fetch else None

    def bounded(params):
        nonlocal calls
        if calls >= MAX_CALLS:
            raise _Pause
        calls += 1
        response = fetch(params)
        # A declared volume beyond the entire run budget is best split
        # immediately. Detailed checks on each subwindow stay in snap.collect.
        if params['pageIndex'] == 0 and isinstance(response,dict) and str(response.get('code')) == '200':
            result = response.get('result')
            data = result.get('data') if isinstance(result,dict) else None
            if isinstance(data,dict) and 'totalResults' in data:
                total = snap.whole(data['totalResults'])
                if total > snap.MAX_ORDERS:
                    raise ValueError('销售单完整窗口超限，保留原快照')
                if total > PAGE_SIZE * MAX_CALLS:
                    raise Split
        return response

    while upper >= start:
        first = max(start, upper - timedelta(seconds=width-1))
        before = calls
        versions = {} if history else None
        try:
            part = snap.collect(first.strftime(snap.TIME_FORMAT), upper.strftime(snap.TIME_FORMAT),
                                bounded, page_size=PAGE_SIZE, newer_orders=orders, newer_lines=len(rows), archive=versions, packages=packages,
                                channels=channels, deliveries=deliveries)
        except (_Pause, Split) as reason:
            if isinstance(reason, Split) or calls-before == MAX_CALLS:
                if first == upper:
                    raise ValueError('一秒内订单已超单轮上限，保留原快照')
                width = max(1, int((upper-first+SECOND).total_seconds())//2)
                if calls < MAX_CALLS:
                    continue
            checkpoint()
            return dict(state='pending',start=start.strftime(snap.TIME_FORMAT),end=end.strftime(snap.TIME_FORMAT),
                        total=len(rows), excluded_orders=excluded)
        if len(orders)>snap.MAX_ORDERS or len(rows)+len(part['rows'])>snap.MAX_LINES:
            raise ValueError('销售单完整窗口超限，保留原快照')
        if history:
            try:
                jky_history.record(history,application,part,versions)
            except jky_history.ERRORS:
                # The optional index must not block the main snapshot publication.
                print('历史归档失败，当前销售快照继续采集，请核对历史覆盖区间',file=sys.stderr)
        rows.extend(part['rows'])
        excluded += part['excluded_orders']
        upper = first - SECOND
        if calls-before < MAX_CALLS//4:
            width = min(maximum, width*2)
        if upper >= start:
            checkpoint()

    result = dict(start=start.strftime(snap.TIME_FORMAT), end=end.strftime(snap.TIME_FORMAT),
                  observed_at=snap._now().strftime(snap.TIME_FORMAT), excluded_orders=excluded, rows=rows)
    if (excluded or require_rows) and not rows:
        raise ValueError('没有可展示的销售单')
    current = snap.page(path)
    if any(prior[k] != current[k] for k in ('end','observed_at','total')):
        raise ValueError('销售单快照已更新，停止覆盖')
    snap.publish(path,result,group_read=group_read,deliveries=deliveries)
    stored = snap.page(path)
    if (stored['state'] not in ('ready','stale') or stored['total'] != len(rows)
            or stored['end'] != result['end']):
        raise ValueError('销售单快照回读失败')
    file.unlink(missing_ok=True)
    return stored


def run(args):
    expiry=datetime.strptime(args.until,snap.TIME_FORMAT)
    if snap._now()>expiry:
        print("已到查询截止时间，保留上次销售单快照")
        return
    app=json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"])/"app.json").read_text())
    env=dict(HOME="/nonexistent",LANG="C.UTF-8",PATH="/usr/bin:/bin",
             JKY_APP_KEY=app["app_key"],JKY_APP_SECRET=app["app_secret"])
    if not env["JKY_APP_KEY"] or not env["JKY_APP_SECRET"]:
        raise ValueError("缺少销售单凭证")
    calls = 0
    def fetch(params, method=snap.METHOD):
        nonlocal calls
        if snap._now()>expiry or calls>=MAX_CALLS:
            raise ValueError("达到本轮查询上限，保留上次完整销售单快照")
        calls+=1
        if not args.cli:
            return jackyun_api.call(method, params, app, timeout=45)
        p=subprocess.run([args.cli,"api","call","--method",snap.METHOD,"--json",json.dumps(params)],
                         env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=45)
        if p.returncode or len(p.stdout)>24000000:
            raise ValueError("销售单请求失败或单页数据过大")
        return json.loads(p.stdout,parse_float=Decimal)
    # The legacy CLI exposes query parameters in argv. Only use the direct reader for kit lookups.
    package_fetch = None if args.cli else lambda params: fetch(params,jky_packages.METHOD)
    channel_fetch = None if args.cli else lambda params: fetch(params,jky_channels.METHOD)
    result=refresh(args.output,fetch,snap._now()-timedelta(minutes=2),args.hours,
                   package_fetch=package_fetch,channel_fetch=channel_fetch,
                   application=app['app_key'],segment_hours=6,history=getattr(args,'history',None))
    if result['state']=='pending':
        print('sales window pending',result['start'],result['end'],'pages',calls,
              'checked lines',result['total'],'excluded',result['excluded_orders'])
        return
    print("sales window",result["start"],result["end"],"pages",calls,"lines",result["total"],
          "excluded",result["excluded_orders"],"checked rows",len(result["rows"]),
          "amounts available",sum(row["amount_cents"] is not None for row in result["rows"]))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--cli", help="显式选择 CLI，默认通过 HTTPS API 读取")
    parser.add_argument("--output",required=True)
    parser.add_argument("--history",help="可选，使用相同采集结果同步保存独立的销售历史，不增加外部请求")
    parser.add_argument("--until",required=True)
    parser.add_argument("--hours",type=int,choices=range(1,169),default=24)
    try:
        run(parser.parse_args())
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError, RecursionError) as exc:
        # upstream exceptions may contain personal data or credentials
        tb=exc.__traceback__
        while tb.tb_next:
            tb=tb.tb_next
        print("sales sync failed",type(exc).__name__,Path(tb.tb_frame.f_code.co_filename).name,tb.tb_lineno,file=sys.stderr)
        sys.exit(1)
