"""Read disordered invoice notes and tables as local, untrusted evidence.

This layer only identifies labelled values and their source. It has no access to
orders, never chooses a buyer/product, and never calculates spreadsheet formulas.
"""
import base64
import binascii
import csv
import io
import re
import unicodedata
import zipfile
import zlib
from xml.etree import ElementTree as ET

from invoice_import import MAX_BYTES, _text, _xml, _zero_widths


_LABELS = {
    'order': '订单号 销售单号 销售订单号 销售订单编号 订单编号 原订单号 原始订单号 平台订单号 外部订单号 商家订单号 单号 订单 order orderno orderid',
    'sku': 'SKU 库存编码 商品条码 条码 SKU编码 SKU编号 SKU代码 货号 商品货号 商品编码 商家编码 商家货号 货品编码 产品编码 库存SKU 核对SKU skucode',
    'product': '下游开票品名 销项开票品名 销项品名 申请开票品名 开票品名 开票名称 发票品名 上家发票品名 上游发票品名 上游品名 进项品名 进项发票品名 台账品名 销售台账品名 库存品名 吉客云品名 吉客云库存品名 吉客云库存商品名称 原单品名 项目名称 项目(商品或服务)名称 品名 商品名称 货物名称 商品名 产品名称 商品和服务名称 商品或服务名称 product',
    'code': '商品和服务税收分类编码 商品与服务税收分类编码 商品和服务税收编码 商品与服务税收编码 税收分类编码 商品税收分类编码 商品税收编码 税务分类编码 税收编码 税务编码 税收分类代码 税编 分类编码 taxcode',
    'rate': '开票税率 增值税税率 适用税率 税率/征收率 税率 税点 taxrate rate',
    'unit': '计量单位 商品单位 数量单位 单位 unit',
    'spec': '规格型号 商品规格 规格 型号 spec',
    'seller': '销售方名称 销方名称 销方抬头 销售方 销方 开票主体 销售单位 seller',
    'buyer': '购买方纳税人名称 购买方名称 购方名称 购方纳税人名称 购方抬头 购买方抬头 购货单位 购买方 购方 发票抬头 开票抬头 抬头 受票方名称 受票方 buyer',
    'tax_id': '购买方纳税人识别号 购方纳税人识别号 购买方税号 购方税号 纳税人识别号 统一社会信用代码 购买方纳税人识别号/统一社会信用代码 受票方税号 税号 taxid',
    'kind': '发票种类 发票类型 开票类型 发票票种 票种 票类 kind',
    'quantity': '开票数量 开票件数 商品数量 数量 件数 qty quantity',
    'amount': '价税合计金额 价税合计 含税总金额 含税金额 价税总额 含税总额 开票金额 申请金额 销售净额 金额 总额 amount',
    'serial': '发票流水号 开票流水号 流水号 serial',
    'price': '含税单价 销售单价 单价 price',
}
_ALIASES = {a.casefold(): key for key, names in _LABELS.items() for a in names.split()}
_TAGS = '|'.join(re.escape(a) for a in sorted(_ALIASES, key=len, reverse=True))
# With adjacent fields a value may have no trailing whitespace (e.g. 税率13%单位件).
# Do not recognise fragments of other labels like 销方税号 as 购方税号.
_TAG = re.compile(r'(' + _TAGS + r'|编码(?=\s*(?:[:=：＝]\s*)?[0-9]{19}(?![0-9]))|含税(?=\s*(?:[:=：＝]\s*)?[¥￥0-9]))(?:\s*[:=：＝]\s*|\s+|(?<![a-zA-Z])|(?=[^a-zA-Z]|$))', re.I)
_OTHER_LABEL = re.compile(r'(?:销方|销售方|购方|购买方|受票方)(?:税号|纳税人识别号|地址|电话|开户行|账号|银行账号|开户银行|邮箱)')
_SEP = re.compile(r'[，、；;|。]|,(?!\d{3}(?:\D|$))')
_DANGEROUS = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
_ID_FIELDS = {'order','sku','code','tax_id','serial'}
_ANCHORS = {'sku','order','product','serial'}
_UNITS = r'件|盒|支|箱|个|瓶|套|袋|包|条|台|罐|双|卷|张|片|本|只|公斤|千克|吨|米|克|升|组|套装|批|桶|对|块'


