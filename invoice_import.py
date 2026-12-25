"""Read invoice product names from one local table. Never calculate spreadsheet formulas."""
import csv
import io
import posixpath
import re
import unicodedata
import zipfile
import zlib
from xml.etree import ElementTree as ET

MAX_BYTES = 3 * 1024 * 1024
MAX_ROWS = 1000
MAX_COLUMNS = 256
HEADERS = {
    'stock_name': ('吉客云库存全称','吉客云库存商品全称','吉客云库存名称','吉客云库存商品名','吉客云商品品名','吉客云库存品名','吉客云库存商品名称','吉客云商品名称',
                   '吉客云商品全称','吉客云名称','吉客云品名','吉客云全称','吉客云商品名','库存全称','库存名称',
                   '库存商品名称','库存品名','商品全称','产品全称','全称','映射名称','对应全称','库存商品全称'),
    'name': ('发票品名简称','上家品名','供方品名','上家发票品名','上家发票简称','上家发票上的名称','上家发票缩写','上家发票名称','上游发票品名','供方发票品名','供应商发票品名',
             '上家发票上的缩写','发票简称','发票名称','发票商品名称','发票缩写','品名简称','进项票品名','产品简称','简称','发票品名','品名', '开票品名', '上游品名', '进票品名', '进项品名', '产品名', '产品名称',
             '商品名称', '商品名', '商品品名', '商品或服务名称', '项目名称', '货物或应税劳务、服务名称',
             '货物或应税劳务服务名称', '货物名称', '物料名称', '名称', 'name', 'productname', 'goodsname'),
    'sku': ('sku', 'sku编码', 'sku编号', 'sku代码', 'skuid', 'skucode', '货号', '商品编码', '商家编码',
            '商品货号', '规格编码', '产品编码', '物料编码', '商品条码', '条形码', '条码', 'goodsno', 'barcode'),
    'spec': ('规格','规格型号','型号','商品规格','产品规格','spec','skuname'),
    'owner': ('货主', '货主名称', '货主名', '货主公司', 'owner', 'ownername'),
}
_FORMULA = object()
_BAD_CELL = object()


def _csv_rows(raw):
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        try:
            text = raw.decode('gb18030')
        except UnicodeDecodeError:
            raise ValueError('CSV 编码无法识别，请另存为 UTF-8 CSV') from None
    if '\x00' in text:
        raise ValueError('请选择 UTF-8 或 GB18030 编码的 CSV')
    reader = csv.reader(io.StringIO(text, newline=''), strict=True)
    for row in reader:
        yield reader.line_num, dict(enumerate(row))


def _xml(book, path):
    data = book.read(path)
    if b'<!DOCTYPE' in data.upper() or b'\x00' in data:
        raise ValueError('请另存为标准 XLSX 文件')
    return ET.fromstring(data)


def _text(el):
    return ''.join(t.text or '' for t in el.findall('{*}t') + el.findall('{*}r/{*}t'))


def _sheet_path(book):
    manifest = _xml(book, 'xl/workbook.xml')
    sheet = next((s for s in manifest.findall('{*}sheets/{*}sheet')
                  if s.get('state', 'visible') == 'visible'), None)
    if sheet is None:
        raise ValueError('Excel 没有可见工作表')
    rid = next((v for k, v in sheet.attrib.items() if k.endswith('}id')), None)
    for rel in _xml(book, 'xl/_rels/workbook.xml.rels'):
        if rid and rel.get('Id') == rid and rel.get('Type','').endswith('/worksheet'):
            path = posixpath.normpath(posixpath.join('xl', rel.get('Target',''))).lstrip('/')
            if path.startswith('xl/worksheets/'):
                return path
    raise ValueError('无法读取首个可见工作表，请将品名表移到最前面')


def _zero_widths(book):
    if 'xl/styles.xml' not in book.namelist():
        return {}
    root = _xml(book, 'xl/styles.xml')
    codes = {e.get('numFmtId'): e.get('formatCode','') for e in root.findall('{*}numFmts/{*}numFmt')}
    widths = {}
    for i, xf in enumerate(root.findall('{*}cellXfs/{*}xf')):
        code = codes.get(xf.get('numFmtId'), '')
        if re.fullmatch('0{2,128}', code):
            widths[str(i)] = len(code)
    return widths


