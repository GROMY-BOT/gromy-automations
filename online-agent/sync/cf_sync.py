#!/opt/homebrew/bin/python3
"""
cf_sync.py — MYAPP-SVR v2 Online Agent Sync

Pushes MYAPP system state to Cloudflare KV for external consumption.

Phase 1 (this file): outbound push only — health, tesco, putio, logs.
Phase 2 (future): bidirectional — pull pending queue, process, push results.

Schedule (via two launchd plists):
    06:00–22:00  every 30 minutes  com.myapp.v2.online_agent.sync.day
    22:00–06:00  every 60 minutes  com.myapp.v2.online_agent.sync.night

KV keys written:
    myapp:dashboard  — health (score/grade/label/groups+services), tesco, putio
    myapp:logs       — master.log tail, errors.log tail (200 lines each)

State: ~/Automations-v2/online-agent/state/sync_state.json
Logs:  ~/Automations-v2/logs/online-agent/cf_sync.log
"""

import json
import sys
import urllib.request
import time
import urllib.error
from datetime import datetime, date as _date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger
from shared.credentials import get as _cred_get
from shared.state_reader import write_system_status

_RETRY_ATTEMPTS   = 3
_RETRY_DELAY_S    = 5
_TRANSIENT_ERRNOS = {50, 51, 54, 60, 64, 65}

log = get_logger("cf_sync", "online-agent")

STATE_DIR    = BASE / "state"
ONLINE_STATE = BASE / "online-agent" / "state" / "sync_state.json"
SYSTEM_STATE  = STATE_DIR / "system_state.json"
TESCO_STATE   = STATE_DIR / "tesco_state.json"
PUTIO_STATE   = STATE_DIR / "putio_state.json"
SCHOOL_STATE  = STATE_DIR / "school_state.json"
FAMILY_STATE  = STATE_DIR / "family_events_state.json"
MASTER_LOG   = BASE / "logs" / "master.log"
ERRORS_LOG   = BASE / "logs" / "errors.log"

LOG_TAIL_LINES = 200

CF_API_TOKEN    = _cred_get("cloudflare", "api_token")
CF_ACCOUNT_ID   = _cred_get("cloudflare", "account_id")
CF_KV_NAMESPACE = _cred_get("cloudflare", "kv_namespace_id")
CF_KV_BASE      = (
    f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}"
    f"/storage/kv/namespaces/{CF_KV_NAMESPACE}/values"
)

_WARN_SCORE = 50

SERVICE_GROUPS = [
    {"name": "Core Systems", "weight": 45, "services": [
        ("imessage_bot",                          "iMessage Bot",   40),
        ("myapp_watchdog",                        "Watchdog",       20),
        ("queue_drain",                           "Message Queue",  15),
        ("log_aggregator",                        "Log Aggregator", 15),
        ("backup_scripts",                        "Backup",         10),
    ]},
    {"name": "Collectors", "weight": 25, "services": [
        ("school_collector",                      "School Collector", 40),
        ("spond_collector",                       "Sport A / Spond",  20),
        ("train_collector",                       "Train Collector",  20),
        ("tesco_collector",                       "Tesco Scraper",    10),
        ("nas_dsm_collector",                     "NAS DSM",          10),
    ]},
    {"name": "Calendar", "weight": 10, "services": [
        ("family_events_collector",               "Family Events",   25),
        ("calendar_writer",                       "Cal Writer",      15),
        ("event_reminders",                       "Event Reminders", 15),
        ("personal_cal_collector_admin_personal", "Admin Calendar",  10),
        ("work_cal_collector",                    "Work Calendar",   15),
        ("personal_cal_collector_adult2",           "Adult2 Calendar",   10),
        ("personal_cal_collector_child1",           "Child1 Calendar",   10),
    ]},
    {"name": "Widgets", "weight": 10, "services": [
        ("nas_monitor",      "NAS Monitor",       30),
        ("photos_collector", "Photos Collector",  25),
        ("putio_collector",  "put.io Downloads",  25),
        ("plex_collector",   "Plex",              20),
    ]},
    {"name": "Agents", "weight": 10, "services": [
        ("f1_collector",      "F1 Collector",      35),
        ("online_agent_sync", "Online Agent",      20),
        ("sports_dispatcher", "Sports Dispatcher", 20),
        ("file_mover",        "File Mover",        10),
        ("morning_report",    "Morning Report",      5),
        ("cmdb_compiler",     "CMDB Compiler",     10),
    ]},
]