def _label(value):
    s = unicodedata.normalize('NFKC', value).casefold()
    s = re.sub(r'[\s_*:]+', '', s)
    s = re.sub(r'\((?:元|%|必填|选填|人民币|含税|征收率|19位|19位数字|统一社会信用代码)\)$', '', s)
    if s in ('是否含税','含税标志','是否含税(是/否)'):
        return '_inclusive'
    if s in ('特定业务类型','是否使用优惠政策','是否享受优惠政策','优惠政策类型','折扣金额','不含税金额',
             '不含税单价','未税金额','未税单价','附加要素名称','附加要素内容','不动产单元代码/网签合同备案编号'):
        return '_special'
    return _ALIASES.get(s)


class _Numeric(str):
    """Retain cell type until the header has determined how to read it."""


def _add(fields, issues, key, value):
    number = isinstance(value, _Numeric)
    value = value.strip()
    if not value:
        return
    if key in ('_inclusive','_special'):
        if ((key=='_inclusive' and value!='是') or
                (key=='_special' and value not in ('否','0','0.00','无'))):
            issues.append('请单独核对未税、折扣或特殊业务，暂只支持普通含税资料')
        return
    label = _LABELS[key].split()[0]
    if key in _ID_FIELDS and value.startswith("'") and value[1:].isalnum():
        value=value[1:]
    if key in _ID_FIELDS and (number or re.fullmatch(r'[+-]?\d+(?:\.\d*)?[eE][+-]?\d+',value)):
        raise ValueError(f'{label}请在原表设为文本后重新填写，避免丢失前导零或末位')
    if len(value) > 256 or _DANGEROUS.search(value) or value.startswith(('=', '+', '@')):
        issues.append(label+'过长或含异常字符，请核对原文')
        return
    if key in ('price', 'amount'):
        value = re.sub(r'^([¥￥]|人民币)\s*|\s*元$', '',value)
        if re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?',value):
            value = value.replace(',', '')
    if key == 'quantity':
        match = re.fullmatch(r'(\d+)\s*('+_UNITS+')', value)
        if match:
            value = match[1]
            _add(fields,issues,'unit',match[2])
    if key in fields and fields[key] != value:
        issues.append(f'{label}有多个值，请拆分或更正资料')
    elif value:
        fields[key] = value


_SHORT = re.compile(r'专票|普票|\d+(?:\.\d+)?[%％]|\d+(?:'+_UNITS+')')
_KIND = re.compile(r'(?:(?:麻烦|请|帮忙|麻烦帮忙)?开(?:个|一张)?)?(普票|专票|普通发票|增值税专用发票|增值税普通发票)')


def _context(known):
    # Match whole tokens only. If an order and a SKU share a value, the caller
    # must label it explicitly rather than picking either based on precedence.
    anchors = {}
    for key in ('order','sku','product','buyer','tax_id'):
        for value in (known or {}).get(key,()):
            if isinstance(value,str) and value.strip():
                anchors.setdefault(value.strip().casefold(),set()).add(key)
    return anchors


def _phrase(value, fields, issues, anchors):
    s = value.strip()
    if not s:
        return
    kind = _KIND.fullmatch(s)
    keys = anchors.get(s.casefold())
    if kind:
        _add(fields,issues,'kind',kind[1])
    elif keys:
        if len(keys)==1:
            _add(fields,issues,next(iter(keys)),s)
        else:
            issues.append('无标签内容同时匹配多个字段，请补上订单号、SKU 或品名等标签')
    elif re.fullmatch(r'\d+(?:\.\d+)?\s*[%％]', s):
        _add(fields,issues,'rate',s)
    elif re.fullmatch(r'\d+\s*(?:'+_UNITS+')', s):
        _add(fields,issues,'quantity',s)
    else:
        tokens = s.split()
        if len(tokens)>1 and all(_SHORT.fullmatch(t) or _KIND.fullmatch(t) or t.casefold() in anchors
                                 for t in tokens):
            for token in tokens:
                _phrase(token,fields,issues,anchors)
        else:
            issues.append('有未识别内容，请补上字段名或单独核对')


