"""禾序 ERP: HTTP entry point, database lifecycle, sessions, and authorization."""
import full_runtime
import argparse
import contextlib
import datetime as dt
import fcntl
import getpass
import gzip
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import time
from functools import lru_cache
from http import HTTPStatus
from http.cookies import SimpleCookie, CookieError
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from wsgiref.simple_server import WSGIRequestHandler, make_server

import notifications
import access
import audit_log
import batch_guard
import portal
import party_registry
import finance_control
import credit
import staff_scope
import staff_modules
import sales_scope
import ai_usage
import rebate_source
import statements
import workbench_mcp
import integration_api
import center
import reconciliation
import ad_check
import feishu_sso
import employee_feishu
import employee_delivery
import business_desks
import ads
import jobs
import agent_read
import rebate_contracts
import agent_feed
import source_access
import live_sources
import products
import supplier
import trade

BASE = Path(__file__).resolve().parent
STATIC = (BASE / "static").resolve()
MODULES = {"trade": trade, "ads": ads, "products": products, "jobs": jobs, "supplier": supplier}
CN = dt.timezone(dt.timedelta(hours=8))
SESSION_SECONDS = 12 * 3600
HASH_ROUNDS = 350000
MAX_BODY = 8 * 1024 * 1024
TRUSTED_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript",
                 ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
                 ".woff2": "font/woff2", ".jpg": "image/jpeg", ".webp": "image/webp"}
JOB_SCHEMA = """CREATE TABLE IF NOT EXISTS erp_job_roles(
  user_id INTEGER PRIMARY KEY REFERENCES erp_users(id),
  job TEXT NOT NULL CHECK(job IN ('operations','finance','sales')))"""
AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS erp_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS erp_users(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','editor','viewer')));
CREATE TABLE IF NOT EXISTS erp_user_profiles(
  user_id INTEGER PRIMARY KEY REFERENCES erp_users(id),
  display_name TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS erp_disabled_users(user_id INTEGER PRIMARY KEY REFERENCES erp_users(id));
""" + JOB_SCHEMA + """;
CREATE TABLE IF NOT EXISTS erp_sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES erp_users(id),
  csrf TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS erp_sessions_expiry ON erp_sessions(expires);
CREATE TABLE IF NOT EXISTS erp_login_attempts(
  bucket TEXT PRIMARY KEY, attempts INTEGER NOT NULL, since INTEGER NOT NULL);

"""


AUDIT_SCHEMA = """CREATE TABLE IF NOT EXISTS erp_audit(
  id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES erp_users(id), host_uid INTEGER,
  action TEXT NOT NULL, created_at TEXT NOT NULL,
  CHECK ((host_uid IS NULL) != (user_id IS NULL)))"""


def initialize_job_roles(db):
    """Expand the previous two-job CHECK atomically, preserving every assignment."""
    current = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='erp_job_roles'").fetchone()
    if current and "'sales'" not in current[0]:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("ALTER TABLE erp_job_roles RENAME TO erp_job_roles_before_sales")
            db.execute(JOB_SCHEMA)
            db.execute("INSERT INTO erp_job_roles(user_id,job) SELECT user_id,job FROM erp_job_roles_before_sales")
            db.execute("DROP TABLE erp_job_roles_before_sales")


def initialize_audit(db):
    """Keep existing event IDs and give local maintenance a distinct principal."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        columns = {r["name"] for r in db.execute("PRAGMA table_info(erp_audit)")}
        if columns and "host_uid" not in columns:
            db.execute("ALTER TABLE erp_audit RENAME TO erp_audit_before_host_events")
            db.execute(AUDIT_SCHEMA)
            db.execute("""INSERT INTO erp_audit(id,user_id,action,created_at)
                SELECT id,user_id,action,created_at FROM erp_audit_before_host_events""")
            db.execute("DROP TABLE erp_audit_before_host_events")
        else:
            db.execute(AUDIT_SCHEMA)


def demo_mode():
    return os.getenv("ERP_DEMO", "0") == "1"


def dbpath():
    default = "demo.sqlite3" if demo_mode() else "erp.sqlite3"
    return Path(os.environ.get("ERP_DB") or BASE / "data" / default).resolve()


def connect():
    path = dbpath()
    db = sqlite3.connect(str(path), timeout=12)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=12000")
    return db


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, HASH_ROUNDS)
    return f"{HASH_ROUNDS}:{salt.hex()}:{digest.hex()}"


def matches(password, stored):
    rounds, salt, expected = stored.split(":")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
    return hmac.compare_digest(digest.hex(), expected)


def check_user(name, password):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
        raise ValueError("用户名须为 1–64 个字符")
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("密码须为 12–256 个字符")
    if not demo_mode() and password.casefold().startswith("demoerp-"):
        raise ValueError("请为正式环境设置独立密码")


def check_display_name(value):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value.strip()) > 64:
        raise ValueError("姓名/显示名须为 0–64 个字符")
    cleaned = value.strip()
    if any(ord(ch) < 32 for ch in cleaned):
        raise ValueError("姓名/显示名不能包含控制字符")
    return cleaned


def initialize():
    """Used by an explicit prestart step or the local CLI, before serving requests."""
    path = dbpath()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(str(path) + ".init.lock", "a") as lock, contextlib.closing(connect()) as db:
        fcntl.flock(lock, fcntl.LOCK_EX)
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(AUTH_SCHEMA)
        mode = "demo" if demo_mode() else "production"
        current = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
        if current and current[0] != mode:
            raise RuntimeError("演示库与正式库须使用不同的 ERP_DB 路径")
        if not current:
            username = "demo" if demo_mode() else os.getenv("ERP_ADMIN_USER", "admin").strip()
            password = secrets.token_urlsafe(32) if demo_mode() else os.getenv("ERP_ADMIN_PASSWORD", "")
            check_user(username, password)
        initialize_job_roles(db)
        initialize_audit(db)
        for module in MODULES.values():
            module.init(db)
        portal.init(db)
        party_registry.init(db)
        finance_control.init(db)
        rebate_source.init(db)
        rebate_contracts.init(db)
        statements.init(db)
        with db:
            if not current:
                db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'admin')",
                           (username, hash_password(password)))
                db.execute("INSERT INTO erp_settings VALUES('mode',?)", (mode,))
            if demo_mode() and not db.execute("SELECT 1 FROM erp_settings WHERE key='random_demo_password'").fetchone():
                if current:
                    db.execute("UPDATE erp_users SET password_hash=? WHERE name='demo'", (hash_password(secrets.token_urlsafe(32)),))
                    db.execute("DELETE FROM erp_sessions WHERE user_id=(SELECT id FROM erp_users WHERE name='demo')")
                db.execute("INSERT INTO erp_settings VALUES('random_demo_password','1')")
            done = db.execute("SELECT 1 FROM erp_settings WHERE key='demo_seeded'").fetchone()
            if demo_mode() and not done:
                for module in MODULES.values():
                    module.seed(db)
                db.execute("INSERT INTO erp_settings VALUES('demo_seeded','1')")
            elif demo_mode():
                supplier.seed(db)  # An existing v1 demo already contains its sample orders.
        center.init(db)
        reconciliation.init(db)
        feishu_sso.init(db)
        employee_feishu.init(db)
        with db:
            employee_delivery.init(db)
        business_desks.init(db)
        staff_modules.init(db)
        ai_usage.init(db)
        audit_log.init(db)
        path.chmod(0o600)


class ResponseError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


def cookie_value(environ):
    raw = SimpleCookie()
    try:
        raw.load(environ.get("HTTP_COOKIE", ""))
    except CookieError:
        return ""
    return raw["erp_sid"].value[:160] if "erp_sid" in raw else ""


