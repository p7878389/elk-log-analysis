"""管理员变更审计与 MCP 调用日志统计。"""
import io
import json
import math
import os
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
import code_core as code
import diag
import elk_core as core


AUDIT_LOG_MAX = 10 * 1024 * 1024
AUDIT_LOG_BACKUPS = 5
MAX_QUERY_DAYS = 3650
MAX_QUERY_HOURS = MAX_QUERY_DAYS * 24
_AUDIT_LOCK = threading.Lock()


def _open_0600(path, flags):
    return os.open(path, flags, 0o600)


class AuditWriteError(Exception):
    """fail-closed 管理变更审计落盘失败。"""


def admin_audit_path():
    return os.path.join(code._cache_dir(code.load_code_config()), "admin_audit.log")


def _rotate_audit_file(path):
    if not os.path.exists(path) or os.path.getsize(path) <= AUDIT_LOG_MAX:
        return
    for i in range(AUDIT_LOG_BACKUPS, 1, -1):
        src = "%s.%d" % (path, i - 1)
        dst = "%s.%d" % (path, i)
        if os.path.exists(src):
            os.replace(src, dst)
    os.replace(path, path + ".1")


def _event_written(path, event_id):
    """仅在上一次投递可能已经落盘时查重，常规写入无需扫描日志。"""
    needle = json.dumps(event_id).encode("ascii")
    for suffix in [""] + [".%d" % n for n in range(1, AUDIT_LOG_BACKUPS + 1)]:
        try:
            with open(path + suffix, "rb") as stream:
                for line in stream:
                    if needle in line:
                        try:
                            if json.loads(line).get("id") == event_id:
                                return True
                        except ValueError:
                            continue
        except FileNotFoundError:
            continue
    return False


def write_admin_audit(actor, action, target, ok, detail=None, diff=None, task_id=None, fail_closed=True,
                      event_id=None, operation_id=None, phase=None, replay=False, timestamp=None):
    """写入独立管理变更审计（/data/cache/admin_audit.log）。
    权限类变更 fail_closed=True；磁盘自救操作 fail_closed=False（失败降级写 stderr 并返回告警文本）。"""
    rec = {
        "id": event_id or "aud-" + uuid.uuid4().hex[:12],
        "ts": timestamp or datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "actor": str(actor or ""),
        "action": str(action or ""),
        "target": diag._mask_text(target or "")[:200],
        "ok": None if ok is None else bool(ok),
    }
    if phase:
        rec["phase"] = phase
    if operation_id:
        rec["operation_id"] = operation_id
    if detail:
        rec["detail"] = diag._mask_text(detail)[:300]
    if diff is not None:
        rec["diff"] = diff
    if task_id:
        rec["task_id"] = str(task_id)
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    try:
        path = admin_audit_path()
        with _AUDIT_LOCK:
            if replay and _event_written(path, event_id):
                return None
            _rotate_audit_file(path)
            with open(path, "a", encoding="utf-8", opener=_open_0600) as f:
                if os.name != "nt":
                    try:
                        if (os.fstat(f.fileno()).st_mode & 0o777) != 0o600:
                            os.fchmod(f.fileno(), 0o600)
                    except OSError:
                        pass
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
        return None
    except OSError as e:
        warn = "管理变更审计写入失败（%s）：%s" % (action, e)
        sys.stderr.write("[%s] %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), warn))
        sys.stderr.flush()
        if fail_closed:
            raise AuditWriteError(warn)
        return warn


def read_admin_audit(days=30, actor=None, action=None, page=1, page_size=50, task_id=None):
    base = admin_audit_path()
    files = ["%s.%d" % (base, i) for i in range(AUDIT_LOG_BACKUPS, 0, -1)] + [base]
    safe_days = max(1, min(MAX_QUERY_DAYS, int(days)))
    cutoff = (datetime.now() - timedelta(days=safe_days)).strftime("%Y-%m-%dT%H:%M:%S")
    # 在同一轮转状态下复制原始日志，及时关闭文件，避免阻碍 Windows 上的轮转。
    snapshots = []
    with _AUDIT_LOCK:
        rotated_exists = any(os.path.exists(path) for path in files[:-1])
        for path in files:
            try:
                with open(path, "rb") as stream:
                    snapshots.append(stream.read())
            except OSError:
                continue

    filtered = []
    earliest = latest = None
    for snapshot in snapshots:
        with io.TextIOWrapper(io.BytesIO(snapshot), encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict) or not record.get("ts"):
                    continue
                ts = record["ts"]
                if earliest is None or ts < earliest:
                    earliest = ts
                if latest is None or ts > latest:
                    latest = ts
                if ts < cutoff or (task_id and record.get("task_id") != task_id):
                    continue
                if actor and record.get("actor") != actor:
                    continue
                if action and record.get("action") != action:
                    continue
                filtered.append(record)
    filtered.sort(key=lambda r: r.get("ts", ""), reverse=True)
    page = max(1, page)
    page_size = max(1, min(200, page_size))
    start = (page - 1) * page_size
    cov_status = "empty" if earliest is None else ("partial" if rotated_exists and earliest and earliest > cutoff else "full")
    return {
        "coverage": {
            "requested_since": cutoff,
            "requested_until": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "earliest_ts": earliest,
            "latest_ts": latest,
            "rotated_truncated": cov_status == "partial",
            "status": cov_status,
            "label": "暂无可用记录" if cov_status == "empty" else ("仅统计现存日志" if cov_status == "partial" else "完整覆盖"),
        },
        "total": len(filtered),
        "page": page,
        "page_size": page_size,
        "items": filtered[start:start + page_size],
    }


# ---------------------------------------------------------------- 调用日志分析（mcp.log）

def _parse_iso(ts):
    try:
        return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
    except (TypeError, ValueError):
        return None


def _percentile(vals, p):
    if not vals:
        return 0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil(len(s) * p)) - 1))
    return s[idx]