def _note(line, anchors):
    if len(line)>30000:
        raise ValueError('单条资料过长，请分成多行整理')
    fields, issues = {}, []
    for chunk in _SEP.split(line):
        matches = []
        for count, tag in enumerate(_TAG.finditer(chunk)):
            if count>100:
                raise ValueError('单行字段过多，请按订单或商品分行')
            # SKU-123 and ORDER-123 can themselves be whole identifiers.
            if (tag[1].casefold() in ('sku','order') and tag[0]==tag[1]
                    and chunk[tag.start():].split(None,1)[0].casefold() in anchors):
                continue
            if matches and matches[-1].end()==tag.start():
                continue
            if tag.start() and not chunk[tag.start()-1].isspace():
                if not matches:
                    continue
                # An adjacent label must follow an actual value, not the middle
                # of an unrelated label like 折扣金额 or a firm/product name.
                val = chunk[matches[-1].end():tag.start()].strip()
                if not val or re.search(r'(?:折扣|不含税|上游|供货|销售方|销方|进项)$',val):
                    continue
                if tag[1].isascii() and val[-1:].isascii() and val[-1:].isalpha():
                    continue
                if (_ALIASES.get(matches[-1][1].casefold()) in ('seller','buyer','product')
                        and not re.search(r'[:=：＝]',tag[0]) and tag[1] not in ('税率','税收分类编码','税号','SKU','订单号')):
                    continue
            matches.append(tag)

        _phrase(chunk[:matches[0].start()] if matches else chunk, fields, issues, anchors)
        for i, tag in enumerate(matches):
            end = matches[i+1].start() if i+1<len(matches) else len(chunk)
            value = chunk[tag.end():end].strip()
            key = _ALIASES.get(tag[1].casefold(),'amount' if tag[1]=='含税' else 'code')
            pieces = value.split()
            if key in ('sku','order','serial','code','tax_id','unit') and len(pieces)>1 and all(
                    _SHORT.fullmatch(v) for v in pieces[1:]):
                value = pieces[0]
                for token in pieces[1:]:
                    _phrase(token,fields,issues,anchors)
            if _OTHER_LABEL.match(chunk,tag.start()) and tag[1] in ('销方','销售方','购方','购买方','受票方'):
                issues.append('请单独注明开票主体或购买方名称，地址、银行和销方税号不能作为抬头')
            elif value:
                _add(fields, issues, key, value)
            else:
                issues.append(tag[1]+'缺少值')
    return fields, issues


def _entry(source, n, fields, issues):
    messages = list(dict.fromkeys(issues))
    if not fields and not messages:
        messages.append('未识别到开票字段，请核对表头和内容')
    return dict(source=f'{source}第{n}行', fields=fields, issues=messages[:5])


def _records(rows, source, anchors):
    """Tables use column labels. Vertical forms and notes use blank-line blocks."""
    header, labels = {}, set()
    pending, warnings, first, previous = {}, [], 0, 0
    for n, cells in rows:
        nonempty = {k:v for k,v in cells.items() if v.strip()}
        names = {col:_label(v) for col,v in nonempty.items()}
        known = {c:k for c,k in names.items() if k}
        values = list(nonempty.values())
        vertical = (values and len(values)%2==0 and all(_label(v) for v in values[::2])
                    and all(not _label(v) for v in values[1::2]))
        heading = not vertical and (len(known)>=2 or len(known)==len(nonempty)==1)
        if first and (not nonempty or heading or n > previous+1):
            yield _entry(source,first,pending,warnings)
            pending, warnings, first = {}, [], 0
        previous = n
        if not nonempty:
            header, labels = {}, set()
            continue
        if heading:
            header, labels = known, set(names)
            continue
        if header:
            fields, issues = {}, []
            for col, value in nonempty.items():
                if col in header:
                    _add(fields, issues, header[col], value)
                elif col not in labels:
                    issues.append('数据超出表头范围，请检查列位置')
            yield _entry(source,n,fields,issues)
            continue
        fields, issues = {}, []
        if vertical:
            for name, val in zip(values[::2], values[1::2]):
                _add(fields,issues,_label(name),val)
        else:
            fields, issues = _note(' '.join(values),anchors)
        if first and _ANCHORS & fields.keys() & pending.keys():
            yield _entry(source,first,pending,warnings)
            pending, warnings, first = {}, [], 0
        first = first or n
        for key,val in fields.items():
            _add(pending,warnings,key,val)
        warnings.extend(issues)
    if first:
        yield _entry(source,first,pending,warnings)