def fingerprint(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


GROUP_WRITES = frozenset(("/api/trade/groups", "/api/trade/window", "/api/trade/items"))


def group_editor(row):
    # This exception is bound to the designated internal reader, not to the viewer role.
    editor = os.environ.get("ERP_GROUP_EDITOR", "").strip()
    return bool(editor and row and row["role"] == "viewer" and row["name"] == editor
                and agent_read.allowed(row, demo_mode()))


def manages_contracts(row):
    return bool(row and access.can_finance(row["role"]) and not row["ad_scoped"]
                and not demo_mode() and os.environ.get("ERP_AGENT_FILE", "").strip())


def ai_reader(row):
    return not demo_mode() and source_access.designated(row)


def compact_site():
    # Dedicated agency installation. Standalone demos and other tenant deployments
    # have separate provisioning and do not share the agency's snapshots.
    return not demo_mode() and (os.getenv("ERP_COMPACT_ONLY") == "1" or
                                bool(os.environ.get("ERP_AGENT_FILE", "").strip()))


def reserved_staff(name):
    # Designated shared and service identities may have grants outside their
    # stored role. Never repurpose them as a personal account from the compact UI.
    return compact_site() and (not employee_feishu._personal(name) or
        name in {os.getenv(k, '').strip() for k in ('ERP_AGENT_READER', 'ERP_GROUP_EDITOR')})


def unified_staff(row):
    """Opt-in at deployment. Never use data from the browser to decide membership."""
    if (os.getenv('ERP_UNIFIED_ADMIN') != '1' or os.getenv('ERP_LOCAL_CONTEXT')=='acceptance'
            or not internal_workspace(row) or row['role']=='sales'):
        return False
    if 'enabled' in row.keys() and not row['enabled']:
        return False
    return employee_feishu.human_identity(row['name'])


def effective_staff(row):
    # Keep stored jobs and module filters intact for a return to separated roles.
    return dict(row, role='admin', unified_admin=True) if unified_staff(row) else row


def is_unified(row):
    return bool(row and 'unified_admin' in row.keys() and row['unified_admin'] is True and row['role']=='admin')


def staff_list(db):
    members = [dict(r) for r in db.execute("""SELECT u.id AS user_id,u.name,
        COALESCE(p.display_name,'') AS display_name,
        CASE WHEN pc.id IS NOT NULL THEN 'customer' ELSE COALESCE(j.job,u.role) END AS role,
        EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1) AS ad_scoped,
        pc.client,u.id NOT IN (SELECT user_id FROM erp_disabled_users) AS enabled
        FROM erp_users u LEFT JOIN erp_user_profiles p ON p.user_id=u.id
        LEFT JOIN portal_users pu ON pu.user_id=u.id LEFT JOIN portal_clients pc ON pc.id=pu.client_id
        LEFT JOIN erp_job_roles j ON j.user_id=u.id ORDER BY u.name""")]
    for member in members:
        member["reserved"] = reserved_staff(member["name"])
        if unified_staff(member):
            member['unified_admin'] = True
    if compact_site():
        staff_modules.attach(db, members)
        sales_scope.attach(db, members)
    # Track password resets for stale-tab protection without ever reading the hash.
    resets = dict(db.execute("""SELECT action,MAX(id) FROM erp_audit
                                WHERE action LIKE '重置密码 %' GROUP BY action"""))
    for member in members:
        member["version"] = fingerprint(json.dumps([member, resets.get('重置密码 '+member["name"])]))
    return members


def check_staff_target(db, data, ad_scope=False):
    name = data.get("username")
    if not isinstance(name, str) or not name.strip() or not name.isprintable():
        raise ValueError("请核实登录名")
    if reserved_staff(name.strip()):
        raise ResponseError(403, "共享和系统账号由主机维护，请使用个人账号")
    if data.get('role') == 'sales' and (not compact_site() or data.get('kind') == 'ad_scoped'):
        raise ValueError('销售岗位仅适用于内部销售工作台')
    if ad_scope and compact_site() and "staff_version" in data:
        current = next((r for r in staff_list(db) if r["name"] == name.strip()), None)
        if not current or data["staff_version"] != current["version"]:
            raise ValueError("员工岗位版本已变化，请刷新后再设置客户权限")
    if not ad_scope and "expected_version" in data:
        current = next((r for r in staff_list(db) if r["name"] == name.strip()), None)
        if not current or data["expected_version"] != current["version"]:
            raise ValueError("员工资料版本已变化，请刷新后重试")


def internal_workspace(row):
    return (bool(row) and compact_site() and not row["ad_scoped"] and not source_access.reserved(row)
            and row["role"] in ("viewer","admin","operations","editor","finance","sales"))


def stock_plan_allowed(row):
    return (internal_workspace(row) and (is_unified(row) or not reserved_staff(row["name"]))
            and access.permits(row["role"], "/api/trade/stock-plan", {})
            and (os.getenv("ERP_DESK_WRITES") != "admin" or row["role"] == "admin"))


def stock_refresh_allowed(row):
    return bool(os.getenv('ERP_JKY_REFRESH_SIGNAL') and os.getenv('ERP_JKY_INVENTORY_FILE')
                and internal_workspace(row)
                and (row['role'] in ('admin', 'operations', 'editor', 'finance') or group_editor(row)))


def session_info(row, db=None):
    row = effective_staff(row)
    prefs = {}
    if is_unified(row):
        prefs['unified_admin'] = True
    if internal_workspace(row):
        if full_runtime.enabled():
            prefs["full_suite"]=True
            if db is not None and row['role'] in ('admin','sales') and full_runtime.history():
                prefs['history_access']=row['role']=='admin' or bool(db.execute(
                    'SELECT 1 FROM staff_order_pool WHERE user_id=?',(row['id'],)).fetchone())
        from stock_alert_rules import default_threshold
        # Opaque UI preference scope, rotated on login. Never persist the
        # account name, session cookie or CSRF token in the browser.
        prefs.update(stock_threshold=default_threshold(),
                     preference_scope=fingerprint('stock-filter:' + row['csrf'])[:32])
        if os.getenv('ERP_LOCAL_CONTEXT') in ('sample', 'reports', 'acceptance'):
            prefs['local_context'] = os.environ['ERP_LOCAL_CONTEXT']
            if prefs['local_context']=='acceptance' and os.getenv('ERP_FINANCE_REHEARSAL')=='1':
                prefs['finance_rehearsal']=True
            if prefs['local_context']=='acceptance' and os.getenv('ERP_LOCAL_CALENDAR')=='1':
                prefs['order_calendar']=True
        prefs.update(can_read_products=products.compact_allowed(row,'/api/products/list','GET'),
                     can_write_products=products.compact_allowed(row,'/api/products/list','POST'))
        if row['role']=='admin':
            prefs['sync_notices'] = live_sources.admin_notices(dt.datetime.now(CN))
            if prefs.get('local_context')=='sample' and os.getenv('ERP_LOCAL_TRIAL_DAY'):
                from p0_trial import sheets
                prefs['trial_sheets']=sheets(os.environ['ERP_LOCAL_TRIAL_DAY'])
    info = {**prefs, "desk_access": [p for p in sorted(business_desks.PATHS) if business_desks.allowed(row,p)],
            "desk_writes": [p for p in sorted(business_desks.PATHS) if business_desks.allowed(row,p,True)],
            "can_plan_stock": stock_plan_allowed(row),
            "can_refresh_stock": stock_refresh_allowed(row), "ai_reader": ai_reader(row), "can_edit_groups": group_editor(row), "can_manage_contracts": manages_contracts(row),
            "agent_feed": agent_read.allowed(row, demo_mode()), "ad_scoped": bool(row and row["ad_scoped"]), "authenticated": bool(row), "demo": demo_mode(),
            "username": row["name"] if row else None, "role": row["role"] if row else None,
            "csrf": row["csrf"] if row else None, "today": dt.datetime.now(CN).date().isoformat()}

    if compact_site() and db is not None:
        selected = info["modules"] = staff_modules.selection(db, row)
        if selected is not None:
            for key in ("desk_access", "desk_writes"):
                info[key] = [p for p in info[key] if staff_modules.permits(selected, p, {}, {})]
            if "trade" not in selected:
                for key in ("can_plan_stock", "can_refresh_stock", "can_read_products", "can_write_products", "can_edit_groups"):
                    info[key] = False
            if "ads" not in selected:
                info.update(agent_feed=False, can_manage_contracts=False)
    return info


def session(db, environ):
    sid = cookie_value(environ)
    if not sid or not feishu_sso.session_valid(sid):
        return None
    row = db.execute("""SELECT u.id,u.name,EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1) AS ad_scoped,CASE WHEN EXISTS(SELECT 1 FROM portal_users WHERE user_id=u.id) THEN 'customer' WHEN u.role='editor' THEN COALESCE(j.job,u.role) ELSE u.role END AS role,s.csrf FROM erp_sessions s
        JOIN erp_users u ON u.id=s.user_id LEFT JOIN erp_job_roles j ON j.user_id=u.id WHERE s.token_hash=? AND s.expires>? AND u.id NOT IN (SELECT user_id FROM erp_disabled_users)""",
                      (fingerprint(sid), int(time.time()))).fetchone()
    return effective_staff(row)


def session_cookie(value, age):
    secure = os.getenv("ERP_SECURE_COOKIE", "0" if demo_mode() else "1") == "1"
    return ("Set-Cookie", f"erp_sid={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}"
            + ("; Secure" if secure else ""))


def parse_json(environ, *, max_size=None):
    if environ.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/json":
        raise ResponseError(415, "请使用 JSON 格式提交")
    try:
        size = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise ResponseError(400, "请求长度无效")
    limit = 24 * 1024 * 1024 if environ.get("PATH_INFO") == "/api/products/assets" else MAX_BODY
    if max_size is not None:
        limit = max_size
    if not 0 < size <= limit:
        raise ResponseError(413 if size > limit else 400, f"请求为空或超过 {limit // (1024 * 1024)} MiB 限额")
    def no_nan(_):
        raise ValueError
    try:
        value = json.loads(environ["wsgi.input"].read(size).decode("utf-8"), parse_constant=no_nan)
    except (ValueError, RecursionError):
        raise ResponseError(400, "无法读取 JSON 请求")
    if not isinstance(value, dict):
        raise ResponseError(400, "请求应为 JSON 对象")
    return value


def verify_origin(environ):
    # Non-browser clients can omit Origin but must present their authenticated session and CSRF.
    origin = environ.get("HTTP_ORIGIN")
    if origin:
        source = urlsplit(origin)
        host = environ.get("HTTP_HOST", "").lower()
        if source.scheme not in ("https", "http") or source.netloc.lower() != host:
            raise ResponseError(403, "请求来源与工作台域名不一致")


def login_peer(environ):
    peer = environ.get("REMOTE_ADDR", "")
    proxy = os.getenv("ERP_TRUSTED_PROXY", "")
    forwarded = environ.get("HTTP_X_FORWARDED_FOR", "")
    if proxy and forwarded:
        try:
            addresses = {ipaddress.ip_address(info[4][0]) for info in socket.getaddrinfo(
                proxy, None, type=socket.SOCK_STREAM)}
            if ipaddress.ip_address(peer) in addresses:
                return str(ipaddress.ip_address(forwarded.rsplit(",",1)[-1].strip()))
        except (OSError, ValueError):
            pass
    return peer


@lru_cache(maxsize=48)
def static_asset(filename, mtime_ns, size, compressed=False):
    content = filename.read_bytes()
    if compressed:
        content = gzip.compress(content, compresslevel=4, mtime=0)
    return content, '"' + hashlib.sha256(content).hexdigest() + '"'


UI_PREVIEW = "/api/ui-preview/"
UI_PREVIEW_WEB = BASE / "ui-preview" / "web"


def ui_preview(environ, who, path):
    """Staff workspace and data have independent permissions."""
    if not who:
        if path == UI_PREVIEW:
            return 401, (STATIC / "compact-login.html").read_bytes(), "text/html", []
        raise ResponseError(401, "请先登录")
    key = path[len(UI_PREVIEW):]
    if key == 'data/ads':
        if not (agent_read.allowed(who, demo_mode()) or ai_reader(who)):
            raise ResponseError(403, "无权读取千川日报")
        import live_compact_ads
        if environ.get('QUERY_STRING'):
            raise ResponseError(400, '日报接口不接受额外参数')
        audit_log.identify(environ, who["name"])
        try:
            body = json_bytes(live_compact_ads.read(who, demo_mode()))
        except PermissionError:
            raise ResponseError(403, '无权读取千川日报') from None
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            raise ResponseError(503, '千川日报暂不可用，请检查同步情况') from None
        headers = [('Cache-Control','private, no-store'),('Vary','Cookie, Accept-Encoding')]
        if len(body) > 4096 and re.search(r'(?:^|,)\s*gzip\s*(?:,|$)', environ.get('HTTP_ACCEPT_ENCODING',''), re.I):
            body = gzip.compress(body, compresslevel=4, mtime=0)
            headers.append(('Content-Encoding','gzip'))
        return 200, body, 'application/json', headers
    if not internal_workspace(who) and not environ.get("hexu.agent_pilot_ui"):
        raise ResponseError(403, "当前账号无权使用内部工作台")
    if key and not re.fullmatch(r"assets/index-[A-Za-z0-9_-]+\.(?:js|css)", key):
        raise ResponseError(404, "精简版文件不存在")
    root = UI_PREVIEW_WEB.resolve()
    file = (root / (key or "index.html")).resolve()
    if root not in file.parents or not file.is_file():
        raise ResponseError(404, "精简版文件不存在")
    headers = [("Cache-Control", "private, no-store"), ("X-Robots-Tag", "noindex, nofollow"),
               ("Vary", "Cookie, Accept-Encoding")]
    compress = bool(re.search(r"(?:^|,)\s*gzip\s*(?:,|$)", environ.get("HTTP_ACCEPT_ENCODING", ""), re.I))
    info = file.stat()
    body, _ = static_asset(file, info.st_mtime_ns, info.st_size, compress)
    if compress:
        headers.append(("Content-Encoding", "gzip"))
    return 200, body, TRUSTED_TYPES[file.suffix], headers


def local_demo_allowed(environ):
    if not demo_mode() or environ.get("REMOTE_ADDR") not in ("127.0.0.1", "::1"):
        return False
    host = environ.get("HTTP_HOST","")
    local_host = re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?",host,re.I)
    return bool(local_host) and not any(environ.get(header) for header in
            ("HTTP_FORWARDED","HTTP_X_FORWARDED_FOR","HTTP_X_FORWARDED_HOST","HTTP_X_REAL_IP"))


def login(db, environ, data):
    local_demo = data == {"demo": True} and not environ.get("hexu.agent_pilot_ui") and local_demo_allowed(environ)
    if local_demo:
        name, password = "demo", ""
    else:
        name, password = data.get("username"), data.get("password")
    if not isinstance(name, str) or not isinstance(password, str) or len(password) > 256 or len(name) > 64:
        raise ResponseError(400, "请输入用户名和密码")
    now = int(time.time())
    name = name.strip()
    # Separate per-account and high-volume peer throttles. Only the configured immediate proxy supplies a client IP.
    scopes = [(fingerprint("name:" + name), 12),
              (fingerprint("peer:" + login_peer(environ)), 160)]
    def check_limit(timestamp):
        for bucket, maximum in scopes:
            hit = db.execute("SELECT attempts FROM erp_login_attempts WHERE bucket=? AND since>?",
                             (bucket, timestamp - 600)).fetchone()
            if hit and hit[0] >= maximum:
                raise ResponseError(429, "登录尝试过于频繁，请稍后再试")

    check_limit(now)
    original = db.execute("SELECT id,password_hash FROM erp_users WHERE name=?", (name,)).fetchone()
    fake = f"{HASH_ROUNDS}:" + "00" * 16 + ":" + "00" * 32
    verified = local_demo or matches(password, original["password_hash"] if original else fake)
    db.execute("BEGIN IMMEDIATE")
    now = int(time.time())
    db.execute("DELETE FROM erp_login_attempts WHERE since<=?", (now - 600,))
    check_limit(now)
    user = db.execute("SELECT * FROM erp_users WHERE name=? AND id NOT IN (SELECT user_id FROM erp_disabled_users)", (name,)).fetchone()
    if not (verified and original and user and user["id"] == original["id"]
            and user["password_hash"] == original["password_hash"]):
        for bucket, _ in scopes:
            db.execute("""INSERT INTO erp_login_attempts VALUES(?,1,?)
                ON CONFLICT(bucket) DO UPDATE SET attempts=attempts+1""", (bucket, now))
        db.commit()  # Persist failed attempt counters even though this request returns 401.
        raise ResponseError(401, "用户名或密码错误")
    db.execute("DELETE FROM erp_login_attempts WHERE bucket=?", (scopes[0][0],))
    sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    db.execute("DELETE FROM erp_sessions WHERE expires<=? OR token_hash=?",
               (now, fingerprint(cookie_value(environ))))
    db.execute("INSERT INTO erp_sessions VALUES(?,?,?,?)",
               (fingerprint(sid), user["id"], csrf, now + SESSION_SECONDS))
    job=db.execute("SELECT job FROM erp_job_roles WHERE user_id=?",(user["id"],)).fetchone()
    role = job[0] if job and user["role"]=="editor" else user["role"]
    if db.execute("SELECT 1 FROM portal_users WHERE user_id=?", (user["id"],)).fetchone():
        role = "customer"
    return session_info({**dict(user),"ad_scoped":staff_scope.active(db,user["id"]),"role":role, "csrf": csrf}, db), [session_cookie(sid, SESSION_SECONDS)]


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def assert_same_staff(db, environ, who):
    current = session(db, environ)
    if not current or current['ad_scoped'] or any(current[k] != who[k] for k in ('id','name','role','csrf')):
        raise ResponseError(403, '会话或权限已变化，请重新登录')


def local_archive_access(environ, who, db):
    # This capability can only be injected by the loopback launcher, never by an HTTP header.
    context = os.getenv('ERP_LOCAL_CONTEXT')
    if context=='acceptance' and internal_workspace(who) and who['role']=='sales':
        return bool(environ.get('hexu.local_archive') and 'materials' in (staff_modules.selection(db,who) or []))
    return (environ.get('hexu.local_archive') and internal_workspace(who)
            and who['role'] == 'admin'
            and ((context in ('sample', 'reports') and who['name'] == 'localfinance')
                 or (context == 'acceptance' and who['name'] == 'localadmin')))


def local_archive_request(environ, method):
    if not environ.get('hexu.local_archive'):
        raise ResponseError(404, '本机资料空间未启用')
    if method != 'POST':
        raise ResponseError(405, '请通过资料空间操作')
    verify_origin(environ)
    with contextlib.closing(connect()) as db:
        who = session(db, environ)
        if not who:
            raise ResponseError(401, '请先登录')
        if not local_archive_access(environ, who, db) or not hmac.compare_digest(
                environ.get('HTTP_X_CSRF_TOKEN','').encode(), who['csrf'].encode()):
            raise ResponseError(403, '当前本机账号无权访问资料空间')
        payload = parse_json(environ, max_size=17 * 1024 * 1024)
        assert_same_staff(db, environ, who)
        from local_archive import handle
        root, _ = environ['hexu.local_archive']
        if payload.get('action') == 'generate':
            if who['role']!='admin':raise ResponseError(403,'仅管理员可生成系统报表')
            from qa.local_archive_exports import generate
            value = generate(db,root,dict(who),payload)
        else:
            value = handle(root, ('sales:'+str(who['id'])) if who['role']=='sales' else who['name'], payload)
    return 200, json_bytes(value), 'application/json', []


def route(environ):
    path, method = environ.get("PATH_INFO", "/"), environ.get("REQUEST_METHOD", "GET").upper()
    if method not in ("GET", "HEAD", "POST"):
        raise ResponseError(405, "请求方法不支持")
    if environ.get("hexu.agent_pilot_ui") and path.startswith(UI_PREVIEW) and method=="GET":
        with contextlib.closing(connect()) as db:
            return ui_preview(environ,session(db,environ),path)
    if path=="/api/agent/key":
        import agent_pilot_key
        return agent_pilot_key.request(environ,method)
    if path=="/api/agent/file":
        import agent_pilot_files
        return agent_pilot_files.request(environ,method)
    if path == "/api/agent/chat" and environ.get("hexu.real_agent"):
        from qa import jky_assistant
        return jky_assistant.request(environ,method)
    if path == "/api/agent/chat":
        import agent_pilot
        return agent_pilot.request(environ, method)
    if path in ("/.well-known/oauth-protected-resource/mcp","/.well-known/oauth-protected-resource"):
        return workbench_mcp.metadata(environ)
    if path == '/api/local-archive':
        return local_archive_request(environ, method)
    if path in employee_feishu.PATHS:
        return employee_feishu.endpoint(environ)
    if path in feishu_sso.PATHS:
        return feishu_sso.endpoint(environ)
    if path == "/mcp":
        return workbench_mcp.endpoint(environ)
    if path == "/healthz" and method in ("GET","HEAD"):
        with contextlib.closing(connect()) as db:
            mode = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
            if not mode or mode[0] != ("demo" if demo_mode() else "production"):
                raise ResponseError(503, "服务尚未初始化")
        return 200, json_bytes({"status":"ok"}), "application/json", []
    if path=="/api/openapi.json" and method=="GET":
        return 200,json_bytes(integration_api.spec()),"application/json",[]
    if path=="/api/v1/import" and method=="POST":
        integration_api.authorize_feed(environ)
        audit_log.identify(environ,"机器 API / v1")
        data=parse_json(environ)
        environ['erp.info']=audit_log.safe(data)
        prepared=integration_api.prepare(data)
        environ["erp.info"]["sha256"]=prepared[2]
        with contextlib.closing(connect()) as db, db:
            mode=db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
            if not mode or mode[0]!=("demo" if demo_mode() else "production"):
                raise ResponseError(503,"数据库模式不匹配")
            preview=data.get("preview") is True
            db.execute("BEGIN" if preview else "BEGIN IMMEDIATE")
            if not preview:
                audit_log.begin(db,environ)
            value=integration_api.ingest(db,data,prepared)
            if preview:
                db.commit()
                audit_log.event(db,environ,"preview",value)
            else:
                audit_log.finish(db,environ,value)
        return 200,json_bytes(value),"application/json",[]
    if path.startswith(UI_PREVIEW) and method != "GET":
        raise ResponseError(405, "精简版接口仅支持读取")
    if not path.startswith("/api/"):
        if method == "POST":
            raise ResponseError(405, "请求方法不支持")
        if compact_site() and path in ("/", "/static/index.html", "/index.html"):
            with contextlib.closing(connect()) as db:
                who = session(db, environ)
            if who and internal_workspace(who):
                return ui_preview(environ, who, UI_PREVIEW)
            if who and who["ad_scoped"] and who["role"]!="customer" and not source_access.reserved(who):
                return 200, (STATIC / "compact-ads.html").read_bytes(), "text/html", [("Cache-Control","private, no-store")]
            # Always return a usable same-tab login on the public home page.
            return 200, (STATIC / "compact-login.html").read_bytes(), "text/html", []
        if compact_site() and path not in ("/static/compact-login.css", "/static/compact-login.js",
                                               "/static/compact-ads.js", "/static/compact-ads.css"):
            raise ResponseError(404, "页面不存在")
        if path == "/":
            filename = STATIC / "index.html"
        elif path.startswith("/static/"):
            filename = (STATIC / path[len("/static/"):]).resolve()
        else:
            raise ResponseError(404, "页面不存在")
        content_type = TRUSTED_TYPES.get(filename.suffix)
        if STATIC not in filename.parents or not content_type or not filename.is_file():
            raise ResponseError(404, "文件不存在")
        if path.startswith("/static/") and filename.suffix != ".html":
            info = filename.stat()
            compressible = filename.suffix in (".css", ".js") and info.st_size >= 1024
            encodings = environ.get("HTTP_ACCEPT_ENCODING", "").lower().split(",")
            compressed = compressible and any(
                re.fullmatch(r"gzip(?:\s*;\s*q=(?:1(?:\.0{0,3})?|0\.(?!0{1,3}$)\d{1,3}))?", e.strip())
                for e in encodings)
            body, tag = static_asset(filename, info.st_mtime_ns, info.st_size, compressed)
            tags = [v.strip().removeprefix("W/") for v in environ.get("HTTP_IF_NONE_MATCH","").split(",")]
            headers = [("ETag",tag),("Cache-Control","public, no-cache")]
            if compressible:
                headers.append(("Vary", "Accept-Encoding"))
            if compressed:
                headers.append(("Content-Encoding", "gzip"))
            if tag in tags or "*" in tags:
                return 304, b"", content_type, headers
            return 200, body, content_type, headers
        return 200, filename.read_bytes(), content_type, []

    if method == "HEAD":
        raise ResponseError(405, "请求方法不支持")
    query = {k:v[-1] for k,v in parse_qs(environ.get("QUERY_STRING",""), max_num_fields=80).items()}
    with contextlib.ExitStack() as guards, contextlib.closing(connect()) as db, db:
        expected = "demo" if demo_mode() else "production"
        mode = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
        if not mode or mode[0] != expected:
            raise ResponseError(503, "数据库模式不匹配")
        if method == "POST":
            verify_origin(environ)
            requester=session(db,environ) if path != "/api/login" else None
            if path != "/api/login" and not requester:
                raise ResponseError(401, "请先登录")
            if requester and requester["ad_scoped"] and path not in ("/api/logout","/api/reconcile"):
                raise ResponseError(403,"当前账号仅可操作获授权的广告账户")
            data = parse_json(environ)
            if requester:
                audit_log.identify(environ,requester["name"])
            elif path=="/api/login":
                audit_log.identify(environ,"未验证登录")
            environ['erp.info']={} if path in business_desks.PATHS or path in ("/api/assistant",employee_feishu.API,employee_delivery.SEND) else audit_log.safe(data)
            if path=="/api/jobs/import":
                data["_guard"]=True
                if isinstance(data.get("text"),str):
                    environ["erp.info"]["sha256"]=hashlib.sha256(data["text"].encode()).hexdigest()
                # Check both before CPU-heavy parsing and after obtaining the transaction.
                import compact_finance_guard
                if not compact_finance_guard.permits(db,requester["id"],path,data):
                    raise ResponseError(403,"请使用有权限的个人财务或管理员账号")
                if not access.permits(requester["role"],path,data) or not hmac.compare_digest(
                        environ.get("HTTP_X_CSRF_TOKEN","").encode(),requester["csrf"].encode()):
                    raise ResponseError(403,"无权导入或会话校验失败")
                parsed_csv=None if data.get("review_only") is True else jobs.prepare_csv(data.get("kind"),data.get("text"))
            if path=="/api/staff/credentials":
                if requester["role"]!="admin" or not hmac.compare_digest(
                        environ.get("HTTP_X_CSRF_TOKEN","").encode(),requester["csrf"].encode()):
                    raise ResponseError(403,"账号管理权限校验失败")
                check_user(data.get("username"),data.get("password"))
                new_hash=hash_password(data["password"])
            preview=path in ("/api/ads/profit-preview","/api/ad-check") or (path=="/api/jobs/import" and data.get("preview") is True)
            prepare_first = ((path == business_desks.SALES and data.get('action') in ('wechat_parse','wechat_ocr','names_ai'))
                             or (path == employee_feishu.API and data.get('action') in employee_feishu.SETUP_ACTIONS)
                             or path in ("/api/assistant","/api/jobs/generate","/api/products/assets","/api/products/web-preview")
                             or bool(re.fullmatch(r"/api/jobs/reports/\d+/retry",path)))
            if path != "/api/login":
                db.execute("BEGIN" if prepare_first or preview else "BEGIN IMMEDIATE")
        else:
            db.execute("BEGIN")
        who = None if path == "/api/login" else session(db, environ)
        # Sales is a fixed role ceiling, independent of custom module selections.
        # Never fall through to legacy dashboards, exports, finance or AI APIs.
        if who and who["role"] == "sales":
            allowed = (path in ("/api/session", "/api/logout")
                       or (internal_workspace(who) and (
                           path in (business_desks.SALES,business_desks.COLLECTION)
                           or (method == "GET" and (
                               path == UI_PREVIEW or path.startswith(UI_PREVIEW + "assets/")
                               or (path == "/api/trade/orders" and query.get("source") == "jackyun"
                                   and set(query) <= {"source","q","offset","until","client","audit"}))))))
            if not allowed:
                raise ResponseError(403, "销售岗位仅可访问本人销售与应收工作台")
        machine = ai_reader(who)
        if source_access.reserved(who):
            if not machine and path not in ("/api/session", "/api/logout"):
                raise ResponseError(403, "只读通道未启用")
            raw = parse_qs(environ.get("QUERY_STRING",""), keep_blank_values=True, max_num_fields=80)
            if (any(len(v)!=1 for v in raw.values()) or raw.keys()!=query.keys()
                    or not source_access.permits(method, path, query)):
                raise ResponseError(403, "此账号仅允许指定的数据查询")
        selected = staff_modules.selection(db, who) if compact_site() else None
        if who and who['role']=='sales' and path==business_desks.SALES:
            feature = query.get('view') if method=='GET' else data.get('action')
            if feature in ('performance','orders_excel','after') and feature not in (selected or []):
                raise ResponseError(403, '请联系主管开通该销售功能')
        if (selected is not None and path not in ("/api/session", UI_PREVIEW)
                and not path.startswith(UI_PREVIEW + "assets/")
                and not staff_modules.permits(selected, path, query, data if method == "POST" else {})):
            raise ResponseError(403, "该账号未开放此功能模块")
        if path.startswith(UI_PREVIEW):
            return ui_preview(environ, who, path)
        headers = []
        if path == "/api/session" and method == "GET":
            value = session_info(who, db)
            if local_archive_access(environ, who, db):
                value['local_archive'] = environ['hexu.local_archive'][1]
            if environ.get("hexu.real_agent"):
                from qa import jky_assistant
                value["real_agent"]=jky_assistant.allowed(db,who)
                if value["real_agent"] and jky_assistant.full_runtime.automation():
                    value["report_automation"]=True
                if jky_assistant.local_rules(): value["local_rules"]=True
            value["local_demo"] = local_demo_allowed(environ)
            if value["local_demo"] and who and os.getenv("ERP_AGENT_PILOT")=="1":
                import agent_pilot
                if db.execute("SELECT 1 FROM erp_settings WHERE key=? AND value='1'",(agent_pilot.MARKER,)).fetchone():
                    value["agent_pilot"] = bool(agent_pilot.scope(db, who))
                    value["agent_pilot_live"] = os.getenv("ERP_AGENT_PILOT_LIVE")=="1"
            value["feishu_sso"] = not demo_mode() and feishu_sso.enabled()
        elif path == "/api/login" and method == "POST":
            value, headers = login(db, environ, data)
            audit_log.identify(environ,value["username"])
        else:
            if not who:
                raise ResponseError(401, "请先登录")
            audit_log.identify(environ,who["name"])
            agent = agent_read.allowed(who, demo_mode())
            scoped = who["ad_scoped"]
            if scoped and path!="/api/logout" and (demo_mode() or (method,path) not in (
                    ("GET","/api/my-ads"),("GET","/api/reconcile"),("POST","/api/reconcile"))):
                raise ResponseError(403,"当前账号仅可访问获授权的广告账户")
            if compact_site() and path=="/api/agency-statements":
                import desk_approval
                if (not desk_approval.employee(db,who["id"],writing=method=="POST") or
                        not hmac.compare_digest(environ.get("HTTP_X_CSRF_TOKEN","").encode(),who["csrf"].encode())):
                    raise ResponseError(403,"请使用有权限的个人财务或管理员账号")
                headers.append(("Cache-Control","private, no-store"))
            product_request = compact_site() and (path=="/api/products" or path.startswith("/api/products/"))
            if product_request:
                if not products.compact_allowed(who,path,method):
                    raise ResponseError(403,"该岗位没有此项商品权限")
                if not hmac.compare_digest(environ.get("HTTP_X_CSRF_TOKEN","").encode(),who["csrf"].encode()):
                    raise ResponseError(403,"请刷新商品资料并重新确认当前账号")
                headers.append(("Cache-Control","private, no-store"))
                environ["erp.info"]={}
            if method=="GET":
                environ["erp.info"]={} if product_request or path in business_desks.PATHS or path in ("/api/assistant",employee_feishu.API,employee_delivery.SEND) else audit_log.safe(query)
            if (method == 'GET' and (path in business_desks.PATHS or path in ('/api/staff','/api/staff/ad-scope','/api/my-ads','/api/assistant','/api/finance-control',employee_feishu.API,employee_delivery.SEND))
                    and 'HTTP_X_CSRF_TOKEN' in environ
                    and not hmac.compare_digest(environ['HTTP_X_CSRF_TOKEN'].encode(), who['csrf'].encode())):
                raise ResponseError(403, '当前账号已切换，请刷新页面后重试')
            if method == "POST":
                supplied = environ.get("HTTP_X_CSRF_TOKEN", "")
                if not hmac.compare_digest(supplied.encode(), who["csrf"].encode()):
                    raise ResponseError(403, "会话校验失败，请刷新页面")
                if "_funds_proof" in data:
                    raise ValueError("资金凭证请从财务工作台送审")
                if compact_site() and path in finance_control.FUNDS_ROUTES:
                    raise ResponseError(403,"请通过客户资金登记凭证并送审")
                if path in business_desks.PATHS and not business_desks.allowed(who,path,True):
                    raise ResponseError(403,"当前岗位未开放此操作")
                import compact_finance_guard
                if not compact_finance_guard.permits(db,who["id"],path,data):
                    raise ResponseError(403,"请使用有权限的个人财务或管理员账号")
                if not (access.permits(who["role"],path,data)
                        or (path == business_desks.SUBSCRIPTIONS and business_desks.allowed(who,path,True))
                        or (path in GROUP_WRITES and group_editor(who))
                        or (path == "/api/stock-refresh" and stock_refresh_allowed(who))):
                    raise ResponseError(403,"当前岗位无此操作权限")
                if path in ("/api/staff", "/api/staff/credentials", "/api/staff/status", "/api/staff/ad-scope", staff_modules.API):
                    check_staff_target(db, data, ad_scope=path=="/api/staff/ad-scope")
                if path == "/api/stock-refresh" and data:
                    raise ValueError("库存刷新不接受参数")
                if path != "/api/ad-check":
                    data["_actor"]=who["name"]
                if path in ("/api/assistant",business_desks.SALES):
                    guards.enter_context(ai_usage.tracking(db, who, path, data))
                if not prepare_first and not preview and path != employee_delivery.SEND:
                    audit_log.begin(db,environ)
                if path in ("/api/ads/spend","/api/ads/wallets"):
                    data.setdefault("expected_version",0)
            if path == "/api/logout" and method == "POST":
                db.execute("DELETE FROM erp_sessions WHERE token_hash=?", (fingerprint(cookie_value(environ)),))
                value, headers = {"ok": True}, [session_cookie("",0)]
            elif who["role"]=="customer":
                if method!="GET" or path!="/api/portal":
                    raise ResponseError(403,"客户账号仅可访问本人的门户")
                value=portal.read(db,who["id"],query)
            elif path=="/api/portal":
                raise ResponseError(403,"请使用客户账号")
            elif path in business_desks.PATHS:
                value = business_desks.run(db,who,path,method,data if method == 'POST' else query,environ)
            elif path == "/api/trade/stock-plan":
                if not stock_plan_allowed(who) or not hmac.compare_digest(
                        environ.get("HTTP_X_CSRF_TOKEN", "").encode(), who["csrf"].encode()):
                    raise ResponseError(403, "无权操作库存计划或账号已切换，请刷新核对")
                import inventory_web
                try:
                    value = inventory_web.run(db, who, method, data if method == "POST" else query, environ, guards)
                except PermissionError:
                    raise ResponseError(403, "当前账号无权操作库存计划") from None
                headers.append(("Cache-Control", "private, no-store"))
            elif path == "/api/stock-refresh":
                if not stock_refresh_allowed(who):
                    raise ResponseError(403, "当前岗位不可刷新库存")
                if environ.get("QUERY_STRING"):
                    raise ValueError("库存刷新不接受参数")
                import stock_refresh
                try:
                    value = stock_refresh.status(request=method == "POST")
                except (OSError, ValueError):
                    raise ResponseError(503, "库存刷新通道暂不可用") from None
                headers.append(("Cache-Control", "private, no-store"))
            elif path=="/api/staff/ad-scope":
                if who["role"]!="admin" or demo_mode():
                    raise ResponseError(403,"仅正式环境管理员可维护客户权限")
                value=staff_scope.settings(db) if method=="GET" else staff_scope.save(db,data,who)
            elif path=="/api/my-ads" and method=="GET":
                if not scoped:
                    raise ResponseError(403,"请使用已限定客户范围的账号")
                if compact_site() and not environ.get("HTTP_X_CSRF_TOKEN"):
                    raise ResponseError(403,"请刷新并核实当前员工账号")
                headers.append(("Cache-Control","private, no-store"))
                if os.getenv('ERP_LOCAL_CONTEXT')=='acceptance':
                    from qa import local_scoped_ads
                    value=local_scoped_ads.read(db,who['id'],query.get('day'))
                else:
                    value=staff_scope.mine(db,who["id"],query.get("day"))
            elif path in (employee_feishu.API,employee_delivery.SEND):
                if environ.get('QUERY_STRING') and (path == employee_feishu.API or method != 'GET'):
                    raise ValueError('该操作不接受网址参数')
                if path == employee_feishu.API:
                    value = employee_feishu.manage(db,who,method,data if method=='POST' else {},environ)
                    import period_delivery
                    value['setup'] = period_delivery.setup(db,who,value,environ.get('HTTP_HOST',''))
                    value['can_send'] = bool(value['enabled'] and value['bound'] and employee_delivery.enabled())
                else:
                    value = employee_delivery.web(db,who,method,data if method=='POST' else query,environ)
            elif path=="/api/assistant":
                import assistant
                if method=="GET" and query.get('view') == 'usage':
                    if set(query) != {'view'} or not environ.get('HTTP_X_CSRF_TOKEN'):
                        raise ResponseError(403,'请从当前账号查看 AI 用量')
                    value=ai_usage.report(db, who)
                    headers.append(('Cache-Control', 'private, no-store'))
                elif method=="POST" and data.get('action') == 'set_ai_budget':
                    if who['role'] != 'admin':
                        raise ResponseError(403,'仅管理员可设置 AI 周额度')
                    db.commit()
                    db.execute('BEGIN IMMEDIATE')
                    assert_same_staff(db, environ, who)
                    audit_log.begin(db, environ)
                    value=ai_usage.set_budget(db, who, data)
                    environ['erp.info']=dict(action='set_ai_budget',id=data['user_id'],budget=data['budget'])
                elif method=="GET":
                    value=assistant.options(who,demo_mode(),environ)
                    if compact_site() and not agent:
                        value['agents'] = [key for key in value['agents'] if key != 'ads']
                        value['queries'].pop('ads', None)
                    environ["erp.info"]=dict(outcome="ok")
                else:
                    import business_query
                    if compact_site() and data.get('agent') == 'ads' and not agent:
                        raise ResponseError(403, '当前账号无权查询广告日报')
                    analyzing = 'confirm_analysis' in data
                    if analyzing:
                        token = data.pop('receipt', None)
                        assistant.validate_analysis(data, who, demo_mode(), environ)
                        query, agent_name, model = data['query'], data['agent'], data['model']
                        tool = query['tool']
                    elif "query" in data:
                        if data.keys() - {"agent","query","_actor"}:
                            raise ValueError("直接查询不接受模型、密钥或额外字段")
                        query = data["query"]
                        agent_name = data.get("agent")
                        tool, _, _ = business_query.validate(who, agent_name, query)
                        environ["erp.info"] = dict(agent=agent_name, provider="builtin", tool=tool)
                        model = "builtin"
                    else:
                        # No transaction during provider I/O. Recheck identity before ERP reads.
                        db.commit()
                        tool,args=assistant.plan(data,who,demo_mode(),environ)
                        db.execute("BEGIN")
                        current=session(db,environ)
                        if not current or current["id"]!=who["id"] or current["role"]!=who["role"] or current["ad_scoped"]:
                            raise ResponseError(403,"会话或权限已变化，请重新登录")
                        who = current
                        agent_name, model = data["agent"], data["model"]
                        query = dict(tool=tool, args=args)
                    if tool:
                        answer,detail=business_query.run(db,who,demo_mode(),agent_name,query)
                    else:
                        answer,detail=args,{}
                    value=dict(answer=answer,detail=detail,model=model,tools=[tool] if tool else [])
                    if analyzing:
                        employee_delivery.verify(db,who,agent_name,detail['card'],token)
                    db.commit()
                    if analyzing:
                        # No SQLite transaction across external I/O. Check the live session
                        # before releasing the projection and again before returning it.
                        assert_same_staff(db, environ, who)
                        value['analysis'] = assistant.analyze(data,who,demo_mode(),environ,detail)
                    db.execute("BEGIN IMMEDIATE")
                    assert_same_staff(db, environ, who)
                    if tool:
                        value['receipt'] = employee_delivery.receipt(db,who,agent_name,detail['card'])
                    audit_log.begin(db,environ)
                    environ["erp.info"]["outcome"]="ok"
            elif path=="/api/agency-overview" and method=="GET":
                if not access.can_finance(who["role"]) and not demo_mode():
                    raise ResponseError(403,"仅管理员和财务可查经营数据")
                import agency_overview
                value=agency_overview.overview(db,query.get("day"))
            elif (path=="/api/ads/profits" and method=="GET" and (agent or "material_version" in query)
                  and not demo_mode() and not access.can_finance(who["role"])):
                raise ResponseError(403,"历史台账与素材明细仅限管理员或财务复核")
            elif path=="/api/rebate-contracts":
                if not manages_contracts(who):
                    raise ResponseError(403, "仅正式站管理员和财务可维护客户返点合同")
                feed = agent_read.load() if method=="POST" and data.get("action")=="create" else None
                if method=="GET" and query=={"directory":"1"}:
                    feed = agent_read.load()
                    value = dict(source="qianchuan_agent", accounts=agent_read.profit_directory(feed))
                else:
                    value = rebate_contracts.api(db, method, data if method=="POST" else query, who, feed)
            elif agent and path=="/api/reconcile" and method=="GET":
                feed=agent_read.load()
                if query == {"directory":"1"}:
                    value=dict(demo=False, source="qianchuan_agent", accounts=agent_feed.directory(feed))
                elif query == {"directory":"profit"}:
                    value=dict(demo=False, source="qianchuan_agent", accounts=agent_read.profit_directory(feed))
                elif query.get("view")=="month" and set(query) <= {"view","day"}:
                    import agent_month
                    value=agent_month.read(feed,query.get("day"))
                elif set(query) <= {"day"}:
                    value=agent_feed.daily(feed,query.get("day"))
                else:
                    raise ResponseError(400,"日耗查询仅支持业务日期或跨日目录")
            elif agent and path in ("/api/reconcile","/api/reconcile/post-review","/api/ads/profits") and method=="POST":
                raise ResponseError(403,"代理商报表仅供查看，不能直接改账或结算")
            elif (agent or manages_contracts(who)) and path=="/api/ads/profit-preview" and method=="POST":
                value=agent_read.profit(agent_read.load(), data, contract_db=db)
            elif path=="/api/reconcile" and method=="GET":
                if "view" in query:
                    raise ResponseError(403,"仅授权代理商报表读者可查月内消耗")
                demo = demo_mode()
                if not demo and not access.permits(who["role"],path,{}):
                    raise ResponseError(403,"当前岗位无权查看千川原始对账明细")
                uid = who["id"] if scoped else None
                if "directory" in query:
                    if query != {"directory": "1"}:
                        raise ValueError("跨日查找请单独使用 directory=1")
                    value = dict(demo=demo, accounts=reconciliation.directory(db, demo=demo, uid=uid))
                else:
                    value = reconciliation.read(db, day=query.get("day"), demo=demo, uid=uid)
                    closed = not demo and value["day"] <= db.execute(
                        "SELECT closed_through FROM fin_control WHERE id=1").fetchone()[0]
                    value.update(demo=demo, closed=closed,
                                 editable=demo or (not closed and access.permits(who["role"],path,{})),
                                 can_post=not scoped and not demo and not closed and access.permits(
                                     who["role"],"/api/reconcile/post-review",{}))
            elif path=="/api/reconcile" and method=="POST":
                if demo_mode():
                    raise ResponseError(403,"公开演示只能在当前浏览器模拟修改")
                environ["erp.action"]="千川日耗 / 更正"
                if scoped and not staff_scope.allowed_correction(db,who["id"],data):
                    raise ResponseError(403,"该日记录不在授权范围")
                value=reconciliation.correct(db,data)
                environ["erp.info"]=dict(account_id=data["advertiser_id"],day=data["day"],
                    before_cents=value["before_cents"],after_cents=value["after_cents"],version=value["version"])
            elif path=="/api/ad-check":
                demo = demo_mode()
                if method == "GET":
                    if not demo and not access.permits(who["role"], path, {}):
                        raise ResponseError(403, "仅管理员和财务可访问平台文件核对")
                    raw_qs = environ.get("QUERY_STRING", "")
                    strict_q = ad_check.parse_strict_query(raw_qs, ad_check._SAMPLE_ALLOWED)
                    if strict_q.get("sample") == "1":
                        if not demo:
                            raise ResponseError(403, "仅演示环境支持模拟样例")
                        value = ad_check.sample(db, strict_q)
                    elif strict_q.get("sample") not in (None, "", "0"):
                        raise ValueError("sample 参数无效")
                    else:
                        ad_check.parse_strict_query(raw_qs, ad_check._META_ALLOWED)
                        value = ad_check.meta(db, demo=demo)
                elif method == "POST":
                    if demo:
                        raise ResponseError(403, "演示环境禁止提交核对，请使用模拟样例")
                    environ["erp.action"] = "千川消耗核对 / 预览"
                    environ["erp.info"] = {k: str(data[k])[:150] for k in ("client", "start", "end") if isinstance(data.get(k), str)}
                    value = ad_check.check(db, data)
            elif path=="/api/ad-readiness":
                if method != "GET":
                    raise ResponseError(405, "请求方法不支持")
                if not demo_mode() and not access.permits(who["role"], path, {}):
                    raise ResponseError(403, "仅管理员和财务可访问接入自查")
                strict_q = ad_check.parse_strict_query(environ.get("QUERY_STRING", ""), ad_check._READINESS_ALLOWED)
                value = ad_check.check_readiness(strict_q)
            elif path=="/api/center" and method=="GET":
                if "daily" in query:
                    if who["role"]!="admin" or demo_mode():
                        raise ResponseError(403,"仅正式环境管理员可以查阅千川对账明细")
                    import qianchuan_import
                    value={"rows":qianchuan_import.list_daily(db,query["daily"])}
                else:
                    value=live_sources.attach(center.status(db,who["role"]=="admin",demo_mode()),who,demo_mode())
            elif path=="/api/center" and method=="POST":
                if who["role"]!="admin" or demo_mode():
                    raise ResponseError(403,"仅正式环境管理员可以管理连接")
                value=center.submit(db,data,environ)
            elif path=="/api/trace" and method=="GET":
                if who["role"]!="admin":
                    raise ResponseError(403,"仅管理员可读取操作日志")
                value=audit_log.query(db,query)
            elif path=="/api/jobs/import" and method=="POST" and data.get("preview") is True:
                value=jobs.api(db,"POST","/import",data,{},prepared=parsed_csv)
            elif path=="/api/parties" and method=="GET":
                value=party_registry.list_parties(db,query)
            elif path=="/api/finance-control":
                if not access.can_finance(who["role"]):
                    raise ResponseError(403,"仅财务或管理员可访问")
                headers.append(("Cache-Control","private, no-store"))
                if compact_site() and method=="GET" and not environ.get("HTTP_X_CSRF_TOKEN"):
                    raise ResponseError(403,"请刷新页面确认当前账号")
                if compact_site() and (query.get("view")=="funds" or (method=="POST" and data.get("action")=="funds")):
                    import funds_desk
                    environ["erp.info"]={"action":"funds"}
                    if not business_desks.allowed(who,business_desks.COLLECTION,method=="POST"):
                        raise ResponseError(403,"当前岗位不可操作客户资金")
                    if method=="GET" and query=={"view":"funds"}:
                        value=funds_desk.options(db,who)
                    elif method=="POST" and not query and data.get("action")=="funds":
                        value=funds_desk.submit(db,data,who)
                    else:
                        raise ValueError("请通过资金表单操作")
                else:
                    value=finance_control.api(db,method,data if method=="POST" else query,who,MODULES)
            elif path=="/api/reconcile/post-review" and method=="POST":
                if demo_mode():
                    raise ResponseError(403,"演示环境禁止过账")
                environ["erp.action"]="千川日耗 / 复核过账"
                if finance_control.requires_review(db,path,data):
                    value=finance_control.submit(db,path,data,who)
                else:
                    value=reconciliation.post_review(db,data)
                environ["erp.info"]={k:data.get(k) for k in
                    ("advertiser_id","day","ledger_version","expected_version","cost_cents","eligible_cents")}
            elif path in ("/api/rebate-source","/api/agency-statements","/api/credit") and demo_mode():
                if method!="GET" or path=="/api/rebate-source" or "download" in query:
                    raise ResponseError(403,"演示环境仅供浏览")
                if path=="/api/credit":
                    value=credit.overview(db,ads.asday(query["date"]) if "date" in query else ads.today())
                else:
                    value=statements.api(db,method,{},query,dict(who,demo=True))
            elif method=="POST" and finance_control.requires_review(db,path,data):
                value=finance_control.submit(db,path,data,who)
            elif path in ("/api/credit","/api/agency-statements","/api/rebate-source"):
                if not access.can_finance(who["role"]):
                    raise ResponseError(403,"仅管理员和财务可访问")
                if path=="/api/rebate-source":
                    value=rebate_source.api(db,method,data if method=="POST" else query,who)
                else:
                    module=credit if path=="/api/credit" else statements
                    value=module.api(db,method,data if method=="POST" else {},query,who)
            elif method=="POST" and path in ("/api/ads/profit-preview","/api/ads/profits") and "algorithm" in data:
                if path!="/api/ads/profit-preview":
                    raise ResponseError(400,"自动核算不支持保存")
                if data.get("algorithm")!="auto_2026":
                    raise ResponseError(400,"不支持的利润算法")
                import auto_profit
                value=auto_profit.preview(db,data,demo=demo_mode(),role=who["role"])
            elif method=="POST" and path in ("/api/ads/profit-preview","/api/ads/profits") and "rebate_batch" in data:
                if demo_mode() or not access.can_finance(who["role"]):
                    raise ResponseError(403,"仅正式环境管理员和财务可使用返点批次")
                value=rebate_source.profit(db,data,save=path.endswith("/profits"))
            elif method=="POST" and path=="/api/jobs/import" and data.get("review_only") is True:
                raise ResponseError(409,"请先启用双人审批")
            elif path=="/api/audit" and method=="GET":
                if who["role"]!="admin":
                    raise ResponseError(403,"仅管理员可查询审计")
                before=trade.integer(query.get("before",2**63-1),"游标",1,2**63-1)
                value={"rows":[dict(r) for r in db.execute("""WITH events AS (
                    SELECT a.id, COALESCE(u.name, '主机 CLI UID ' || a.host_uid) AS name,
                           a.action, a.created_at
                      FROM erp_audit a LEFT JOIN erp_users u ON u.id=a.user_id WHERE a.id<?)
                    SELECT id,name,action,strftime('%Y-%m-%dT%H:%M:%SZ',created_at) AS created_at
                      FROM events WHERE (?='' OR name=?) ORDER BY id DESC LIMIT 50""",
                    (before,query.get("user",""),query.get("user","")))]}
            elif path=="/api/staff/credentials" and method=="POST":
                username=data.get("username")
                username=username.strip()
                operation=data.get("operation")
                if operation=="create":
                    display_name=check_display_name(data.get("display_name"))
                    kind=data.get("kind")
                    requested_role=data.get("role")
                    if kind not in (None,"internal","staff","customer","ad_scoped") or (kind=="ad_scoped" and demo_mode()):
                        raise ValueError("请选择账号类型")
                    if "modules" in data and (not compact_site() or kind in ("customer","ad_scoped")):
                        raise ValueError("仅内部员工可分配模块")
                    if kind=="customer":
                        if requested_role not in (None,"","viewer"):
                            raise ValueError("外部客户账号不可授予内部岗位")
                    elif kind=="ad_scoped":
                        if requested_role not in (None,"","viewer"):
                            raise ValueError("新建限定广告账号只允许只读岗位；已有员工请通过广告范围限权")
                    elif requested_role not in (None,"","viewer","operations","finance","editor","sales"):
                        raise ValueError("新增账号岗位无效，且不可通过网页授予管理员")
                    db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                        (username,new_hash))
                    uid=db.execute("SELECT id FROM erp_users WHERE name=?",(username,)).fetchone()[0]
                    if display_name:
                        db.execute("INSERT INTO erp_user_profiles(user_id,display_name) VALUES(?,?)",(uid,display_name))
                    if kind=="customer":
                        portal.bind(db,username,data.get("client"),who["id"])
                    else:
                        if requested_role and requested_role!="viewer":
                            integration_api.assign_role(db,{"username":username,"role":requested_role},who["id"])
                        if kind=="ad_scoped" and not demo_mode():
                            staff_scope.save(db,dict(username=username,restricted=True,expected_version=0,
                                                    grants=[],reason="新建限定广告账号，等待分配客户"),who)
                        if "modules" in data:
                            members = staff_list(db)
                            new_user = next(m for m in members if m["user_id"] == uid)
                            staff_modules.save(db, dict(username=username, version=new_user["version"],
                                                        modules=data["modules"]), who, members)
                elif operation=="reset":
                    target=db.execute("SELECT id FROM erp_users WHERE name=? AND role!='admin'",(username,)).fetchone()
                    if not target:
                        raise ValueError("请选择非管理员账号")
                    db.execute("UPDATE erp_users SET password_hash=? WHERE id=?",(new_hash,target[0]))
                    db.execute("DELETE FROM erp_sessions WHERE user_id=?",tuple(target))
                else:
                    raise ValueError("请选择账号操作")
                db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                    (who["id"],("新建账号 " if operation=="create" else "重置密码 ")+username))
                value={"ok":True}
            elif path=="/api/staff/status" and method=="POST":
                target=db.execute("SELECT id FROM erp_users WHERE name=? AND role!='admin'",(data.get("username"),)).fetchone()
                enabled=data.get("enabled")
                if not target or type(enabled)!=bool:
                    raise ValueError("请选择非管理员账号和启停状态")
                if target[0]==who["id"]:
                    raise ValueError("不能停用当前登录账号")
                if enabled:
                    db.execute("DELETE FROM erp_disabled_users WHERE user_id=?",tuple(target))
                else:
                    db.execute("INSERT OR IGNORE INTO erp_disabled_users VALUES(?)",tuple(target))
                    db.execute("DELETE FROM erp_sessions WHERE user_id=?",tuple(target))
                db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                    (who["id"],("启用 " if enabled else "停用 ")+data["username"]))
                value={"enabled":enabled}
            elif path=="/api/notifications/resolve" and method=="POST":
                received=data.get("received")
                if type(received)!=bool:
                    raise ValueError("须核实是否送达")
                rid=trade.integer(data.get("report_id"),"报表编号",1)
                notifications.resolve(db,rid,received)
                action="确认送达" if received else "核实未送达并申请补发"
                db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                    (who["id"],f"日报 {rid} {action}"))
                value={"status":"已送达" if received else "待重试"}
            elif path == staff_modules.API:
                if not compact_site() or who["role"] != "admin" or method != "POST":
                    raise ResponseError(403, "仅正式工作台管理员可配置员工模块")
                if 'sales_scope' in data:
                    value = sales_scope.save(db,data,who,staff_list(db))
                else:
                    value = staff_modules.save(db, data, who, staff_list(db))
                headers.append(("Cache-Control","private, no-store"))
            elif path=="/api/staff":
                if who["role"]!="admin":
                    raise ResponseError(403,"仅管理员可分配岗位")
                if method=="POST":
                    if compact_site() and data.get("role") is not None:
                        for member in staff_list(db):
                            if member["name"] == data.get("username"):
                                staff_modules.trim_role(db, member, data["role"])
                    integration_api.assign_role(db,data,who["id"])
                value={"rows":staff_list(db)}
                if compact_site():
                    import staff_overview
                    staff_overview.attach(db, value["rows"], who)
                headers.append(("Cache-Control","private, no-store"))
                value["clients"]=portal.clients(db)
            elif method=="GET" and path=="/api/trade/orders" and "source" in query:
                environ["erp.info"] = {"source":"jackyun"}
                raw = parse_qs(environ.get("QUERY_STRING",""), keep_blank_values=True, max_num_fields=80)
                if any(len(v)!=1 for v in raw.values()):
                    raise ValueError("吉客云筛选条件重复")
                finance_view = query.get("view") in ("finance","settlement")
                permitted = machine or who["role"] in ("admin","sales") or agent or (finance_view and who["role"] == "finance")
                if demo_mode() or not permitted:
                    raise ResponseError(403, "当前账号不可读取此吉客云数据")
                if query["source"] != "jackyun":
                    raise ValueError("不支持的数据源")
                if query.get("view")=="settlement":
                    import jky_settlement
                    if machine:
                        raise ResponseError(403,"机器通道未开放销售结算单")
                    raw = parse_qs(environ.get("QUERY_STRING",""), keep_blank_values=True, max_num_fields=80)
                    if raw.keys()!=query.keys() or any(len(v)!=1 or not v[0].strip() for v in raw.values()):
                        raise ValueError("结算筛选条件为空或重复")
                    value = jky_settlement.read(os.getenv("ERP_JKY_SETTLEMENT_FILE"), query)
                    headers.append(("Cache-Control","private, no-store"))
                elif query.get("view")=="history":
                    import jky_history
                    if machine:
                        raise ResponseError(403,"机器通道未开放历史快照")
                    raw = parse_qs(environ.get("QUERY_STRING",""), keep_blank_values=True, max_num_fields=80)
                    if raw.keys()!=query.keys() or any(len(v)!=1 or not v[0].strip() for v in raw.values()):
                        raise ValueError("销售历史筛选条件为空或重复")
                    value = jky_history.read(os.getenv("ERP_JKY_HISTORY_FILE"),query)
                    headers.append(("Cache-Control","private, no-store"))
                elif finance_view:
                    import jky_financial
                    # The general parser omits blanks. Never let an empty or repeated
                    # customer filter silently turn into an unscoped finance request.
                    raw = parse_qs(environ.get("QUERY_STRING",""), keep_blank_values=True, max_num_fields=80)
                    if "exact_unit" in raw and ("exact_unit" not in query or any(len(v)!=1 for v in raw.values())):
                        raise ValueError("财务筛选条件为空或重复")
                    value = jky_financial.read(os.getenv("ERP_JKY_FINANCE_FILE"), query)
                elif query.get("view") == "evidence":
                    import sales_evidence
                    value = sales_evidence.read(os.getenv("ERP_JKY_ORDERS_FILE"), query)
                else:
                    if set(query)-{"source","q","offset","until","client","audit"}:
                        raise ValueError("吉客云销售单只支持客户、关键词、截止日、审核状态和分页")
                    if 'client' in raw and ('client' not in query or not query['client'].strip()):
                        raise ValueError("销售单客户筛选条件为空")
                    import order_snapshot
                    value = order_snapshot.page(os.getenv("ERP_JKY_ORDERS_FILE"), q=query.get("q",""),
                                                offset=query.get("offset",0), until=query.get("until"),
                                                client=query.get("client",""), ledger=None if machine else db,
                                                scope=sales_scope.for_user(db,who,orders=True),
                                                audit=query.get("audit") if not machine else None)
                    if not machine and full_runtime.available():
                        import jky_goods_brand
                        jky_goods_brand.decorate(value["rows"])
                        import source_calibration
                        source_calibration.list_costs(db,who,value["rows"])
                    headers.append(("Cache-Control","private, no-store"))
                    if machine:
                        # Do not expand pre-existing machine grants to staff or customer names.
                        value.pop("client", None)
                        value.pop("clients", None)
                        value["rows"] = [{key: row[key] for key in order_snapshot.BASE_COLUMNS}
                                         for row in value["rows"]]
            elif method=="GET" and path=="/api/trade/stock" and query.get("include_jackyun")=="1" and not query.get("sku"):
                if machine:
                    value = {}
                else:
                    value = trade.api(db, method, "/stock", {}, query)
                    value["stock_source"] = center.stock_status(db)
                report = os.environ.get("ERP_JKY_INVENTORY_FILE")
                if report and not demo_mode():
                    from jackyun_report import load_report
                    try:
                        snapshot = load_report(report)
                        if not machine:
                            from inventory_display import with_display_units
                            snapshot = with_display_units(snapshot)
                        value["jackyun"] = snapshot
                    except (ValueError, OSError, RecursionError):
                        value["report_error"] = True
            elif path=="/api/integrations" and method=="GET":
                value=live_sources.attach(integration_api.status(db),who,demo_mode())
            elif path == "/api/dashboard" and method == "GET":
                value = {"trade": trade.api(db,"GET","/overview",{},query),
                         "ads": ads.api(db,"GET","/overview",{},query), "today":session_info(who)["today"]}
            else:
                parts = path.split("/",3)
                if len(parts) < 3 or parts[2] not in MODULES:
                    raise ResponseError(404, "接口不存在")
                subpath = "/" + parts[3] if len(parts) > 3 else "/"
                if method == "GET":
                    data = {}
                if method == "POST" and prepare_first:
                    writer_started = False
                    def start_write():
                        nonlocal writer_started
                        if writer_started:
                            return
                        db.commit()
                        db.execute("BEGIN IMMEDIATE")
                        current = session(db,environ)
                        if not current or current["id"] != who["id"]:
                            raise ResponseError(401,"请先登录")
                        if (not access.permits(current["role"],path,data) or
                                (product_request and not products.compact_allowed(current,path,method))):
                            raise ResponseError(403,"当前岗位无此操作权限")
                        audit_log.begin(db,environ)
                        writer_started = True
                    value = MODULES[parts[2]].api(db,method,subpath,data,query,start_write=start_write)
                    start_write()
                elif method=="POST" and path=="/api/jobs/import":
                    value=jobs.api(db,method,subpath,data,query,prepared=parsed_csv)
                else:
                    value = MODULES[parts[2]].api(db, method, subpath, data, query)
                if method == "POST" and path != "/api/ads/profit-preview":
                    db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,?)",
                               (who["id"], path[:200], dt.datetime.now(dt.timezone.utc).isoformat()))
        if method=="POST" and preview:
            db.commit()
            audit_log.event(db,environ,"preview",value)
        elif method=="POST":
            audit_log.finish(db,environ,{} if path == employee_feishu.API or path in business_desks.PATHS else value)
        elif path!="/api/session" and (path!="/api/trace" or query.get("export")=="csv"):
            db.commit()
            audit_log.event(db,environ,"ok",{} if path == employee_feishu.API or path in business_desks.PATHS else value)
        result = json_bytes(value)
    if method == 'GET' and (path in business_desks.PATHS or (path == '/api/trade/stock' and 'jackyun' in value)):
        headers.extend([('Cache-Control', 'private, no-store'), ('Vary', 'Cookie, Accept-Encoding')])
        if len(result) > 4096 and re.search(r'(?:^|,)\s*gzip\s*(?:,|$)', environ.get('HTTP_ACCEPT_ENCODING',''), re.I):
            result = gzip.compress(result, compresslevel=3, mtime=0)
            headers.append(('Content-Encoding', 'gzip'))
    retired=environ.pop('center.retire',None)
    if retired:
        try:
            retired.unlink(missing_ok=True)
        except OSError:
            logging.warning('旧授权已解除绑定，需要运维清理未引用的凭证文件')
    return 200, result, "application/json", headers


