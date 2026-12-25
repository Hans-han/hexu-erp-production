"""General blue invoice Excel export. User workbooks supply layout, never package parts.

The reference layout follows the national platform's public 普通发票/增值税专用发票
examples. The taxpayer's current blank workbook takes precedence at export time.
"""
import io
import re
import unicodedata
import zipfile
import zlib
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

from invoice_import import MAX_BYTES, _text, _xml
from jobs import excel_column

_SHEETS = ('1-发票基本信息', '2-发票明细信息', '3-特定业务信息', '4-附加要素信息')
_SERIAL = '发票流水号'
_CODE = '商品和服务税收编码'
_BASIC = (_SERIAL, '发票类型', '特定业务类型', '是否含税', '受票方自然人标识', '购买方名称',
          '购买方纳税人识别号', '购买方证件类型', '购买方证件号码', '购买方国籍（地区）',
          '购买方地址', '购买方电话', '购买方开户银行', '购买方银行账号', '备注', '购买方邮箱')
_DETAIL = (_SERIAL, '项目名称', _CODE, '规格型号', '单位', '数量', '单价', '金额', '税率',
           '折扣金额', '是否使用优惠政策', '优惠政策类型')
_EXTRA = (_SERIAL, '附加要素名称', '数据类型', '附加要素内容')
_REFERENCE = (_BASIC, _DETAIL, (_SERIAL, '特定业务类型'), _EXTRA)

# Ordinary invoice subset reconstructed from the published examples, NOT a
# downloaded portal file or a claim of compatibility with a specific province.
# https://www.thepaper.cn/newsDetail_forward_33527471 (上海税务, figures 5–10)
# https://finance.sina.com.cn/wm/2026-06-24/doc-iniepeir8257849.shtml
# On pages 1/2 the header is row 3. Page 3 has a further business grouping
# row. Pages 3/4 are structural only — never synthesize special transactions.
_GENERAL = (
    (3, _BASIC + ('购买方经办人姓名', '购买方经办人证件类型', '购买方经办人证件号码',
                  '经办人国籍（地区）', '经办人自然人纳税人识别号',
                  '销售方地址', '销售方电话', '销售方开户银行', '销售方银行账号',
                  '是否展示购买方地址电话', '是否展示购买方银行账号',
                  '是否展示销售方地址电话', '是否展示销售方银行账号', '收款人', '复核人')),
    (3, _DETAIL),
    (4, (_SERIAL, '不动产单元代码/网签合同备案编号', '详细地址', '建筑服务发生地', '建筑项目名称',
         '跨地（市）标志', '跨区域涉税事项报验管理编号', '起运地', '到达地', '运输工具种类',
         '运输工具牌号', '运输货物名称')),
    (3, _EXTRA),
)
_GUIDES = (
    '企业蓝字发票 · 请核对购买方名称、税号、发票类型和含税标识。以税局导入校验结果为准。',
    '按发票流水号关联基本信息。单价和金额均含税，税率以小数表示。',
    '本批次为一般业务，未填列特定业务信息。',
    '本批次未填列附加要素。',
)
_REQUIRED = ({_SERIAL, '发票类型', '是否含税', '购买方名称', '购买方纳税人识别号'}, set(_DETAIL[:9]))
_ALIASES = {
    '发票种类': '发票类型', '购买方纳税人名称': '购买方名称', '购方名称': '购买方名称',
    '购买方税号': '购买方纳税人识别号', '购方纳税人识别号': '购买方纳税人识别号',
    '含税标志': '是否含税', '商品和服务税收分类编码': _CODE, '商品与服务税收分类编码': _CODE,
    '商品与服务税收编码': _CODE, '税收分类编码': _CODE, '税率/征收率': '税率',
    '购方税号': '购买方纳税人识别号', '购方纳税人名称': '购买方名称',
    '购买方纳税人识别号(统一社会信用代码)': '购买方纳税人识别号',
    '购买方纳税人识别号/统一社会信用代码': '购买方纳税人识别号',
    '是否含税(是/否)': '是否含税', '购买方自然人标识': '受票方自然人标识',
    '发票票种': '发票类型', '商品和服务名称': '项目名称', '计量单位': '单位',
    '项目(商品或服务)名称': '项目名称', '商品或服务名称': '项目名称',
    '税率(征收率)': '税率', '是否享受优惠政策': '是否使用优惠政策',
    '含税单价': '单价', '含税金额': '金额', '单价(含税)': '单价', '金额(含税)': '金额',
    '单价(元)': '单价', '金额(元)': '金额', '含税单价(元)': '单价', '含税金额(元)': '金额',
}
_KINDS = {'专票': '增值税专用发票', '普票': '普通发票'}
_MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PACKAGE = 'http://schemas.openxmlformats.org/package/2006'
_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.'
_NOTICE = '仅供核对 · 未加载税局空白模板，请勿上传'
_DRAFT = '待补码草稿 · 仅供核对，税收分类编码待补，请勿直接上传'
_INVALID = '请下载税局空白通用模板，使用原始 .xlsx 文件'
_BAD_XML = re.compile(r'[\x00-\x1f\ud800-\udfff\ufffe\uffff]')


