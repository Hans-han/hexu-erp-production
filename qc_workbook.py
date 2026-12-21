"""Project visible monthly Qianchuan XLSX sheets to the readMonthly paste format.

Read cached results only. Never calculate formulas, follow external links, or
return the other report sheets or the workbook itself to the browser.
"""
import base64
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import io
import posixpath
import re
from xml.etree import ElementTree
import zipfile
import zlib

from invoice_import import MAX_BYTES, _xml, _text

HEADER = ('回款主体', '品牌', '总计', '日均消耗', '消耗差')
TOTAL = re.compile(r'(?:千川)?(?:合计|总计|汇总)')
MAX_OUTPUT = 2000000


def _value(cell, shared, *, required=True):
    if cell is None:
        return ''
    kind = cell.get('t', 'n')
    value = cell.findtext('{*}v', '')
    if cell.find('{*}f') is not None and (not value or kind == 'e'):
        if not required:
            return ''
        raise ValueError('公式无有效缓存，请在 Excel 重新计算并保存，或粘贴核对后的值')
    if kind == 's':
        if not re.fullmatch(r'[0-9]{1,7}', value) or int(value) >= len(shared):
            raise ValueError('文字索引无效，请重新另存工作簿')
        value = shared[int(value)]
    elif kind == 'inlineStr':
        node = cell.find('{*}is')
        value = _text(node) if node is not None else ''
    elif kind not in ('str', 'n', 'd'):
        if not required:
            return ''
        raise ValueError('单元格格式不支持，请在 Excel 检查错误值并重新计算')
    value = value.strip()
    if required and (len(value)>180 or any(c in value for c in '\r\n\t\x00')):
        raise ValueError('单元格过长或包含换行，请检查表格')
    return value


def _amount(value, cell):
    if not value or cell.get('t', 'n') != 'n':
        return value
    if not re.fullmatch(r'-?\d+(?:\.\d*)?(?:[Ee][+-]?\d{1,3})?', value):
        raise ValueError('消耗金额无效')
    amount = Decimal(value)
    if abs(amount) >= 10**12:
        raise ValueError('消耗金额超限')
    rounded = amount.quantize(Decimal('0.01'))
    if abs(amount-rounded) > Decimal('0.000001'):
        raise ValueError('消耗金额请保留到分')
    return format(rounded, 'f')


def _date(value, origin):
    if re.fullmatch(r'\d{1,6}(?:\.0+)?', value):
        day = origin + timedelta(days=int(Decimal(value)))
        if not 2000 <= day.year < 2100:
            raise ValueError('日期序号超出范围，请检查表头')
        return day.isoformat()
    if re.fullmatch(r'20\d\d-\d\d-\d\dT00:00:00(?:\.0+)?Z?',value):
        return value[:10]
    if not re.fullmatch(r'(?:20\d{2}[/年-])?\d{1,2}[/月-]\d{1,2}(?:日|/\d{2,4})?', value):
        raise ValueError('日期列不是有效日期，请核对表头')
    return value


def _columns(row):
    cells={}
    col=-1
    for cell in row.iterfind('{*}c'):
        ref=cell.get('r')
        if ref:
            match=re.fullmatch(r'([A-Z]{1,3})\d{1,7}',ref)
            if not match:
                raise ValueError('无法识别单元格位置')
            col=0
            for c in match[1]:
                col=col*26+ord(c)-64
            col-=1
        else:
            col+=1
        if col in cells:
            raise ValueError('同一行出现重复单元格')
        cells[col]=cell
    return cells


