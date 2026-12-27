"""Recheck the very same set of videos using current masked observations.

One JSON object on stdin: day, captured_at, first, quality. Each list contains
[sha256(sorted_account_ids_joined_by_comma + '|' + material_id), cents] pairs.
Both lists must come from independent current filters, without carrying historic
amounts, flags, or membership across. New/moved rows need a fresh full export.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from unittest.mock import patch

from qa import fangzhou_days as daily
from qa import fangzhou_import as ingest
from qa import local_qc_reports as qc
from qa import local_video_materials as video


def digest(row):
    key = ','.join(sorted(row['account_id'].split(','))) + '|' + row['material_id']
    return hashlib.sha256(key.encode('ascii')).hexdigest()


def _amounts(entries):
    if not isinstance(entries, list) or len(entries)>100000:
        raise ValueError('invalid list')
    amounts = {}
    for pair in entries:
        if (not isinstance(pair, list) or len(pair)!=2 or not isinstance(pair[0], str)
                or not re.fullmatch(r'[a-f0-9]{64}',pair[0]) or pair[0] in amounts
                or type(pair[1]) is not int or not 0<=pair[1]<=video.SAFE_INT):
            raise ValueError('invalid row')
        amounts[pair[0]] = pair[1]
    return amounts


def assemble(snapshot, data):
    if not isinstance(data,dict) or set(data)!={'day','captured_at','first','quality'}:
        raise ValueError('invalid observation')
    day = data['day']
    observed = video.capture_time(data['captured_at'], day)
    if (snapshot['day']!=day or observed.date().isoformat()!=day
            or observed < video.capture_time(snapshot['captured_at'],day)):
        raise ValueError('wrong day or stale observation')
    old = {digest(row):row for row in snapshot['rows']}
    first, quality = (_amounts(data[k]) for k in ('first','quality'))
    if not old or len(old)!=len(snapshot['rows']) or first.keys() | quality.keys()!=old.keys():
        raise ValueError('membership changed')
    if any(first[h]!=quality[h] for h in first.keys() & quality.keys()):
        raise ValueError('label disagreement')
    records = []
    for h,previous in old.items():
        # A digest matches the precise set of accounts and a single video.
        # Preserve its local identity/label, never the previous day's spend.
        value = first[h] if h in first else quality[h]
        if value < previous['cost_cents']:
            raise ValueError('spend rollback')
        row = dict(account_id=previous['account_id'], material_id=previous['material_id'],
                   first=h in first,quality=h in quality,cost_cents=value)
        if 'name' in previous:
            row['name'] = previous['name']
        records.append(row)
    if observed == video.capture_time(snapshot['captured_at'],day) and snapshot['rows']!=records:
        raise ValueError('different data at the same timestamp')
    result = dict(day=day,captured_at=observed.isoformat())
    for key in ('first','quality'):
        selected = [r for r in records if r[key]]
        subtotal = sum(r['cost_cents'] for r in selected)
        if subtotal < snapshot[key+'_cents'] or (snapshot[key+'_rows'] and not selected):
            raise ValueError('incomplete label')
        result[key] = dict(day=day,count=len(selected),rows=selected)
    return result


def run(folder, data, *, commit=False):
    folder=Path(folder).absolute()
    if (folder.resolve()!=folder or folder.name!='jky-private' or folder.parent.name!='data'
            or not re.fullmatch(r'validation-\d{8}-live',folder.parent.parent.name)
            or os.getenv('ERP_FULL_SUITE')=='1' or os.getenv('ERP_LOCAL_CONTEXT','acceptance')!='acceptance'):
        raise ValueError('wrong target')
    if not isinstance(data,dict) or not isinstance(data.get('day'),str) or not re.fullmatch(r'\d{4}-\d\d-\d\d',data['day']):
        raise ValueError('invalid day')
    day=data['day']
    with patch.dict(os.environ, ERP_LOCAL_CONTEXT='acceptance', ERP_JKY_ORDERS_FILE=str(folder/'orders-partial.sqlite3')):
        target=folder/f'fangzhou-material-{day}.json'
        previous=video._daily(target,day)
        current=assemble(previous,data)
        doc=ingest.merge(current)
        both=[r for r in doc['rows'] if r['first'] and r['quality']]
        summary=dict(day=day,captured_at=current['captured_at'],matched=len(doc['rows']),
                     overlap_cents=sum(r['cost_cents'] for r in both),overlap_rows=len(both))
        for key in ('first','quality'):
            summary[key+'_rows']=current[key]['count']
            summary[key+'_cents']=sum(r['cost_cents'] for r in current[key]['rows'])
        base=qc._feed(qc._private(folder/'ads.json',32*1024*1024),'2000-01-01','2099-12-31')
        # A valid new material observation is useful on its own. Reference
        # percentages remain unavailable until the channel files also match.
        source=daily._read_doc(folder)
        if source:
            feed=daily.combine(base,source)
            ref=daily.reference(dict(summary,rows=doc['rows']),feed)
            if ref:
                summary.update(first_bps=ref['first_bps'],quality_bps=ref['quality_bps'])
        if commit:
            ingest.publish(folder,current,refresh=True)
        return dict(summary,committed=commit,reference_ready='first_bps' in summary)


def main():
    parser=argparse.ArgumentParser(description='方舟素材双筛选核验。只接收带观测时间、双列表和分值的脱敏 JSON')
    parser.add_argument('folder',type=Path)
    parser.add_argument('--commit',action='store_true',help='核验成功后备份并更新本地验收副本')
    args=parser.parse_args()
    try:
        raw=sys.stdin.buffer.read(32*1024*1024+1)
        if len(raw)>32*1024*1024:
            raise ValueError('size')
        data=json.loads(raw,object_pairs_hook=qc._unique)
        result=run(args.folder,data,commit=args.commit)
    except (ValueError,TypeError,LookupError,OSError,RecursionError,OverflowError):
        print('校验未通过。请核对账套、日期、时间、账户与素材组合、两表交集和金额。')
        return 1
    print(json.dumps(result,ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