def _lines(text):
    if _DANGEROUS.search(text):
        raise ValueError('文字含不可识别的控制符，请粘贴纯文本或另存为 UTF-8 CSV')
    if text.count('\n')>5000 or text.count('\r')>5000:
        raise ValueError('请移除空行，资料应在 5000 行以内')
    lines = text.splitlines()
    delimiter = None
    for line in lines[:30]:
        for sep in ('\t',',','，',';','|'):
            if sep in line and sum(bool(_label(x.strip('"'))) for x in line.split(sep))>=2:
                delimiter = sep
                break
        if delimiter:
            break
    if not delimiter and any('\t' in row for row in lines):
        delimiter = '\t'
    if not delimiter:
        for n,line in enumerate(lines,1):
            if n==1:
                words=line.split()
                by_space=len(words)>=2 and all(_label(k) for k in words)
            yield n,dict(enumerate(line.split())) if by_space else {0:line}
        return
    reader=csv.reader(io.StringIO(text,newline=''),delimiter=delimiter,strict=True,skipinitialspace=True)
    for row in reader:
        if len(row)>256:
            raise ValueError('每张表最多支持 256 列')
        yield reader.line_num,dict(enumerate(row))


def _sheet_rows(sheet, strings, widths):
    if sheet.find('.//{*}f') is not None:
        raise ValueError('工作表含公式，请复制为纯值后再导入')
    if any(e.get('hidden','0') not in ('0','false') or e.get('zeroHeight') in ('1','true')
           for e in sheet.iter()):
        raise ValueError('请先检查并移除隐藏行列')
    previous, size = 0, 0
    for row in sheet.iterfind('{*}sheetData/{*}row'):
        ref=row.get('r',str(previous+1))
        if not re.fullmatch(r'[1-9]\d{0,6}',ref) or int(ref)<=previous:
            raise ValueError('工作表行号不正确')
        previous = int(ref)
        cells, col = {}, 0
        for cell in row.findall('{*}c'):
            addr = cell.get('r')
            if addr:
                match=re.fullmatch(r'([A-Z]{1,3})([1-9]\d{0,6})',addr)
                if not match or int(match[2])!=previous:
                    raise ValueError('工作表单元格位置不正确')
                col=0
                for ch in match[1]:
                    col=26*col+ord(ch)-64
            else:
                col+=1
            kind, val = cell.get('t','n'), cell.findtext('{*}v','')
            if kind=='inlineStr':
                item=cell.find('{*}is')
                val=_text(item) if item is not None else ''
            elif kind=='s':
                if not re.fullmatch(r'\d{1,7}',val) or int(val)>=len(strings):
                    raise ValueError('工作表文字索引不正确')
                val=strings[int(val)]
            elif kind=='n' and val:
                if not re.fullmatch(r'-?\d+(?:\.\d+)?',val) or len(val.split('.')[0])>15:
                    raise ValueError('数字过长或为科学计数法，请在原表按文本重新填写编码')
                if re.fullmatch(r'\d+',val):
                    val=val.zfill(widths.get(cell.get('s'),0))
                val=_Numeric(val)
            elif kind not in ('n','str'):
                raise ValueError('工作表含错误值或不支持的单元格，请粘贴为纯文本')
            if val:
                if col>256 or col in cells:
                    raise ValueError('工作表列数超过 256 或存在重复单元格')
                size+=len(val)
                if size>1024*1024:
                    raise ValueError('工作表有效内容过大，请只保留需要的开票资料')
                cells[col]=val
        yield previous,cells