def _norm(label):
    return re.sub(r'[\s\u200b\ufeff]', '', unicodedata.normalize('NFKC', label))


def _field(label):
    # Only remove known annotations. In particular, a column labelled 不含税
    # or a rate requested in percent must never receive our tax-inclusive data.
    short = re.sub(r'\((?:必填|专票必填|普票必填|非必填|选填|有条件必填)\)$', '',
                   _norm(label).strip('*'))
    return _ALIASES.get(short, short)


def _sheet_role(name):
    # Resolve the logical role independently of workbook tab order or file name.
    plain = re.sub(r'[.、_—–-]', '', _norm(name))
    for i, title in enumerate(_SHEETS):
        suffix = title[2:]
        if i == 3 and plain.endswith('附加票据信息'):
            suffix = '附加票据信息'
        if plain in (suffix, str(i+1)+suffix, '0'+str(i+1)+suffix):
            return i, f'{i+1}-{suffix}'
    raise ValueError('无法识别税局工作表，请使用批量导入开具发票通用模板')


def _requirements(labels, fields, hints):
    # Per-column requirements may be declared above the header or in it.
    # Keep both kinds separate: 专票必填 does not block a batch of 普票.
    rules = {}
    for i in range(1, max(max(hints, default=0), len(fields))+1):
        hint = _norm(hints.get(i, ''))
        label = _norm(labels[i-1]) if i <= len(labels) else ''
        field = fields[i-1] if i <= len(fields) else ''
        required = set()
        if (hint.startswith(('必填', '必须填写', '强制填写')) or '*' in label or '(必填)' in label):
            required.update(_KINDS.values())
        for kind, value in _KINDS.items():
            if hint.startswith((kind+'必填', value+'必填')) or '('+kind+'必填)' in label:
                required.add(value)
        if required and not field:
            raise ValueError(f'第 {i} 列有未适配的必填项')
        size = re.search(r'限([0-9]{1,4})(?:个)?字符', hint)
        if field and (required or size):
            rules[field] = (required, int(size[1]) if size else None)
    return rules


def _read_row(row, number, shared):
    cells = {}
    for cell in row.findall('{*}c'):
        match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', cell.get('r', ''))
        if not match or int(match[2]) != number:
            raise ValueError('请检查模板中的单元格位置')
        col = 0
        for char in match[1]:
            col = col * 26 + ord(char) - 64
        if col in cells:
            raise ValueError('模板中有重复单元格')
        value = cell.findtext('{*}v', '')
        kind = cell.get('t', 'n')
        if kind == 's':
            if not re.fullmatch(r'[0-9]{1,6}', value) or int(value) >= len(shared):
                raise ValueError('模板文字索引无效')
            value = shared[int(value)]
        elif kind == 'inlineStr':
            item = cell.find('{*}is')
            value = _text(item) if item is not None else ''
        elif kind not in ('str', 'n', 'd', 'b'):
            raise ValueError('请移除模板中的错误值')
        if len(value) > 32767 or (value and col > 512):
            raise ValueError('模板单元格长度或列号超出支持范围')
        cells[col] = value.strip()
    return {k: v for k, v in cells.items() if v}