def _extract(root, shared, origin):
    result=[]
    count=0
    start=None
    for n,row in enumerate(root.iterfind('{*}sheetData/{*}row'),1):
        cells=_columns(row)
        if start is None:
            labels={i:_value(c,shared,required=False).strip() for i,c in cells.items() if i<64}
            p=next((i for i,v in labels.items() if v==HEADER[0] and labels.get(i+1)==HEADER[1]),None)
            if p is None or tuple(labels.get(p+i) for i in range(5))!=HEADER:
                continue
            start=p
            dates=[]
            for idx in range(start+5,start+36):
                cell=cells.get(idx)
                text=_value(cell,shared)
                if not text:
                    break
                dates.append(_date(text,origin))
                count+=int(cell.find('{*}f') is not None)
            if not dates or any(i>=start+5+len(dates) and _value(c,shared) for i,c in cells.items()):
                raise ValueError('日期列须连续且不超过 31 天，请检查月表')
            result.append('\t'.join([*HEADER,*dates]))
            continue
        if len(result)>5000:
            raise ValueError('每张月表最多 5000 行，请分批核对')
        payer,brand=(_value(cells.get(start+i),shared) for i in (0,1))
        marks=[re.sub(r'\s+', '', s) for s in (payer,brand)]
        if start:
            marks.append(re.sub(r'\s+', '', _value(cells.get(start-1),shared,required=False)))
        if any(re.fullmatch(r'(?:千川)?小计',s) for s in marks):
            continue
        total=next((s for s in marks if TOTAL.fullmatch(s)),None)
        if not total and not payer and not brand:
            if any(_value(cells.get(i),shared) for i in (start+2,*range(start+5,start+5+len(dates)))):
                raise ValueError(f'第 {n} 行有金额但无回款主体和品牌，请检查')
            continue
        fields=[total or payer,'' if total else brand]
        for i in range(start,start+5+len(dates)):
            if i in (start+3,start+4):
                fields.append('')  # average and delta are never used to derive spend
                continue
            cell=cells.get(i)
            if cell is not None and cell.find('{*}f') is not None:
                count+=1
            if i>=start+2:
                fields.append(_amount(_value(cell,shared),cell))
        if any(i>=start+5+len(dates) and _value(c,shared) for i,c in cells.items()):
            raise ValueError(f'第 {n} 行存在无对应日期的内容，请检查')
        result.append('\t'.join(fields))
        if total:
            break
    return result,count


def _read(book):
    files=book.infolist()
    if (len(files)>1000 or sum(f.file_size for f in files)>16*1024*1024
            or len(set(book.namelist()))!=len(files)):
        raise ValueError('Excel 内容过大或文件重复，请拆分工作簿')
    workbook=_xml(book,'xl/workbook.xml')
    props=workbook.find('{*}workbookPr')
    origin=(date(1904,1,1) if props is not None and props.get('date1904') in ('1','true')
            else date(1899,12,30))
    links={r.get('Id'):r for r in _xml(book,'xl/_rels/workbook.xml.rels')
           if r.get('Type','').endswith('/worksheet') and r.get('TargetMode','Internal')=='Internal'}
    shared=[]
    if 'xl/sharedStrings.xml' in book.namelist():
        shared=[_text(el) for el in _xml(book,'xl/sharedStrings.xml').iterfind('{*}si')]
    sheets=[]
    parts=[]
    cached=skipped=size=0
    seen=set()
    for sheet in workbook.iterfind('{*}sheets/{*}sheet'):
        if sheet.get('state','visible')!='visible':
            continue
        rid=next((v for k,v in sheet.attrib.items() if k.endswith('}id')),None)
        rel=links.get(rid)
        if rel is None:
            skipped+=1
            continue
        target=posixpath.normpath(posixpath.join('xl',rel.get('Target',''))).lstrip('/')
        if not target.startswith('xl/worksheets/') or target in seen or len(seen)>=64:
            raise ValueError('工作表路径无效、重复或数量过多')
        seen.add(target)
        lines,count=_extract(_xml(book,target),shared,origin)
        if not lines:
            skipped+=1
            continue
        size+=sum(len(line)+1 for line in lines)
        if size>MAX_OUTPUT:
            raise ValueError('月表内容过大，请按月拆分核对')
        cached+=count
        parts.extend(lines)
        sheets.append(sheet.get('name','')[:64])
    if not sheets:
        raise ValueError('未找到可见的千川月表，请保留回款主体、品牌、总计、日均消耗、消耗差及日期列')
    return dict(text='\n'.join(parts),sheets=sheets,skipped=skipped,cached=cached)


def read_book(content):
    if type(content) is not str or not content or len(content)>4*((MAX_BYTES+2)//3):
        raise ValueError('请选择 3 MB 以内的 XLSX 文件')
    try:
        raw=base64.b64decode(content,validate=True)
    except ValueError:
        raise ValueError("请上传有效的 XLSX 工作簿") from None
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            return _read(book)
    except (zipfile.BadZipFile,ElementTree.ParseError,InvalidOperation,RuntimeError,
            zlib.error,UnicodeError,EOFError,LookupError,OSError,OverflowError):
        raise ValueError('无法读取该工作簿，请重新另存为 XLSX') from None
