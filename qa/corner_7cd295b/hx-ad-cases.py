#!/usr/bin/env python3
"""Run from any folder. Set ERP_REPO to override the local checkout path."""
import os
import sqlite3
import sys
from pathlib import Path

sys.dont_write_bytecode = True
repo = Path(os.environ.get("ERP_REPO", "."))
sys.path.insert(0,str(repo))
import ads
import trade
import jobs


def setup():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    for module in (trade,ads,jobs):
        module.init(db)
    for key,client in [("A","甲"),("B","乙")]:
        ads.account(db,dict(account_id=key,client=client,start_date="2026-01-01",wallet_id="W"))
    db.commit()
    return db


def post(db,path,**data):
    with db:
        return ads.api(db,"POST","/"+path,data,{})


def current(db,date):
    row = ads.api(db,"GET","/rebates",{},dict(date=date))["rows"][0]
    return {key:row.get(key) for key in ("policy_id","metric_value","base","estimated","actual","difference")}


def terms():
    return dict(client="甲",name="合并",end_date="2026-12-31",mode="flat",layer="agency",pooled_clients=["甲","乙"])


def conflicting_revision():
    print("\nCase 1: 同批次相同账户和日期，金额不同（金额单位为分）")
    db=setup()
    day="2026-01-31"
    post(db,"policies",policy_id="P1",start_date=day,tiers=[dict(min=0,bps=100),dict(min=20000,bps=500)],**terms())
    for key,value in (("A",10000),("B",9999)):
        post(db,"spend",account_id=key,date=day,spend=value)
    post(db,"confirmations",policy_id="P1",date=day,amount=1000)
    before=current(db,day)
    print("修订前",before)
    csv="account_id,date,spend\nB,2026-01-31,8888\nB,2026-01-31,7777\n"
    print(csv.strip())
    rejection=None
    try:
        with db:
            receipt=jobs.import_rows(db,"spend",csv,actor="财务",revision_id="REVISE002",revision_reason="补录实账")
            print("导入回执",receipt)
    except ValueError as error:
        rejection=str(error)
        print("已拒绝",rejection)
    after=current(db,day)
    value=db.execute("SELECT spend FROM ad_spend WHERE account_id='B' AND date=?",(day,)).fetchone()[0]
    count=db.execute("SELECT count(*) FROM job_imports").fetchone()[0]
    print("修订后",after,"账户 B 消耗 spend",value,"新增导入批次",count)
    db.close()
    return bool(rejection) and before==after and value==9999 and count==0


def hidden_metric():
    print("\nCase 2: 新版本生效日已有非金额指标，不能导致指标不可见")
    db=setup()
    day="2026-02-01"
    cfg=dict(terms(),tiers=[dict(min=1,bps=100)],metric="新客数")
    for key in ["A","B"]:
        post(db,"spend",account_id=key,date=day,spend=10000)
    post(db,"policies",policy_id="P1",start_date="2026-01-01",**cfg)
    post(db,"confirmations",policy_id="P1",date=day,metric_value=5,metric_reference="日报")
    before=current(db,day)
    print("换版前",before)
    try:
        receipt=post(db,"policies",policy_id="P2",previous_id="P1",start_date=day,**cfg)
        print("换版回执",receipt)
    except ValueError as error:
        print("已拒绝",error)
    after=current(db,day)
    print("换版后",after)
    print("底表指标",[tuple(r) for r in db.execute("SELECT * FROM ad_metric_snapshots")])
    db.close()
    return after["metric_value"]==5 and after["estimated"]==200


if __name__=="__main__":
    print("代码目录",repo)
    results=[conflicting_revision(),hidden_metric()]
    for i,ok in enumerate(results,1):
        print("Case",i,"PASS" if ok else "FAIL 异常仍可复现")
    sys.exit(0 if all(results) else 1)