def application(environ, start_response):
    try:
        status, body, media, extras = route(environ)
        jobs.wake_after_commit(environ, status)
    except Exception as e:
        if isinstance(e, ResponseError):
            status, msg = e.status, e.message
        elif isinstance(e,batch_guard.Conflict) or (isinstance(e,ValueError) and '版本已变化' in str(e)):
            status, msg = 409, str(e)
        elif isinstance(e, products.EditConflict):
            status, msg = 409, str(e)
        elif isinstance(e, ValueError):
            status, msg = 400, str(e) or "提交的内容无效"
        elif isinstance(e, LookupError):
            status, msg = 404, "未找到指定记录或字段"
        elif isinstance(e, sqlite3.IntegrityError) and str(e) in ("会计期间已关闭","须经双人审批","客户账号不可授予内部岗位"):
            status, msg = 409, str(e)
        elif isinstance(e, sqlite3.IntegrityError):
            status, msg = 409, "记录冲突，请检查是否重复或关联数据不存在"
        elif isinstance(e, sqlite3.OperationalError) and "locked" in str(e):
            status, msg = 503, "数据库繁忙，请稍后重试"
        else:
            logging.exception("ERP request failed: %s", environ.get("PATH_INFO","")[:180])
            status, msg = 500, "服务处理失败，请联系管理员核查日志"
        audit_log.record_failure(environ,status)
        body, media, extras = json_bytes({"error":msg}), "application/json", []
    if status==503:
        extras.append(("Retry-After","2"))
    if environ.get("erp.request"):
        extras.append(("X-Request-ID",environ["erp.request"]))
    csp = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
           "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; object-src 'none'; "
           "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
    if environ.get("PATH_INFO", "").startswith(UI_PREVIEW):
        csp = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
               "img-src data:; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
    headers = [("Content-Type", media + ("; charset=utf-8" if media.startswith("text/") or media=="application/json" else "")),
               ("Referrer-Policy","no-referrer" if environ.get("PATH_INFO") in (*feishu_sso.PATHS,*employee_feishu.PATHS) else "same-origin"), ("X-Content-Type-Options","nosniff"),
               ("Content-Security-Policy",csp), ("X-Frame-Options","DENY")] + extras
    if status != 304:
        headers.append(("Content-Length",str(len(body))))
    if not any(name=="Cache-Control" for name,_ in headers):
        headers.append(("Cache-Control","no-store"))
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [] if environ.get("REQUEST_METHOD") == "HEAD" else [body]


