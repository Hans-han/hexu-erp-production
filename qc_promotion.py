"""Join a trusted, single-date Qianchuan account export to the private daily feed.

All amounts in the export are yuan. Neither an account's bidding spend nor
fixed 'yesterday' columns provide evidence for either promotion split here.
"""
import csv
from datetime import date, timedelta
from decimal import Decimal
import io
import os
from pathlib import Path
import re
import stat
import unicodedata
from xml.etree import ElementTree
import zipfile
import zlib

from invoice_import import MAX_BYTES, _csv_rows, _sheet_path, _text, _xml
from qc_workbook import _columns, _value


DEFAULT_DIR = '/var/lib/hexu-qianchuan/promotions'
_CATEGORIES = {'standard':'标准推广', 'roi2':'全域推广'}
_HEADERS = {
    'day': ('日期','数据日期','报表日期','统计日期','消耗日期','统计日','投放日期'),
    'account': ('账户ID','账号ID','投放账户ID','投放账号ID','广告主ID','千川账户ID','千川账号ID'),
    'company': ('公司ID','客户公司ID'),
    'agent': ('代理商ID','代理商账户ID'),
}
for _key, _name in _CATEGORIES.items():
    _HEADERS[_key] = (_name+'消耗',)
    _HEADERS[_key+'_grant'] = (_name+'赠款消耗',)
    _HEADERS[_key+'_paid'] = (_name+'非赠款消耗',)


def _header(value):
    if not isinstance(value, str):
        return ''
    text = re.sub(r'[\s_\-—–－·]+', '', unicodedata.normalize('NFKC', value)).upper()
    return re.sub(r'\(元\)$', '', text)


def _indices(row):
    names = {i:_header(v) for i,v in row.items()}
    if not any(v in _HEADERS['account'] for v in names.values()):
        return {}
    result = {}
    for field, options in _HEADERS.items():
        matches = [i for i,v in names.items() if v in options]
        if len(matches) > 1:
            raise ValueError('推广日报列重复')
        if matches:
            result[field] = matches[0]
    if 'day' not in result:
        raise ValueError('请保留单日统计日期')
    found = False
    for category in _CATEGORIES:
        has_grant, has_paid = (category+suffix in result for suffix in ('_grant','_paid'))
        if has_grant != has_paid:
            raise ValueError('赠款与非赠款列须成对出现')
        found |= has_grant
    if not found:
        raise ValueError('缺少同日推广赠款与非赠款列')
    return result


def _date(text):
    text = text.strip()
    m = re.fullmatch(r'(20[0-9]{2})[-/年]([0-9]{1,2})[-/月]([0-9]{1,2})日?', text)
    if not m:
        raise ValueError('需单一统计日期')
    return date(*map(int,m.groups())).isoformat()


def _money(text):
    raw = text.strip()
    if not re.fullmatch(r'[¥￥]?(?:[0-9]{1,14}|[0-9]{1,3}(?:,[0-9]{3}){1,4})(?:\.[0-9]{1,2}0*)?', raw):
        raise ValueError('推广金额缺失或不是精确到分的非负元金额')
    cents = int(Decimal(raw.lstrip('¥￥').replace(',','')) * 100)
    if cents >= 2**53:
        raise ValueError('推广金额超限')
    return cents