def _layout(sheet, name, idx, shared):
    # Only extract the headings. Instructions, cached values and sample rows must
    # not become unreviewed outbound data. Preformatted empty rows are normal.
    if any(x.get('hidden', '0') not in ('0', 'false') or x.get('zeroHeight') in ('1', 'true')
           or x.get('width') in ('0', '0.0') or x.get('ht') in ('0', '0.0') for x in sheet.iter()):
        raise ValueError('空白模板不能含隐藏行或列')
    if sheet.find('.//{*}f') is not None or sheet.find('.//{*}hyperlink') is not None:
        raise ValueError('空白模板不能含单元格公式或链接')
    if len(sheet.findall('{*}sheetData')) != 1:
        raise ValueError(_INVALID)
    previous, header = 0, None
    hints = {}
    for row in sheet.iterfind('{*}sheetData/{*}row'):
        ref = row.get('r', '')
        if not re.fullmatch(r'[1-9][0-9]{0,6}', ref) or int(ref) <= previous:
            raise ValueError('空白模板中的行号有误')
        previous = int(ref)
        cells = _read_row(row, previous, shared)
        if not cells:
            continue
        if _DRAFT in cells.values():
            raise ValueError('待补码草稿不能作为税局空白模板')
        if _NOTICE in cells.values():
            raise ValueError('参考样表不能作为税局模板，请从电子税务局下载空白模板')
        if header:
            raise ValueError(f'{name} 已有数据，请使用未填写的空白模板')
        if previous > 32 or max(cells) > 512:
            raise ValueError('表头位置超出支持范围，请核对模板版本')
        # Some instructions repeat an isolated header above the actual table.
        words = {_field(v) for v in cells.values()}
        if _SERIAL not in words or len(words) < 2 or (idx < 2 and len(_REQUIRED[idx] & words) < 2):
            hints = cells
            continue
        labels = tuple(re.sub(r'[\t\r\n]+', '', cells.get(i, '')) for i in range(1, max(cells)+1))
        fields = [_field(label) for label in labels]
        if any(len(s) > 100 or _BAD_XML.search(s) or _norm(s).startswith(('=', '+', '-', '@')) for s in labels):
            raise ValueError('表头格式异常，请使用税局原始模板')
        rules = {}
        if idx < 2:
            if not all(fields) or len(set(fields)) != len(fields):
                raise ValueError(f'{name} 存在空白或重复列名')
            missing = _REQUIRED[idx].difference(fields)
            if missing:
                raise ValueError(f'{name} 缺少列：{"、".join(sorted(missing))}')
            rules = _requirements(labels, fields, hints)
        header = (name, previous, labels, rules)
    if not header:
        raise ValueError(f'{name} 未找到发票流水号表头')
    return header


def _parse(book):
    files = book.infolist()
    if (len(files) > 160 or sum(f.file_size for f in files) > 16*1024*1024 or
            len({f.filename.lower() for f in files}) != len(files)):
        raise ValueError('模板解压后过大或含重复文件')
    for item in files:
        path = item.filename
        if item.is_dir():
            continue
        if (item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or not path.endswith(('.xml', '.rels')) or '..' in path or '\\' in path
                or path.lower().startswith(('xl/externallinks/', 'xl/macrosheets/', 'xl/embeddings/'))):
            raise ValueError('请使用不含宏、外链或嵌入文件的空白模板')
        if path.endswith('.rels'):
            if any(r.get('TargetMode', 'Internal') != 'Internal' or
                   re.search(r'[:\\]|^//', r.get('Target', '')) for r in _xml(book, path)):
                raise ValueError('请使用不含外链的空白模板')
    types = _xml(book, '[Content_Types].xml')
    if any(re.search('macroEnabled|vbaProject|externalLink', t.get('ContentType', ''), re.I) for t in types):
        raise ValueError('请使用不含宏和外链的空白模板')
    if not any(t.get('PartName') == '/xl/workbook.xml' and
               t.get('ContentType') == _MIME+'sheet.main+xml' for t in types):
        raise ValueError(_INVALID)
    sheets = _xml(book, 'xl/workbook.xml').findall('{*}sheets/{*}sheet')
    if not 2 <= len(sheets) <= 4:
        raise ValueError('请使用含基本信息与明细信息的税局通用空白模板')
    paths = {}
    for rel in _xml(book, 'xl/_rels/workbook.xml.rels'):
        if rel.get('Type', '').endswith('/worksheet'):
            target = rel.get('Target', '')
            match = re.fullmatch(r'(?:/xl/)?(worksheets/sheet[0-9]+\.xml)', target)
            if not match or not rel.get('Id') or rel.get('Id') in paths:
                raise ValueError(_INVALID)
            paths[rel.get('Id')] = 'xl/' + match[1]
    shared = []
    if 'xl/sharedStrings.xml' in book.namelist():
        shared = [_text(s) for s in _xml(book, 'xl/sharedStrings.xml').findall('{*}si')]
    result, used = {}, set()
    for sheet in sheets:
        idx, name = _sheet_role(sheet.get('name', ''))
        target = paths.get(sheet.get('{%s}id' % _REL))
        if not target or target in used or idx in result or sheet.get('state', 'visible') != 'visible':
            raise ValueError('请使用没有隐藏表或重复表的空白模板')
        used.add(target)
        result[idx] = _layout(_xml(book, target), name, idx, shared)
    if not {0, 1} <= result.keys():
        raise ValueError('模板缺少发票基本信息或发票明细信息')
    if used != {p for p in book.namelist() if p.startswith('xl/worksheets/') and p.endswith('.xml')}:
        raise ValueError('请移除未引用的工作表')
    return [result[i] for i in sorted(result)]


