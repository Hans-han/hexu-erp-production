"""Actual local DSH + loopback MCP/model. Only synthetic fixtures."""
import datetime
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import agent_pilot_runtime as runtime
from agent_pilot import projection

orig=subprocess.run


def diagnostic(*a,**k):
    try:
        return orig(*a,**k)
    except subprocess.CalledProcessError as e:
        print(e.stderr[-3000:],file=sys.stderr)
        raise


if __name__=="__main__":
    cases=[({"get_ad_spend":["演示品牌A"],"get_stock":["DEMO-SKU"],"find_order":["DEMO-1001"]},
            ("get_ad_spend","演示品牌A")),
           ({"get_ad_spend":["演示品牌A"]},("get_ad_spend","演示品牌A")),
           ({"get_stock":["DEMO-SKU"]},("get_stock","DEMO-SKU")),
           ({"find_order":["DEMO-1001"]},("find_order","DEMO-1001"))]
    with patch("subprocess.run",diagnostic):
        for scope,query in cases:
            runtime.run(scope,query,lambda:projection(*query,datetime.date(2026,12,25)),lambda:None)
            print("PASS: Harness tool list + no extra log + actual tool round trip:",query[0],flush=True)