def _xlsx(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        parts=book.infolist()
        if (len(parts)>200 or len({x.filename.lower() for x in parts})!=len(parts)
                or sum(x.file_size for x in parts)>16*1024*1024):
            raise ValueError('Excel 解压后过大或文件结构重复')
        for item in parts:
            path=item.filename
            if item.is_dir():
                continue
            if (item.flag_bits & 1 or item.compress_type not in (0,8) or '..' in path or '\\' in path
                    or not path.endswith(('.xml','.rels')) or path.lower().startswith(('xl/externallinks/','xl/macrosheets/'))):
                raise ValueError('请使用无密码、无宏和无外链的 .xlsx 资料')
            if path.endswith('.rels') and any(r.get('TargetMode','Internal')!='Internal'
                    or re.search(r'[:\\]|^//',r.get('Target','')) for r in _xml(book,path)):
                raise ValueError('请移除 Excel 外部链接')
        if any(re.search('macroEnabled|vbaProject|externalLink',r.get('ContentType',''),re.I)
               for r in _xml(book,'[Content_Types].xml')):
            raise ValueError('请使用无宏和外链的 Excel 文件')
        sheets = _xml(book,'xl/workbook.xml').findall('{*}sheets/{*}sheet')
        if not 1<=len(sheets)<=16:
            raise ValueError('请保留 1 至 16 张工作表')
        rels = {r.get('Id'):r.get('Target','') for r in _xml(book,'xl/_rels/workbook.xml.rels')
                if r.get('Type','').endswith('/worksheet')}
        strings = ([_text(el) for el in _xml(book,'xl/sharedStrings.xml').findall('{*}si')]
                   if 'xl/sharedStrings.xml' in book.namelist() else [])
        widths=_zero_widths(book)
        seen=set()
        for sheet in sheets:
            name=sheet.get('name','')
            rid=next((v for k,v in sheet.attrib.items() if k.endswith('}id')),None)
            path=rels.get(rid,'')
            if (not rid or not name or len(name)>31 or sheet.get('state','visible')!='visible'
                    or not re.fullmatch(r'(?:/xl/)?worksheets/sheet\d+\.xml',path)):
                raise ValueError('请使用无隐藏表的标准 Excel 文件')
            path=path.lstrip('/') if path.startswith('/') else 'xl/'+path
            if path in seen:
                raise ValueError('请移除重复工作表')
            seen.add(path)
            yield name, _sheet_rows(_xml(book,path),strings,widths)


def parse(data, *, known=None):
    """Return independent fragments, preserving order only for source tracing."""
    if not isinstance(data,dict):
        raise ValueError('开票资料格式有误')
    text, files = data.get('text',''), data.get('files',[])
    if not isinstance(text,str) or len(text)>30000:
        raise ValueError('单次粘贴最多 30000 字')
    if not isinstance(files,list) or len(files)>5:
        raise ValueError('一次最多选择 5 个资料文件')
    anchors = _context(known)
    results=[]
    def append(rows,source):
        for item in _records(rows,source,anchors):
            if len(results)>=500:
                raise ValueError('本次资料超过 500 条，请分批整理')
            results.append(item)
    size = 0
    try:
        append(_lines(text.lstrip('\ufeff')),'粘贴')
        for f in files:
            if not isinstance(f,dict):
                raise ValueError('请选择 Excel 或 CSV 资料文件')
            name, content=f.get('name'),f.get('content')
            if (not isinstance(name,str) or len(name)>150 or _DANGEROUS.search(name)
                    or '/' in name or '\\' in name or not name.lower().endswith(('.xlsx','.csv'))):
                raise ValueError('请使用 .xlsx 或 .csv 格式的资料文件')
            if not isinstance(content,str) or not content or len(content)>4*((MAX_BYTES-size+2)//3):
                raise ValueError('请检查资料文件，合计限 3 MB')
            raw=base64.b64decode(content,validate=True)
            size+=len(raw)
            if size>MAX_BYTES:
                raise ValueError('资料文件合计限 3 MB')
            before=len(results)
            if name.lower().endswith('.csv'):
                try:
                    value=raw.decode('utf-8-sig')
                except UnicodeDecodeError:
                    value=raw.decode('gb18030')
                append(_lines(value),name+' · ')
            else:
                for title,rows in _xlsx(raw):
                    append(rows,name+' · '+title+' · ')
            if before==len(results):
                raise ValueError(name+' 未找到开票资料，请检查表头和数据行')
    except (zipfile.BadZipFile,ET.ParseError,zlib.error,binascii.Error,UnicodeError,csv.Error,LookupError,
            OSError,EOFError,OverflowError):
        raise ValueError('资料文件读取失败，请检查 Excel 或 CSV 编码和内容') from None
    if not results:
        raise ValueError('请粘贴开票资料或选择含数据的 Excel / CSV')
    return results