def maintain_user(db, name, password, requested_role=None):
    """Apply one host-authorized account change and its audit record atomically."""
    name = name.strip()
    check_user(name, password)
    if demo_mode() and name == "demo":
        raise ValueError("请保留演示登录，另建测试账号")
    if requested_role not in (None, "admin", "editor", "viewer", "operations", "finance", "sales"):
        raise ValueError("岗位无效")
    new_hash = hash_password(password)
    with db:
        db.execute("BEGIN IMMEDIATE")
        env={"PATH_INFO":"CLI --user","erp.info":{"username":name}}
        audit_log.identify(env,"主机 UID "+str(os.geteuid()))
        audit_log.begin(db,env)
        existing = db.execute("""SELECT u.id, CASE WHEN u.role='editor' THEN COALESCE(j.job,u.role) ELSE u.role END AS role,
            d.user_id IS NOT NULL AS disabled
            FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id
            LEFT JOIN erp_disabled_users d ON d.user_id=u.id WHERE u.name=?""",(name,)).fetchone()
        role = requested_role or (existing["role"] if existing else "viewer")
        if existing and existing["disabled"] and role == "admin":
            raise ValueError("停用账号须先启用才可授予管理员岗位")
        if role == "sales" and (not compact_site() or reserved_staff(name)
                                or (existing and (staff_scope.active(db, existing["id"])
                                    or db.execute("SELECT 1 FROM portal_users WHERE user_id=?", (existing["id"],)).fetchone()))):
            raise ValueError("销售岗位仅适用于内部销售工作台个人账号")
        stored_role = "editor" if role in ("operations","finance","sales") else role
        db.execute("""INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,?)
            ON CONFLICT(name) DO UPDATE SET password_hash=excluded.password_hash,role=excluded.role""",
            (name,new_hash,stored_role))
        uid = existing["id"] if existing else db.execute("SELECT id FROM erp_users WHERE name=?", (name,)).fetchone()[0]
        if requested_role:
            sales_scope.change_job(db,uid,role,name)
            db.execute("DELETE FROM erp_job_roles WHERE user_id=?", (uid,))
            if role in ("operations","finance","sales"):
                db.execute("INSERT INTO erp_job_roles VALUES(?,?)", (uid,role))
        if not db.execute("""SELECT 1 FROM erp_users u WHERE u.role='admin'
            AND NOT EXISTS (SELECT 1 FROM erp_disabled_users d WHERE d.user_id=u.id) LIMIT 1""").fetchone():
            raise ValueError("须至少保留一名启用的管理员")
        db.execute("DELETE FROM erp_sessions WHERE user_id=?", (uid,))
        operation = "重设密码" if existing else "新建账号"
        before = existing["role"] if existing else "无"
        db.execute("INSERT INTO erp_audit(host_uid,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                   (os.geteuid(), f"{operation} {name}；岗位 {before} → {role}"))
        audit_log.finish(db,env,dict(role=role,operation=operation))


class RequestHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        # OAuth callbacks carry single-use credentials in the query string.
        self.log_message('"%s %s" %s %s', self.command, self.path.partition("?")[0], code, size)


def main():
    parser = argparse.ArgumentParser(description="禾序 ERP")
    parser.add_argument("--demo", action="store_true", help="使用隔离的演示数据库")
    parser.add_argument("--init", action="store_true", help="初始化后退出")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--user", metavar="NAME", help="新增用户或重设密码（交互输入）")
    parser.add_argument("--role", choices=["admin","editor","viewer","operations","finance","sales"], default=None)
    args = parser.parse_args()
    if args.demo:
        os.environ["ERP_DEMO"] = "1"
    initialize()
    if args.user:
        passwd = getpass.getpass("设置新密码：")
        if passwd != getpass.getpass("再次输入："):
            raise ValueError("两次输入的密码不一致")
        with contextlib.closing(connect()) as db:
            maintain_user(db,args.user,passwd,args.role)
        print("账号已保存。")
    elif not args.init:
        print(f"禾序 ERP   http://127.0.0.1:{args.port}", flush=True)
        with make_server("127.0.0.1", args.port, application, handler_class=RequestHandler) as httpd:
            httpd.serve_forever()


if __name__ == "__main__":
    main()
