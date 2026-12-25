"""Manual sales ownership and ad attribution. No changes to margins or platform data."""
import finance_control
import sales_receivables
import sales_scope
import trade

FIELDS = {'line_id', 'owner', 'spend', 'evidence'}


def _release_claim(db, who, line, source, old_owner):
    """Drop only a displaced salesperson's open claim, in the attribution transaction."""
    debt = line.get('receivable')
    owner = (line.get('attribution') or {}).get('owner') or source.get('source_salesperson')
    if not debt or owner == old_owner:
        return
    item = sales_receivables._item(line)
    if sales_receivables._receipts(db, item) >= debt['principal']:
        return
    # Select the latest ownership transition first. Filtering by role before
    # this step could release a newer finance or operations claimant instead.
    claimant = db.execute("""WITH latest AS (
            SELECT id,kind,employee_id FROM cd_events
            WHERE item=? AND kind IN ('claim','release','assign') ORDER BY id DESC LIMIT 1
        )
        SELECT u.id,u.name,j.job AS role FROM latest e
        LEFT JOIN cd_assignments a ON a.event_id=e.id
        JOIN erp_users u ON u.id=CASE e.kind WHEN 'claim' THEN e.employee_id
                                             WHEN 'assign' THEN a.recipient_id END
        JOIN erp_job_roles j ON j.user_id=u.id
        WHERE u.role='editor' AND j.job='sales'""", (item,)).fetchone()
    if not claimant or sales_scope.for_user(db, claimant).allows(source, line):
        return
    # Normal release clears the reminder on replay, retaining the original
    # reminder, claim, payment evidence and terms for financial audit.
    db.execute("""INSERT INTO cd_events(item,kind,actor,employee_id,day,note)
                  VALUES(?,'release',?,?,?,?)""",
               (item, who['name'], who['id'], trade.today().isoformat(),
                f"销售归属变更，原认领人 {claimant['name']} 已无此行权限，自动释放"))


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
    states, current, _ = desk._statuses(db, [line], rights)
    if states[key]['hold']:
        raise ValueError(states[key]['hold'])
    owner = desk._text(data, 'owner', '销售负责人', False, 60)
    spend = desk._num(data, 'spend', '本行投放分摊', optional=True)
    evidence = desk._text(data, 'evidence', '分摊依据', spend is not None, 180)
    if spend is None and evidence:
        raise ValueError('请填写分摊金额或清空分摊依据')
    source = current[key]['row'] if key in current else line['source']
    old_owner = (line.get('attribution') or {}).get('owner') or source.get('source_salesperson')
    attribution = dict(owner=owner, spend=spend, evidence=evidence)
    if owner or spend is not None:
        line['attribution'] = attribution
    else:
        line.pop('attribution', None)
    db.execute('UPDATE sd_lines SET payload=? WHERE line_id=?', (desk._json(line), key))
    _release_claim(db, who, line, source, old_owner)
    audit = dict(action='attribution', line_id=key, version=version, **attribution)
    change = db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)',
                        (who['name'], 'attribution', desk._json(audit)))
    return dict(ok=True, version=change.lastrowid)
