"""Receive a complete, already-authenticated ERP read in a private, one-use form."""
from pathlib import Path
import json
import os
import sys
import time
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from qa import qc_intake
from jky_local_catalog import ROOT, store
import order_snapshot as snap
import jackyun_api as api

SAMPLE='orders-recent.sqlite3'
FORM=qc_intake.FORM.replace('千川账户日报','销售单与财务状态').replace('日报 JSON','原单 JSON').replace('账户明细','销售明细').replace('账户日报','销售单')

FORM=FORM.replace('账户原单 JSON','原单 JSON').replace('<form autocomplete="off">','<form autocomplete="off">').replace('<button type="submit">','<button type="button" id="add">追加一段</button> <button type="submit">').replace('form.onsubmit=','let chunks=[];document.querySelector("#add").onclick=()=>{chunks.push(text.value); text.value="";out.textContent="已暂存 "+chunks.length+" 段，共 "+chunks.join("").length+" 字符"};form.onsubmit=').replace('body:text.value','body:chunks.join("")+text.value')

def receive(raw,folder):
    d=json.loads(raw,object_pairs_hook=api._unique,parse_constant=api._reject_constant)
    target=folder/SAMPLE
    if target.exists() or target.is_symlink(): raise FileExistsError()
    report=d['snapshot']
    if len(report['rows'])!=d['total'] or not report['rows']:raise ValueError
    retained=[]
    for r in report['rows']:
        if set(r)!=set(snap.BASE_COLUMNS):raise ValueError
        if '2026-11-25'<=r['ordered_at'][:10]<='2026-12-24':
            retained.append(snap._checked_row(r))
    if not retained:raise ValueError
    # Preserve the unabridged verified detail only when the line and every base field agree.
    prior=snap.page(folder/'orders.sqlite3')
    rich={r['line_id']:r for r in prior['rows']}
    for i,row in enumerate(retained):
        full=rich.get(row['line_id'])
        if full and all(row[k]==full[k] for k in snap.BASE_COLUMNS):retained[i]=full
    summary={}
    for k in ('sales','payable','customer_balance','supplier_balance','settlement'):
        obj=d['summary'][k]
        if obj['state'] not in ('ready','stale','error','unconfigured'):raise ValueError
        info={key:obj.get(key) for key in ('start','end','observed_at','attempted_at','state','total','sync_error')}
        if any(a is not None and type(a) not in (str,int) or len(str(a))>32 for a in info.values()):raise ValueError
        summary[k]=info
    snap.publish(target,dict(report,rows=retained))
    store(folder,'erp-observation.json',summary)
    return f"已保存 {len(set(r['order_no'] for r in retained))} 个订单，{len(retained)} 行商品。仅覆盖原快照，不代表整月。"

if __name__=='__main__':
    os.umask(0o077)
    with patch.multiple(qc_intake,FORM=FORM,save_report=receive),qc_intake.listener(ROOT) as server:
        print('http://'+server.host+server.route,flush=True)
        until=time.monotonic()+1500
        while not server.done and time.monotonic()<until: server.handle_request()
