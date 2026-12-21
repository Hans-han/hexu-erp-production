"""Contract references and internal expenses frozen when a sales line is priced."""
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
        if problems and (known_contract or 'confirm_variance' in data) and not confirmed:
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