def _template(raw):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise ValueError('请上传 3 MB 以内的税局空白 .xlsx 文件')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            return _parse(book)
    except (zipfile.BadZipFile, ET.ParseError, zlib.error, LookupError, RuntimeError,
            UnicodeError, OSError, EOFError, OverflowError):
        raise ValueError(_INVALID) from None


def checked_code(value):
    """Keep an empty code for drafts. Never turn a malformed code into a blank."""
    if value == '':
        return ''
    if (not isinstance(value, str) or not re.fullmatch('[0-9]{19}', value)
            or value in ('0'*19, '9'*19)):
        raise ValueError('税收分类编码无效，请核实资料中的 19 位编码')
    return value


def _records(rows):
    result = [[], [], [], []]
    serials = set()
    for number, row in enumerate(rows, 1):
        serial = row['serial']
        kind = _KINDS.get(row['kind'])
        if not isinstance(serial, str) or not re.fullmatch('[0-9]{20}', serial) or serial in serials:
            raise ValueError('发票流水号须为不重复的 20 位数字')
        serials.add(serial)
        buyer, tax_id = row['buyer'], row['buyer_tax_id']
        code = checked_code(row.get('code', ''))
        if not kind or not buyer or not tax_id:
            raise ValueError(f'第 {number} 行缺少有效的票种或企业购方信息')
        if not row['product'] or not row['unit']:
            raise ValueError(f'第 {number} 行请填写项目名称和单位')
        quantity, price, amount, rate = (row[k] for k in ('quantity', 'price', 'amount', 'rate'))
        if (type(quantity) is not int or quantity <= 0 or
                not all(isinstance(v, Decimal) and v.is_finite() and v > 0 for v in (price, amount, rate))
                or rate >= 1 or abs(price.as_tuple().exponent) > 16 or abs(rate.as_tuple().exponent) > 8
                or (price * quantity).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) != amount):
            raise ValueError(f'第 {number} 行数量、单价、含税金额或税率有误')
        result[0].append({_SERIAL: serial, '发票类型': kind, '是否含税': '是', '受票方自然人标识': '否',
                          '购买方名称': buyer, '购买方纳税人识别号': tax_id})
        # Portal template entry is text, even for quantities, prices and rates.
        result[1].append({_SERIAL: serial, '项目名称': row['product'], _CODE: code, '规格型号': row['spec'],
                          '单位': row['unit'], '数量': str(quantity), '单价': format(price, 'f'),
                          '金额': format(amount, '.2f'), '税率': format(rate, 'f'), '是否使用优惠政策': '否'})
    return result


