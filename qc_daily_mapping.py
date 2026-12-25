"""Offline brand mapping for personal Qianchuan reports.

python3 -B qc_daily_mapping.py report.xlsx mapping.json

The workbook importer produces suggestions only. To verify account ownership,
use a version-2 file with by_account IDs mapped to lists of records containing
payer, brand, company_id, valid_from, valid_to and evidence_ref. Both dates are
inclusive and must come from dated ownership records; the importer never
generates or stamps such bindings.
"""
import argparse
import base64
from datetime import date
import json
import os
from pathlib import Path
import re
import tempfile

import qc_workbook


_MAX_JSON = 4 * 1024 * 1024
_MISSING = {"", "-", "—", "待核", "未知", "待确认", "未匹配"}


def _latest_day(labels):
    """Excel dates arrive as ISO. Also recognize dated Chinese and US headers."""
    parsed = []
    for label in labels:
        parts = re.split(r"[/年月-]", label.rstrip("日"))
        if len(parts) == 3 and len(parts[0]) == 4:
            year, month, day = map(int, parts)
        elif len(parts) == 3 and len(parts[-1]) in (2, 4):
            month, day, year = map(int, parts)
            if len(parts[-1]) == 2:
                year += 2000
        elif len(parts) == 2:
            month, day = map(int, parts)
            year = None
        else:
            raise ValueError("请核对月表日期")
        parsed.append((year, month, day))
    years = {y for y, _, _ in parsed if y is not None}
    if len(years) != 1 or len({m for _, m, _ in parsed}) != 1:
        raise ValueError("每张月表须属于同一月份，至少一个日期要带年份")
    year = years.pop()
    if not 2000 <= year < 2100:
        raise ValueError("请核对月表年份")
    return max(date(year, m, d) for _, m, d in parsed)


def _label(value):
    if (not isinstance(value, str) or len(value) > 180 or not value.isprintable()
            or value.strip() != value or value in _MISSING):
        raise ValueError("请核对回款主体与品牌")
    return value


def _extract(raw):
    report = qc_workbook.read_book(base64.b64encode(raw).decode("ascii"))
    latest = None
    candidates = {}
    missing_names = 0
    for line in report["text"].split("\n"):
        cells = line.split("\t")
        if tuple(cells[:5]) == qc_workbook.HEADER:
            current = _latest_day(cells[5:])
            if latest is None or current > latest:
                latest = current
                candidates.clear()
                missing_names = 0
            continue
        payer, brand = cells[:2]
        if current != latest or qc_workbook.TOTAL.fullmatch(payer):
            continue
        if payer in _MISSING:
            missing_names += 1
            continue
        # A blank brand alongside a filled row is still ambiguous.
        candidates.setdefault(_label(payer), set()).add(None if brand in _MISSING else _label(brand))
    customers = {payer: next(iter(brands)) for payer, brands in candidates.items()
                 if len(brands) == 1 and None not in brands}
    return latest, customers, len(candidates) - len(customers), missing_names


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("映射键重复")
    return obj


def load():
    """Return ({account_id: (payer, brand)}, {customer: brand}) or reject the whole file."""
    path = os.getenv("ERP_QC_DAILY_MAPPING", "")
    if not path.strip():
        return {}, {}
    try:
        with open(path, "rb") as stream:
            raw = stream.read(_MAX_JSON + 1)
        return parse(raw)
    except (OSError, ValueError, RecursionError):
        raise ValueError("千川品牌映射不可用，请检查文件权限、名称及账户 ID") from None


def parse(raw):
    """Validate an already read mapping without consulting process environment."""
    if len(raw) > _MAX_JSON:
        raise ValueError
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    if (not isinstance(data, dict) or data.keys() != {"version", "by_account", "by_customer"}
            or type(data["version"]) is not int or data["version"] != 1
            or not isinstance(data["by_account"], dict) or not isinstance(data["by_customer"], dict)):
        raise ValueError
    accounts = {}
    for account, entry in data["by_account"].items():
        if (not re.fullmatch("[1-9][0-9]{0,39}", account)
                or not isinstance(entry, dict) or entry.keys() != {"payer", "brand"}):
            raise ValueError
        accounts[account] = (_label(entry["payer"]), _label(entry["brand"]))
    return accounts, {_label(k): _label(v) for k, v in data["by_customer"].items()}


