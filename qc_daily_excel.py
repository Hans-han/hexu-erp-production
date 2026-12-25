"""Dated, in-memory Qianchuan export. Same closed day and cents as the personal card.

No spreadsheet runtime or template is installed on the report host. Only fixed
formulas are emitted. Names/IDs are inline strings, never links or formulas.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
import re
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

import ad_monitor
from jobs import excel_column as col
import qc_daily_mapping
import qc_spend
from qc_workbook import HEADER

MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE = 'http://schemas.openxmlformats.org/package/2006'
MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.'
ONE = timedelta(days=1)
DETAIL = ('回款主体', '品牌', '账户名称', '账户 ID', '全域消耗', '全域赠款', '全域非赠款',
          '标准推广消耗', '标准赠款', '标准非赠款', '推广总消耗', '首发素材消耗', '首发占比',
          '优质素材消耗', '优质占比', '双标签消耗', '核对提示')
AMOUNTS = ('total_cents', 'grant_cents', 'non_grant_cents', 'standard_cents', 'standard_grant_cents',
           'standard_non_grant_cents', 'promotion_cents', 'first_cents', 'quality_cents', 'overlap_cents')
ISSUES = {'sum_mismatch': '全域分项之和不符', 'daily_mismatch': '全域金额与日报不符',
          'incomplete': '全域分项不全'}
MAX_ROWS = 5000


def _owner(row, mapping, day):
    by_account, _, _ = mapping
    aid = row['advertiser_id']
    if row['mismatch']:
        return ('归属待核 ' + aid, '待核')
    verified, result = qc_daily_mapping.resolve(by_account,row,day)
    if verified:
        return verified
    if result=='conflict':
        return ('归属待核 ' + aid, '待核')
    name = row['customer'].strip()
    if not name:
        return ('归属待核 ' + aid, '待核')
    return (name, '待核')  # Payer-name hints are never booked as a verified brand.


def _account(row, owner, item):
    notes = []
    if row['mismatch'] or not row['customer'].strip() or owner[0].startswith('归属待核 '):
        notes.append('核对归属')
    if owner[1] == '待核':
        notes.append('核对品牌')
    if item['roi2_split_issue']:
        notes.append(ISSUES[item['roi2_split_issue']])
    elif item['grant_cents'] is None:
        notes.append('缺全域分项')
    if item['obsolete']:
        notes.append('补录待核')
    if item.get('standard_split_issue'):
        notes.append('标准分项异常')
    elif item['standard_grant_cents'] is None:
        notes.append('缺标准分项')
    if item['first_cents'] is None:
        if item['full_first_cents'] is not None:
            notes.append('仅全域首发 %.2f、优质 %.2f' % (item['full_first_cents']/100, item['full_quality_cents']/100))
        else:
            notes.append('缺素材明细')
    return (*owner, row['advertiser_name'], row['advertiser_id'],
            *(item[k] for k in AMOUNTS), '、'.join(notes))


def report(db, who, when):
    """Load one validated feed snapshot, never substitute an earlier day."""
    return from_snapshot(when, ad_monitor._day_snapshot(db, who, when.date() - ONE, when))


def from_snapshot(when, snapshot):
    source, items = snapshot
    end = when.date() - ONE
    day = end.isoformat()
    current = source.get(day)
    if not current or any(row['cost_cents'] is None for row in current):
        return None
    mapping = qc_daily_mapping.load_verified()
    dates = [end - i * ONE for i in range(end.day)]
    grouped = {}
    rosters = {}
    keys = set()
    # On the second of each month the comparison baseline is outside the month.
    for d in dates if end.day > 1 else dates + [end - ONE]:
        amounts = defaultdict(list)
        members = defaultdict(set)
        for row in source.get(d.isoformat(), []):
            key = _owner(row, mapping, d.isoformat())
            amounts[key].append(row['cost_cents'])
            members[key].add((row['advertiser_id'], row['company_id'], row['mismatch']))
        if d in dates:
            keys.update(amounts)
        grouped[d] = {k: ad_monitor._total(v) for k, v in amounts.items()}
        rosters[d] = members
    if max(len(keys), len(current)) > MAX_ROWS:
        raise ValueError('日报超过明细行数上限')
    ordered = sorted(keys, key=lambda k: (-(grouped[end].get(k) or 0), k))
    details = [_account(row, _owner(row, mapping,day), items[row['advertiser_id']]) for row in current]
    details.sort(key=lambda r: (-r[4], r[3]))
    return _workbook(end, _monthly(dates, grouped, rosters, ordered), _detail(day, details))


def _label(ref, value, style=3):
    text = re.sub(r'[\x00-\x1f\ud800-\udfff\ufffe\uffff]', ' ', str(value))
    if len(text) > 512:
        raise ValueError('日报名称过长')
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'


def _money(ref, cents, style=4, formula=None):
    if cents is None:
        return _label(ref, '待核', 6)
    if abs(cents) >= 10**15:
        raise ValueError('金额超出 Excel 精确范围')
    expr = f'<f>{escape(formula)}</f>' if formula else ''
    return f'<c r="{ref}" s="{style}">{expr}<v>{Decimal(cents)/100:.2f}</v></c>'


def _sum(ref, span, values, style=7):
    total = ad_monitor._total(values)
    return _money(ref, total, style, f'IF(COUNT({span})={len(values)},ROUND(SUM({span}),2),"待核")')


def _summary(n, values, prev, comparable, total=False):
    count = len(values)
    span = f'F{n}:{col(5 + count)}{n}'
    amount = ad_monitor._total(values)
    avg = None if amount is None else int((Decimal(amount)/count).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    delta = values[0] - prev if comparable and prev is not None and values[0] is not None else None
    # On day one include the previous month's last amount only in the delta, never in the sum.
    diff = f'IF(COUNT(F{n}:G{n})=2,ROUND(F{n}-G{n},2),"待核")' if count > 1 else (
        f'IF(COUNT(F{n})=1,ROUND(F{n}-{Decimal(prev)/100:.2f},2),"待核")' if prev is not None else None)
    return [_sum(f'C{n}', span, values, 7 if total else 9),
            _money(f'D{n}', avg, 7 if total else 4, f'IF(COUNT(C{n})=1,ROUND(C{n}/{count},2),"待核")'),
            _money(f'E{n}', delta, 8 if total else 5, diff)]


def _monthly(dates, grouped, rosters, keys):
    end = dates[0]
    prev = end - ONE
    def comparable(key):
        current, old = rosters[end].get(key), rosters[prev].get(key)
        return current and current == old and not any(mismatch for _, _, mismatch in current)
    rows = []
    for n, key in enumerate(keys, 3):
        values = [grouped[d].get(key) for d in dates]
        row = [_label(f'A{n}', key[0]), _label(f'B{n}', key[1], 6 if key[1]=='待核' else 3)]
        row += _summary(n, values, grouped[prev].get(key), comparable(key))
        row += [_money(f'{col(i)}{n}', v) for i, v in enumerate(values, 6)]
        rows.append(row)
    n = len(rows) + 3
    values = [ad_monitor._total(grouped[d].values()) for d in dates]
    matched = rosters[end].keys() == rosters[prev].keys() and all(comparable(k) for k in rosters[end])
    total = [_label(f'A{n}', '千川总计', 10), _label(f'B{n}', '', 10)]
    total += _summary(n, values, ad_monitor._total(grouped[prev].values()), matched, True)
    for j, d in enumerate(dates, 6):
        c = col(j)
        # Sum that day's actual roster. A missing day or incomplete roster is never zero.
        total.append(_sum(f'{c}{n}', f'{c}3:{c}{n-1}', list(grouped[d].values())))
    title = f'千川全域消耗（元）    {dates[-1]:%Y-%m-%d} 至 {end:%Y-%m-%d}'
    note = '日均按本月已过自然日计算。消耗差为昨日减前日。缺报或不可比显示待核，日合计按当天上报账户汇总。'
    return _sheet(title, [*HEADER, *dates], [42, 19, 19, 17, 17] + [16]*len(dates), rows, total, note, 5)


def _ratio(ref, source, base, amount, spend, total):
    bps = qc_spend.share(amount, spend)
    if bps is None:
        return _label(ref, '无消耗' if spend == 0 else '待核', 6)
    expr = f'IF(COUNT({source},{base})=2,IF({base}>0,ROUND({source}/{base},4),"无消耗"),"待核")'
    return f'<c r="{ref}" s="{16 if total else 15}"><f>{escape(expr)}</f><v>{Decimal(bps)/10000:.4f}</v></c>'


def _detail(day, entries):
    rows = []
    def numbers(n, amounts, total=False):
        cells = []
        for j,c in enumerate('EFGHIJKLNP'):
            ref = c+str(n)
            if total:
                cell = _sum(ref, f'{c}3:{c}{n-1}', [r[j+4] for r in entries])
            else:
                pair = {'E':'F%d:G%d'%(n,n), 'H':'I%d:J%d'%(n,n), 'K':'E%d,H%d'%(n,n)}.get(c)
                expr = f'IF(COUNT({pair})=2,ROUND(SUM({pair}),2),"待核")' if pair else None
                if c in 'EH' and None in amounts[j+1:j+3]:
                    expr = None
                cell = _money(ref, amounts[j], 9 if c in 'EHK' else 4, expr)
            cells.append(cell)
            if c in 'LN':
                out = 'M' if c=='L' else 'O'
                cells.append(_ratio(out+str(n), ref, 'K'+str(n), amounts[j], amounts[6], total))
        return cells
    for n, entry in enumerate(entries, 3):
        row = [_label(f'{col(j)}{n}', v, 13 if j == 4 else 3) for j, v in enumerate(entry[:4], 1)]
        row += numbers(n, entry[4:-1])
        row.append(_label(f'Q{n}', entry[-1], 6 if entry[-1] else 3))
        rows.append(row)
    n = len(rows) + 3
    total = [_label(f'{c}{n}', '千川总计' if c=='A' else '', 10) for c in 'ABCD']
    totals = [ad_monitor._total(r[j+4] for r in entries) for j in range(len(AMOUNTS))]
    total.extend(numbers(n, totals, True))
    total.append(_label(f'Q{n}', f'{len(entries)} 个账户', 14))
    note = '推广总消耗为全域与标准之和。首发和优质分别除以推广总消耗，双标签会同时计入两类。金额缺失时不补零。'
    return _sheet(f'千川账户明细（元）    {day}', DETAIL,
                  [42,19,41,25,18,16,18,18,16,18,19,18,14,18,14,17,50], rows, total, note, 2)


def _row(n, cells, height):
    return f'<row r="{n}" ht="{height}" customHeight="1">' + ''.join(cells) + '</row>'


def _sheet(title, headers, widths, rows, total, note, freeze):
    last = col(len(headers))
    n = len(rows) + 3
    top = col(freeze+1) + '3'
    # Avoid putting the title across the frozen pane boundary.
    cut = col(freeze)
    header = []
    for j, text in enumerate(headers, 1):
        ref = col(j) + '2'
        if isinstance(text, date):
            header.append(f'<c r="{ref}" s="11"><v>{(text-date(1899,12,30)).days}</v></c>')
        else:
            header.append(_label(ref, text, 2))
    cols = ''.join(f'<col min="{j}" max="{j}" width="{width}" customWidth="1"/>'
                   for j, width in enumerate(widths, 1))
    banner = [_label('A1', title, 1)] + [_label(col(j)+'1', '', 1) for j in range(freeze+1, len(headers)+1)]
    content = [_row(1, banner, 31), _row(2,header,25)]
    for i, row in enumerate(rows,3):
        content.append(_row(i,row,34))
    content.extend([_row(n,total,27), _row(n+1,[_label(f'A{n+1}', note, 12)], 34)])
    return (f'<worksheet xmlns="{MAIN}"><sheetViews><sheetView showGridLines="0" workbookViewId="0">'
            f'<pane xSplit="{freeze}" ySplit="2" topLeftCell="{top}" activePane="bottomRight" state="frozen"/>'
            f'</sheetView></sheetViews><cols>{cols}</cols><sheetData>{"".join(content)}</sheetData>'
            f'<autoFilter ref="A2:{last}{n-1}"/><mergeCells count="2"><mergeCell ref="A1:{cut}1"/>'
            f'<mergeCell ref="A{n+1}:{last}{n+1}"/></mergeCells>'
            '<pageSetup orientation="landscape" fitToWidth="1" fitToHeight="0"/></worksheet>')


def _styles():
    fonts = [(11,'183C36',False),(14,'FFFFFF',True),(11,'FFFFFF',True),
             (11,'11654D',True),(10,'935014',False),(10,'536B66',False)]
    font_xml = ''.join(f'<font>{"<b/>" if bold else ""}<sz val="{size}"/><color rgb="FF{rgb}"/>'
                       '<name val="Microsoft YaHei"/></font>' for size,rgb,bold in fonts)
    fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>']
    for rgb in ('123D36','286652','E1F2E9','FFF3DC','F2F8F5'):
        fills.append(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{rgb}"/><bgColor indexed="64"/></patternFill></fill>')
    # font, fill, number format, alignment
    styles = [(0,0,0,'left'),(1,2,0,'left'),(2,3,0,'center'),(0,0,0,'left'),(0,0,4,'right'),
              (0,0,165,'right'),(4,5,0,'center'),(3,4,4,'right'),(3,4,165,'right'),(3,6,4,'right'),
              (3,4,0,'left'),(2,3,164,'center'),(5,6,0,'left'),(0,0,49,'left'),(3,4,0,'center'),
              (3,6,10,'right'),(3,4,10,'right')]
    xfs = ''.join(f'<xf numFmtId="{fmt}" fontId="{font}" fillId="{fill}" borderId="{int(i>=3)}" xfId="0" '
                  'applyAlignment="1" applyFont="1" applyNumberFormat="1" applyFill="1" applyBorder="1">'
                  f'<alignment horizontal="{align}" vertical="center" wrapText="{int(not fmt)}"/></xf>'
                  for i,(font,fill,fmt,align) in enumerate(styles))
    return (f'<styleSheet xmlns="{MAIN}"><numFmts count="2"><numFmt numFmtId="164" formatCode="mm/dd"/>'
            '<numFmt numFmtId="165" formatCode="+#,##0.00;-#,##0.00;0.00"/></numFmts>'
            f'<fonts count="{len(fonts)}">{font_xml}</fonts><fills count="{len(fills)}">{"".join(fills)}</fills>'
            '<borders count="2"><border/><border><bottom style="thin"><color rgb="FFE0EBE6"/></bottom></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(styles)}">{xfs}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _relations(*pairs):
    items = ''.join(f'<Relationship Id="rId{i}" Type="{REL}/{kind}" Target="{target}"/>'
                    for i,(kind,target) in enumerate(pairs,1))
    return f'<Relationships xmlns="{PACKAGE}/relationships">{items}</Relationships>'


def _workbook(day, monthly, detail):
    files = {'xl/workbook.xml':'sheet.main', 'xl/styles.xml':'styles',
             'xl/worksheets/sheet1.xml':'worksheet', 'xl/worksheets/sheet2.xml':'worksheet'}
    types = ''.join(f'<Override PartName="/{path}" ContentType="{MIME}{kind}+xml"/>' for path,kind in files.items())
    parts = {
        '[Content_Types].xml': f'<Types xmlns="{PACKAGE}/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             f'<Default Extension="xml" ContentType="application/xml"/>{types}</Types>',
        '_rels/.rels': _relations(('officeDocument','xl/workbook.xml')),
        'xl/_rels/workbook.xml.rels': _relations(('worksheet','worksheets/sheet1.xml'),
                                               ('worksheet','worksheets/sheet2.xml'), ('styles','styles.xml')),
        'xl/workbook.xml': f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>'
             f'<sheet name="千川{day.month}月消耗" sheetId="1" r:id="rId1"/>'
             '<sheet name="账户明细" sheetId="2" r:id="rId2"/></sheets><calcPr calcMode="auto"/></workbook>',
        'xl/styles.xml': _styles(), 'xl/worksheets/sheet1.xml': monthly, 'xl/worksheets/sheet2.xml': detail,
    }
    buf = BytesIO()
    with ZipFile(buf,'w') as book:
        for path, text in parts.items():
            book.writestr(ZipInfo(path), text.encode(), compress_type=ZIP_DEFLATED)
    return buf.getvalue()