def _cell(cell, strings, widths):
    if cell.find('{*}f') is not None:
        return _FORMULA
    kind = cell.get('t', 'n')
    value = cell.findtext('{*}v', '')
    if kind == 'inlineStr':
        node = cell.find('{*}is')
        return '' if node is None else _text(node)
    if kind == 's':
        if not value.isdecimal() or len(value) > 8 or int(value) >= len(strings):
            return _BAD_CELL
        return strings[int(value)]
    if kind == 'n' and value:
        if not re.fullmatch(r'\d+(?:\.0+)?', value):
            return _BAD_CELL
        digits = value.split('.')[0]
        if len(digits.lstrip('0')) > 15:
            return _BAD_CELL
        return digits.zfill(widths.get(cell.get('s'), 0))
    return value if kind in ('str','n') else _BAD_CELL


def _xlsx_rows(raw, *, issued=False, pricing=False, bank=False, preview_numbers=False):
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        if len(book.filelist) > 1000 or sum(f.file_size for f in book.filelist) > 16*1024*1024:
            raise ValueError('Excel 内容过大，请仅保留品名表或另存为 CSV')
        path = _sheet_path(book)
        strings = []
        if 'xl/sharedStrings.xml' in book.namelist():
            strings = [_text(el) for el in _xml(book, 'xl/sharedStrings.xml').findall('{*}si')]
        widths = _zero_widths(book)
        previous = 0
        for row in _xml(book, path).iterfind('{*}sheetData/{*}row'):
            pos = row.get('r', str(previous+1))
            if not pos.isdecimal() or len(pos)>7 or int(pos) <= previous:
                raise ValueError('Excel 行号无效，请另存后重新上传')
            previous = int(pos)
            fields, col = {}, -1
            for cell in row.findall('{*}c'):
                addr = cell.get('r')
                if addr:
                    match = re.fullmatch(r'([A-Z]{1,3})[0-9]+', addr)
                    if not match:
                        raise ValueError('Excel 单元格位置无效')
                    col = 0
                    for ch in match[1]:
                        col = col * 26 + ord(ch) - 64
                    col -= 1
                else:
                    col += 1
                value = _cell(cell, strings, widths)
                if preview_numbers and value is _BAD_CELL and cell.get('t','n')=='n':
                    raw_number=cell.findtext('{*}v','')
                    if re.fullmatch(r'[+-]?\d{1,12}(?:\.\d{1,6})?',raw_number):
                        value=raw_number
                if bank and cell.get('t','n') == 'n' and cell.findtext('{*}v',''):
                    if col in (0,1,4,6):
                        raise ValueError(f'第 {pos} 行流水号、订单号、SKU 和销项票号必须为文本，请保留前导零')
                    if col == 7 and value is not _FORMULA:
                        value = cell.findtext('{*}v','')
                if pricing and cell.get('t','n') == 'n' and cell.findtext('{*}v',''):
                    if col in (0,1,10):
                        raise ValueError(f'第 {pos} 行订单号和 SKU 请用文本格式保留前导零')
                    if col in (6,7) and value is not _FORMULA:
                        value = cell.findtext('{*}v','')
                if issued and cell.get('t','n') == 'n' and cell.findtext('{*}v',''):
                    if col in (0,1,4):
                        raise ValueError(f'第 {pos} 行订单号、SKU 和票号必须为文本，以免丢失前导零')
                    if col == 7 and value is not _FORMULA:
                        value = cell.findtext('{*}v','')
                if value != '':
                    if col in fields:
                        raise ValueError(f'第 {pos} 行存在重复单元格')
                    fields[col] = value
            yield previous, fields


def _columns(row):
    cleaned = {i: re.sub(r'[\s_*＊]+', '', unicodedata.normalize('NFKC', s)).casefold()
               for i, s in row.items() if isinstance(s, str)}
    cleaned = {i:v.replace('极客云','吉客云') for i,v in cleaned.items()}
    columns = {}
    for key, aliases in HEADERS.items():
        for alias in aliases:
            found = [i for i, v in cleaned.items() if v == alias]
            if len(found) > 1:
                raise ValueError('表头重复，请仅保留一列“'+alias+'”')
            if found:
                if key == 'stock_name' and key in columns:
                    raise ValueError('存在多个吉客云库存全称列，请只保留一列')
                columns[key] = found[0]
                if key != 'stock_name':
                    break
    if 'name' in columns and 'stock_name' not in columns:
        # Only treat a generic product header as a target alongside an invoice column.
        other = [i for i,v in cleaned.items() if i != columns['name'] and v in ('商品名称','商品名','产品名称')]
        if len(other)==1 and cleaned[columns['name']] not in ('商品名称','商品名','产品名称'):
            columns['stock_name'] = other[0]
    return columns


