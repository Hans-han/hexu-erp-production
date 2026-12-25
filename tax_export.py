"""Prepare domestic business-to-business blue invoices for manual tax portal import.

No tax login, invoice issuance, external requests or ledger mutations. The workbook
contains only reviewed outgoing fields. The seller is a human check against the
portal's current taxpayer, never a way to switch that taxpayer from the client.
"""
import base64
import binascii
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import os
import re

import invoice_export
from invoice_import import MAX_BYTES
import sales_adjustments
import tax_workbook
import trade

_FIELDS = {'action', 'version', 'seller', 'confirmed', 'mode', 'template', 'entries', '_actor'}
_ITEM = {'line_id', 'code', 'unit', 'spec', 'rate'}
_RATES = ('13', '9', '6')
_CENT = Decimal('0.01')


def _blank(data):
    mode, payload = data.get('mode'), data.get('template')
    if mode in ('general', 'reference') and payload == '':
        return None
    if mode != 'template' or not isinstance(payload, str) or not payload or len(payload) > 4 * (MAX_BYTES // 3):
        raise ValueError('请选择通用格式、参考样表，或上传不超过 3 MB 的税局空白模板')
    try:
        raw = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('请重新选择税局下载的 .xlsx 空白模板') from None
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError('税局空白模板应为 3 MB 以内的 .xlsx 文件')
    return raw


def _serial(line):
    # One application, one serial. Reordering the batch, changing tax attributes
    # or exporting again must not give another serial to the same application.
    import_key = 'tax-v1|{}|{}'.format(line['source']['line_id'], len(line.get('invoice_history') or []))
    digest = hashlib.sha256(import_key.encode('ascii')).digest()
    return str(10**19 + int.from_bytes(digest, 'big') % (9 * 10**19))


def _price(amount, qty):
    # Avoid a two-decimal unit-price rounding error on e.g. 100.00 / 3.
    # Respect both the template's length and Excel's significant digit limit.
    raw = amount / qty
    places = min(13, 14 - max(0, raw.adjusted()))
    price = raw.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP).normalize()
    if (price <= 0 or len(format(price, 'f')) > 16 or
            (price * qty).quantize(_CENT, rounding=ROUND_HALF_UP) != amount):
        raise ValueError('含税单价无法准确还原本行金额，请财务单独开具')
    return price


def resolve_tax_code(sku, product, spec, supplied='', *, catalog=None):
    """Only use a supplied value or an exact match in a future approved catalogue.

    No service is connected. An absent match must stay blank, never inferred
    from product descriptions or tax rates.
    """
    if supplied == '' and catalog is not None:
        supplied = catalog.get((sku, product, spec), '')
    return tax_workbook.checked_code(supplied)


def _record(line, entry, seller):
    import sales_desk as desk
    inv = line['invoice']
    title = inv['title']
    buyer = desk._text(title, 'title', '购买方名称', size=100)
    tax_id = desk._text(title, 'tax', '购买方税号', size=20)
    if (buyer in ('个人','自然人') or len(tax_id) not in (15, 18, 20)
            or not re.fullmatch('[A-Z0-9]+', tax_id)):
        raise ValueError('只支持企业抬头，请核实购买方税号')
    if buyer == seller:
        raise ValueError('购买方与销方名称相同，请核实开票主体')
    product = desk._text(inv, 'name', '下游开票品名', size=100)
    if entry.get('rate') not in _RATES:
        raise ValueError('请财务确认适用税率，此导出不支持零税率、免税等特殊业务')
    rate = Decimal(entry['rate']) / 100
    unit = desk._text(entry, 'unit', '计量单位', size=20)
    spec = desk._text(entry, 'spec', '规格型号', False, 40)
    code = resolve_tax_code(line['sku'], product, spec, entry.get('code', ''))
    qty = inv['out_qty']
    amount = Decimal(inv['amount']).scaleb(-2)
    return dict(serial=_serial(line), kind=inv['kind'], buyer=buyer, buyer_tax_id=tax_id,
                product=product, code=code, unit=unit, spec=spec, quantity=qty,
                amount=amount, price=_price(amount, qty), rate=rate)


