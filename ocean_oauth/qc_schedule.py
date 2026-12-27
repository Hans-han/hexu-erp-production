"""Qianchuan scheduler: yesterday by default; historical backfill only by explicit request."""
import argparse
import datetime as dt
import json
import os
import re
import stat
import sys
from pathlib import Path

import marketing_oauth as mo
import qc_collect as qc

DEFAULT_START_DAY_PATH = Path("/etc/hexu-qianchuan/start-day")
BACKFILL_WINDOW_DAYS = 7
MAX_BACKFILL_PER_RUN = 2
_DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class ScheduleError(ValueError):
    """Safe error without credentials, IDs, or raw payloads."""


def _load_optional_start_day(start_day_path):
    path = Path(start_day_path)
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise ScheduleError("无法读取启用起日配置") from None
    if not stat.S_ISREG(st.st_mode):
        raise ScheduleError("启用起日配置必须为常规文件")
    if st.st_mode & 0o037:
        raise ScheduleError("启用起日配置文件权限过宽")
    if st.st_uid not in (0, os.geteuid()):
        raise ScheduleError("启用起日配置文件属主无效")
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        raise ScheduleError("启用起日配置读取失败") from None
    if not _DAY_RE.fullmatch(raw):
        raise ScheduleError("启用起日格式无效，应为 YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        raise ScheduleError("启用起日日期无效") from None


def _existing(path, key, agency, standard):
    """Return a complete local day or None. Never replace a foreign snapshot."""
    previous = mo._read_private_json(path)
    if previous is None and not path.exists():
        return None
    if not previous or previous.get("agent_id") != agency or previous.get("day") != key:
        raise ScheduleError("日报日期或代理商不符，未自动覆盖")
    try:
        coverage = qc.standard_coverage(previous, standard)
    except (KeyError, TypeError, AttributeError):
        raise ScheduleError("日报格式无效，未自动覆盖") from None
    if not coverage["accounts"] or coverage["requested"] != coverage["verified"] or (
            standard and standard.get("require_all") and not coverage["all_accounts"]):
        return None
    return coverage


def _gaps(yesterday, start_day, state_dir, agency=None, standard=None):
    if start_day is None:
        return []
    if start_day > yesterday:
        return []
    gaps = []
    for offset in range(1, BACKFILL_WINDOW_DAYS):
        day = yesterday - dt.timedelta(days=offset)
        if day < start_day:
            break
        key = day.isoformat()
        path = state_dir / "days" / f"{key}.json"
        if path.is_symlink():
            raise ScheduleError("历史日报路径无效")
        if not path.exists() or (standard and not _existing(path, key, agency, standard)):
            gaps.append(key)
    return gaps


def plan(state_dir, agent_config_path, start_day_path=DEFAULT_START_DAY_PATH, *, backfill=False):
    """Local preflight. No OAuth service, job lock, network or writes."""
    agent, config = qc._load_agent_config(agent_config_path)
    ids, _ = qc._standard_config(config)
    yesterday = qc._beijing_today() - dt.timedelta(days=1)
    start = _load_optional_start_day(start_day_path) if backfill else None
    gaps = _gaps(yesterday, start, Path(state_dir), agent, config)
    coverage = _existing(Path(state_dir)/"days"/f"{yesterday}.json", yesterday.isoformat(), agent, config)
    return dict(yesterday=yesterday.isoformat(), standard_accounts=len(ids), yesterday_ready=bool(coverage),
                standard_batches=(len(ids) + qc._STANDARD_BATCH - 1) // qc._STANDARD_BATCH,
                backfill_days=gaps[:MAX_BACKFILL_PER_RUN], pending_days=gaps[MAX_BACKFILL_PER_RUN:])


def run_schedule(
    config_path=None,
    state_dir=None,
    agent_config_path=qc.DEFAULT_AGENT_CONFIG,
    start_day_path=DEFAULT_START_DAY_PATH,
    min_request_interval=qc.MIN_REQUEST_INTERVAL_SECONDS,
    backfill=False,
    missing_only=False,
):
    profile = mo._PROFILE
    if profile.name != "qianchuan":
        raise ScheduleError("仅允许在千川模式下运行日调度")
    st_dir = Path(state_dir) if state_dir is not None else profile.state_dir
    yesterday = qc._beijing_today() - dt.timedelta(days=1)
    yesterday_str = yesterday.isoformat()

    start_day = _load_optional_start_day(start_day_path) if backfill else None
    agent, standard = None, None
    coverage = None
    if missing_only:
        agent, standard = qc._load_agent_config(agent_config_path)
        coverage = _existing(st_dir/"days"/f"{yesterday_str}.json", yesterday_str, agent, standard)
    if coverage is None:
        y_res = qc.run_collect(
            day=yesterday_str,
            config_path=config_path,
            state_dir=st_dir,
            agent_config_path=agent_config_path,
            min_request_interval=min_request_interval,
        )
    else:
        y_res = dict(status="already_complete", standard_coverage=coverage)
    backfilled = []
    if agent is None and start_day is not None and y_res.get("standard_coverage", {}).get("requested"):
        agent, standard = qc._load_agent_config(agent_config_path)
    gaps = _gaps(yesterday, start_day, st_dir, agent, standard)
    for key in gaps[:MAX_BACKFILL_PER_RUN]:
        b_res = qc.run_collect(
            day=key, config_path=config_path, state_dir=st_dir, agent_config_path=agent_config_path,
            min_request_interval=min_request_interval,
        )
        backfilled.append({"day": key, "status": b_res["status"]})

    return {
        "yesterday": yesterday_str,
        "yesterday_status": y_res["status"],
        "standard_coverage": y_res.get("standard_coverage"),
        "pending_days": gaps[MAX_BACKFILL_PER_RUN:],
        "backfilled": backfilled,
    }


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="千川日采集：默认仅昨天，补采需单独指定")
    parser.add_argument("--backfill", action="store_true", help="同时补采启用起日后的历史缺口")
    parser.add_argument("--plan", action="store_true", help="仅在本地核查采集计划，不联网也不保存")
    parser.add_argument("--missing-only", action="store_true", help="已齐的日报跳过，不重复调用接口")
    args = parser.parse_args(argv)
    try:
        backfill = args.backfill or os.getenv("HEXU_QC_BACKFILL") == "1"
        if args.plan:
            res = plan(mo._PROFILE.state_dir, qc.DEFAULT_AGENT_CONFIG, backfill=backfill)
        elif args.missing_only:
            res = run_schedule(backfill=backfill, missing_only=True)
        else:
            res = run_schedule(backfill=backfill)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    except (ScheduleError, qc.CollectError, mo.OAuthError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("日调度执行失败", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
