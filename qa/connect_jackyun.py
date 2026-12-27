"""Connect this Mac to the existing Jackyun self-use app. Run only from a private terminal."""
import argparse
from contextlib import closing
import http.client
import stat
import socket
import ssl
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT))
import jky_order_audit as audit
from jky_local_catalog import ROOT, store

CLI=ROOT/'bin'/'jky-cli'
ALLOWED=frozenset((audit.api.SALES,audit.OUT,audit.api.STOCK,audit.LIST,audit.TYPES,audit.VENDOR))


class MissingAuthorization(Exception):
    pass


def call(method,params):
    if method not in ALLOWED:
        raise ValueError('只允许核对指定订单及其关联价格')
    # Order numbers and barcodes must not appear in the OS process list.
    with tempfile.NamedTemporaryFile('w',dir=ROOT,suffix='.json',encoding='utf-8') as tmp:
        json.dump(params,tmp,ensure_ascii=False,allow_nan=False)
        tmp.flush()
        result=subprocess.run([str(CLI),'api','call','--method',method,'--file',tmp.name],
                              timeout=45,capture_output=True,stdin=subprocess.DEVNULL)
    if result.returncode:
        if '未找到 appkey/appsecret' in (result.stderr+result.stdout).decode('utf8','ignore').lower():
            raise MissingAuthorization()
        raise OSError('官方 CLI 查询失败')
    if not 0<len(result.stdout)<=4_000_000:
        raise ValueError('查询结果大小不符合预期')
    return json.loads(result.stdout,parse_float=Decimal,parse_constant=audit.api._reject_constant,
                      object_pairs_hook=audit.api._unique)


def read_sample():
    if ROOT.is_symlink() or ROOT.stat().st_mode & 0o077:
        raise ValueError('需要私有目录')
    source=ROOT/'order_sample.json'
    if source.is_symlink() or not source.is_file() or source.stat().st_mode & 0o077 or source.stat().st_size>250000:
        raise ValueError('抽查样本不可用')
    sample=json.loads(source.read_text(encoding='utf8'))
    numbers, _=audit._sample(sample)
    return sample,numbers


def save_result(sample, report, via):
    if read_sample()[0]!=sample:
        raise ValueError('抽样已切换')
    report['via']=via
    if len(json.dumps(report,ensure_ascii=False,separators=(',',':')).encode('utf8'))>250000:
        raise ValueError('核对报告过大，保留上次结果')
    store(ROOT,'order_audit.json',report)
    return report


def preflight(*, window=False):
    try:
        if window:
            if ROOT.is_symlink() or ROOT.parent.is_symlink() or ROOT.stat().st_mode&0o077:
                raise ValueError
        elif len(read_sample()[1])!=5:
            raise ValueError('抽样数量有误')
    except (OSError,ValueError,KeyError,TypeError):
        raise ValueError('请先确认本机的五笔抽查订单') from None
    # No credentials or HTTP request. Check the official TLS endpoint before opening Keychain.
    with closing(http.client.HTTPSConnection(audit.api.HOST,timeout=8)) as gateway:
        gateway.connect()


def _refresh_orders(sample, fetch, via, *, packages=None, channels=None):
    # Reuse the validated sales response. Only the projection is written to the ERP.
    from qa.jky_intake import publish_orders
    sales = None
    def capture(method, params):
        nonlocal sales
        response = fetch(method,params)
        if method == audit.api.SALES:
            sales = response
        return response
    report = audit.collect(sample,capture)
    if read_sample()[0]!=sample:
        raise ValueError('抽样已切换')
    try:
        publish_orders(ROOT,sample,sales,packages=packages,channels=channels)
    except (OSError, ValueError, ArithmeticError, KeyError, TypeError, RecursionError):
        report['issues'].append('本轮原单字段或修改时间不完整，ERP 订单未刷新。')
    return save_result(sample,report,via)


def mac_refresh(app):
    if (type(app) is not dict or set(app)!={'app_key','app_secret'} or
            any(type(v) is not str or not 5<=len(v)<=256 or not v.isascii() or
                not v.isprintable() or '*' in v or any(c.isspace() for c in v) for v in app.values())):
        raise ValueError('应用凭证格式不正确')
    sample,numbers=read_sample()
    if len(numbers)!=5:
        raise ValueError('请先确认本机的五笔抽查订单')
    # Only the collector supplies these parameters. Never accept method names from the GUI.
    def read(method,params):
        if method not in ALLOWED:
            raise ValueError('非核对接口')
        if method==audit.api.SALES and params!=audit.orders_request(numbers):
            raise ValueError('超出抽查范围')
        return audit.api._send_read(method, params, app, 20, 4_000_000)
    from jky_packages import Lookup, METHOD
    packages=Lookup(lambda params: audit.api.call(METHOD, params, app, timeout=20))
    import jky_channels
    channels=jky_channels.Lookup(lambda p: audit.api.call(jky_channels.METHOD,p,app,timeout=20))
    return _refresh_orders(sample,read,'local-api',packages=packages,channels=channels)