def selected(db, data, rights, version, allowed=_ITEM):
    """Authoritative snapshot shared by read-only matching and final generation."""
    import sales_desk as desk
    if not rights.get('finance'):
        desk._denied()
    if desk._num(data, 'version', '开票池版本') != version:
        raise ValueError('开票池已变化，请返回并重新查询待开票记录')
    entries = data.get('entries')
    if not isinstance(entries, list) or not 1 <= len(entries) <= 50:
        raise ValueError('每批请选择 1 至 50 行待开票申请')
    lines = {}
    for i, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or entry.keys() - allowed:
            raise ValueError(f'第 {i} 行只能补充税收编码、税率、单位和规格')
        key = desk._id(entry)
        if key in lines:
            raise ValueError(f'第 {i} 行重复，请勿重复选择')
        line = desk._load(db, key)
        inv = (line or {}).get('invoice')
        if (not inv or line['source']['line_id'] != key or inv.get('withdrawn') or
                inv.get('handoff') or inv.get('issued') is not None):
            raise ValueError(f'第 {i} 行不在待开票中，请核对交接和实票记录')
        if sales_adjustments.pending(db, key) or sales_adjustments.latest(db, key):
            raise ValueError(f'第 {i} 行有跨期调整，请单独核对')
        lines[key] = line

    selected = list(lines.values())
    states, _, _ = desk._statuses(db, selected, rights)
    titles = {r['id']: dict(r) for r in db.execute('SELECT * FROM sd_titles')}
    issues, groups = invoice_export.review_candidates(db, selected, rights, states, titles)
    for i, (key, line) in enumerate(lines.items(), 1):
        inv = line['invoice']
        if key in issues:
            raise ValueError(f'第 {i} 行{issues[key]}，请先处理后再导出')
        if not groups[inv['in_no'].upper()]['verified']:
            raise ValueError(f'第 {i} 行请先核对进项整票，再导出税局开票表')
    return selected


def export(db, data, rights, version):
    import sales_desk as desk
    if data.keys() - _FIELDS or data.get('action') != 'tax_export':
        raise ValueError('导出表单含额外字段，请重新选择开票申请')
    lines = selected(db, data, rights, version)
    seller = desk._text(data, 'seller', '销方名称', size=100)
    if len(seller) < 2 or data.get('confirmed') is not True:
        raise ValueError('请确认销售方、税局登录主体、含税金额和开票资料一致')
    template = _blank(data)
    records, products, codes = [], {}, {}
    total = 0
    for i, (line, entry) in enumerate(zip(lines, data['entries']), 1):
        inv = line['invoice']
        try:
            record = _record(line, entry, seller)
        except ValueError as exc:
            raise ValueError(f'第 {i} 行{exc}') from None
        product = (line['sku'], record['product'])
        fields = tuple(record[k] for k in ('unit','spec','rate'))
        code = record['code']
        if (products.setdefault(product, fields) != fields or
                (code and codes.setdefault(product, code) != code)):
            raise ValueError(f'第 {i} 行与相同 SKU、开票品名的税务信息不一致')
        total += inv['amount']
        records.append(record)
    if total > 2**53-1:
        raise ValueError('金额合计过大，请分批导出')
    raw = tax_workbook.build(records, template, general=data['mode']=='general')
    tag = {'template':'税局批量导入', 'general':'通用开票表_待税局校验',
           'reference':'税局参考样表_仅供核对'}[data['mode']]
    missing_codes = sum(not r['code'] for r in records)
    if missing_codes:
        tag = '待补码草稿_' + tag
    if os.getenv('ERP_LOCAL_CONTEXT') == 'sample':
        tag = '演练勿提交_' + tag
    return dict(ok=True, mode=data['mode'], version=version, count=len(records), total_cents=total,
                missing_codes=missing_codes, draft=bool(missing_codes),
                filename=f'{tag}_{trade.today().isoformat()}_{len(records)}张.xlsx',
                serials=[r['serial'] for r in records], content=base64.b64encode(raw).decode('ascii'))
