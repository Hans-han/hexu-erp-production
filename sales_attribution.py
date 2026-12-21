"""Manual sales ownership and ad attribution. No changes to margins or platform data."""
import finance_control

FIELDS = {'line_id', 'owner', 'spend', 'evidence'}


def save(db, who, data, version):
    """Called within the sales-desk write transaction after its version check."""
    import sales_desk as desk
    rights = desk._rights(who)
    if not rights['finance']:
        desk._denied()
    if not FIELDS.issubset(data):
        raise ValueError('请完整提交销售归属，未分摊金额请留空')
    key = desk._id(data)
    line = desk._load(db, key)
    if not line or line['source']['line_id'] != key:
        raise ValueError('请先核价并保存订单行')
    finance_control.ensure_open_day(db, line['source']['ordered_at'][:10])
    states, _, _ = desk._statuses(db, [line], rights)
    if states[key]['hold']:
        raise ValueError(states[key]['hold'])
    owner = desk._text(data, 'owner', '销售负责人', False, 60)
    spend = desk._num(data, 'spend', '本行投放分摊', optional=True)
    evidence = desk._text(data, 'evidence', '分摊依据', spend is not None, 180)
    if spend is None and evidence:
        raise ValueError('请填写分摊金额或清空分摊依据')
    attribution = dict(owner=owner, spend=spend, evidence=evidence)
    if owner or spend is not None:
        line['attribution'] = attribution
    else:
        line.pop('attribution', None)
    db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?', (desk._json(line), key))
    audit = dict(action='attribution', line_id=key, version=version, **attribution)
    change = db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)',
                        (who['name'], 'attribution', desk._json(audit)))
    return dict(ok=True, version=change.lastrowid)