def _cell(ref, value, style=0):
    if value is None or value == '':
        return ''
    if not isinstance(value, str) or _BAD_XML.search(value) or len(value) > 256:
        raise ValueError('开票字段过长或包含非法字符，请核对')
    # Explicit text cells retain long IDs and leading zeros. No formula tags.
    text = escape(re.sub(r'_(?=x[0-9a-fA-F]{4}_)', '_x005F_', value))
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _worksheet(layout, data, bills, guide, draft):
    name, number, labels, rules = layout
    fields = [_field(x) for x in labels]
    # Never shift the uploaded template's headers to make room for a notice.
    if draft and number > 1:
        guide = _DRAFT
    wide = {_SERIAL, '购买方名称', '购买方纳税人识别号', '项目名称', _CODE}
    parts = [f'<worksheet xmlns="{_MAIN}"><sheetViews><sheetView workbookViewId="0">'
             f'<pane ySplit="{number}" topLeftCell="A{number+1}" activePane="bottomLeft" state="frozen"/>'
             '</sheetView></sheetViews><cols>']
    for i, field in enumerate(fields, 1):
        width = max(14, min(len(field)*2+4, 40), 32 if field in wide else 0)
        parts.append(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>')
    parts.append('</cols><sheetData>')
    columns = [excel_column(i + 1) for i in range(len(fields))]
    if guide:
        parts.append('<row r="1" ht="28" customHeight="1">'+_cell('A1', guide, 2)+'</row>')
    for n in range(2 if guide else 1, number):
        parts.append(f'<row r="{n}"><c r="A{n}"/></row>')
    parts.append(f'<row r="{number}" ht="25" customHeight="1">')
    parts.extend(_cell(col+str(number), label, 1) for col, label in zip(columns, labels))
    parts.append('</row>')
    for n, (record, bill) in enumerate(zip(data, bills), number+1):
        for field, (required, limit) in rules.items():
            value = record.get(field) or ''
            if draft and field == _CODE and field in record and not value:
                continue  # The only template exception is a missing detail code in a labelled draft.
            if not value and bill['发票类型'] in required:
                raise ValueError(f'{name} 第 {n} 行缺少模板必填项：{field}')
            if limit is not None and len(value) > limit:
                raise ValueError(f'{name} 第 {n} 行{field}超过模板限制的 {limit} 字符')
        parts.append(f'<row r="{n}">')
        for col, field in zip(columns, fields):
            if draft and field == _CODE and record.get(field) == '':
                # A genuinely blank, text-formatted cell retains 19 digits when filled in later.
                parts.append(f'<c r="{col}{n}" s="4"/>')
            else:
                parts.append(_cell(col+str(n), record.get(field), 3))
        parts.append('</row>')
    parts.append('</sheetData>')
    if guide:
        parts.append(f'<mergeCells count="1"><mergeCell ref="A1:{columns[-1]}1"/></mergeCells>')
    if draft and number == 1:
        parts.append(f'<headerFooter><oddHeader>{_DRAFT}</oddHeader></headerFooter>')
    parts.append('</worksheet>')
    return ''.join(parts)


_STYLES = f'''<styleSheet xmlns="{_MAIN}">
<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font>
<font><b/><color rgb="FFFFFFFF"/><sz val="11"/></font>
<font><b/><color rgb="FF9B4616"/><sz val="12"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF126454"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFFFEBD6"/></patternFill></fill></fills>
<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="5"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFill="1" applyFont="1"/>
<xf numFmtId="0" fontId="2" fillId="3" borderId="0" xfId="0" applyFill="1" applyFont="1"/>
<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="49" fontId="0" fillId="3" borderId="0" xfId="0" applyNumberFormat="1" applyFill="1"/></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''


def _rels(pairs):
    items = ''.join(f'<Relationship Id="rId{i}" Type="{_REL}/{kind}" Target="{path}"/>'
                    for i, (kind, path) in enumerate(pairs, 1))
    return f'<Relationships xmlns="{_PACKAGE}/relationships">{items}</Relationships>'


def build(rows, template=None, *, general=False):
    """One approved line per invoice. Never copy a source workbook or attach ERP-only fields."""
    if not isinstance(general, bool) or (general and template is not None):
        raise ValueError('通用格式与税局原始模板只能选择一种')
    reference = template is None and not general
    if general:
        layouts = [(title, row, labels, {}) for title, (row, labels) in zip(_SHEETS, _GENERAL)]
    elif reference:
        layouts = [(title, 3, labels, {}) for title, labels in zip(_SHEETS, _REFERENCE)]
    else:
        layouts = _template(template)
    try:
        records = _records(rows)
    except (TypeError, KeyError, InvalidOperation):
        raise ValueError('开票字段缺失或格式错误') from None
    draft = any(not r[_CODE] for r in records[1])
    out = io.BytesIO()
    types = [('workbook.xml', 'sheet.main'), ('styles.xml', 'styles')]
    sheets, rels = [], []
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as book:
        for i, layout in enumerate(layouts, 1):
            path = f'worksheets/sheet{i}.xml'
            sheets.append(f'<sheet name={quoteattr(layout[0])} sheetId="{i}" r:id="rId{i}"/>')
            types.append((path, 'worksheet'))
            rels.append(('worksheet', path))
            guide = _GUIDES[i-1] if general else _NOTICE if reference and records[0] else ''
            book.writestr('xl/'+path, _worksheet(layout, records[i-1], records[0], guide, draft))
        overrides = ''.join(f'<Override PartName="/xl/{path}" ContentType="{_MIME}{kind}+xml"/>'
                            for path, kind in types)
        book.writestr('[Content_Types].xml', f'<Types xmlns="{_PACKAGE}/content-types">'
                      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Default Extension="xml" ContentType="application/xml"/>'+overrides+'</Types>')
        book.writestr('_rels/.rels', _rels([('officeDocument', 'xl/workbook.xml')]))
        book.writestr('xl/_rels/workbook.xml.rels', _rels(rels + [('styles', 'styles.xml')]))
        book.writestr('xl/styles.xml', _STYLES)
        book.writestr('xl/workbook.xml', f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
                      + ''.join(sheets) + '</sheets></workbook>')
    return out.getvalue()