def _day(value):
    if (not isinstance(value,str) or date.fromisoformat(value).isoformat()!=value
            or not '2000-01-01'<=value<='2099-12-31'):
        raise ValueError('请填写账户归属生效日期')
    return value


def _identity(value):
    if not isinstance(value,str) or not re.fullmatch(r'[1-9][0-9]{0,39}',value):
        raise ValueError('请核对账户 ID 和企业 ID')
    return value


def verified(raw):
    """Return dated, evidenced records, unverified name hints, and schema status.

    Legacy ID-only rows cannot be promoted by inferring effective dates.
    Several valid intervals may describe a transfer. An overlap is resolved
    per date, fail closed, so it cannot suppress unrelated accounts or days.
    """
    if len(raw)>_MAX_JSON:
        raise ValueError('映射表过大')
    data=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_unique)
    if (not isinstance(data,dict) or data.keys()!={"version","by_account","by_customer"}
            or type(data["version"]) is not int or data["version"] not in (1,2)
            or not isinstance(data["by_account"],dict) or not isinstance(data["by_customer"],dict)):
        raise ValueError('无效的账户归属映射')
    if data['version']==1:
        old,hints=parse(raw)
        return {},hints,'legacy_unverified' if old else 'ready'
    bindings={}
    fields={'payer','brand','company_id','valid_from','valid_to','evidence_ref'}
    for account,entries in data['by_account'].items():
        _identity(account)
        if not isinstance(entries,list) or not 1<=len(entries)<=1000:
            raise ValueError('有效期记录不完整')
        rows=[]
        for entry in entries:
            if not isinstance(entry,dict) or entry.keys()!=fields:
                raise ValueError('缺生效日期或归属凭据')
            first,last=_day(entry['valid_from']),_day(entry['valid_to'])
            if first>last:
                raise ValueError('账户归属有效期倒置')
            rows.append((first,last,_identity(entry['company_id']),_label(entry['payer']),
                         _label(entry['brand']),_label(entry['evidence_ref'])))
        bindings[account]=tuple(sorted(rows))
    return bindings,{_label(k):_label(v) for k,v in data['by_customer'].items()},'ready'


def resolve(bindings,row,day):
    """Date + advertiser and legal payer identity must all match the report."""
    day=_day(day)
    entries=bindings.get(row['advertiser_id'],())
    if row['mismatch']:
        return None,'conflict'
    if not entries:
        return None,'unmapped'
    active=[r for r in entries if r[0]<=day<=r[1]]
    if not active:
        return None,'outside_term'
    if len(active)!=1:
        return None,'conflict'
    _,_,company,payer,brand,_=active[0]
    if row['company_id']!=company or row['customer'].strip()!=payer:
        return None,'conflict'
    return (payer,brand),'verified'


def load_verified():
    path=os.getenv('ERP_QC_DAILY_MAPPING','')
    if not path.strip():
        return {},{},'missing'
    try:
        with open(path,'rb') as fh:
            return verified(fh.read(_MAX_JSON+1))
    except (OSError,ValueError,RecursionError):
        return {},{},'invalid'  # A broken map must not hide account amounts.


def _publish(destination, customers):
    raw = json.dumps({"version": 1, "by_customer": customers, "by_account": {}},
                     ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    if len(raw) > _MAX_JSON:
        raise ValueError("映射表过大")
    with tempfile.NamedTemporaryFile(dir=destination.parent) as temp:
        os.fchmod(temp.fileno(), 0o600)
        temp.write(raw)
        temp.flush()
        os.fsync(temp.fileno())
        # Publish the entire file in one step. Existing files and symlinks win.
        os.link(temp.name, destination)


def main(argv=None):
    parser = argparse.ArgumentParser(description="从最新可见千川月表生成独立品牌映射，不覆盖已有文件")
    parser.add_argument("xlsx", type=Path)
    parser.add_argument("new_json", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.xlsx.open("rb") as source:
            data = source.read(qc_workbook.MAX_BYTES + 1)
        day, customers, ambiguous, unnamed = _extract(data)
        _publish(args.new_json, customers)
    except FileExistsError:
        parser.exit(1, "目标已存在，请使用新文件名。\n")
    except (OSError, ValueError):
        parser.exit(1, "无法导入，请检查工作簿、可见月表日期和文件权限。\n")
    print(f"截至 {day}，已提取 {len(customers)} 个主体。品牌缺失或冲突 {ambiguous} 个，"
          f"缺回款主体 {unnamed} 行，均未自动匹配。")


if __name__ == "__main__":
    main()
