"""Read-only bank statement checks against sales lines, effective invoices and proof references."""
import base64
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import re
import zipfile
import zlib
from xml.etree import ElementTree
import invoice_import
import prepayments
import sales_receivables
import staff_modules
import trade

HEADER = ('流水号','订单号','到账日','往来单位','SKU','我方主体','销项票号','金额（元）')


def _parse(data):
    import sales_desk as desk
    ext = data.get('format')
    text = data.get('content')
    if ext not in ('xlsx','csv','paste') or not isinstance(text,str) or len(text)>4194304:
        raise ValueError('请选择 3 MB 以内的 XLSX、CSV 或粘贴明细')
    if ext == 'paste':
        rows = ((i,dict(enumerate(line.split('\t')))) for i,line in enumerate(text.splitlines(),1))
    else:
        try:
            raw=base64.b64decode(text,validate=True)
        except ValueError:
            raise ValueError('请重新选择银行明细文件') from None
        rows=invoice_import._csv_rows(raw) if ext=='csv' else invoice_import._xlsx_rows(raw,bank=True)
    result=[]
    header=False
    today=trade.today().isoformat()
    for i,cells in rows:
        if not any(cells.values()):
            continue
        if any(not isinstance(v,str) or (v and not v.isprintable()) or len(v)>120 or (j>7 and v.strip())
               for j,v in cells.items()):
            raise ValueError(f'第 {i} 行请使用模板八列，不能有公式、换行或过长内容')
        values=tuple(cells.get(j,'').strip() for j in range(8))
        if not header:
            header=True
            if values==HEADER:
                continue
            if ext!='paste':
                raise ValueError('首行与银行流水模板不符，请下载模板填写')
        if len(result)>=1000:
            raise ValueError('一次最多核对 1,000 条流水，请按订单分批')
        ref,order,day,client,sku,company,number,amount=values
        try:
            ref=prepayments.checked_ref(ref)
            desk._day(day)
        except ValueError as error:
            raise ValueError(f'第 {i} 行{error}') from None
        if day>today or not all((order,sku,client,company)):
            raise ValueError(f'第 {i} 行到账日不可在未来，订单号、SKU、往来单位和我方主体必填')
        if not re.fullmatch(r'-?[0-9]{1,11}(?:\.[0-9]{1,2})?',amount) or not Decimal(amount):
            raise ValueError(f'第 {i} 行金额须为非零元金额，最多两位小数，退回用负数')
        result.append(dict(row=i,ref=ref,order=order,day=day,client=client,sku=sku,company=company,
                           number=number,amount=int(Decimal(amount)*100)))
    if not result:
        raise ValueError('请至少填写一条银行流水')
    return result


def _proofs(db, refs):
    # Scan once, including older ledgers with inconsistent casing or full-width characters.
    result=defaultdict(list)
    norm=prepayments.bank_ref
    for p in db.execute('SELECT ref,item,payer,payee,amount,paid_on FROM cd_proofs'):
        key=norm(p[0])
        if key in refs:
            result[key].append(tuple(p[1:]))
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in ('tr_vouchers','customer_deposits','ad_repayments'):
        if table in tables:
            for ref, in db.execute('SELECT ref FROM '+table):
                key=norm(ref)
                if key in refs:
                    result[key].append(None)
    return result


def _judge(row, candidates, existing, repeated, used):
    if repeated:
        return '重复流水，整组排除'
    if not candidates:
        return '未匹配订单与 SKU'
    if len(candidates)!=1:
        return '同单同 SKU 多行，需拆分核对'
    line=candidates[0]
    if line['hold']:
        return '原单待复核'
    ar=line.get('receivable') or {}
    issued=(line.get('invoice') or {}).get('issued') or {}
    if row['number'] and row['number'].upper()!=issued.get('out_no','').upper():
        return '销项票号不符'
    if len(existing)>1 or (existing and existing[0] is None):
        return '流水号已在其他业务登记'
    refund=row['amount']<0
    normal=sales_receivables.norm
    if existing:
        item,payer,payee,value,paid=existing[0]
        expected=('refund:' if refund else '')+sales_receivables._item(line)
        if item!=expected or paid!=row['day'] or abs(row['amount'])!=value:
            return '已有流水的归属、日期或金额不符'
        person,company=(payee,payer) if refund else (payer,payee)
        if normal(person)!=normal(row['client']) or normal(company)!=normal(row['company']):
            return '已有流水的收付主体不符'
    elif normal(row['client'])!=normal(line['client']):
        return '客户名称不符，代付需核实'
    if ar and normal(ar['company'])!=normal(row['company']):
        return '应收主体不符'
    used[line['source']['line_id']].append(row)
    row['included']=True
    row['booked']=bool(existing)
    return ('已登记' if existing else '未登记')+('退款' if refund else '收款')


