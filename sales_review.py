"""Read-only pricing evidence. Stock identifies products, never customers or purchase prices."""
import hashlib
import json

import incoming_invoice
import invoice_aliases
import invoice_names
import sales_pricing


def _drafts(db, keys):
    marks = ','.join('?' for _ in keys)
    return {(key, identity):json.loads(payload) for key, identity, payload in db.execute(
        f'SELECT line_id,identity,payload FROM sd_incoming_drafts WHERE line_id IN ({marks})', keys)}


def _lookup(stock, row):
    if stock is None:
        return '', None
    matches, via, issue = stock.lookup(row, row['sku'])
    if issue:
        return ('' if issue == '未匹配库存' else issue), None
    product = stock.products[matches[0]]
    if row['sku'] and via.startswith('条码') and product['code'] and row['sku'] not in stock.by_code:
        return '货号与库存条码对应的 SKU 不符', None
    # Name matches alone may support an existing catalog check but may never
    # replace a missing order code. Require a unique physical identifier.
    if not row['sku'] and not via.startswith('条码'):
        return '', None
    return '', product


def draft_issues(row, draft, supply, product=None):
    if not draft:
        return []
    issues = []
    reference = product or dict(name=row['goods_name'],spec=row.get('spec',''))
    if invoice_aliases._name_conflict(reference, draft['incoming']):
        issues.append('进项草稿与库存规格不符' if product else '进项草稿与原单规格不符')
    if any(field in draft and draft[field]!=row['qty'] for field in ('in_qty','receipt_qty')):
        issues.append('进项草稿数量与原单不一致')
    if supply is not None and 'in_amount' in draft and draft['in_amount'] != supply*row['qty']:
        issues.append('进项草稿金额与供货合计不一致')
    return issues


class Evidence:
    """Reuse a single verified catalog across a scan. Keep draft data local to its chunk."""
    def __init__(self):
        try:
            self.stock = invoice_aliases.Inventory(invoice_names._products())
        except ValueError:
            self.stock = None
        self.cache = {}

    def inspect(self, db, rows):
        drafts = _drafts(db, [row['line_id'] for row in rows])
        self.details = {}
        links = {}
        for row in rows:
            item = (row['sku'], row['barcode'], row['spec'], row['goods_name'])
            if item not in self.cache:
                self.cache[item] = _lookup(self.stock,row)
            issue, product = self.cache[item]
            draft = drafts.get(incoming_invoice._draft_key(row, db), {}) if drafts else {}
            self.details[row['line_id']] = issue, product, draft
            if (product and row['goods_name']==product['name'] and sales_pricing.valid_barcode(row['barcode'])
                    and row['barcode']==product['barcode'] and row['sku'] in ('',product['code'],product['sku'])
                    and invoice_aliases._same_spec(row['spec'],product['spec'])):
                links[row['line_id']] = (product['sku'],product['name'])
        self.brands = {}
        if links and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='product_library'").fetchone():
            # Product cards are keyed by owner + inventory SKU, not by goodsNo.
            ids = {sku for sku,_ in links.values()}
            marks = ','.join('?' for _ in ids)
            catalog = {(sku,name):brand for sku,name,brand in db.execute(
                f'SELECT sku,name,brand FROM product_library WHERE sku IN ({marks})',tuple(ids))
                if brand and brand.isprintable() and brand==brand.strip() and len(brand)<=120}
            self.brands = {key:catalog[pair] for key,pair in links.items() if pair in catalog}

    def problems(self, row, supply, brand):
        issue, product, draft = self.details[row['line_id']]
        issues = ([issue] if issue else []) + draft_issues(row,draft,supply,product)
        verified = self.brands.get(row['line_id'])
        if verified and brand and verified!=brand:
            issues.append('品牌与库存商品档案不一致')
        return issues

    def fill(self, db, live, hints, plans):
        self.inspect(db,[live[key]['row'] for key in hints])
        extra = set()
        for key,hint in hints.items():
            row = live[key]['row']
            issue, product, _ = self.details[key]
            if not product or issue:
                continue
            code = product['code']
            if key in self.brands and not hint['brand'] and not hint['conflicts']:
                hint['brand'] = self.brands[key]
                hint['sources']['brand'] = '库存商品档案'
            if (not row['sku'] and code and code.isprintable() and len(code)<=120 and code==code.strip()
                    and sales_pricing.trade_code_matches(row,code) and not row.get('combo_role')
                    and not row.get('combo_sku') and not row.get('goods_type','').startswith('组合装')
                    and sales_pricing.valid_barcode(row['barcode']) and row['barcode']==product['barcode']
                    and row['goods_name']==product['name']
                    and invoice_aliases._same_spec(row['spec'],product['spec'])):
                hint['sku'] = code
                hint['sources']['sku'] = '库存条码、品名与规格唯一匹配'
                extra.add(code)
        if extra:
            marks = ','.join('?' for _ in extra)
            plans.extend(dict(r) for r in db.execute(f"""SELECT client,sku,starts,ends,supply,sale FROM sd_rules
                WHERE sku IN ({marks}) ORDER BY starts DESC,client""", tuple(extra)))

    def check(self, live, hints):
        for key,hint in hints.items():
            row = live[key]['row']
            issue, product, draft = self.details[key]
            problems = self.problems(row,hint['supply'],hint['brand'])
            if problems:
                hint['conflicts'].extend(problems)
                hint['batch_block'] = hint['batch_block'] or '、'.join(problems)
            if issue or product or draft:
                # A stock refresh need not bump the ERP ledger version.
                basis = [hint['signature'],issue,product,draft,self.brands.get(key)]
                hint['signature'] = hashlib.sha256(json.dumps(basis,sort_keys=True).encode()).hexdigest()
            issues = list(hint['conflicts'])
            if hint['missing']:
                issues.append('待补'+'、'.join(hint['missing']))
            if not row['sku'] and hint['sku']:
                issues.append('原单缺货号，请核对库存匹配结果')
            hint['review_issues'] = issues
