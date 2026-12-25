"""Read a local, separately labeled Fangzhou material-library subtotal.

This snapshot is reference evidence, not an official ERP full-promotion
total and never an input to billing, account attribution or percentages.
"""
from datetime import date
import json

from qa import local_qc_reports

SOURCE_URL = 'https://agent.oceanengine.com/admin/agent_material_center/video'
BLOB = 'fangzhou-video-library-observation.json'
AMOUNTS = ('first_cents','quality_cents','overlap_cents')
COUNTS = ('first_rows','quality_rows','accounts')


def report(root,args):
    if set(args)!= {'day'} or not isinstance(args['day'],str):
        raise ValueError('请选择单日素材报表')
    day=args['day']
    if date.fromisoformat(day).isoformat()!=day:
        raise ValueError('素材报表日期无效')
    file=root/BLOB
    if not file.exists() and not file.is_symlink():
        return dict(state='missing',day=day)
    try:
        body=json.loads(local_qc_reports._private(file,16*1024),object_pairs_hook=local_qc_reports._unique)
        required={'day','source_url','scope',*AMOUNTS,*COUNTS}
        if (not isinstance(body,dict) or set(body)!=required or body['source_url']!=SOURCE_URL
                or body['scope']!='fangzhou_video_library' or date.fromisoformat(body['day']).isoformat()!=body['day']
                or any(type(body[k]) is not int or not 0<=body[k]<=2**53-1 for k in AMOUNTS)
                or any(type(body[k]) is not int or not 0<=body[k]<=100000 for k in COUNTS)
                or body['overlap_cents']>min(body['first_cents'],body['quality_cents'])
                or body['accounts']>body['first_rows']+body['quality_rows']
                or any(body[k] and not body[c] for k,c in zip(AMOUNTS[:2],COUNTS[:2]))):
            raise ValueError('方舟素材快照结构无效')
    except (ValueError,OSError,TypeError,RecursionError):
        return dict(state='invalid',day=day)
    if body['day']!=day:
        return dict(state='missing',day=day)
    return dict(body,state='ready')