def query_call_logs(days=7, hours=None, since=None, until=None, user=None, tool=None, env=None,
                    cat=None, ok=None, event_id=None, page=1, page_size=50, user_limit=30):
    """解析 mcp.log.1 + mcp.log，返回覆盖范围、KPI、聚合统计、趋势与分页明细。"""
    now = datetime.now()
    until_dt = _parse_iso(until) if until else now
    if until_dt is None:
        until_dt = now
    try:
        if since:
            since_dt = _parse_iso(since) or (until_dt - timedelta(days=7))
        elif hours is not None:
            since_dt = until_dt - timedelta(hours=max(1, min(MAX_QUERY_HOURS, int(hours))))
        else:
            since_dt = until_dt - timedelta(days=max(1, min(MAX_QUERY_DAYS, int(days))))
    except OverflowError:
        since_dt = datetime.min
    since_str = since_dt.strftime("%Y-%m-%dT%H:%M:%S")
    until_str = until_dt.strftime("%Y-%m-%dT%H:%M:%S")

    base = diag.log_path()
    rotated = base + ".1"
    rotated_exists = os.path.exists(rotated)
    all_recs = []
    for p in (rotated, base):
        if not os.path.exists(p):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for lineno, line in enumerate(f, 1):
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(d, dict) or not d.get("ts"):
                        continue
                    if not d.get("id"):
                        d["id"] = "legacy-%s-%d" % (os.path.basename(p), lineno)
                    all_recs.append(d)
        except OSError:
            continue

    earliest_ts = min((r["ts"] for r in all_recs), default=None)
    latest_ts = max((r["ts"] for r in all_recs), default=None)

    if not all_recs:
        cov_status = "empty"
        cov_label = "暂无可用记录"
        rotated_truncated = False
    elif rotated_exists and earliest_ts and earliest_ts > since_str:
        cov_status = "partial"
        cov_label = "仅统计现存日志（轮转已截断窗口起点）"
        rotated_truncated = True
    elif earliest_ts and earliest_ts > since_str:
        cov_status = "partial"
        cov_label = "仅统计现存日志（最早记录晚于窗口起点）"
        rotated_truncated = False
    else:
        cov_status = "full"
        cov_label = "完整覆盖请求窗口"
        rotated_truncated = False

    # 窗口内记录（用于聚合）
    in_window = [r for r in all_recs if since_str <= r.get("ts", "") <= until_str]
    # 筛选后记录（用于列表与明细）
    filtered = list(in_window)
    if event_id:
        # 按 event_id 定位时若不在当前窗口，放宽到全量现存记录查找
        exact = [r for r in all_recs if r.get("id") == event_id]
        filtered = exact if exact else [r for r in filtered if r.get("id") == event_id]
    else:
        if user:
            filtered = [r for r in filtered if (r.get("user") or "") == user]
        if tool:
            filtered = [r for r in filtered if (r.get("tool") or "") == tool]
        if env:
            filtered = [r for r in filtered if (r.get("env") or "") == env]
        if cat:
            filtered = [r for r in filtered if (r.get("cat") or "") == cat]
        if ok is not None:
            want_ok = str(ok).lower() in ("1", "true", "yes")
            filtered = [r for r in filtered if bool(r.get("ok")) is want_ok]

    # 聚合统计基于 in_window（如果带过滤条件则给出 filtered 的总数）
    total = len(in_window)
    fail_cnt = 0
    ms_list = []
    healed_total = 0
    prod_calls = 0

    by_tool = {}
    by_cat = {}
    by_user = {}
    by_env = {}
    lat_lt_500 = 0
    lat_500_2s = 0
    lat_2s_10s = 0
    lat_gt_10s = 0
    slow_calls_all = []
    recent_incidents = []
    trend_buckets = {}
    hourly = False
    effective_start = None
    trend_fmt = "%Y-%m-%d"
    if in_window:
        effective_start = max(since_dt, _parse_iso(earliest_ts) or since_dt)
        req_span_sec = max(1, (until_dt - since_dt).total_seconds())
        hourly = req_span_sec <= 48 * 3600
        trend_fmt = "%m-%d %H:00" if hourly else "%Y-%m-%d"

    # 读取配置用于标识生产环境名
    prod_envs = set()
    try:
        cfg = core.load_config()
        for ename, ecfg in (cfg.get("environments") or {}).items():
            if ecfg.get("production"):
                prod_envs.add(ename)
                for al in ecfg.get("aliases") or []:
                    prod_envs.add(al)
    except Exception:  # noqa: BLE001
        pass

    for r in in_window:
        ms = int(r.get("ms") or 0)
        ms_list.append(ms)
        if ms < 500:
            lat_lt_500 += 1
        elif ms < 2000:
            lat_500_2s += 1
        elif ms < 10000:
            lat_2s_10s += 1
        else:
            lat_gt_10s += 1
        if ms > 20000:
            slow_calls_all.append(r)

        healed = r.get("healed") or []
        healed_total += len(healed)
        is_ok = bool(r.get("ok"))
        if not is_ok:
            fail_cnt += 1
        if (not is_ok) or healed:
            recent_incidents.append(r)

        tname = r.get("tool") or "unknown"
        tb = by_tool.setdefault(tname, {"tool": tname, "total": 0, "fail": 0, "ms_sum": 0})
        tb["total"] += 1
        tb["ms_sum"] += ms
        if not is_ok:
            tb["fail"] += 1
            cname = r.get("cat") or "other"
            cb = by_cat.setdefault(cname, {"cat": cname, "count": 0})
            cb["count"] += 1

        raw_env = r.get("env") or ""
        ename = raw_env or "(未指定)"
        is_prod_env = bool(raw_env and raw_env in prod_envs)
        eb = by_env.setdefault(ename, {"env": ename, "total": 0, "fail": 0, "ms_sum": 0, "production": is_prod_env})
        eb["total"] += 1
        eb["ms_sum"] += ms
        if not is_ok:
            eb["fail"] += 1

        is_prod_call = is_prod_env or r.get("cat") == "prod_guard"
        if is_prod_call:
            prod_calls += 1

        uname = r.get("user") or "(stdio/未具名)"
        ub = by_user.setdefault(uname, {"user": uname, "total": 0, "fail": 0, "prod_calls": 0, "last_ts": ""})
        ub["total"] += 1
        if not is_ok:
            ub["fail"] += 1
        if is_prod_call:
            ub["prod_calls"] += 1
        if r.get("ts", "") > ub["last_ts"]:
            ub["last_ts"] = r.get("ts", "")

        dt = _parse_iso(r["ts"])
        if dt:
            tkey = dt.strftime(trend_fmt)
            tbucket = trend_buckets.setdefault(tkey, {"bucket": tkey, "total": 0, "fail": 0, "ms_sum": 0})
            tbucket["total"] += 1
            tbucket["ms_sum"] += ms
            if not is_ok:
                tbucket["fail"] += 1

    ok_cnt = total - fail_cnt
    tool_rows = sorted(
        ({"tool": v["tool"], "total": v["total"], "fail": v["fail"],
          "avg_ms": int(v["ms_sum"] / v["total"]) if v["total"] else 0}
         for v in by_tool.values()),
        key=lambda x: -x["total"],
    )
    env_rows = sorted(
        ({"env": v["env"], "total": v["total"], "fail": v["fail"],
          "avg_ms": int(v["ms_sum"] / v["total"]) if v["total"] else 0,
          "production": v["production"]}
         for v in by_env.values()),
        key=lambda x: -x["total"],
    )[:12]
    latency_buckets = [
        {"key": "lt_500", "label": "<500ms", "count": lat_lt_500},
        {"key": "500_2s", "label": "0.5-2s", "count": lat_500_2s},
        {"key": "2s_10s", "label": "2-10s", "count": lat_2s_10s},
        {"key": "gt_10s", "label": ">10s", "count": lat_gt_10s},
    ]
    cat_rows = sorted(by_cat.values(), key=lambda x: -x["count"])
    user_rows = sorted(by_user.values(), key=lambda x: -x["total"])
    slow_calls = sorted(slow_calls_all, key=lambda r: -int(r.get("ms") or 0))[:10]

    # 趋势桶：仅覆盖有效范围（不把被轮转截断或早于 earliest_ts 的日期伪造为 0）
    trend = []
    if in_window:
        def _trend_row(key, b=None):
            if not b:
                return {"bucket": key, "total": 0, "ok": 0, "fail": 0, "avg_ms": 0}
            tot = b["total"]
            fail = b["fail"]
            return {
                "bucket": key,
                "total": tot,
                "ok": tot - fail,
                "fail": fail,
                "avg_ms": int(b["ms_sum"] / tot) if tot else 0,
            }

        if hourly:
            cur = effective_start.replace(minute=0, second=0, microsecond=0)
            end_hour = until_dt.replace(minute=0, second=0, microsecond=0)
            while cur <= end_hour:
                k = cur.strftime(trend_fmt)
                trend.append(_trend_row(k, trend_buckets.get(k)))
                cur += timedelta(hours=1)
        else:
            trend = [_trend_row(k, trend_buckets[k]) for k in sorted(trend_buckets)]

    filtered.sort(key=lambda r: r.get("ts", ""), reverse=True)
    page = max(1, page)
    page_size = max(1, min(200, page_size))
    offset = (page - 1) * page_size
    recent_incidents.sort(key=lambda r: r.get("ts", ""), reverse=True)

    items = filtered[offset:offset + page_size]
    for item in items:
        if item.get("ref_trace_id") and not item.get("ref_window"):
            stamp = _parse_iso(item["ts"])
            if stamp:
                utc = stamp.astimezone(timezone.utc)
                item["ref_window"] = {k:(utc+timedelta(minutes=m)).isoformat().replace("+00:00","Z")
                                      for k,m in (("since",-15),("until",15))}
                item["window_estimated"] = True

    return {
        "coverage": {
            "requested_since": since_str,
            "requested_until": until_str,
            "earliest_ts": earliest_ts,
            "latest_ts": latest_ts,
            "rotated_truncated": rotated_truncated,
            "status": cov_status,
            "label": cov_label,
            "total_readable_records": len(all_recs),
        },
        "summary": {
            "total": total,
            "ok": ok_cnt,
            "fail": fail_cnt,
            "fail_rate": round(100.0 * fail_cnt / total, 1) if total else 0.0,
            "avg_ms": int(sum(ms_list) / total) if total else 0,
            "p50_ms": _percentile(ms_list, 0.50),
            "p95_ms": _percentile(ms_list, 0.95),
            "p99_ms": _percentile(ms_list, 0.99),
            "active_users": len(by_user),
            "prod_calls": prod_calls,
            "healed_total": healed_total,
        },
        "by_tool": tool_rows[:20],
        "by_cat": cat_rows,
        "by_user": user_rows[:user_limit],
        "by_env": env_rows,
        "latency_buckets": latency_buckets,
        "slow_calls": slow_calls,
        "trend": trend,
        "recent_incidents": recent_incidents[:10],
        "filtered_total": len(filtered),
        "page": page,
        "page_size": page_size,
        "items": items,
    }