def _xlsx_rows(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        entries = book.infolist()
        if (len(entries) > 1000 or len(set(book.namelist())) != len(entries)
                or sum(e.file_size for e in entries) > 16*1024*1024):
            raise ValueError('推广日报过大或文件重复')
        props = _xml(book,'xl/workbook.xml').find('{*}workbookPr')
        origin = (date(1904,1,1) if props is not None and props.get('date1904') in ('1','true')
                  else date(1899,12,30))
        strings = []
        if 'xl/sharedStrings.xml' in book.namelist():
            strings = [_text(el) for el in _xml(book,'xl/sharedStrings.xml').iterfind('{*}si')]
        indices = {}
        for n,row in enumerate(_xml(book, _sheet_path(book)).iterfind('{*}sheetData/{*}row'), 1):
            cells = _columns(row)
            if not indices:
                fields = {i:_value(c, strings, required=False) for i,c in cells.items()}
                indices = _indices(fields)
            else:
                fields = {}
                for key,i in indices.items():
                    cell = cells.get(i)
                    if cell is None:
                        continue
                    if cell.find('{*}f') is not None:
                        raise ValueError('推广日报请使用平台原始值')
                    val = _value(cell, strings)
                    if cell.get('t','n') == 'n' and val:
                        if key == 'day' and re.fullmatch(r'[0-9]{1,5}(?:\.0+)?', val):
                            val = (origin + timedelta(days=int(Decimal(val)))).isoformat()
                        if key in ('account','company','agent') and not re.fullmatch(r'[1-9][0-9]{0,14}', val):
                            raise ValueError('长账户 ID 必须保留为文本')
                    fields[i] = val
            yield n,fields


def read(raw, suffix, day, agent_id, roster):
    """Validate the whole table before making any changes to its day's observations."""
    if not 0 < len(raw) <= MAX_BYTES or suffix not in ('.csv','.xlsx'):
        raise ValueError('请使用 3 MiB 以内的 CSV 或 XLSX')
    rows = _csv_rows(raw) if suffix == '.csv' else _xlsx_rows(raw)
    indices, result = {}, {}
    try:
        for n,fields in rows:
            if not indices:
                if n > 12:
                    raise ValueError('未识别推广日报表头')
                indices = _indices(fields)
                continue
            row = {key:fields.get(i, '').strip() for key,i in indices.items()}
            if not any(row.values()):
                continue
            aid = row['account']
            if _date(row['day']) != day:
                raise ValueError('推广统计日期与快照不符')
            if aid not in roster or aid in result:
                raise ValueError('账户不在当日清单或同日重复')
            if ('agent' in row and row['agent'] != str(agent_id)
                    or 'company' in row and row['company'] != roster[aid]['company_id']
                    or roster[aid]['mismatch']):
                raise ValueError('推广主体归属不符')
            categories = {}
            for key in _CATEGORIES:
                if key+'_grant' not in row:
                    continue
                grant = _money(row[key+'_grant'])
                paid = _money(row[key+'_paid'])
                if grant + paid >= 2**53 or key in row and _money(row[key]) != grant + paid:
                    raise ValueError('推广赠款、非赠款与同日总额不平')
                categories[key] = (grant,paid)
            result[aid] = categories
    except (csv.Error, zipfile.BadZipFile, ElementTree.ParseError, RuntimeError, zlib.error,
            EOFError, KeyError, IndexError, NotImplementedError, OverflowError):
        raise ValueError('无法读取原始推广日报') from None
    if not result:
        raise ValueError('推广日报为空')
    return result


def _merge(row, day, pairs):
    if 'standard' in pairs:
        gift, paid = pairs['standard']
        if row.get('standard_cents', gift + paid) != gift + paid:
            for field in ('promotion_source','promotion_day','standard_cents',
                          'standard_grant_cents','standard_non_grant_cents'):
                row.pop(field, None)
            row['promotion_issue'] = 'daily_mismatch'
        else:
            row.pop('promotion_issue', None)
            row.update(promotion_day=day, promotion_source='qianchuan_daily', standard_cents=gift+paid,
                       standard_grant_cents=gift, standard_non_grant_cents=paid)
    if 'roi2' in pairs:
        gift, paid = pairs['roi2']
        if (row['cost_cents'] != gift+paid or row.get('roi2_grant_cents', gift) != gift
                or row.get('roi2_non_grant_cents', paid) != paid):
            for field in ('roi2_grant_cents','roi2_non_grant_cents','roi2_day','roi2_source'):
                row.pop(field, None)
            row['roi2_split_issue'] = 'daily_mismatch'
        else:
            row.pop('roi2_split_issue', None)
            row.update(roi2_day=day, roi2_source='qianchuan_daily', roi2_grant_cents=gift,
                       roi2_non_grant_cents=paid)


def _read_file(path):
    fd = os.open(path, os.O_RDONLY | getattr(os,'O_NOFOLLOW',0) | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('仅支持常规文件')
        return stream.read(MAX_BYTES+1)


def apply(feed, directory):
    """Merge only same-day rows. Bad optional reports never suppress the primary feed."""
    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('推广日报目录不可用')
    rejected = []
    for day, rows in feed['days'].items():
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError('日报日期不规范')
        matches = [root/(day+ext) for ext in ('.xlsx','.csv') if os.path.lexists(root/(day+ext))]
        if not matches:
            continue
        try:
            if len(matches) != 1 or matches[0].is_symlink():
                raise ValueError('同日推广日报须为唯一常规文件')
            roster = {row['advertiser_id']:row for row in rows}
            result = read(_read_file(matches[0]), matches[0].suffix, day, feed['agent_id'], roster)
        except (OSError, ValueError):
            rejected.append(day)
            continue
        for aid, categories in result.items():
            _merge(roster[aid], day, categories)
    return rejected
