"""Contract references and internal expenses frozen when a sales line is priced."""
from collections import defaultdict
import re
import unicodedata

import finance_control

DIMENSIONS = ('client', 'brand', 'platform', 'business_type')
FEES = ('freight', 'packing', 'other')
ACTIONS = {
    'contract_price': {'client','sku','starts','ends','supply','sale','supply_ref','sale_ref'},
    'cost_rule': {*DIMENSIONS, *FEES, 'basis', 'note'},
    'remove_cost_rule': {*DIMENSIONS, 'confirmed'},
}
LINE_FIELDS = {'business_type', 'confirm_variance', 'apply_costs'}


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sd_price_revisions (
        id INTEGER PRIMARY KEY, line_id TEXT NOT NULL, actor TEXT NOT NULL,
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, before_json TEXT NOT NULL,
        after_json TEXT NOT NULL, reason TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS sd_price_by_line ON sd_price_revisions(line_id,id);
    CREATE TABLE IF NOT EXISTS sd_contract_prices (
        client TEXT NOT NULL, sku TEXT NOT NULL, starts TEXT NOT NULL, ends TEXT NOT NULL,
        supply INTEGER NOT NULL, sale INTEGER NOT NULL, supply_ref TEXT NOT NULL, sale_ref TEXT NOT NULL,
        PRIMARY KEY(client,sku,starts));
    CREATE TABLE IF NOT EXISTS sd_cost_rules (
        client TEXT NOT NULL, brand TEXT NOT NULL, platform TEXT NOT NULL, business_type TEXT NOT NULL,
        basis TEXT NOT NULL, freight INTEGER NOT NULL, packing INTEGER NOT NULL, other INTEGER NOT NULL,
        note TEXT NOT NULL, PRIMARY KEY(client,brand,platform,business_type));
    """)


def read(db):
    return dict(contracts=[dict(r) for r in db.execute(
        'SELECT * FROM sd_contract_prices ORDER BY client,sku,starts DESC')],
        cost_rules=[dict(r) for r in db.execute(
            'SELECT * FROM sd_cost_rules ORDER BY client,brand,platform,business_type')])


def write(db, data, rights):
    import sales_desk as desk
    if not rights['finance']:
        desk._denied()
    if data['action'] == 'contract_price':
        client, sku = desk._text(data, 'client', '客户'), desk._text(data, 'sku', 'SKU')
        starts, ends = data.get('starts'), data.get('ends')
        desk._period(starts, ends)
        finance_control.ensure_open_day(db, starts)
        if db.execute("""SELECT 1 FROM sd_contract_prices WHERE client=? AND sku=?
                      AND starts!=? AND ends>=? AND starts<=?""", (client,sku,starts,starts,ends)).fetchone():
            raise ValueError('该客户与 SKU 的合同日期重叠，请核对起止日期')
        db.execute("""INSERT INTO sd_contract_prices VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(client,sku,starts) DO UPDATE SET ends=excluded.ends, supply=excluded.supply,
                   sale=excluded.sale, supply_ref=excluded.supply_ref, sale_ref=excluded.sale_ref""",
                   (client,sku,starts,ends,desk._num(data,'supply','合同供货价'),desk._num(data,'sale','合同对下价'),
                    desk._text(data,'supply_ref','供货合同依据'),desk._text(data,'sale_ref','对下合同依据')))
        return
    scope = tuple(desk._text(data,k,'成本匹配条件',False) for k in DIMENSIONS)
    if not any(scope):
        raise ValueError('请至少指定一项成本匹配条件')
    if data['action'] == 'remove_cost_rule':
        if data.get('confirmed') is not True:
            raise ValueError('请确认停用该成本规则')
        if not db.execute('DELETE FROM sd_cost_rules WHERE client=? AND brand=? AND platform=? AND business_type=?',
                          scope).rowcount:
            raise ValueError('成本规则已变化，请刷新')
        return
    if data.get('basis') not in ('line','unit'):
        raise ValueError('请选择按行或按件计费')
    fees = tuple(desk._num(data,k,'内部费用') for k in FEES)
    db.execute("""INSERT INTO sd_cost_rules VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(client,brand,platform,business_type) DO UPDATE SET basis=excluded.basis,
               freight=excluded.freight, packing=excluded.packing, other=excluded.other, note=excluded.note""",
               (*scope,data['basis'],*fees,desk._text(data,'note','成本依据',True,200)))


def contract_check(db, client, sku, day, supply, sale):
    contract = db.execute("""SELECT * FROM sd_contract_prices WHERE client=? AND sku=?
                            AND ? BETWEEN starts AND ends""", (client,sku,day)).fetchone()
    if not contract:
        known = db.execute('SELECT 1 FROM sd_contract_prices WHERE client=? LIMIT 1',(client,)).fetchone()
        return None, ['该客户下单日无适用 SKU 合同'] if known else []
    return dict(contract), [label+'与合同不符' for label,k,v in
                            (('供货价','supply',supply),('对下价','sale',sale)) if contract[k]!=v]


def valid_barcode(value):
    """Keep leading zeros and punctuation. A shared placeholder cannot identify an item."""
    return bool(isinstance(value,str) and value==value.strip() and value.isprintable()
                and value.casefold() not in ('na','n/a','null','none','unknown','无','空','未知','暂无',
                                             '不适用','未提供','无条码','暂无条码','未设置','待定')
                and any(c.isalnum() and c not in '0０' for c in value))


def trade_code_matches(row, sku):
    """Some channels echo the line's barcode in tradeGoodsNo. Never compare it numerically."""
    trade = row.get('trade_sku')
    return not trade or trade==sku or (trade==row.get('barcode') and valid_barcode(trade))


def _spec_value(text):
    # A formatting prefix is not a variant. Keep all model/colour/pack descriptors.
    text = unicodedata.normalize('NFKC',text).strip()
    return re.sub(r'^(?:商品|货品|交易)?规格(?:型号)?\s*:\s*','',text).rstrip(';').strip()


def promotional_gift_note(row):
    """Source display convention: a same-item promo bundle may carry an arrival/gift note in trade_spec."""
    title, spec, trade = (_spec_value(row.get(k) or '') for k in ('goods_name','spec','trade_spec'))
    barcode = row.get('barcode')
    return bool(row.get('gift') == 0 and spec in ('组合','组合装')
                and valid_barcode(barcode) and row.get('trade_sku') == barcode
                and re.match(r'^[(【](?:限时多送|限时加赠|下单赠)', title)
                and re.fullmatch(r'(?:颜色\s*:\s*)?共到手[^;；]+[;；]\s*尺码\s*:\s*如图', trade))


def source_issues(row):
    """Facts on one sales line. Never infer a pack conversion or allocate a parent price."""
    issues = []
    unit, total = row.get('source_sale_unit_cents'), row['sale_cents']
    if unit is not None and total is not None and unit*row['qty']!=total:
        issues.append('吉客云单价与商品销售金额不一致')
    if row.get('unit') and row.get('trade_unit') and row['unit'] != row['trade_unit']:
        issues.append('商品单位与交易单位不一致')
    if row.get('combo_role') or row.get('combo_sku') or row.get('goods_type','').startswith('组合装'):
        # A combination label is not a monetary allocation. Even if an individual
        # component has a positive amount, it might already be billed on its parent.
        issues.append('组合装需核对母子件计价和分摊')
    elif row['sku'] and not trade_code_matches(row,row['sku']):
        issues.append('交易货号与商品货号不一致')
    if row.get('trade_spec') and row.get('spec') and not promotional_gift_note(row):
        import invoice_aliases
        if not invoice_aliases._same_spec(_spec_value(row['trade_spec']), _spec_value(row['spec'])):
            issues.append('交易规格与商品规格不一致')
    return issues


def source_issue(row):
    return '、'.join(source_issues(row))


def _suggest_prices(row, hint, plan, contract, has_contracts):
    """Only an exact customer/SKU price list or contract can provide a supply price."""
    import sales_desk as desk
    sources, conflicts = hint['sources'], hint['conflicts']
    qty, total, unit = row['qty'], row['sale_cents'], row.get('source_sale_unit_cents')
    if has_contracts and not contract:
        conflicts.append('下单日无适用合同')
    if plan and contract and any(plan[k]!=contract[k] for k in ('supply','sale')):
        conflicts.append('客户价目与合同不一致')
    hint['variance_issues'] = source_issues(row)
    conflicts.extend(hint['variance_issues'])
    price = plan or contract
    if price:
        label = ('活动价' if plan['starts'] else '基础价') if plan else '合同价'
        for field in ('supply','sale'):
            hint[field], sources[field] = price[field], label
        if total is not None and price['sale']*qty!=total:
            conflicts.append('对下合计与原单销售金额不一致')
        elif total is None and unit is not None and price['sale']!=unit:
            conflicts.append('对下单价与原单销售单价不一致')
    elif unit is not None:
        if total is None or unit*qty==total:
            hint['sale'], sources['sale'] = unit, '吉客云销售单价'
    elif total is not None:
        # Never use customerTotal, allocated amounts, retail or rounded division.
        if total % qty:
            conflicts.append('原单销售金额无法按件均分到分')
        else:
            hint['sale'], sources['sale'] = total//qty, '吉客云商品销售金额 ÷ 数量'
    if total is None:
        conflicts.append('原单商品销售金额缺失')
    if hint['sale']==0 or hint['supply']==0:
        conflicts.append('存在零价')
    if any(hint[k] is not None and hint[k]*qty>desk.LIMIT for k in ('supply','sale')):
        conflicts.append('单行金额超限')
    labels = dict(client='下游客户',brand='品牌',platform='销售平台',sku='货号',supply='供货价',sale='对下单价')
    hint['missing'] = [label for k,label in labels.items() if hint[k] is None or hint[k]=='']


def fill_suggestions(db, plans, live, hints):
    """Resolve a whole page in memory, in the same order as _match and contract_check."""
    clients = {h['client'] for h in hints.values() if h['client']}
    rules, contracts, known = defaultdict(list), defaultdict(list), set()
    for plan in plans:  # _matches returns dated prices before base prices
        rules[plan['client'],plan['sku']].append(plan)
    if clients:
        marks = ','.join('?' for _ in clients)
        for row in db.execute(f"""SELECT client,sku,starts,ends,supply,sale FROM sd_contract_prices
                                  WHERE client IN ({marks})""",tuple(clients)):
            known.add(row['client'])
            contracts[row['client'],row['sku']].append(row)
    for key,hint in hints.items():
        row = live[key]['row']
        day = row['ordered_at'][:10]
        pair = hint['client'],hint['sku']
        plan = next((p for p in rules[pair] if not p['starts'] or p['starts']<=day<=p['ends']),None)
        contract = next((p for p in contracts[pair] if p['starts']<=day<=p['ends']),None)
        _suggest_prices(row,hint,plan,contract,hint['client'] in known)


def _cost_rule(db, scope):
    matches = db.execute("""SELECT *, (client!='')+(brand!='')+(platform!='')+(business_type!='') AS weight
                         FROM sd_cost_rules WHERE client IN ('',?) AND brand IN ('',?) AND platform IN ('',?)
                         AND business_type IN ('',?) ORDER BY weight DESC LIMIT 2""",scope).fetchall()
    if not matches:
        return None
    if len(matches)>1 and matches[0]['weight']==matches[1]['weight']:
        raise ValueError('内部成本规则同级冲突，请增加更具体的匹配条件或停用冲突规则')
    return {k:matches[0][k] for k in matches[0].keys() if k!='weight'}


def apply(db, data, current, rights, values, price_rule, costs, actor, batch):
    """Recheck changed prices only. Editing a note must never reprice an old line."""
    import sales_desk as desk
    row = current['source']
    day = row['ordered_at'][:10]
    for k in ('confirm_variance','apply_costs'):
        if k in data and type(data[k]) is not bool:
            raise ValueError('请使用有效的核价确认选项')
    business = desk._text(data,'business_type','业务类型',False) if 'business_type' in data else current.get('business_type','')
    values['business_type'] = business
    changed = any(values[k]!=current.get(k) for k in ('client','sku','supply','sale'))
    if changed or data.get('confirm_variance') is True:
        supply, sale = values['supply'], values['sale']
        contract, problems = contract_check(db,values['client'],values['sku'],day,supply,sale)
        if batch and problems:
            raise ValueError('、'.join(problems)+'，请改为单行复核')
        known_contract = bool(contract or problems)
        source_problem = source_issues(row)
        problems.extend(source_problem)
        if price_rule and (price_rule['supply'],price_rule['sale'])!=(supply,sale):
            problems.append('与适用客户价目不符')
        delta = sale*row['qty']-row['sale_cents'] if row.get('sale_cents') is not None else None
        if delta != 0:
            problems.append('原单销售金额缺失' if delta is None else '对下合计与原单销售金额不符')
        if not supply or not sale:
            problems.append('存在零价')
        # Legacy integrations without contract data have no explicit review field.
        # Keep their unverified rows readable and never label them confirmed.
        confirmed = bool(problems and rights['finance'] and data.get('confirm_variance') is True and values['note'])
        if problems and (known_contract or source_problem or 'confirm_variance' in data) and not confirmed:
            raise ValueError('、'.join(problems)+'，请由财务填写差异原因并明确确认')
        if not contract and not price_rule and 'confirm_variance' in data and not values['note']:
            raise ValueError('无适用合同和价目，请填写核价依据')
        current['price_check'] = dict(contract=contract, rule=price_rule, delta=delta, issues=problems,
                                      confirmed=confirmed, actor=actor, reason=values['note'] if confirmed else '')
    scope = tuple(values[k] for k in DIMENSIONS)
    if (scope==tuple(current.get(k,'') for k in DIMENSIONS) and not data.get('apply_costs')
            and all(current.get(k)==costs[k] for k in FEES)):
        return
    rule = _cost_rule(db,scope)
    overrides = []
    if rule:
        multiplier = row['qty'] if rule['basis']=='unit' else 1
        for key in FEES:
            expected = rule[key]*multiplier
            if expected>desk.LIMIT:
                raise ValueError('内部费用总额超限')
            if costs[key] is None or data.get('apply_costs'):
                costs[key] = expected
            elif costs[key]!=expected:
                overrides.append(key)
        if overrides and not values['note']:
            raise ValueError('手填金额覆盖内部成本规则，请备注原因')
    elif data.get('apply_costs'):
        raise ValueError('没有适用的内部成本规则，请刷新后重试')
    current['cost_check'] = dict(rule=rule, overrides=overrides, actor=actor,
                                 reason=values['note'] if overrides else '')


def record_change(db, current, values, actor):
    """Record actual repricings, independently of later note edits or price-list changes."""
    import json
    keys = ('client','sku','supply','sale','price_source')
    before = {k:current[k] for k in keys}
    after = {k:values[k] for k in keys}
    if before == after:
        return
    if values['price_source']=='单行手填' and (
            not values['note'] or values['note'].strip()==current.get('note','').strip()):
        raise ValueError('改客户、货号或手动改价后，请在备注填写新的核价依据')
    db.execute('INSERT INTO sd_price_revisions(line_id,actor,before_json,after_json,reason) VALUES(?,?,?,?,?)',
               (current['source']['line_id'],actor,json.dumps(before),json.dumps(after),values['note']))


def changes(db, key):
    import json
    rows = db.execute("""SELECT datetime(created,'+8 hours'),actor,before_json,after_json,reason
                        FROM sd_price_revisions WHERE line_id=? ORDER BY id DESC LIMIT 30""",(key,))
    return [dict(at=at,actor=actor,before=json.loads(before),after=json.loads(after),reason=reason)
            for at,actor,before,after,reason in rows]