def _detail(line, entries, verified):
    src=line['source']
    ar=line.get('receivable') or {}
    cash=line.get('collection') or {}
    inv=line.get('invoice') or {}
    issued=inv.get('issued') or {}
    amount=(inv.get('effective') or issued).get('amount')
    net=line['net'] if not line['hold'] else None
    incoming=sum(max(r['amount'],0) for r in entries)
    outgoing=sum(max(-r['amount'],0) for r in entries)
    paid=incoming-outgoing if entries else None
    issues=[]
    if line['hold']: issues.append('原单待复核')
    if line['pending'] or line.get('has_adjustment'): issues.append('售后或跨期调整待核对')
    exempt = line.get('invoice_need') == 'none' and not inv
    if not exempt:
        if not issued: issues.append('未回录销项票')
        elif inv.get('review') or amount!=net: issues.append('票单差异')
        elif any((side,str(num).upper()) not in verified for side,num in
                 (('in',inv.get('in_no')),('out',issued.get('out_no')))):
            issues.append('整票待复核')
    if not ar: issues.append('应收未核定')
    elif not cash or cash.get('issue'): issues.append('应收待复核')
    if not entries:
        issues.append('缺银行流水')
    elif net is not None:
        if paid<0: issues.append('退款超过本批收款')
        elif paid<net: issues.append('部分到账' if paid else '净到账为零')
        elif paid>net: issues.append('超收')
        if any(not r['booked'] for r in entries): issues.append('流水未登记')
        if cash and (incoming!=cash['gross_received'] or outgoing!=cash['returned']):
            issues.append('账银差异')
        if ar and paid>ar['principal']: issues.append('超过核定应收')
    return dict(order=src['order_no'],sku=src['sku'],client=line['client'],line_id=src['line_id'],
                exempt=exempt,invoice=issued.get('out_no'),bill=ar.get('bill'),sale=net,issued=amount,bank=paid,
                received=cash.get('received'),principal=ar.get('principal'),refund=outgoing if entries else None,
                delta=None if paid is None or net is None else paid-net,
                invoice_delta=None if amount is None or net is None else amount-net,
                refs='、'.join(r['ref'] for r in entries),status='、'.join(issues) or '核对一致')


def check(db,who,data,rights,version):
    import sales_desk as desk
    modules=staff_modules.selection(db,who)
    if not rights['finance'] or modules is not None and not {'sales','finance','collection'}.issubset(modules):
        raise PermissionError
    if set(data)-{'action','_actor','version','start','end','q','segment','content','format','page_check'}:
        raise ValueError('流水核对字段无效')
    if desk._num(data,'version','版本')!=version:
        raise ValueError('版本已变化，请刷新核对')
    try:
        bank=_parse(data)
    except (csv.Error,zipfile.BadZipFile,ElementTree.ParseError,KeyError,RuntimeError,zlib.error,OSError,EOFError,LookupError):
        raise ValueError('银行明细格式无效，请重新另存') from None
    report=desk._read_report(db,data,rights,who,all_batches=True)
    if data.get('page_check')!=report['page_check']:
        raise ValueError('原单或收款状态有变化，请刷新对账单后重试')
    lines=defaultdict(list)
    for line in report['rows']:
        src=line['source']
        lines[(src['order_no'],src['sku'])].append(line)
    refs=Counter(r['ref'] for r in bank)
    prior=_proofs(db,refs)
    used=defaultdict(list)
    for r in bank:
        r['included']=False
        r['status']=_judge(r,lines.get((r['order'],r['sku'])),prior[r['ref']],refs[r['ref']]>1,used)
    verified={(g['side'],g['number'].upper()) for g in report['invoice_groups'] if g['verified'] and not g['issue']}
    details=[_detail(line,used[line['source']['line_id']],verified) for line in report['rows']]
    total=sum(r['amount'] for r in bank if r['included'])
    if any(abs(n)>2**53-1 for n in [total]+[d[k] for d in details for k in
            ('sale','issued','received','bank','refund','delta','invoice_delta','principal') if d[k] is not None]):
        raise ValueError('合计过大，请缩小核对范围')
    return dict(lines=details,bank=bank,total=total,excluded=sum(not r['included'] for r in bank),
                balanced=sum(d['status']=='核对一致' for d in details))