def window_refresh(app):
    """Use the existing credential only. No configurable method, arbitrary time or output path."""
    import fcntl
    from datetime import timedelta
    from order_snapshot import _now, METHOD
    import sales_reader
    import jky_channels
    import jky_packages
    if (type(app) is not dict or set(app)!={'app_key','app_secret'} or
            any(type(v) is not str or not 5<=len(v)<=256 or not v.isascii() or
                not v.isprintable() or '*' in v or any(c.isspace() for c in v) for v in app.values())):
        raise ValueError('凭证格式无效')
    if ROOT.is_symlink() or ROOT.parent.is_symlink() or ROOT.stat().st_mode&0o077 or ROOT.stat().st_uid!=os.geteuid():
        raise ValueError('本机目录权限异常')
    path=ROOT/'orders-window.sqlite3'
    with open(ROOT/'.window.lock','a',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def get(method):
            def fetch(params):
                response=audit.api.call(method,params,app,timeout=25)
                if method==METHOD:
                    # Stop on restricted or masked data instead of replacing an intact snapshot.
                    result=response.get('result')
                    if not isinstance(result,dict) or result.get('noPrivilegeItem') or result.get('desensitizationItem'):
                        raise ValueError('销售数据权限不足')
                return response
            return fetch
        return sales_reader.refresh(path,get(METHOD),_now()-timedelta(minutes=2),
                    hours=24,segment_hours=6,application=app['app_key'],
                    package_fetch=get(jky_packages.METHOD),channel_fetch=get(jky_channels.METHOD),
                    group_read=False,require_rows=True)


def pipe_refresh(*, window=False, month=False, brands=False, invoices=False):
    # The native app passes credentials once through an anonymous pipe, never argv or a file.
    if not stat.S_ISFIFO(os.fstat(0).st_mode):
        raise ValueError('仅接受本机连接窗口的授权')
    raw=sys.stdin.buffer.read(2049)
    if len(raw)>2048:
        raise ValueError('凭证长度异常')
    app=json.loads(raw,object_pairs_hook=audit.api._unique)
    try:
        if invoices:
            from qa import purchase_invoice_probe, jky_budget
            if type(app) is not dict or set(app)!={'app_key','app_secret'}:
                raise ValueError('本机应用未授权')
            try:
                ok=purchase_invoice_probe.run(ROOT,app)
            except jky_budget.Exhausted:
                ok=False
            if ok:
                print('采购发票首页抽查已完成。仅保存汇总，未核定成本或登记进项。',flush=True)
            else:
                print('采购发票抽查未能核实。请检查应用订阅、查询权限、预算及响应格式。',flush=True)
            return ok
        if brands:
            import jky_goods_brand as brands_worker
            if not isinstance(app,dict) or set(app)!={'app_key','app_secret'}:
                raise ValueError('本机应用未授权')
            total,accepted,skipped=brands_worker.refresh(ROOT,lambda params: audit.api._send_read(
                brands_worker.METHOD,params,app,12,2_000_000))
            print(f'品牌档案只读查询 {total} 个货号，确认 {accepted} 个，未确认 {skipped} 个。',flush=True)
            return total == 0 or accepted > 0
        if month:
            from qa.jky_month import run
            return run(app)
        return window_refresh(app) if window else mac_refresh(app)
    finally:
        if isinstance(app,dict):
            app.clear()


def refresh():
    if CLI.is_symlink() or CLI.parent.is_symlink() or CLI.stat().st_mode & 0o022 or not CLI.is_file():
        raise ValueError('本机 CLI 不可用')
    sample,_=read_sample()
    return _refresh_orders(sample,call,'local-cli')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--mac-pipe',action='store_true',help=argparse.SUPPRESS)
    mode.add_argument('--check-network',action='store_true')
    mode.add_argument('--check-window',action='store_true',help=argparse.SUPPRESS)
    mode.add_argument('--orders-month',action='store_true',help=argparse.SUPPRESS)
    mode.add_argument('--purchase-invoices',action='store_true',help=argparse.SUPPRESS)
    mode.add_argument('--goods-brands',action='store_true',help=argparse.SUPPRESS)
    mode.add_argument('--orders-window',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    os.umask(0o077)
    try:
        if args.check_network or args.check_window:
            try:
                preflight(window=args.check_window)
            except ValueError:
                print('本机订单目录权限异常。' if args.check_window else '本机样本不完整或权限异常，需要原 5 单。')
                return 1
            except socket.gaierror:
                print('无法解析吉客云网关 open.jackyun.com，请检查本机网络和 DNS。')
                return 3
            except ssl.SSLError:
                print('吉客云 HTTPS 安全连接失败，请检查网络与系统时间。')
                return 3
            except (OSError,http.client.HTTPException):
                print('无法连接吉客云 HTTPS 网关，请检查本机网络。')
                return 3
            print('本机样本可读，吉客云网关 HTTPS 连接正常。')
            return 0
        if args.purchase_invoices:
            return 0 if pipe_refresh(invoices=True) else 7
        if args.goods_brands:
            return 0 if pipe_refresh(brands=True) else 7
        if args.orders_month:
            return 0 if pipe_refresh(month=True) else 7
        if args.orders_window:
            state=pipe_refresh(window=True)
            if state['state']=='pending':
                print('已保存进度，未覆盖原快照。再次运行继续取数。')
                return 6
            print('按修改时间完成同步，共',state['total'],'行。跳过删除、空单或格式异常的订单',state['excluded_orders'],'笔。')
            return 0
        report=pipe_refresh() if args.mac_pipe else refresh()
    except MissingAuthorization:
        print('本机尚未完成吉客云 API 授权。原核对结果已保留。')
        return 2
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError,subprocess.TimeoutExpired,RecursionError):
        print('本机直连核对未完成，未替换旧结果。请检查现有应用、查询权限、网络和原单信息。')
        return 1
    rows=report['rows']
    print('本机直连成功。',report['time'],len(set(r['order_no'] for r in rows)),'单，',len(rows),'行。')
    print('双号齐全',sum(bool(r.get('web_order_no')) for r in rows),'行，销售金额核平',
          sum(bool(r.get('amount_checked')) for r in rows),'行。')
    for issue in report['issues']:
        print(issue)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
