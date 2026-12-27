"""Operational Qianchuan spend. No network, incentive calculation or ledger writes."""
import json
import os

from agent_feed import MAX_SAFE_INT, _validate_day


def cents(value):
    return type(value) is int and 0 <= value <= MAX_SAFE_INT


def local_fangzhou(row):
    """An acceptance copy of Fangzhou daily totals has no grant breakdown."""
    return ('local_fangzhou_day' in row and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance'
            and os.getenv('ERP_FULL_SUITE')!='1')


def _local_total(row, day):
    full, standard = row.get('cost_cents'), row.get('standard_cents')
    try:
        _validate_day(day)
    except ValueError:
        return {}
    if (row['local_fangzhou_day'] != day or row.get('mismatch') is not False
            or row.get('promotion_issue') or row.get('promotion_day',day) != day
            or not cents(full) or not cents(standard) or not cents(full+standard)):
        return {}
    components=None
    for prefix in ('','local_'):
        if prefix+'live_cents' not in row and prefix+'goods_cents' not in row:
            continue
        live, goods = row.get(prefix+'live_cents'), row.get(prefix+'goods_cents')
        if (not cents(live) or not cents(goods) or live+goods != full
                or components is not None and components!=(live,goods)):
            return {}
        components=(live,goods)
    return dict(standard=standard, standard_source='方舟分日消耗')


def daily_promotion(row, day):
    """Trust only date-scoped promotion reports. The bid statement is a different metric."""
    if local_fangzhou(row):
        return _local_total(row, day)
    result = {}
    dated = row.get('promotion_day') == day
    if (dated and row.get('promotion_source') == 'qianchuan_standard_api'
            and not row.get('promotion_issue') and cents(row.get('standard_cents'))):
        result.update(standard=row['standard_cents'], standard_source='千川标准推广接口')
    if row.get('promotion_issue') == 'daily_mismatch':
        result.update(standard_split_issue='daily_mismatch')
    if row.get('roi2_split_issue') == 'daily_mismatch':
        result.update(roi2_split_issue='daily_mismatch')
    for prefix, total_key in [('standard', 'standard_cents'), ('roi2', 'cost_cents')]:
        if prefix == 'standard' and (not dated or row.get('promotion_source') != 'qianchuan_daily'):
            continue
        if prefix == 'roi2' and (row.get('roi2_source') != 'qianchuan_daily' or row.get('roi2_day') != day):
            continue
        if prefix+'_split_issue' in result:
            continue
        grant, paid = (row.get(prefix + suffix) for suffix in ('_grant_cents', '_non_grant_cents'))
        total = row.get(total_key)
        if grant is None and paid is None:
            continue
        if not cents(grant) or not cents(paid) or not cents(grant+paid):
            result[prefix+'_split_issue'] = 'incomplete'
        elif total is not None and (not cents(total) or total != grant+paid):
            result[prefix+'_split_issue'] = 'sum_mismatch'
        elif prefix == 'standard':
            result.update(standard=grant+paid, standard_grant=grant, standard_source='千川当日明细')
        elif total is not None:
            result.update(grant=grant, grant_source='千川当日明细')
    return result


def share(amount, total):
    """Rounded basis points, computed once from sums, never averaged across accounts."""
    if not cents(amount) or not cents(total) or total == 0 or amount > total:
        return None
    return (amount * 10000 + total // 2) // total


def ratios(data):
    for name in ('first','quality'):
        data[name+'_bps'] = share(data[name+'_cents'], data['promotion_cents'])
    return data


def _index(path, agency):
    if not os.path.isabs(path) or not agency:
        return {}
    import material_feed
    try:
        owner, packed = material_feed._verified_index(path)
        if owner == agency and (os.getenv('ERP_REBATE_AGENT_ID') or agency) == agency:
            return packed
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        pass
    return {}


def _file_amounts(item, total):
    if not item or item[1] != total:
        return None
    first = quality = overlap = 0
    for _, cost, good, debut in json.loads(item[2]):
        if good:
            quality += cost
        if debut:
            first += cost
        if good and debut:
            overlap += cost
    return first, quality, overlap


class Materials:
    """Isolate operational video reports from contractual rebate files.

    Separate official files can cover full-domain and standard campaigns or a
    single all-campaign export. Only match by agency, account, date and amount.
    """
    def __init__(self, agency):
        self.agency = agency
        self.video = bool(os.getenv('ERP_QC_MATERIAL_FILE') and agency)
        names = ('ERP_MATERIAL_FILE', 'ERP_QC_STANDARD_MATERIAL_FILE', 'ERP_QC_TOTAL_MATERIAL_FILE')
        paths = [os.getenv(name, '').strip() for name in names]
        # The same snapshot must not count towards two channels, even for equal spends.
        identities = []
        for path in paths:
            try:
                meta = os.stat(path, follow_symlinks=False)
                identities.append((meta.st_dev, meta.st_ino))
            except (OSError, ValueError):
                identities.append(None)
        self.ambiguous = any(k and identities.count(k) > 1 for k in identities)
        self.full = _index(paths[0], agency) if not self.video else {}
        self.standard = _index(paths[1], agency)
        self.combined = _index(paths[2], agency)

    def attach(self, data, aid, day):
        if not data:
            return data
        full, standard = data['total_cents'], data['standard_cents']
        total = full+standard if cents(full) and cents(standard) and cents(full+standard) else None
        data.update(promotion_cents=total, first_cents=None, quality_cents=None, overlap_cents=None,
                    full_first_cents=None, full_quality_cents=None, material_source='')
        if data['owner_mismatch'] or not cents(full):
            return ratios(data)
        key = (aid, day)
        if self.ambiguous and total != 0:
            return ratios(data)
        full_pair = None
        if not full:
            full_pair = (0,0,0)
        elif self.video:
            import qc_material_collect
            record = qc_material_collect.lookup(self.agency, day, aid, full)
            if record:
                full_pair = tuple(record[k] for k in ('first_cents','quality_cents','overlap_cents'))
        else:
            full_pair = _file_amounts(self.full.get(key), full)
        if full_pair:
            data.update(full_first_cents=full_pair[0], full_quality_cents=full_pair[1])
        if total is None:
            return ratios(data)
        pair = _file_amounts(self.combined.get(key), total)
        if pair:
            source = '千川合计素材明细'
        elif key not in self.combined:
            # A verified zero channel cannot contribute any spend to a tag.
            standard_pair = _file_amounts(self.standard.get(key), standard) if standard else (0,0,0)
            if full_pair and standard_pair:
                pair = tuple(a+b for a,b in zip(full_pair, standard_pair))
                source = '千川计划素材' if self.video else '千川素材明细'
        if pair:
            data.update(first_cents=pair[0], quality_cents=pair[1], overlap_cents=pair[2], material_source=source)
        return ratios(data)