def _extract(rows, no_header=False):
    result = []
    columns = {'name':0, 'stock_name':1} if no_header else None
    for number, cells in rows:
        if cells and max(cells) >= MAX_COLUMNS:
            raise ValueError('品名表最多支持 256 列')
        if columns is None:
            if number > 20:
                break
            candidate = _columns(cells)
            if 'name' in candidate:
                columns = candidate
            continue
        record = dict(row=number, name='', sku='', owner='')
        for key, index in columns.items():
            value = cells.get(index, '')
            if value is _FORMULA or value is _BAD_CELL:
                raise ValueError(f'第 {number} 行品名、库存全称或商品标识格式异常，请粘贴为文本值，长编码请核对原值')
            value = value.strip()
            if len(value) > 300 or any(ord(c)<32 and c not in '\t\n\r' for c in value):
                raise ValueError(f'第 {number} 行含无效字符或单项超过 300 字')
            if key == 'sku' and re.fullmatch(r'[+-]?\d+(?:\.\d+)?[eE][+-]?\d+', value):
                raise ValueError(f'第 {number} 行 SKU 为科学计数法，请核实后按文本上传')
            record[key] = value
        if not any(record[k] for k in columns):
            continue
        if not record['name']:
            raise ValueError(f'第 {number} 行缺少品名，请补齐后重试')
        result.append(record)
        if len(result) > MAX_ROWS:
            raise ValueError('每次最多导入 1000 条品名，请分批上传')
    if columns is None:
        raise ValueError('请在首个可见工作表或 CSV 前 20 行设置“发票品名”和“吉客云库存全称”列。无表头请勾选按 A、B 两列读取')
    if not result:
        raise ValueError('未找到品名数据，请核对表头及工作表')
    return result


def parse_file(filename, raw_bytes, *, no_header=False):
    if not isinstance(raw_bytes, bytes) or not raw_bytes:
        raise ValueError('品名文件为空')
    if len(raw_bytes) > MAX_BYTES:
        raise ValueError('品名文件最大 3 MB，请分批上传')
    suffix = filename.lower() if isinstance(filename, str) else ''
    try:
        if suffix.endswith('.csv'):
            return _extract(_csv_rows(raw_bytes), no_header)
        if suffix.endswith('.xlsx'):
            return _extract(_xlsx_rows(raw_bytes), no_header)
    except csv.Error:
        raise ValueError('CSV 字段格式异常，请检查引号与分隔符') from None
    except (zipfile.BadZipFile, ET.ParseError, KeyError, RuntimeError, zlib.error, OSError, EOFError, LookupError):
        raise ValueError('Excel 文件不完整或格式不支持，请另存为 XLSX 或 CSV') from None
    raise ValueError('仅支持 .xlsx 或 .csv 品名表')


ISSUED_HEADERS = ('订单号','SKU','抬头','票种','销项票号','品名','数量','金额（元）')


def issued_preview(data):
    # Parse external results only. Creation of ledger records requires independent confirmation.
    import base64
    if data.get('action') == 'issued_template':
        import jobs
        return dict(content=base64.b64encode(jobs.xlsx(ISSUED_HEADERS, [])).decode('ascii'))
    content = data.get('content')
    if not isinstance(content,str) or len(content) > MAX_BYTES*4//3:
        raise ValueError('实票文件最大 3 MB')
    try:
        raw = base64.b64decode(content, validate=True)
    except ValueError:
        raise ValueError('文件无法读取') from None
    ext = data.get('format')
    if ext not in ('csv','xlsx'):
        raise ValueError('请选择 XLSX 或 CSV')
    rows = _csv_rows(raw) if ext=='csv' else _xlsx_rows(raw, issued=True)
    result = []
    header = False
    try:
        for pos, cells in rows:
            if not any(cells.values()):
                continue
            if any(not isinstance(v,str) or len(v)>200 or (v and not v.isprintable()) for v in cells.values()):
                raise ValueError(f'第 {pos} 行请使用普通文本或数值，不能包含公式或换行')
            values = [cells.get(i,'').strip() for i in range(8)]
            if any(i>=8 and v.strip() for i,v in cells.items()) or not all(values):
                raise ValueError(f'第 {pos} 行请完整填写模板的八列')
            if not header:
                if tuple(values) != ISSUED_HEADERS:
                    raise ValueError('首行与实票回录模板不符，请下载模板填写')
                header = True
                continue
            if len(result)>=50:
                raise ValueError('一次最多回录 50 行')
            result.append('\t'.join(values))
    except (csv.Error, zipfile.BadZipFile, ET.ParseError, KeyError, RuntimeError, zlib.error, OSError, EOFError, LookupError):
        raise ValueError('实票文件格式无效，请重新另存') from None
    if not result:
        raise ValueError('未读到实票明细')
    return dict(text='\n'.join(result))
