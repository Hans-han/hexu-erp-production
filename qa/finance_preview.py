"""Loopback preview with separate credentials, session cookies and ledgers.

python3 -B -m qa.finance_preview --rehearsal   # disposable historical replay
python3 -B -m qa.finance_preview --local       # existing offline acceptance book
python3 -B -m qa.finance_preview --local --validation 20261226  # independent developer copy, needs npm run build:acceptance
"""
import argparse
import errno
import os
import re
from contextlib import ExitStack, nullcontext
from pathlib import Path
import signal
import sys
from unittest.mock import patch

import server
from qa import finance_rehearsal, local_jky_erp as local, focus_worker
from qa.three_roles_local import Server, Quiet, make_server


def validation_folder(label):
    """Only an explicitly selected, private, non-symlinked validation copy."""
    if not re.fullmatch(r'[0-9]{8}(?:-[a-z0-9]{1,12})?', label):
        raise ValueError('验收副本标识无效')
    root = finance_rehearsal.PRIVATE / ('validation-' + label)
    folder = root / 'data' / 'jky-private'
    for part in (finance_rehearsal.PRIVATE,root,root/'data',folder):
        if (part.resolve() != part or not part.is_dir() or part.stat().st_uid != os.geteuid()
                or part.stat().st_mode & 0o077):
            raise ValueError('请使用本人私有的隔离副本目录')
    return root,folder


def preview_web(folder, validation=None):
    # Only an explicit developer validation book can opt into receipt samples.
    # Neither a URL parameter nor a client-side preference selects the bundle.
    build='web-acceptance' if validation is not None else 'web'
    ui=folder/build
    if (folder.is_symlink() or ui.is_symlink() or (ui/'index.html').is_symlink() or
            not (ui/'index.html').is_file()):
        command='build:acceptance' if validation is not None else 'build'
        raise ValueError('请先在 ui-preview 运行 npm run '+command)
    return ui


def main():
    args=argparse.ArgumentParser(description='本机财务验收，原单只读，禁用外发任务')
    mode=args.add_mutually_exclusive_group(required=True)
    mode.add_argument('--rehearsal', action='store_true',help='隔离副本和模拟凭证，退出清除')
    mode.add_argument('--local', action='store_true',help='原本机验收账本，手工操作会保留')
    args.add_argument('--port', type=int, default=0)
    args.add_argument('--validation', help='本机独立验收副本标识，例如 20261226')
    args.add_argument('--sales-export',type=Path,help='用同批销售明细一次补齐客户名称、结算对象与财务核对信息')
    args.add_argument('--open',action='store_true',help='在本机浏览器打开登录页')
    opt=args.parse_args()
    if opt.sales_export and not (opt.local and opt.validation):
        args.error('只允许在独立验收副本补齐销售导出')
    if opt.validation is not None and not opt.local:
        args.error('独立验收副本只能与 --local 一起使用')
    if not sys.stdout.isatty() or opt.port and not 1024<=opt.port<=65535:
        args.error('请在本机终端启动，使用非特权端口，勿记录临时密码')
    try:
        ui=preview_web(Path(__file__).resolve().parents[1]/'ui-preview', opt.validation)
    except ValueError as exc:
        args.error(str(exc))
    signal.signal(signal.SIGTERM, lambda *args: sys.exit(0))
    with ExitStack() as stack:
        http=stack.enter_context(make_server('127.0.0.1',opt.port,None,server_class=Server,handler_class=Quiet))
        stack.enter_context(patch.object(server,'UI_PREVIEW_WEB',ui))
        stack.enter_context(patch.object(focus_worker,'background',lambda _path:nullcontext()))
        if opt.rehearsal:
            password,report=stack.enter_context(finance_rehearsal.workspace(local_rules=True))
            print('财务演练 · 隔离副本 · 凭证模拟，退出清除',report['counts'],'审核日志',report['audit_count'])
        else:
            if opt.validation is not None:
                import source_calibration, jky_goods_brand
                try:
                    root,folder=validation_folder(opt.validation)
                except (OSError,ValueError):
                    args.error('本机验收副本不存在或目录权限不符')
                stack.enter_context(patch.object(local,'ROOT',root))
                for module in (source_calibration,jky_goods_brand):
                    stack.enter_context(patch.object(module,'ROOT',folder))
            stack.enter_context(patch.object(local,'ORDER_FILE',finance_rehearsal.ORDERS))
            password=stack.enter_context(local.workspace(keep=True,full=True,separate=True,local_rules=True))
            if opt.sales_export:
                from qa import verified_sales_import
                from zipfile import BadZipFile
                from xml.etree.ElementTree import ParseError
                import sqlite3
                try:
                    lines,names,_=verified_sales_import.refresh(folder/finance_rehearsal.ORDERS,opt.sales_export)
                    print('同批销售明细已复核',lines,'行，客户名称',names,'行，财务字段仅供核对')
                except (ValueError,KeyError,TypeError,AttributeError,ArithmeticError,OSError,BadZipFile,ParseError,sqlite3.Error):
                    args.error('销售来源或批次校验失败，请选择同批已核验的吉客云合并货品导出')
            print('本机验收账本 · 订单快照只读，手工确认的价格保留在本机')
        http.set_app(local.local_app(http.server_port,full=True))
        url=f'http://127.0.0.1:{http.server_port}/'
        print(url,local.FULL_USER,password,flush=True)
        print('登录后在「全部模块」打开「系统结构」。保持此窗口开启，按 Control+C 停止。',flush=True)
        if opt.open:
            import webbrowser
            webbrowser.open(url)
        http.serve_forever()


if __name__=='__main__':
    try:
        main()
    except OSError as exc:
        if exc.errno==errno.EADDRINUSE:
            sys.exit('此端口已占用。请检查已有的验收窗口，不要在未知服务输入密码。')
        if exc.errno in (errno.EWOULDBLOCK,errno.EAGAIN):
            sys.exit('已有本地服务在使用该账本，请查看原验收窗口。')
        raise
    except KeyboardInterrupt:
        pass
