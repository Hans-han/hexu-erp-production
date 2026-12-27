"""Read three Fangzhou account-by-day XLSX exports without publishing any data."""
from decimal import Decimal
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree
import zipfile
import zlib

from agent_feed import _require_safe_cents
from invoice_import import MAX_BYTES, _sheet_path, _text, _xml
from qc_promotion import _date, _money
from qc_workbook import _columns, _value


_SOURCES = {
    'live': '巨量千川-竞价(整体(不含标准))',
    'goods': '巨量千川商品-竞价(整体(不含标准))',
    'standard': '巨量千川-竞价(标准投放)',
}
_FIELDS = ('日期', '账户ID', '账户名称', '代理商账户ID', '公司ID', '公司名称', '消耗')


def _identifier(cell, value):
    # Company IDs in the original export are often numeric, e.g. 1.23456789E9.
    # Never recover a long account ID from a rounded Excel number.
    if cell.get('t', 'n') == 'n':
        if re.fullmatch(r'[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]{1,2})?', value):
            number = Decimal(value)
            if 0 < number < 10**15 and number == number.to_integral_value():
                return str(int(number))
        raise ValueError('编号应为正整数，超过 15 位请保留文本格式')
    if not re.fullmatch(r'[1-9][0-9]{0,39}', value):
        raise ValueError('账户或公司编号无效')
    return value


def _indices(row, strings):
    labels = {}
    for i, cell in _columns(row).items():
        label = _value(cell, strings, required=False)
        if label in _FIELDS:
            if label in labels or cell.find('{*}f') is not None:
                raise ValueError('方舟账户表头重复或包含公式')
            labels[label] = i
    if len(labels) != len(_FIELDS):
        raise ValueError('请导出方舟账户列表并按日期分日，保留账户、公司与消耗列')
    return labels


def _parse(book):
    files = book.infolist()
    if (len(files) > 1000 or len(set(book.namelist())) != len(files)
            or sum(f.file_size for f in files) > 16 * 1024 * 1024):
        raise ValueError('方舟报表过大或内容重复，请按日期拆分')
    if len(_xml(book, 'xl/workbook.xml').findall('{*}sheets/{*}sheet')) != 1:
        raise ValueError('方舟报表须为单个工作表')
    strings = []
    if 'xl/sharedStrings.xml' in book.namelist():
        strings = [_text(s) for s in _xml(book, 'xl/sharedStrings.xml').iterfind('{*}si')]
    rows = _xml(book, _sheet_path(book)).iterfind('{*}sheetData/{*}row')
    header = next(rows, None)
    if header is None:
        raise ValueError('方舟报表没有表头')
    indices = _indices(header, strings)
    agent = None
    accounts = {}
    for n, row in enumerate(rows, 2):
        cells = _columns(row)
        if not cells:
            continue
        record = {}
        # Yesterday's spend and the grant split are not reliable in these files.
        for key, i in indices.items():
            cell = cells.get(i)
            if cell is None or cell.find('{*}f') is not None:
                raise ValueError(f'第 {n} 行缺少{key}或包含公式')
            value = _value(cell, strings)
            if not value or not value.isprintable():
                raise ValueError(f'第 {n} 行{key}无效')
            record[key] = _identifier(cell, value) if key.endswith('ID') else value
        if agent is not None and agent != record['代理商账户ID']:
            raise ValueError('同一报表包含多个代理商账户')
        agent = record['代理商账户ID']
        key = (_date(record['日期']), record['账户ID'])
        if key in accounts:
            raise ValueError('同一日期的账户重复')
        identity = (record['账户名称'], record['公司名称'], record['公司ID'])
        accounts[key] = (identity, _money(record['消耗']))
    if not accounts:
        raise ValueError('方舟报表没有账户明细')
    return agent, accounts


def _load(path, kind):
    name = unicodedata.normalize('NFKC', path.name)
    if (not name.startswith(f'营销投放数据-{_SOURCES[kind]}-账户列表-')
            or path.suffix.lower() != '.xlsx'):
        raise ValueError(f'文件名应为{_SOURCES[kind]}的账户列表')
    if (path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES
            or not zipfile.is_zipfile(path)):
        raise ValueError('无效的方舟 XLSX，可能下载被限流或文件超过 3 MiB')
    try:
        with zipfile.ZipFile(path) as book:
            return _parse(book)
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, RuntimeError, zlib.error, EOFError):
        raise ValueError('无法解析方舟 XLSX，请重新导出') from None


def read(live: Path, goods: Path, standard: Path) -> dict:
    """Join by exact (day, account) and owner. Full-domain spend is live + goods."""
    agent, streams = _load(live, 'live')
    goods_agent, products = _load(goods, 'goods')
    standard_agent, regular = _load(standard, 'standard')
    if agent != goods_agent or agent != standard_agent:
        raise ValueError('三份报表的代理商账户不同')
    if streams.keys() != products.keys() or streams.keys() != regular.keys():
        raise ValueError('三份报表的日期或当日账户范围不同')
    days = {}
    for key in sorted(streams):
        day, account = key
        identity, live_cents = streams[key]
        if identity != products[key][0] or identity != regular[key][0]:
            raise ValueError('同日同一账户的名称或公司归属不一致')
        name, customer, company_id = identity
        goods_cents, standard_cents = products[key][1], regular[key][1]
        _require_safe_cents(live_cents + goods_cents + standard_cents, '推广合计')
        days.setdefault(day, {})[account] = dict(
            name=name, customer=customer, company_id=company_id,
            live_cents=live_cents, goods_cents=goods_cents, standard_cents=standard_cents)
    return dict(agent_id=agent, days=days)
