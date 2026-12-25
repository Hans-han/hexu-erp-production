"""Run a temporary, loopback-only, synthetic ERP UI. No worker or business connectors."""
import contextlib
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import webbrowser
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import server
import agent_pilot


def seed(db,password):
    db.execute("INSERT INTO erp_settings VALUES(?, '1')",(agent_pilot.MARKER,))
    db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
               ("pilot-ads",server.hash_password(password)))
    for brand in agent_pilot.BRANDS:
        db.execute("INSERT INTO ad_clients(client) VALUES(?)",(brand,))
        db.execute("INSERT INTO ad_accounts VALUES(?,?,?,?,?)",(brand[-1],brand,"fixture","fixture","2026-01-01"))
    uid=db.execute("SELECT id FROM erp_users WHERE name='pilot-ads'").fetchone()[0]
    db.execute("INSERT INTO staff_ad_scopes VALUES(?,1,1)",(uid,))
    db.execute("INSERT INTO staff_ad_grants VALUES(?,?,?)",(uid,"演示品牌A","A"))
    db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'editor')",
               ("pilot-sales",server.hash_password(password)))
    seller=db.execute("SELECT id FROM erp_users WHERE name='pilot-sales'").fetchone()[0]
    db.execute("INSERT INTO erp_job_roles VALUES(?,'sales')",(seller,))
    db.execute("CREATE TABLE agent_pilot_sales_orders(user_id INTEGER NOT NULL,order_no TEXT NOT NULL,PRIMARY KEY(user_id,order_no))")
    db.execute("INSERT INTO agent_pilot_sales_orders VALUES(?,?)",(seller,"DEMO-1001"))
    db.execute("CREATE TABLE agent_pilot_costs(sku TEXT PRIMARY KEY,cents INTEGER NOT NULL)")
    db.execute("INSERT INTO agent_pilot_costs VALUES(?,?)",("DEMO-SKU",23746))
    return uid


class Threaded(ThreadingMixIn,WSGIServer):
    daemon_threads=True


def app(environ,start):
    path=environ.get("PATH_INFO")
    if not server.local_demo_allowed(environ):
        start("404 Not Found",[("Content-Length","0")]);return [b""]
    if path=="/":
        with contextlib.closing(server.connect()) as db:
            who=server.session(db,environ)
            if who:
                start("303 See Other",[("Location",server.UI_PREVIEW),("Cache-Control","no-store"),("Content-Length","0")])
                return [b""]
        body=(server.STATIC/"compact-login.html").read_bytes()
        start("200 OK",[("Content-Type","text/html; charset=utf-8"),("Cache-Control","no-store")])
        return [body]
    if (path in ("/api/login","/api/logout","/api/session",agent_pilot.API,"/api/agent/file","/api/agent/key",
                 "/static/compact-login.js","/static/compact-login.css") or
            path==server.UI_PREVIEW or path.startswith(server.UI_PREVIEW+"assets/")):
        environ["hexu.agent_pilot_ui"]=True
        return server.application(environ,start)
    start("404 Not Found",[("Content-Length","0")])
    return [b""]


def main():
    npm=shutil.which("npm")
    if not npm:
        raise SystemExit("请先安装 Node.js/npm。")
    with tempfile.TemporaryDirectory(prefix="hexu-synthetic-pilot-") as tmp:
        root=Path(tmp)
        web=root/"web"
        subprocess.run([npm,"run","build","--","--outDir",str(web)],cwd=ROOT/"ui-preview",check=True)
        qc_key=os.environ.get("ERP_QIANCHUAN_MCP_KEY","") if "--live-model" in sys.argv else ""
        for name in list(os.environ):
            if name.startswith(("ERP_","DEEPSEEK_","DSH_","FEISHU_","OCEAN_","JKY_")):
                del os.environ[name]
        os.environ.update(ERP_DEMO="1",ERP_DB=str(root/"demo.sqlite3"),ERP_SECURE_COOKIE="0",ERP_AGENT_PILOT="1")
        if "--live-model" in sys.argv:
            os.environ["ERP_AGENT_PILOT_LIVE"]="1"
            if qc_key:
                os.environ["ERP_QIANCHUAN_MCP_KEY"]=qc_key
        server.UI_PREVIEW_WEB=web
        import wechat_intake
        wechat_intake.prepare_ocr(root)
        password=secrets.token_urlsafe(18)
        server.initialize()
        with contextlib.closing(server.connect()) as db, db:
            db.execute("UPDATE erp_users SET password_hash=? WHERE name='demo'",(server.hash_password(password),))
            seed(db,password)
        with make_server("127.0.0.1",0,app,server_class=Threaded) as service:
            url=f"http://{'localhost' if '--live-model' in sys.argv else '127.0.0.1'}:{service.server_port}/"
            print(f"\n禾序 ERP · Agent 只读试点：{url}\n管理员：demo\n投手（仅品牌A）：pilot-ads\n销售：pilot-sales\n临时密码：{password}\n退出即删除试点账套。\n",flush=True)
            if "--no-browser" not in sys.argv:
                webbrowser.open(url)
            try:
                service.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__=="__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    main()
