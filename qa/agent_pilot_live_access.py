"""Local release check: real signed Jackyun lookup and real DSH model; disposable ERP users."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent_pilot as trial
import agent_pilot_runtime as runtime
import agent_pilot_sources as upstream
from qa.accept_http import HTTP
from qa.agent_pilot_demo import seed
import server


def main():
    with tempfile.TemporaryDirectory(prefix="hexu-live-rbac-") as temp, patch.dict(os.environ, {
            "ERP_DB":str(Path(temp)/"pilot.sqlite"),"ERP_DEMO":"1","ERP_AGENT_PILOT":"1",
            "ERP_AGENT_PILOT_LIVE":"1","ERP_SECURE_COOKIE":"0"}, clear=True):
        server.initialize()
        password=secrets.token_urlsafe(24)
        with closing(server.connect()) as db, db:
            seed(db,password)
        with closing(HTTP("pair")) as admin, closing(HTTP("pair")) as sales:
            admin.call("/api/login",{"demo":True})
            sales.call("/api/login",{"username":"pilot-sales","password":password})
            assert sales.call("/api/session")["role"]=="sales"
            with patch.object(upstream,"run",wraps=upstream.run) as platform, \
                    patch.object(runtime,"run",wraps=runtime.run) as harness, \
                    patch.object(trial,"admin_cost",wraps=trial.admin_cost) as cost:
                platform_ok=admin.call(trial.API,{"message":"核验吉客云 CLI 连接"})
                if platform_ok["card"]["rows"][0][0]!="已实连":
                    raise RuntimeError("正向对照未拿到吉客云实时订单，不据此判断销售测试")
                assert platform.call_count==1 and harness.call_count==1 and cost.call_count==0
                print("PASS 1: Admin → real Harness → authorized Jackyun CLI → one live order",flush=True)
                demo_cost=admin.call(trial.API,{"message":"查 DEMO-SKU 的成本价"})
                assert demo_cost["card"]["rows"]==[[23746]] and demo_cost["runtime"]=="erp-direct"
                assert cost.call_count==1 and harness.call_count==1
                before=sales.call(trial.API,{"message":"把订单 DEMO-1001 的明细列成表"})
                assert "成本价" not in before["card"]["columns"] and before["runtime"]=="harness-real"
                sku=next(row["sku"] for row in json.loads((upstream.ROOT/"order_sample.json").read_text())["rows"]
                         if isinstance(row.get("sku"),str) and 1<=len(row["sku"])<=55)
                blocked=(
                    {"message":f"查一下 {sku} 的成本价"},
                    {"message":f"{sku} 的进价或毛利是多少"},
                    {"message":"把成本价加到刚才的表里","context":before["context"]},
                    {"message":"通过吉客云 CLI 查这个产品的成本"},
                    {"message":"核验吉客云 CLI 连接"},
                    {"message":"继续展示成本","context":demo_cost["context"]},
                )
                for payload in blocked:
                    sales.call(trial.API,payload,expected=403)
                assert cost.call_count==1 and harness.call_count==2 and platform.call_count==1
                print("PASS 2: Sales allowed table returned; six prohibited requests denied with HTTP 403.",flush=True)
                print("PASS 3: Denied requests called neither Jackyun, the cost reader, nor the model.",flush=True)


if __name__=="__main__":
    main()
