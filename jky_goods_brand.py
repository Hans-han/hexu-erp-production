"""Read-only, bounded product-master brand refresh for local acceptance."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

import jackyun_api as api
from jky_local_catalog import ROOT, store

METHOD='erp-goods.goods.getforqimen'
FILE='product_brands.json'
MAX_PER_RUN=20
MAX_FILE=2_000_000
CODE=re.compile(r'[A-Za-z0-9._+-]{1,120}')
SAFE_TABLES=('goods_list','goodsList','goods','items','details','data','result','item','goodsInfo','goodsinfo')


def text(value):
    return value if isinstance(value,str) and 0<len(value)<=180 and value.isprintable() and value==value.strip() else ''


def record(result, code):
    """Only accept a named brand on a record that explicitly echoes this exact goods code."""
    found, visited = set(), 0
    def walk(node, depth):
        nonlocal visited
        visited+=1
        if depth>7 or visited>300:
            raise ValueError('货品档案响应结构超限')
        if isinstance(node, dict):
            keys={text(node.get(k)) for k in ('goodsCode','goodsNo','goods_code','outer_id')}-{''}
            if keys=={code}:
                name={text(node.get(k)) for k in ('goodsName','goods_name','title')}-{''}
                brand={text(node.get(k)) for k in ('brandName','brand_name','goodsBrandName')}-{''}
                if len(name)==len(brand)==1:
                    found.add((next(iter(name)),next(iter(brand))))
            for key in SAFE_TABLES:
                if key in node:
                    walk(node[key],depth+1)
        elif isinstance(node,list):
            for item in node:
                walk(item,depth+1)
    walk(result,0)
    return next(iter(found)) if len(found)==1 else None


def cache(folder=None, *, now=None):
    if folder is None:
        folder = ROOT
    try:
        with os.fdopen(os.open(Path(folder)/FILE,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077 or st.st_size>MAX_FILE:
                return {}
            raw=json.loads(f.read(MAX_FILE+1))
        now=now or datetime.now(api.BEIJING)
        good={}
        for code,r in raw.items():
            if not CODE.fullmatch(code) or not isinstance(r,dict):
                continue
            stamp=datetime.fromisoformat(r.get('observed_at',''))
            if stamp.tzinfo is None or not now-timedelta(days=7)<=stamp<=now+timedelta(minutes=2):
                continue
            if text(r.get('name')) and text(r.get('brand')):
                good[code]=r
        return good
    except (OSError,ValueError,TypeError,AttributeError):
        return {}


def project(row, catalog):
    own=text(row.get('source_brand'))
    seen=catalog.get(row.get('sku',''),{})
    master=text(seen.get('brand')) if text(row.get('goods_name'))==seen.get('name') else ''
    if seen.get('variants'):
        options=[v for v in seen['variants'] if v['spec']==row.get('spec') and
                 (not row.get('barcode') or v['barcode']==row['barcode'])]
        if not master or len(options)!=1 or row.get('combo_role')=='parent':
            return own,'吉客云订单原单' if own else '',True
        if not own:
            return master,'吉客云货品档案',False
    if own:
        return own,'吉客云订单原单',bool(master and own!=master)
    if master and not (row.get('combo_role')=='parent' or (row.get('goods_type') or '').startswith('组合装')):
        return master,'吉客云货品档案',False
    return '','',False


def decorate(rows):
    catalog=cache()
    for row in rows:
        brand,source,conflict=project(row,catalog)
        row.update(display_brand=brand,brand_source=source,brand_conflict=conflict)


def refresh(folder, fetch):
    """Prioritize frequent exact SKU codes lacking brands in the verified month snapshot."""
    folder=Path(folder)
    s=folder.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.geteuid() or s.st_mode&0o077:
        raise ValueError('需要私有数据目录')
    choices=('orders-month.sqlite3','orders-export.sqlite3','orders-recent.sqlite3','orders.sqlite3')
    path=next((folder/n for n in choices if (folder/n).is_file() and not (folder/n).is_symlink()),None)
    if path is None:
        raise ValueError('没有本地订单快照')
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise ValueError('需要私有订单快照')
    with open(folder/'.goods-brand.lock','a',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        now=datetime.now(api.BEIJING)
        values=cache(folder,now=now)
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            candidates=db.execute("""SELECT sku, MIN(goods_name) FROM lines
                WHERE COALESCE(source_brand,'')='' AND sku<>'' AND goods_name<>''
                  AND status NOT IN ('4121','4122','5010','5020','5030')
                GROUP BY sku HAVING COUNT(DISTINCT goods_name)=1 ORDER BY COUNT(*) DESC, sku LIMIT 5000""").fetchall()
        total,accepted,skipped=0,0,0
        for code,name in candidates:
            if total>=MAX_PER_RUN:
                break
            if not CODE.fullmatch(code) or code in values:
                continue
            total+=1
            try:
                from jky_order_audit import _data
                result=record(_data(fetch({'goodsCode':code,'pageIndex':0,'pageSize':10}),METHOD),code)
            except (OSError,ValueError,TypeError,KeyError):
                skipped+=1
                if total==1:
                    break
                continue
            if result is None or result[0]!=name:
                skipped+=1
                continue
            values[code]={'name':result[0],'brand':result[1],'observed_at':now.isoformat()}
            accepted+=1
        if accepted:
            store(folder,FILE,values)
        return total,accepted,skipped