def _read_json(path: Path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default if default is not None else {}


def _ago(ts: str) -> str:
    if not ts:
        return "—"
    try:
        dt = datetime.fromisoformat(ts.replace("Z", ""))
        mins = int((datetime.now() - dt.replace(tzinfo=None)).total_seconds() / 60)
        if mins < 60:    return f"{mins}m ago"
        if mins < 1440:  return f"{mins // 60}h ago"
        return f"{mins // 1440}d ago"
    except Exception:
        return "—"


def _tail(path: Path, n: int) -> str:
    """Read the last n lines of a file efficiently."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            buf = bytearray()
            pos = f.tell()
            lines_found = 0
            while pos > 0 and lines_found < n:
                step = min(4096, pos)
                pos -= step
                f.seek(pos)
                chunk = f.read(step)
                buf = bytearray(chunk) + buf
                lines_found = buf.count(b"\n")
            text = buf.decode("utf-8", errors="replace")
            return "\n".join(text.splitlines()[-n:])
    except Exception:
        return ""


def _kv_put(key: str, value: str) -> bool:
    """Write one key to Cloudflare KV. Returns True on success."""
    url = f"{CF_KV_BASE}/{key}"
    req = urllib.request.Request(
        url,
        data=value.encode("utf-8"),
        method="PUT",
        headers={
            "Authorization": f"Bearer {CF_API_TOKEN}",
            "Content-Type":  "application/json",
        },
    )
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                result = json.loads(r.read())
                return result.get("success", False)
        except urllib.error.HTTPError as e:
            log.error(f"KV PUT {key} failed: HTTP {e.code} {e.reason}")
            return False
        except urllib.error.URLError as exc:
            _transient = isinstance(exc.reason, OSError) and exc.reason.errno in _TRANSIENT_ERRNOS
            if _transient and attempt < _RETRY_ATTEMPTS - 1:
                log.warning("KV PUT %s attempt %d/%d failed (%s) — retrying in %ds",
                            key, attempt + 1, _RETRY_ATTEMPTS, exc.reason, _RETRY_DELAY_S)
                time.sleep(_RETRY_DELAY_S)
            else:
                log.error(f"KV PUT {key} failed: {exc}")
                return False
        except Exception as ex:
            log.error(f"KV PUT {key} failed: {ex}")
            return False
    return False



def _build_health() -> dict:
    sys_state = _read_json(SYSTEM_STATE, {"services": {}})
    services = sys_state.get("services", {})

    def _svc_score(key):
        svc = services.get(key, {})
        st = svc.get("status", "unknown")
        has_err = bool(svc.get("last_error"))
        if st == "ok" and not has_err: return 100
        if (st == "ok" and has_err) or st == "warn": return _WARN_SCORE
        if st == "error": return 0
        return 60

    group_results = []
    for g in SERVICE_GROUPS:
        g_total = g_wsum = 0
        svc_list = []
        for key, name, w in g["services"]:
            score = _svc_score(key)
            g_total += w * score
            g_wsum  += w
            svc = services.get(key, {})
            st  = svc.get("status", "unknown")
            svc_list.append({
                "key":    key,
                "name":   name,
                "status": st if st in ("ok", "warn", "error") else "unknown",
                "ago":    _ago(svc.get("last_run", "")),
                "error":  (svc.get("last_error") or "")[:120],
            })
        g_score = int(g_total / g_wsum) if g_wsum else 100
        group_results.append({
            "name":     g["name"],
            "score":    g_score,
            "weight":   g["weight"],
            "services": svc_list,
        })

    sys_total = sys_wsum = 0
    for gr in group_results:
        sys_total += gr["weight"] * gr["score"]
        sys_wsum  += gr["weight"]
    score = int(sys_total / sys_wsum) if sys_wsum else 100

    if score >= 90:   label, grade = "All Systems OK", "perfect"
    elif score >= 75: label, grade = "Degraded",       "warning"
    else:             label, grade = "Critical",       "critical"

    return {"score": score, "grade": grade, "label": label, "groups": group_results}



def _build_tesco() -> dict:
    d = _read_json(TESCO_STATE, {})
    meta = d.get("meta", {})
    return {
        "last_updated":   meta.get("last_updated", ""),
        "status":         meta.get("status", "unknown"),
        "shopping_count": len(d.get("shopping", [])),
        "club_count":     len(d.get("clubcard_specials", [])),
    }



def _build_putio() -> dict:
    d = _read_json(PUTIO_STATE, {})
    meta = d.get("meta", {})
    items = d.get("transfers", d.get("items", d.get("downloads", [])))
    return {
        "last_updated": meta.get("last_updated", ""),
        "status":       meta.get("status", "unknown"),
        "count":        len(items) if isinstance(items, list) else 0,
    }



_SCHOOL_DAY_TYPES = frozenset({"school-lesson", "school-activity", "term-time"})

_TYPE_EMOJI = {
    "birthday":      "🎂",
    "party":         "🎉",
    "holiday":       "🏖",
    "school holiday":"🏖",
    "sport":         "🎽",
    "sport_a":       "🏐",
    "trip":          "🚌",
    "exam":          "📝",
    "appointment":   "🏥",
    "dental":        "🦷",
    "dining":        "🍽",
    "other":         "📌",
}

def _type_emoji(event_type: str) -> str:
    return _TYPE_EMOJI.get((event_type or "").lower(), "📌")

def _today_str() -> str:
    from zoneinfo import ZoneInfo
    from datetime import datetime
    return datetime.now(ZoneInfo("Europe/London")).strftime("%Y-%m-%d")

def _date_label(today: str) -> str:
    try:
        d = datetime.strptime(today, "%Y-%m-%d")
        return d.strftime("%a %-d %b")
    except Exception:
        return today

def _covers_date(ev: dict, today: str) -> bool:
    """True if a family event (all_day) covers today — exclusive end convention."""
    start = ev.get("start_date", "")
    end   = ev.get("end_date", "")
    if not start:
        return False
    if not end or end == start:
        return start == today
    return start <= today < end

def _build_tv_child1() -> dict:
    today = _today_str()

    school_data  = _read_json(SCHOOL_STATE,  {})
    family_data  = _read_json(FAMILY_STATE,  {})

    school_evs  = school_data.get("events", school_data.get("items", []))
    family_evs  = family_data.get("events", [])

    school_today = [e for e in school_evs if e.get("date") == today]
    school_day   = any(_SCHOOL_DAY_TYPES & set(e.get("tags", [])) for e in school_today)

    indicators = []
    fam_allday = [
        e for e in family_evs
        if e.get("all_day") and "child1" in [t.lower() for t in e.get("tags", [])]
        and _covers_date(e, today)
    ]
    for ev in fam_allday:
        emoji = _type_emoji(ev.get("event_type", ""))
        indicators.append(f"{emoji} {ev.get('title', '?')}")

    school_timed = sorted(
        [e for e in school_today if e.get("time_start")],
        key=lambda e: e.get("time_start", "99:99"),
    )
    school_list = [
        {
            "time":     e.get("time_start", ""),
            "end_time": e.get("time_end", ""),
            "item":     e.get("item", ""),
            "location": e.get("location", ""),
            "category": e.get("category", ""),
        }
        for e in school_timed
    ]

    fam_timed = sorted(
        [
            e for e in family_evs
            if not e.get("all_day")
            and e.get("start_date") == today
            and "child1" in [t.lower() for t in e.get("tags", [])]
        ],
        key=lambda e: e.get("start_time", "99:99"),
    )
    fam_list = [
        {
            "title":    ev.get("title", ""),
            "time":     ev.get("start_time", ""),
            "end_time": ev.get("end_time", ""),
            "all_day":  False,
            "type":     ev.get("event_type", ""),
            "emoji":    _type_emoji(ev.get("event_type", "")),
            "location": ev.get("location", "") or "",
        }
        for ev in fam_timed
    ]

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "date":         today,
        "date_label":   _date_label(today),
        "child1": {
            "school_day":    school_day,
            "indicators":    indicators,
            "school":        school_list,
            "family_events": fam_list,
        },
    }



def main():
    log.info("=== cf_sync v1.0.7 ===")
    now    = datetime.now().isoformat(timespec="seconds")
    errors = []

    dashboard = {
        "generated_at": now,
        "health":       _build_health(),
        "tesco":        _build_tesco(),
        "putio":        _build_putio(),
    }
    ok = _kv_put("myapp:dashboard", json.dumps(dashboard))
    if ok:
        log.info("myapp:dashboard pushed OK")
    else:
        log.error("myapp:dashboard push FAILED")
        errors.append("dashboard")

    tv = _build_tv_child1()
    ok = _kv_put("myapp:tv", json.dumps(tv))
    if ok:
        log.info("myapp:tv pushed OK")
    else:
        log.error("myapp:tv push FAILED")
        errors.append("tv")

    logs_blob = {
        "generated_at": now,
        "master":       _tail(MASTER_LOG, LOG_TAIL_LINES),
        "errors":       _tail(ERRORS_LOG, LOG_TAIL_LINES),
    }
    ok = _kv_put("myapp:logs", json.dumps(logs_blob))
    if ok:
        log.info("myapp:logs pushed OK")
    else:
        log.error("myapp:logs push FAILED")
        errors.append("logs")

    ONLINE_STATE.parent.mkdir(parents=True, exist_ok=True)
    sync_state = {
        "last_sync":   now,
        "last_errors": errors,
        "status":      "ok" if not errors else "partial",
    }
    try:
        with open(ONLINE_STATE, "w") as f:
            json.dump(sync_state, f, indent=2)
    except Exception as ex:
        log.error(f"Could not write sync_state.json: {ex}")

    final_status = "ok" if not errors else "error"
    final_error  = f"Failed keys: {errors}" if errors else None
    write_system_status("online_agent_sync", final_status, final_error)

    if errors:
        log.warning(f"cf_sync complete with errors: {errors}")
    else:
        log.info(f"cf_sync complete — {3 - len(errors)}/3 keys pushed")


if __name__ == "__main__":
    main()
