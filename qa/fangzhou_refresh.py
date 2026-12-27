"""One local Excel intake cycle. No publication to cloud, no remote API or scheduler setup."""
import argparse
from collections import defaultdict
from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
import unicodedata
from unittest.mock import patch
import zipfile

from qa import fangzhou_days as days
from qa import fangzhou_spend_import as sheets
from qa import local_qc_reports as qc
from qa import local_video_materials as video

KINDS = ('live', 'goods', 'standard')


def _kind(path):
    name = unicodedata.normalize('NFKC', path.name)
    for kind, label in sheets._SOURCES.items():
        if name.startswith('营销投放数据-' + label + '-账户列表-'):
            return kind
    return None


def _copy(path, dest):
    # Downloads may still be in progress. Only parse a stable private copy.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as src:
        start = os.fstat(src.fileno())
        if (not stat.S_ISREG(start.st_mode) or start.st_uid != os.geteuid()
                or not 0 < start.st_size <= sheets.MAX_BYTES):
            raise ValueError('文件未下载完成或过大')
        raw = src.read(sheets.MAX_BYTES + 1)
        if (len(raw) != start.st_size or start.st_mtime_ns != os.fstat(src.fileno()).st_mtime_ns
                or not os.path.samestat(start, path.lstat())):
            raise ValueError('文件正在更新')
    with dest.open('xb') as out:
        out.write(raw)
    return raw


def _batches(downloads, capture_day, temporary, baseline):
    # Select by business dates inside the workbook, NOT by the download order.
    # A 77-byte rate-limit response sometimes precedes a valid "(1).xlsx" retry.
    groups = defaultdict(dict)
    incomplete = set()
    seen = {}
    total = 0
    for path in downloads.glob('营销投放数据-巨量千川*账户列表-*.xlsx'):
        kind = _kind(path)
        if not kind or days._observed(path).date() != capture_day:
            continue
        total += 1
        if total > 60:
            raise ValueError('下载目录候选过多，请单独放入本次导出')
        copied = temporary / path.name
        raw = _copy(path, copied)
        identity = kind, re.sub(r' \(\d+\)\.xlsx$', '.xlsx', path.name)
        if not zipfile.is_zipfile(copied):
            incomplete.add(identity)
            continue
        if identity in seen:
            if seen[identity].read_bytes() != raw:
                raise ValueError('同一导出存在不同版本')
            continue
        seen[identity] = copied
        agent, rows = sheets._load(copied, kind)
        dates = tuple(sorted({d for d, _ in rows}))
        if baseline and agent != baseline['agent_id']:
            raise ValueError('代理商与本地快照不一致')
        if baseline and all(day in baseline['days'] and
                            days._observed(path) < days._window(baseline['days'][day], day)[0]
                            for day in dates):
            continue
        groups[dates].setdefault(kind, []).append(copied)
    if incomplete.difference(seen):
        raise ValueError('有方舟报表下载失败，保留旧快照')
    if not seen:
        raise ValueError('暂无当天导出的千川账户表')
    batches = []
    for dates, parts in sorted(groups.items()):
        if set(parts) != set(KINDS) or len({len(x) for x in parts.values()}) != 1:
            raise ValueError('同期三种渠道未齐，保留旧快照')
        last = None
        for triple in zip(*(sorted(parts[k], key=days._observed) for k in KINDS)):
            stamps = [days._observed(p) for p in triple]
            if (last and min(stamps) <= last) or max(stamps) - min(stamps) > days.WINDOW:
                raise ValueError('三份渠道报表跨时段或批次重叠')
            last = max(stamps)
            batches.append((max(dates), min(stamps), triple))
    return [triple for _, _, triple in sorted(batches)], len(seen)


def refresh(folder, downloads, *, now=None):
    folder = Path(folder).absolute()
    source = folder / 'orders-partial.sqlite3'
    if (folder.resolve() != folder or folder.name != 'jky-private' or folder.parent.name != 'data'
            or not re.fullmatch(r'validation-\d{8}-live', folder.parent.parent.name)
            or not source.is_file() or source.is_symlink() or os.getenv('ERP_FULL_SUITE') == '1'
            or os.getenv('ERP_LOCAL_CONTEXT', 'acceptance') != 'acceptance'
            or (folder/'daily.json').exists() or (folder/'daily.json').is_symlink()):
        raise ValueError('请选择独立 validation-YYYYMMDD-live/data/jky-private 验收目录')
    with patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_JKY_ORDERS_FILE=str(source)):
        return _run(folder, downloads, now)


def _run(folder, downloads, now):
    today = (now or datetime.now(days.TZ)).astimezone(days.TZ).date()
    raw = qc._private(folder / 'ads.json', 32*1024*1024)
    base = qc._feed(raw, '2000-01-01', '2099-12-31')
    before = days._read_doc(folder)
    with TemporaryDirectory(prefix='fangzhou-xlsx-') as tmp:
        batches, files = _batches(Path(downloads), today, Path(tmp), before)
        if batches:
            days.publish(folder, batches)
    after = days._read_doc(folder)
    feed = days.combine(base, after)
    day = max(after['days'])
    period = after['days'][day]
    rows = feed['days'][day]
    material = folder / f'fangzhou-material-{day}.json'
    result = dict(updated=before != after, files=files, batches=len(batches), through=day,
                  observed_from=period['observed_from'], observed_to=period['observed_to'],
                  accounts=len(rows), today=day == today.isoformat(),
                  standard_cents=sum(r['standard_cents'] for r in rows),
                  full_cents=sum(r['cost_cents'] for r in rows), materials='missing')
    if material.exists():
        try:
            snap = video._daily(material, day)
            ref = days.reference(snap, feed)
            result.update(materials='reference' if ref else 'pending', captured_at=snap['captured_at'],
                          capture_source=snap['capture_source'])
            if ref:
                result.update(first_bps=ref['first_bps'], quality_bps=ref['quality_bps'])
        except (ValueError, OSError, LookupError, OverflowError, TypeError, RecursionError):
            result['materials'] = 'invalid'
    return result


def main():
    p = argparse.ArgumentParser(description='从方舟原始 Excel 更新独立私有验收副本')
    p.add_argument('folder', type=Path)
    p.add_argument('--downloads', type=Path, default=Path.home()/'Downloads')
    args = p.parse_args()
    try:
        report = refresh(args.folder, args.downloads)
    except ValueError as exc:
        # Parser errors can include source values. Only surface fixed intake reasons.
        safe = {'暂无当天导出的千川账户表', '同期三种渠道未齐，保留旧快照',
                '三份渠道报表跨时段或批次重叠', '有方舟报表下载失败，保留旧快照',
                '请选择独立 validation-YYYYMMDD-live/data/jky-private 验收目录'}
        print(str(exc) if str(exc) in safe else '方舟报表校验未通过，请核对时间、账户、归属和金额。')
        return 1
    except (OSError, LookupError, OverflowError, TypeError, RecursionError, zipfile.BadZipFile):
        print('本机报表不可用，请检查私有验收目录与文件完整性。')
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['today'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
