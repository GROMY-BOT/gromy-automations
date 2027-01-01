#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Web Console v2
webadmin2/app.py  —  FastAPI + uvicorn, port 5055

Multi-user auth (username/password), role-based access control.
(The old Flask console was retired on 28 Sep 2026.)

Users:    admin / adult2 / child1  (usernames = Apple IDs)
Auth:     SHA256+salt hashed passwords in state/webadmin2_users.json
RBAC:     per-page access stored in state/webadmin2_rbac.json
Backgrounds: webadmin2/static/auth_bg.jpg  (login page)
             webadmin2/static/main_bg.jpg  (post-login)
"""

import asyncio, fcntl, hashlib, json, os, secrets, subprocess, sys, threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request, Form, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
import uvicorn

HERE   = Path(__file__).parent
BASE   = HERE.parent
STATIC = HERE / "static"
STATIC.mkdir(exist_ok=True)

CONTACTS_PATH      = BASE / "shared" / "contacts.json"
MERAKI_GROUPS_PATH = BASE / "shared" / "meraki_groups.json"
ADULT2_TERMS_PATH    = BASE / "shared" / "adult2_private_terms.json"
SYSTEM_STATE_PATH  = BASE / "state"  / "system_state.json"
ANNOUNCEMENTS_PATH = BASE / "state"  / "announcements_sent.json"
MORNING_RPT_PATH   = BASE / "state"  / "morning_report_state.json"
STATE_DIR          = BASE / "state"
USERS_PATH         = STATE_DIR / "webadmin2_users.json"
SETTINGS_PATH      = STATE_DIR / "webadmin2_settings.json"
RBAC_PATH          = STATE_DIR / "webadmin2_rbac.json"
RESETS_PATH        = STATE_DIR / "webadmin2_resets.json"
SHOPPING_XLSX      = Path.home() / "Library/CloudStorage/OneDrive-Personal/Automations/Shopping/Shopping.xlsx"
AUTH_BG  = STATIC / "auth_bg.jpg"
MAIN_BG  = STATIC / "main_bg.jpg"

BIND_HOST     = "0.0.0.0"
BIND_PORT     = 5055
SESSION_HOURS = 2
LOG_LINES     = 300

HARD_ADMIN_ONLY = {"meraki", "logs", "services", "announcements", "access_control", "system", "files"}

ADMIN_PAGES = {"access_control", "settings", "adult2_privacy", "services", "users", "credentials"}
ADMIN_TABS  = [
    ("Access Control", "/access-control", "access_control"),
    ("Settings",       "/settings",       "settings"),
    ("Adult2 Privacy",   "/adult2-privacy",   "adult2_privacy"),
    ("Services",       "/services",       "services"),
    ("Users",          "/users",          "users"),
    ("Credentials",    "/admin/credentials", "credentials"),
]

DEFAULT_RBAC = {
    "dashboard":      {"admin": "full",    "adult2": "view",    "child1": "view"},
    "contacts":       {"admin": "full",    "adult2": "view",    "child1": "view"},
    "sports":         {"admin": "full",  "adult2": "limited", "child1": "none"},
    "family_events":  {"admin": "full",    "adult2": "limited", "child1": "limited"},
    "messaging":      {"admin": "full",    "adult2": "limited", "child1": "limited"},
    "broadcasts":     {"admin": "full",    "adult2": "none",    "child1": "none"},
    "tesco":          {"admin": "full",    "adult2": "full",    "child1": "full"},
    "meraki":         {"admin": "full",    "adult2": "none",    "child1": "none"},
    "adult2_privacy":   {"admin": "full",    "adult2": "none",    "child1": "none"},
    "logs":           {"admin": "full",    "adult2": "none",    "child1": "none"},
    "announcements":  {"admin": "full",    "adult2": "none",    "child1": "none"},
    "services":       {"admin": "full",    "adult2": "none",    "child1": "none"},
    "morning_report": {"admin": "full",    "adult2": "none",    "child1": "none"},
    "files":          {"admin": "full",    "adult2": "none",    "child1": "none"},
    "settings":       {"admin": "full",    "adult2": "none",    "child1": "none"},
    "access_control": {"admin": "full",    "adult2": "none",    "child1": "none"},
    "admin":          {"admin": "full",    "adult2": "none",    "child1": "none"},
    "users":          {"admin": "full",    "adult2": "none",    "child1": "none"},
    "usage":          {"admin": "full",    "adult2": "full",    "child1": "full"},
    "system":         {"admin": "full",    "adult2": "none",    "child1": "none"},
    "cmdb":           {"admin": "full",    "adult2": "none",    "child1": "none"},
}

SERVICES = [
    ("imessage_bot",                          "iMessage Bot",       True),
    ("queue_drain",                           "Message Queue",      True),
    ("log_aggregator",                        "Log Aggregator",     False),
    ("myapp_watchdog",                        "Watchdog",           False),
    ("school_collector",                      "School Collector",   True),
    ("spond_collector",                       "Sport A / Spond",    False),
    ("family_events_collector",               "Family Events",      False),
    ("tesco_collector",                       "Tesco Scraper",      False),
    ("train_collector",                       "Train Collector",    False),
    ("putio_collector",                       "put.io Downloads",   False),
    ("plex_collector",                        "Plex",               False),
    ("nas_monitor",                           "NAS Monitor",        False),
    ("nas_dsm_collector",                     "NAS DSM",            False),
    ("work_cal_collector",                    "Work Calendar",      False),
    ("personal_cal_collector_adult2",           "Adult2 Calendar",      False),
    ("personal_cal_collector_admin_personal", "Admin Calendar",     False),
    ("personal_cal_collector_child1",           "Child1 Calendar",      False),
    ("morning_report",                        "Morning Report",     False),
    ("event_reminders",                       "Event Reminders",    False),
    ("calendar_writer",                       "Cal Writer",         False),
    ("photos_collector",                      "Photos Collector",   False),
    ("backup_scripts",                        "Backup",             False),
    ("file_mover",                            "File Mover",         False),
    ("cmdb_compiler",                         "CMDB Compiler",      False),
    ("f1_collector",                          "F1 Collector",       False),
    ("online_agent_sync",                     "Online Agent",        False),
    ("sports_dispatcher",                     "Sports Dispatcher",  False),
    ("telemetry_server",                      "Telemetry",           False),
]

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
        ("morning_report",    "Morning Report",     5),
        ("cmdb_compiler",     "CMDB Compiler",     10),
    ]},
]
_WARN_SCORE = 50


LOG_FILES = [
    ("master",       BASE / "logs" / "master.log",                                  "Master"),
    ("errors",       BASE / "logs" / "errors.log",                                  "Errors"),
    ("orchestrator", BASE / "logs" / "orchestrator"  / "orchestrator.log",          "Orchestrator"),
    ("imessagebot",  BASE / "logs" / "delivery"      / "imessage_bot.log",          "iMessage Bot"),
    ("queuedrain",   BASE / "logs" / "delivery"      / "queue_drain.log",           "Queue Drain"),
    ("logagg",       BASE / "logs" / "launchd"       / "logaggregator.launchd.log", "Log Aggregator"),
    ("school",       BASE / "logs" / "collector"     / "school.log",                "School"),
    ("tesco",        BASE / "logs" / "collector"     / "tesco.log",                 "Tesco"),
    ("train",        BASE / "logs" / "collector"     / "train.log",                 "Train"),
    ("putio",        BASE / "logs" / "collector"     / "putio_collector.log",       "put.io"),
    ("nas",          BASE / "logs" / "collector"     / "nas.log",                   "NAS Monitor"),
    ("nasdsm",       BASE / "logs" / "collector"     / "nas_dsm.log",               "NAS DSM"),
    ("spond",        BASE / "logs" / "collector"     / "spond.log",                 "Spond"),
    ("ewelink",      BASE / "logs" / "collector"     / "ewelink_collector.log",     "EWeLink"),
    ("f1",           BASE / "logs" / "collector"     / "f1_collector.log",          "F1"),
    ("sportsdispatch", BASE / "logs" / "delivery"    / "sports_dispatcher.log",     "Sports Dispatcher"),
    ("calwriter",    BASE / "logs" / "delivery"      / "calendar_writer.log",       "Calendar Writer"),
    ("telemetry",    BASE / "logs" / "telemetry.log",                                "Telemetry"),
    ("watchdog",     BASE / "logs" / "watchdog"      / "myapp_watchdog.log",        "Watchdog"),
    ("backups",      BASE / "logs" / "watchdog"      / "backup_scripts.log",         "Backups"),
    ("cmdbcompiler",  BASE / "logs" / "launchd"      / "cmdb_compiler.launchd.log",  "CMDB Compiler"),
    ("photos",        BASE / "logs" / "collector"    / "photos_collector.log",       "Photos Collector"),
    ("onlineagent",   BASE / "logs" / "online-agent" / "cf_sync.log",                 "Online Agent"),
    ("consoletunnel", BASE / "logs" / "online-agent" / "ct_runner.log",               "Console Tunnel"),
    ("eventrem",      BASE / "logs" / "launchd"      / "eventreminders.launchd.log",  "Event Reminders"),
]

LOG_GROUPS = [
    ("core",       "Core Systems", ["imessagebot", "orchestrator", "queuedrain", "logagg", "watchdog", "backups"]),
    ("collectors", "Collectors",   ["school", "spond", "tesco", "train", "putio", "nasdsm"]),
    ("calendar",   "Calendar",     ["calwriter", "eventrem"]),
    ("widgets",    "Widgets",      ["photos", "nas", "putio"]),
    ("agents",     "Agents",       ["onlineagent", "consoletunnel", "sportsdispatch", "f1", "cmdbcompiler"]),
    ("monitor",    "Monitor",      ["telemetry", "ewelink"]),
]

SUBSCRIPTION_FORMATS = [
    {"id": 6711, "label": "F1 — Next Race",        "tiers": ["whitelist"]},
    {"id": 6721, "label": "F1 — Results",           "tiers": ["whitelist"]},
    {"id": 6731, "label": "F1 — Standings",         "tiers": ["whitelist"]},
    {"id": 7111, "label": "Rugby — Next Match",     "tiers": ["whitelist"]},
    {"id": 7121, "label": "Rugby — Results",        "tiers": ["whitelist"]},
    {"id": 6712, "label": "F1 — Next (Greylist)",   "tiers": ["greylist"]},
    {"id": 6722, "label": "F1 — Results (Grey)",    "tiers": ["greylist"]},
    {"id": 7112, "label": "Rugby — Next (Grey)",    "tiers": ["greylist"]},
    {"id": 7122, "label": "Rugby — Results (Grey)", "tiers": ["greylist"]},
]

BROADCAST_ROWS = [
    {"label": "Morning Reminder",     "format_ids": {7501: "admin", 7502: "adult2", 7503: "child1"}},
    {"label": "Weekly Summary",       "format_ids": {7511: "admin", 7512: "adult2", 7513: "child1"}},
    {"label": "Team Selection Alert", "format_ids": {7601: "admin", 7602: "adult2", 7603: "child1"}},
    {"label": "Fixture Alert",        "format_ids": {7611: "admin", 7612: "adult2", 7613: "child1"}},
    {"label": "NAS Failure Alert",    "format_ids": {7621: "admin"}},
    {"label": "Watchdog Alert",       "format_ids": {7631: "admin"}},
    {"label": "Collector Failure",    "format_ids": {7641: "admin"}},
]

BROADCAST_FORMATS = [
    {"id": 7501, "tags": ["admin"]},   {"id": 7502, "tags": ["adult2"]},
    {"id": 7503, "tags": ["child1"]}, {"id": 7511, "tags": ["admin"]},
    {"id": 7512, "tags": ["adult2"]},    {"id": 7513, "tags": ["child1"]},
    {"id": 7601, "tags": ["admin"]},   {"id": 7602, "tags": ["adult2"]},
    {"id": 7603, "tags": ["child1"]}, {"id": 7611, "tags": ["admin"]},
    {"id": 7612, "tags": ["adult2"]},    {"id": 7613, "tags": ["child1"]},
    {"id": 7621, "tags": ["admin"]},   {"id": 7631, "tags": ["admin"]},
    {"id": 7641, "tags": ["admin"]},
]

NAV_ITEMS = [
    ("dashboard",      "📊", "Dashboard",      "/dashboard"),
    ("usage",          "📈", "Usage",          "/usage"),
    ("contacts",       "👥", "Contacts",       "/contacts"),
    ("family_events",  "🗓️", "Family Events",  "/family-events"),
    ("sports",         "🔔", "Subscriptions",  "/subscriptions"),
    ("messaging",      "💬", "Messaging",      "/messaging"),
    ("tesco",          "🛒", "Tesco",          "/tesco"),
    ("meraki",         "📡", "Meraki",         "/meraki"),
    ("nas",            "💾", "NAS",            "/nas"),
    ("files",          "📁",  "Files",          "/files"),
    ("logs",           "📋", "Logs",           "/logs"),
    ("system",         "⚡", "System",         "/system"),
    ("cmdb",           "📚", "CMDB",           "http://192.0.2.71:5055/cmdb/"),
    ("admin",          "🔧", "Admin",          "/admin"),
]


def _read_json(path: Path, default=None):
    if not path.exists():
        return default if default is not None else {}
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default if default is not None else {}

def _write_json(path: Path, data) -> None:
    """Write data to path atomically.

    Uses a separate lock file so the target is never truncated before the lock
    is held (the old open(path,"w") pattern truncated immediately, leaving a
    window where readers would see an empty file).  Matches the pattern used by
    shared/state_reader.py.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(str(path) + ".lock")
    with open(lock_path, "w") as _lf:
        fcntl.flock(_lf, fcntl.LOCK_EX)
        try:
            tmp = Path(str(path) + ".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            fcntl.flock(_lf, fcntl.LOCK_UN)


def _get_secret() -> str:
    p = STATE_DIR / "webadmin2_secret.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        try:
            return json.loads(p.read_text())["key"]
        except Exception:
            pass
    k = secrets.token_hex(32)
    p.write_text(json.dumps({"key": k}))
    return k

def _hash_pw(pw: str) -> str:
    """Hash a password with scrypt (stdlib KDF). Format: 'scrypt:<hex_salt>:<hex_hash>'."""
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt:{salt.hex()}:{h.hex()}"

def _verify_pw(pw: str, stored: str) -> bool:
    """Verify password against stored hash.  Accepts both scrypt and legacy SHA-256 formats."""
    try:
        if stored.startswith("scrypt:"):
            _, salt_hex, h_hex = stored.split(":", 2)
            h = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt_hex), n=16384, r=8, p=1, dklen=32)
            return h.hex() == h_hex
        salt, h = stored.split(":", 1)
        return hashlib.sha256(f"{salt}{pw}".encode()).hexdigest() == h
    except Exception:
        return False

def _load_users() -> dict:
    return _read_json(USERS_PATH, {})

def _setup_allowed() -> bool:
    """First-run /setup is allowed ONLY if the users file is verifiably absent (or a valid empty {}).
    Any read or parse error means "unknown", so fail closed rather than reopen admin creation."""
    try:
        with open(USERS_PATH, encoding="utf-8") as f:
            raw = f.read()
    except FileNotFoundError:
        return True
    except Exception:
        return False
    try:
        return json.loads(raw) == {}
    except Exception:
        return False

def _save_users(u: dict):
    _write_json(USERS_PATH, u)

def _load_settings() -> dict:
    return _read_json(SETTINGS_PATH, {
        "auth_bg_enabled": True,
        "main_bg_enabled": True,
        "bg_opacity": 40,
        "card_opacity":    15,
        "text_primary":   "226,228,233",
        "text_secondary": "156,163,175",
        "text_muted":     "75,85,99",
        "text_accent":    "74,124,247",
    })

def _save_settings(s: dict):
    _write_json(SETTINGS_PATH, s)

_rbac_cache: dict  = {}
_rbac_cache_ts: float = 0.0
_rbac_cache_lock = threading.Lock()
_RBAC_TTL = 30

def _load_rbac() -> dict:
    import time as _t
    global _rbac_cache, _rbac_cache_ts
    with _rbac_cache_lock:
        if _rbac_cache and _t.monotonic() - _rbac_cache_ts < _RBAC_TTL:
            return _rbac_cache
        saved = _read_json(RBAC_PATH, {})
        rbac = {k: dict(v) for k, v in DEFAULT_RBAC.items()}
        for page, perms in saved.items():
            if page in HARD_ADMIN_ONLY or page not in rbac:
                continue
            rbac[page].update(perms)
        for page in HARD_ADMIN_ONLY:
            rbac[page] = {"admin": "full", "adult2": "none", "child1": "none"}
        _rbac_cache = rbac
        _rbac_cache_ts = _t.monotonic()
        return rbac

def _save_rbac(rbac: dict):
    global _rbac_cache_ts
    safe = {p: v for p, v in rbac.items() if p not in HARD_ADMIN_ONLY}
    _write_json(RBAC_PATH, safe)
    with _rbac_cache_lock:
        _rbac_cache_ts = 0.0

def _load_contacts():
    raw = _read_json(CONTACTS_PATH, {})
    return raw if isinstance(raw, list) else raw.get("contacts", [])

def _save_contacts(contacts: list):
    raw = _read_json(CONTACTS_PATH, {})
    if isinstance(raw, list):
        _write_json(CONTACTS_PATH, contacts)
    else:
        raw["contacts"] = contacts
        _write_json(CONTACTS_PATH, raw)


def _session_user(request: Request) -> Optional[dict]:
    u = request.session.get("user")
    if not u:
        return None
    exp = u.get("expires_at")
    if exp and datetime.fromisoformat(exp) < datetime.now():
        request.session.clear()
        return None
    return u

def _user_access(user: dict, page: str) -> str:
    if not user:
        return "none"
    role = user.get("role", "")
    if role == "admin":
        return "full"
    return _load_rbac().get(page, {}).get(role, "none")

LEVELS = {"none": 0, "view": 1, "limited": 2, "full": 3}

def _check(request: Request, page: str, min_lvl: str = "view") -> Optional[dict]:
    user = _session_user(request)
    if not user:
        return None
    access = _user_access(user, page)
    if LEVELS.get(access, 0) >= LEVELS.get(min_lvl, 1):
        return user
    return "forbidden"

ADMIN_USERNAME = "admin@example.com"
CONTROL_CODES = {
    "imessage_bot": "IB", "queue_drain": "QD", "log_aggregator": "LA", "myapp_watchdog": "WD",
    "school_collector": "SC", "spond_collector": "SP", "family_events_collector": "FE", "tesco_collector": "TS",
    "train_collector": "TR", "putio_collector": "PI", "plex_collector": "PX", "nas_monitor": "NM", "nas_dsm_collector": "NC",
    "work_cal_collector": "WC", "personal_cal_collector_adult2": "CR",
    "personal_cal_collector_admin_personal": "CG", "personal_cal_collector_child1": "CM", "morning_report": "MR", "calendar_writer": "CW", "event_reminders": "ER",
    "f1_collector": "F1", "sports_dispatcher": "SD", "photos_collector": "PH", "online_agent_sync": "OA", "console_tunnel": "CT",
    "file_mover": "FM",
    "cmdb_compiler": "CC",
    "telemetry_server": "TL",
    "backup_scripts": "BD",
}


def _is_admin(user) -> bool:
    return isinstance(user, dict) and user.get("username") == ADMIN_USERNAME


def _control_module():
    """The service control module, or None if it cannot be loaded (then no buttons are drawn and the action refuses)."""
    try:
        if str(BASE) not in sys.path:
            sys.path.insert(0, str(BASE))
        import importlib
        return importlib.import_module("commands.service_control_handler")
    except Exception:
        return None


def _ctl_btn(key, friendly, act, label, tip):
    import html as _h
    return ('<button class="btn btn-g btn-sm" style="width:100%%;padding-left:0;padding-right:0;text-align:center;justify-content:center" title="%s" data-name="%s" '
            'onclick="event.stopPropagation();svcCtl(\'%s\',\'%s\',this)">%s</button>') % (_h.escape(tip), _h.escape(friendly), key, act, label)


def _ctl_cell(key, friendly, ctl):
    """Only the buttons that exist for this service: the module's own tables decide, so a refused action has no button."""
    code = CONTROL_CODES.get(key)
    if not code:
        return "<td></td>"
    slots = [
        _ctl_btn(key, friendly, "k", "Kill", "Stop the running copy") if code in ctl.KILLABLE else "<span></span>",
        _ctl_btn(key, friendly, "r", "Restart", "Restart it"),
        _ctl_btn(key, friendly, "x", "Run now", "Run it now") if code in ctl.FORCE_RUNNABLE else "<span></span>",
    ]
    return ('<td><div class="svc-ctl" style="display:grid;grid-template-columns:repeat(3,4.6rem);gap:.35rem">'
            + "".join(slots) + "</div></td>")


def _ctl_div(key, friendly, ctl):
    """Button grid for card layout — same logic as _ctl_cell but returns a div, not a td."""
    code = CONTROL_CODES.get(key)
    if not code:
        return ""
    slots = [
        _ctl_btn(key, friendly, "k", "Kill",    "Stop the running copy") if code in ctl.KILLABLE       else "<span></span>",
        _ctl_btn(key, friendly, "r", "Restart", "Restart it"),
        _ctl_btn(key, friendly, "x", "Run now", "Run it now")            if code in ctl.FORCE_RUNNABLE else "<span></span>",
    ]
    return ('<div class="svc-ctl" style="display:grid;grid-template-columns:repeat(3,4.4rem);gap:.3rem;margin-top:.4rem">'
            + "".join(slots) + "</div>")

def _live_view(st):
    """How one live state looks as a pill."""
    s = (st or {}).get("state")
    if s == "running":   return {"cls": "b-ok", "text": "running", "title": "Running now, PID %s" % st.get("pid")}
    if s == "idle":      return {"cls": "b-muted", "text": "idle", "title": "Loaded and waiting for its next scheduled run"}
    if s == "down":      return {"cls": "b-err", "text": "DOWN", "title": "This should always be running but has no process. Use Restart."}
    if s == "failed":    return {"cls": "b-err", "text": st.get("text") or "failed", "title": "Its last run ended badly. Use Run now to try again, or Restart."}
    if s == "notloaded": return {"cls": "b-warn", "text": "not loaded", "title": "launchd does not have this job. Use Restart to load it."}
    return {"cls": "b-muted", "text": "—", "title": "State unavailable"}


def _live_cell(key, live):
    import html as _h
    code = CONTROL_CODES.get(key)
    v = _live_view(live.get(code)) if code else _live_view(None)
    return '<td class="live" data-key="%s" title="%s"><span class="bdg %s">%s</span></td>' % (key, _h.escape(v["title"]), v["cls"], _h.escape(v["text"]))



_CTL_SCRIPT = """<style>
.svc-ctl .btn{transition:background .12s,border-color .12s,color .12s,box-shadow .12s}
.svc-ctl .btn:hover:not(:disabled){background:rgba(248,113,113,.30)!important;border-color:rgba(252,165,165,.75)!important;color:#fee2e2!important;box-shadow:0 0 0 1px rgba(252,165,165,.25)}
</style>
<script>
async function svcCtl(key,act,btn){
  const svc=btn.dataset.name;
  const ask={k:'Kill '+svc+'? The running copy is stopped.',
             r:'Restart '+svc+'?'+(key==='imessage_bot'?' It will not answer messages for about 10 seconds.':''),
             x:'Run '+svc+' now?'};
  if(!confirm(ask[act])) return;
  const cell=btn.closest('.svc-ctl')||btn.closest('td'); const all=cell.querySelectorAll('button'); all.forEach(function(b){b.disabled=true});
  toast((act==='r'?'Restarting ':act==='k'?'Killing ':'Starting ')+svc+'...');
  try{ const r=await api('/api/service/control',{key:key,action:act}); toast(r.message||'Done',!!r.ok) }
  catch(e){ toast('The request failed',false) }
  all.forEach(function(b){b.disabled=false});
  liveRefresh(); setTimeout(liveRefresh,3000); setTimeout(liveRefresh,8000);
}
var _lrPending = false;
function liveRefresh(){
  if(_lrPending) return;
  _lrPending = true;
  api('/api/service/state',{}).then(function(r){
    _lrPending = false;
    if(!r||!r.states) return;
    document.querySelectorAll('[data-livekey]').forEach(function(td){
      var s=r.states[td.getAttribute('data-livekey')]; if(!s) return;
      var b=td.classList.contains('bdg')?td:td.querySelector('.bdg'); if(!b) return; b.className='bdg '+s.cls; b.textContent=s.text; td.title=s.title||'';
    });
  }).catch(function(){ _lrPending = false; });
}
setInterval(function(){ if(!document.hidden) liveRefresh(); },5000);
</script>"""


def _ago(ts: Optional[str]) -> str:
    if not ts:
        return "—"
    try:
        dt = datetime.fromisoformat(ts.replace("Z", ""))
        mins = int((datetime.now() - dt.replace(tzinfo=None)).total_seconds() / 60)
        if mins < 60:   return f"{mins}m ago"
        if mins < 1440: return f"{mins // 60}h ago"
        return f"{mins // 1440}d ago"
    except Exception:
        return "—"

def _compute_health(live: dict | None = None) -> dict:
    """R24 weighted scoring — MYAPP_Dashboard_Weightings_v2.xlsx.
    live: dict from ServiceControl().live_states() — launchd exit codes override stale JSON.
    """
    live      = live or {}
    sys_state = _read_json(SYSTEM_STATE_PATH, {"services": {}})
    services  = sys_state.get("services", {})

    def _svc_score(key):
        code = CONTROL_CODES.get(key)
        if code and _live_view(live.get(code))["cls"] in ("b-err", "b-warn"):
            return 0
        svc     = services.get(key, {})
        st      = svc.get("status", "unknown")
        has_err = bool(svc.get("last_error"))
        if st == "ok" and not has_err: return 100
        if (st == "ok" and has_err) or st == "warn": return _WARN_SCORE
        if st == "error":              return 0
        return 60

    group_results = []
    for g in SERVICE_GROUPS:
        g_total = g_wsum = 0
        for key, _name, w in g["services"]:
            g_total += w * _svc_score(key)
            g_wsum  += w
        g_score = int(g_total / g_wsum) if g_wsum else 100
        group_results.append({"name": g["name"], "score": g_score, "weight": g["weight"]})

    sys_total = sys_wsum = 0
    for gr in group_results:
        sys_total += gr["weight"] * gr["score"]
        sys_wsum  += gr["weight"]
    score = int(sys_total / sys_wsum) if sys_wsum else 100

    if score >= 90:   label, grade = "All Systems OK", "perfect"
    elif score >= 75: label, grade = "Degraded",       "warning"
    else:             label, grade = "Critical",       "critical"
    return {"score": score, "label": label, "grade": grade, "groups": group_results}

def _grade_color(grade: str) -> str:
    return {"perfect": "#22c55e", "excellent": "#4ade80", "warning": "#f59e0b",
            "poor": "#ef4444", "critical": "#dc2626"}.get(grade, "#9ca3af")

def _send_imessage(apple_id: str, msg: str) -> bool:
    """Delegate to shared/imessage_send.py (argument-passing, not interpolation).
    SEC-004 fix 2026-10-28: replaced private interpolated implementation."""
    import sys as _sys
    if str(BASE) not in _sys.path:
        _sys.path.insert(0, str(BASE))
    from shared.imessage_send import send_imessage as _shared_send
    return _shared_send(apple_id, msg)


CSS = """
:root{--bg:#0a0b0f;--bg2:#0d0f14;--bg3:#111318;--card:rgba(13,15,20,0.90);--card-bg:rgba(28,32,42,0.88);
--cb:rgba(255,255,255,0.06);--sw:210px;--text:#e2e4e9;--t2:#9ca3af;--t3:#4b5563;
--acc:#4a7cf7;--acch:#3a6ce7;--ok:#22c55e;--err:#ef4444;--warn:#f59e0b;--r:12px}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,'SF Pro Display',system-ui,sans-serif;min-height:100vh;line-height:1.5}
body.has-bg{background-size:cover;background-position:center;background-attachment:fixed}
body.has-bg .card{backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px)}

/* Sidebar */
.sidebar{position:fixed;top:0;left:0;width:var(--sw);height:100vh;background:var(--bg2);border-right:1px solid var(--cb);display:flex;flex-direction:column;overflow-y:auto;z-index:100}
.sb-brand{padding:1.1rem .875rem .875rem;border-bottom:1px solid var(--cb);display:flex;align-items:center;gap:.625rem}
.sb-logo{font-size:1.75rem}
.sb-brand h2{font-size:.95rem;font-weight:700;color:var(--text)}
.sb-brand p{font-size:.65rem;color:var(--t3);margin-top:1px}
.nav{flex:1;padding:.375rem 0}
.nav-lnk{display:flex;align-items:center;gap:.5rem;padding:.45rem .75rem;font-size:.8rem;color:var(--t2);text-decoration:none;transition:all .15s}
.nav-lnk:hover{color:var(--text);background:rgba(255,255,255,.04)}
.nav-lnk.active{color:var(--acc);background:rgba(74,124,247,.1);border-right:2px solid var(--acc)}
.nav-ico{font-size:.9rem;width:1.1rem;text-align:center;flex-shrink:0}
.nav-sec{padding:.625rem .75rem .2rem;font-size:.62rem;color:var(--t3);text-transform:uppercase;letter-spacing:.08em;font-weight:600}
.sb-user{padding:.75rem .875rem 2.5rem;border-top:1px solid var(--cb)}
.sb-user .uname{font-size:.8rem;font-weight:600;color:var(--text)}
.sb-user .urole{font-size:.68rem;color:var(--t3)}
.sb-user .lo{display:block;margin-top:.4rem;text-align:center;padding:.35rem;background:rgba(239,68,68,.1);border:1px solid rgba(239,68,68,.2);border-radius:7px;color:#ef4444;font-size:.72rem;text-decoration:none;transition:all .15s}
.sb-user .lo:hover{background:rgba(239,68,68,.2)}
.adm-tabs{display:flex;gap:.25rem;padding:.5rem 1rem;background:var(--bg2);border-bottom:1px solid var(--cb);margin:-1rem -1rem .75rem;flex-wrap:wrap}
.adm-tab{padding:.35rem .75rem;font-size:.8rem;border-radius:6px;color:var(--t2);text-decoration:none;transition:all .15s}
.adm-tab:hover{background:rgba(255,255,255,.06);color:var(--text)}
.adm-tab.active{background:rgba(74,124,247,.15);color:var(--acc);font-weight:500}

/* Layout */
.main{margin-left:var(--sw);padding:1.6rem 1.75rem;min-height:100vh}
.ph{display:flex;align-items:center;justify-content:space-between;margin-bottom:1.25rem}
.pt{font-size:1.15rem;font-weight:700}
.ps{font-size:.75rem;color:var(--t2);margin-top:.15rem}
.row{display:flex;gap:1rem}
.col{flex:1}

/* Cards */
.card{background:var(--card-bg);border:1px solid var(--cb);border-radius:var(--r);overflow:hidden;margin-bottom:1rem}
.card-h{padding:.75rem 1.1rem;border-bottom:1px solid var(--cb);font-size:.82rem;font-weight:600;display:flex;align-items:center;justify-content:space-between}
.card-b{padding:1.1rem}

/* Tables */
.tbl{width:100%;border-collapse:collapse;font-size:.8rem}
.tbl th{padding:.55rem .875rem;background:rgb(35,90,103);color:#fff;font-size:.68rem;font-weight:700;text-transform:uppercase;letter-spacing:.06em;text-align:left}
.tbl td{padding:.55rem .625rem;border-bottom:1px solid rgba(255,255,255,.025);vertical-align:middle}
.tbl tr:last-child td{border-bottom:none}
.tbl tr:hover td{background:rgba(255,255,255,.02)}
.tbl-resp{overflow-x:auto}

/* Forms */
.fg{margin-bottom:.875rem}
.fl{display:block;font-size:.72rem;color:var(--t2);margin-bottom:.3rem;font-weight:500}
.fc{width:100%;background:rgba(255,255,255,.06);border:1px solid var(--cb);border-radius:8px;color:var(--text);font-size:.82rem;padding:.45rem .625rem;outline:none;transition:border-color .15s}
.fc:focus{border-color:var(--acc);box-shadow:0 0 0 3px rgba(74,124,247,.1)}
.fc::placeholder{color:var(--t3)}
select.fc{cursor:pointer}
input[type=range]{width:100%;cursor:pointer;accent-color:var(--acc)}

/* Buttons */
.btn{display:inline-flex;align-items:center;gap:.3rem;padding:.4rem .875rem;border-radius:7px;font-size:.78rem;font-weight:500;cursor:pointer;border:none;transition:all .15s;text-decoration:none}
.btn-p{background:var(--acc);color:#fff}
.btn-p:hover{background:var(--acch)}
.btn-d{background:rgba(239,68,68,.12);color:#ef4444;border:1px solid rgba(239,68,68,.2)}
.btn-d:hover{background:rgba(239,68,68,.22)}
.btn-s{background:rgba(34,197,94,.12);color:#22c55e;border:1px solid rgba(34,197,94,.2)}
.btn-s:hover{background:rgba(34,197,94,.22)}
.btn-g{background:transparent;color:var(--t2);border:1px solid var(--cb)}
.btn-g:hover{color:var(--text);background:rgba(255,255,255,.05)}
.btn-sm{padding:.25rem .5rem;font-size:.72rem}
.btn-row{display:flex;gap:.5rem;align-items:center}

/* Badges */
.bdg{display:inline-flex;align-items:center;padding:.15rem .45rem;border-radius:100px;font-size:.68rem;font-weight:600}
.b-ok{background:rgba(34,197,94,.12);color:#4ade80;border:1px solid rgba(34,197,94,.2)}
.b-err{background:rgba(239,68,68,.12);color:#f87171;border:1px solid rgba(239,68,68,.2)}
.b-warn{background:rgba(245,158,11,.12);color:#fbbf24;border:1px solid rgba(245,158,11,.2)}
.b-info{background:rgba(74,124,247,.12);color:#7aa2f7;border:1px solid rgba(74,124,247,.2)}
.b-muted{background:rgba(255,255,255,.06);color:var(--t2);border:1px solid var(--cb)}

/* Status dots */
.dot{width:7px;height:7px;border-radius:50%;display:inline-block;flex-shrink:0}
.d-ok{background:#22c55e;box-shadow:0 0 5px rgba(34,197,94,.6)}
.d-err{background:#ef4444;box-shadow:0 0 5px rgba(239,68,68,.6)}
.d-warn{background:#f59e0b;box-shadow:0 0 5px rgba(245,158,11,.6)}
.d-off{background:#374151}

/* Toast */
.tc{position:fixed;bottom:1.1rem;right:1.1rem;z-index:9999;display:flex;flex-direction:column;gap:.375rem}
.tst{padding:.65rem .875rem;border-radius:9px;font-size:.78rem;font-weight:500;animation:sli .2s ease;max-width:280px}
.t-ok{background:rgba(34,197,94,.15);border:1px solid rgba(34,197,94,.3);color:#4ade80}
.t-er{background:rgba(239,68,68,.15);border:1px solid rgba(239,68,68,.3);color:#f87171}
@keyframes sli{from{transform:translateX(80px);opacity:0}to{transform:translateX(0);opacity:1}}

/* Tabs */
.tabs{display:flex;border-bottom:1px solid var(--cb);margin-bottom:1.1rem}
.tab{padding:.55rem .875rem;font-size:.8rem;color:var(--t2);cursor:pointer;border-bottom:2px solid transparent;transition:all .15s;background:none;border:none;font-family:inherit}
.tab.active{color:var(--acc);border-bottom-color:var(--acc)}
.pane{display:none}
.pane.active{display:block}

/* Expand rows */
.xrow{cursor:pointer}
.xrow:hover td{background:rgba(255,255,255,.03)}
.xcontent{display:none}
.xcontent.open{display:table-row}
.xcontent td{background:rgba(255,255,255,.02);padding:.5rem .625rem .75rem 2rem;font-size:.75rem;color:var(--t2)}

/* Toggle */
.tog{position:relative;width:34px;height:18px;flex-shrink:0}
.tog input{opacity:0;width:0;height:0}
.tog-sl{position:absolute;inset:0;background:#374151;border-radius:100px;cursor:pointer;transition:.2s}
.tog-sl:before{content:'';position:absolute;width:12px;height:12px;left:3px;bottom:3px;background:#fff;border-radius:50%;transition:.2s}
.tog input:checked + .tog-sl{background:var(--acc)}
.tog input:checked + .tog-sl:before{transform:translateX(16px)}

/* Matrix */
.mtx th,.mtx td{text-align:center;vertical-align:middle}
.mtx td:first-child{text-align:left}

/* Responsive */
.ham{display:none;position:fixed;top:.75rem;left:.75rem;z-index:200;background:rgba(13,15,20,.9);border:1px solid var(--cb);border-radius:8px;padding:.4rem .6rem;cursor:pointer;color:var(--text);font-size:1.1rem}
@media(max-width:768px){
.ham{display:block}
.sidebar{transform:translateX(-100%);transition:transform .25s;z-index:150}
.sidebar.open{transform:translateX(0)}
.main{margin-left:0;padding:.875rem .75rem}
.overlay{display:none;position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:140}
.overlay.open{display:block}
.tbl th:nth-child(4),.tbl td:nth-child(4),.tbl th:nth-child(5),.tbl td:nth-child(5){display:none}
.ph{flex-direction:column;gap:.5rem}
}
"""


def _bg_style(key: str, settings: dict) -> tuple:
    """Returns (body_class, style_attr) for background image."""
    file = AUTH_BG if key == "auth" else MAIN_BG
    enabled = settings.get(f"{key}_bg_enabled", True)
    if not enabled or not file.exists():
        return "", ""
    opacity = settings.get("bg_opacity", 40) / 100
    dim = round(1.0 - opacity, 2)
    return "has-bg", (
        f'background-image:linear-gradient(rgba(10,11,15,{dim}),rgba(10,11,15,{dim})),'
        f'url(/static/{file.name});background-size:cover;background-position:center;'
    )

def _admin_tab_bar(active: str) -> str:
    tabs = "".join(
        f'<a class="adm-tab{chr(32)+"active" if k == active else ""}" href="{url}">{lbl}</a>'
        for lbl, url, k in ADMIN_TABS
    )
    return f'<div class="adm-tabs">{tabs}</div>'

def _base(title: str, active: str, content: str, user: dict, scripts: str = "") -> str:
    settings = _load_settings()
    bg_cls, bg_sty = _bg_style("main", settings)
    role = user.get("role", "")
    display = user.get("display", role.title())
    now_str = datetime.now().strftime("%H:%M")
    nav = ""
    for page, ico, lbl, url in NAV_ITEMS:
        if _user_access(user, page) == "none":
            continue
        cls = "active" if (active == page or (page == "admin" and active in ADMIN_PAGES)) else ""
        _target = ' target="_blank" rel="noopener noreferrer"' if url.startswith("http") else ""
        nav += f'<a class="nav-lnk {cls}" href="{url}"{_target}><span class="nav-ico">{ico}</span><span>{lbl}</span></a>'
    card_op   = settings.get("card_opacity", 88) / 100
    card_rgb  = settings.get("card_color",  "28,32,42")
    card_rgb2 = settings.get("card_color2", "20,24,35")
    card_col  = f"rgba({card_rgb},{card_op:.2f})"
    card_col2      = f"rgba({card_rgb2},{card_op:.2f})"
    text_primary   = settings.get("text_primary",   "226,228,233")
    text_secondary = settings.get("text_secondary", "156,163,175")
    text_muted     = settings.get("text_muted",     "75,85,99")
    text_accent    = settings.get("text_accent",    "74,124,247")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="900">
<title>MYAPP — {title}</title>
<style>{CSS}:root{{--card-bg:{card_col};--card-bg2:{card_col2};--text:rgb({text_primary});--t2:rgb({text_secondary});--t3:rgb({text_muted});--acc:rgb({text_accent});--head:rgb({card_rgb2})}}.tbl tbody tr:nth-child(odd) td{{background:var(--card-bg)}}.tbl tbody tr:nth-child(even) td{{background:var(--card-bg2)}}</style>
</head>
<body class="{bg_cls}" style="{bg_sty}">
<button class="ham" onclick="toggleNav()">☰</button>
<div class="overlay" id="overlay" onclick="closeNav()"></div>
<div class="sidebar" id="sidebar">
  <div class="sb-brand"><img src="/static/logo.png?v={int(__import__('time').time())//86400}" style="width:60px;height:60px;border-radius:10px;object-fit:cover"><div><h2>MYAPP</h2><p>Home Console</p></div></div>
  <nav class="nav">{nav}</nav>
  <div class="sb-user">
    <div class="uname">{display}</div>
    <div class="urole">{role.title()} account</div>
    <a href="/logout" class="lo">Sign out</a>
  </div>
</div>
<div class="main">
  <div class="ph">
    <div><div class="pt">{title}</div>
    <div class="ps">Refreshed at {now_str} &middot; auto-refresh every 15 min</div></div>
  </div>
  {_admin_tab_bar(active) if active in ADMIN_PAGES else ''}{content}
</div>
<div class="tc" id="tc"></div>
<script>
function toggleNav(){{var s=document.getElementById("sidebar"),o=document.getElementById("overlay");s.classList.toggle("open");o.classList.toggle("open")}}
function closeNav(){{document.getElementById("sidebar").classList.remove("open");document.getElementById("overlay").classList.remove("open")}}
function toast(msg,ok=true){{const el=document.createElement('div');el.className='tst '+(ok?'t-ok':'t-er');el.textContent=msg;document.getElementById('tc').appendChild(el);setTimeout(()=>el.remove(),3500)}}
async function api(url,body){{const r=await fetch(url,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});return r.json()}}
function tabs(groupId){{document.querySelectorAll('#'+groupId+' .tab').forEach(t=>t.addEventListener('click',function(){{document.querySelectorAll('#'+groupId+' .tab').forEach(x=>x.classList.remove('active'));document.querySelectorAll('#'+groupId+' .pane').forEach(x=>x.classList.remove('active'));this.classList.add('active');document.getElementById(this.dataset.tab).classList.add('active')}}))}};
function toggleRow(id){{const el=document.getElementById(id);el&&el.classList.toggle('open')}}
</script>
{scripts}
</body>
</html>"""

def _login_page(error="", step="login", username="", token="", _live=None) -> str:
    import html as _h
    username = _h.escape(str(username or ""), quote=True)
    settings = _load_settings()
    bg_cls, bg_sty = _bg_style("auth", settings)
    if _live is None:
        _ctl = _control_module()
        try:    _live = _ctl.ServiceControl().live_states() if _ctl else {}
        except Exception: _live = {}
    health = _compute_health(_live)
    grade_col = _grade_color(health["grade"])
    sys_state = _read_json(SYSTEM_STATE_PATH, {"services": {}})
    svcs = sys_state.get("services", {})
    mini = ""
    for key, friendly, _ in SERVICES:
        svc  = svcs.get(key, {})
        st   = svc.get("status", "unknown")
        code = CONTROL_CODES.get(key)
        if code:
            _lv_cls = _live_view(_live.get(code))["cls"]
            if _lv_cls == "b-err":   dc = "d-err"
            elif _lv_cls == "b-ok":  dc = "d-ok"
            else: dc = "d-ok" if st == "ok" else "d-err" if st == "error" else "d-off"
        else:
            dc = "d-ok" if st == "ok" else "d-err" if st == "error" else "d-off"
        ag = _ago(svc.get("last_run"))
        mini += f'<div class="msvc"><div class="msvc-top"><span class="dot {dc}"></span><span class="msvc-nm">{friendly}</span></div><div class="msvc-ago">{ag}</div></div>'

    try:
        _ct_st = _read_json(SYSTEM_STATE_PATH, {}).get("console_tunnel", {}).get("status", "")
    except Exception:
        _ct_st = ""
    _ct_dc = "d-ok" if _ct_st == "running" else "d-off"
    _ct_ag = "Active" if _ct_st == "running" else "Idle"
    mini  += (f'<div class="msvc"><div class="msvc-top"><span class="dot {_ct_dc}"></span>'
              f'<span class="msvc-nm">Console Tunnel</span></div>'
              f'<div class="msvc-ago">{_ct_ag}</div></div>')

    try:
        import time as _mt
        _caf     = _read_json(BASE / "state" / "caffeinate_state.json", {})
        _caf_act = _caf.get("active", False)
        _caf_rem = 0
        if _caf_act:
            _caf_elapsed = _mt.time() - _caf.get("start_epoch", 0)
            _caf_total   = _caf.get("minutes", 0) * 60
            if _caf_elapsed >= _caf_total:
                _caf_act = False
            else:
                _caf_rem = max(1, int((_caf_total - _caf_elapsed) // 60))
    except Exception:
        _caf_act, _caf_rem = False, 0
    _caf_dc = "d-ok" if _caf_act else "d-off"
    _caf_ag = f"{_caf_rem}m" if _caf_act else "Idle"
    mini  += (f'<div class="msvc"><div class="msvc-top"><span class="dot {_caf_dc}"></span>'
              f'<span class="msvc-nm">&#x2615; Caffeinate</span></div>'
              f'<div class="msvc-ago">{_caf_ag}</div></div>')

    try:
        _lp_ew   = _read_json(BASE / 'state' / 'ewelink_state.json', {})
        _lp_ew_ws = _lp_ew.get('ws_ok', False)
        _lp_ew_lk = any(
            d.get('params', {}).get('water') == 1
            for d in _lp_ew.get('devices', {}).values()
        )
    except Exception:
        _lp_ew_ws, _lp_ew_lk = False, False
    _lp_ew_dc  = 'd-ok' if _lp_ew_ws else 'd-off'
    _lp_ew_ag  = '&#9888; LEAK' if _lp_ew_lk else ('Connected' if _lp_ew_ws else 'Down')
    mini  += (f'<div class="msvc"><div class="msvc-top"><span class="dot {_lp_ew_dc}"></span>'
              f'<span class="msvc-nm">EWeLink</span></div>'
              f'<div class="msvc-ago">{_lp_ew_ag}</div></div>')

    err_html = f'<div class="lerr">{error}</div>' if error else ""

    if step == "login":
        form = f"""{err_html}
        <div class="lft">Sign In</div>
        <div class="lfs">MYAPP Family Console &middot; Local network only</div>
        <form method="post" action="/login">
          <div class="lfl">Username / Apple ID</div>
          <input class="lin" name="username" type="text" autocomplete="username" autofocus value="{username}">
          <div class="lfl" style="margin-top:.75rem">Password</div>
          <input class="lin" name="password" type="password" autocomplete="current-password">
          <button class="lbtn" type="submit">Sign In &rarr;</button>
        </form>
        <a href="/login/forgot" class="llnk">Forgot password?</a>"""
    elif step == "forgot_request":
        form = f"""{err_html}
        <div class="lft">Reset Password</div>
        <div class="lfs">Enter your Apple ID to receive a PIN</div>
        <form method="post" action="/login/forgot">
          <div class="lfl">Username / Apple ID</div>
          <input class="lin" name="username" type="text" autofocus value="{username}">
          <button class="lbtn" type="submit">Send Reset PIN</button>
        </form>
        <a href="/login" class="llnk">&larr; Back to login</a>"""
    elif step == "forgot_verify":
        form = f"""{err_html}
        <div class="lft">Enter PIN</div>
        <div class="lfs">Check your iMessage for the 6-digit PIN</div>
        <form method="post" action="/login/forgot/verify">
          <input type="hidden" name="username" value="{username}">
          <div class="lfl">6-digit PIN</div>
          <input class="lin lin-pin" name="pin" type="text" inputmode="numeric" maxlength="6" autofocus placeholder="000000">
          <button class="lbtn" type="submit">Verify PIN</button>
        </form>
        <a href="/login" class="llnk">&larr; Back to login</a>"""
    else:
        form = f"""{err_html}
        <div class="lft">Set New Password</div>
        <div class="lfs">Choose a strong password</div>
        <form method="post" action="/login/forgot/reset">
          <input type="hidden" name="username" value="{username}">
          <input type="hidden" name="token" value="{token}">
          <div class="lfl">New Password</div>
          <input class="lin" name="password" type="password" autofocus>
          <div class="lfl" style="margin-top:.75rem">Confirm Password</div>
          <input class="lin" name="confirm" type="password">
          <button class="lbtn" type="submit" style="margin-top:1rem">Set Password</button>
        </form>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MYAPP</title>
<style>{CSS}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{min-height:100vh;display:grid;grid-template-columns:1fr 360px}}
.left{{padding:2.25rem 2rem;display:flex;flex-direction:column;gap:1.5rem;overflow-y:auto}}
.right{{background:rgba(10,11,15,.93);border-left:1px solid var(--cb);padding:2.25rem 2rem;display:flex;flex-direction:column;justify-content:center;backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px)}}
.brand{{display:flex;align-items:center;gap:.75rem}}
.b-ico{{font-size:2rem}}
.brand h1{{font-size:1.6rem;font-weight:700;background:linear-gradient(135deg,#fff,#555);-webkit-background-clip:text;-webkit-text-fill-color:transparent}}
.brand p{{font-size:.7rem;color:var(--t3);margin-top:1px}}
.hcard{{background:var(--card);border:1px solid var(--cb);border-radius:var(--r);padding:.875rem 1.1rem}}
.h-score{{font-size:2.25rem;font-weight:800;color:{grade_col};line-height:1}}
.h-lbl{{font-size:.75rem;color:{grade_col};font-weight:600;margin-top:.15rem}}
.h-sub{{font-size:.65rem;color:var(--t3);margin-top:.1rem}}
.mgrid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:.4rem;margin-top:.75rem}}
.msvc{{background:rgba(255,255,255,.03);border:1px solid var(--cb);border-radius:7px;padding:.4rem .5rem}}
.msvc-top{{display:flex;align-items:center;gap:.35rem;margin-bottom:1px}}
.msvc-nm{{font-size:.68rem;font-weight:500;color:var(--text);overflow:hidden;white-space:nowrap;text-overflow:ellipsis}}
.msvc-ago{{font-size:.62rem;color:var(--t3)}}
.shop{{display:flex;align-items:center;gap:.75rem;padding:.75rem .875rem;background:rgba(34,197,94,.06);border:1px solid rgba(34,197,94,.15);border-radius:var(--r);text-decoration:none;color:var(--text);transition:all .15s}}
.shop:hover{{border-color:rgba(34,197,94,.35);transform:translateY(-1px)}}
.shop-ico{{font-size:1.5rem}}
.shop-t h3{{font-size:.85rem;font-weight:600}}
.shop-t p{{font-size:.7rem;color:#4ade80;margin-top:1px}}
.lft{{font-size:1.2rem;font-weight:700;margin-bottom:.2rem}}
.lfs{{font-size:.75rem;color:var(--t2);margin-bottom:1.4rem}}
.lfl{{font-size:.7rem;color:var(--t2);margin-bottom:.3rem;font-weight:500}}
.lin{{width:100%;background:rgba(255,255,255,.07);border:1px solid var(--cb);border-radius:9px;color:var(--text);font-size:.9rem;padding:.6rem .75rem;outline:none;transition:border-color .15s;display:block}}
.lin:focus{{border-color:var(--acc);box-shadow:0 0 0 3px rgba(74,124,247,.1)}}
.lin::placeholder{{color:var(--t3)}}
.lin-pin{{font-size:1.5rem;text-align:center;letter-spacing:.4em;font-family:'SF Mono',monospace}}
.lbtn{{width:100%;border:none;border-radius:9px;padding:.7rem;font-size:.875rem;font-weight:600;cursor:pointer;background:var(--acc);color:#fff;margin-top:.875rem;display:block;transition:all .15s}}
.lbtn:hover{{background:var(--acch);transform:translateY(-1px)}}
.lerr{{background:rgba(239,68,68,.08);border:1px solid rgba(239,68,68,.25);color:#f87171;border-radius:8px;font-size:.75rem;padding:.5rem .75rem;margin-bottom:.875rem}}
.llnk{{display:block;text-align:center;font-size:.72rem;color:var(--t3);text-decoration:none;margin-top:.75rem;transition:color .15s}}
.llnk:hover{{color:var(--t2)}}
@media(max-width:700px){{body{{grid-template-columns:1fr;grid-template-rows:auto auto}}.left{{padding:1.25rem}}.right{{padding:1.5rem}}}}
</style>
</head>
<body class="{bg_cls}" style="{bg_sty}">
<div class="left">
  <div class="brand"><img src="/static/logo.png?v={int(__import__('time').time())//86400}" style="width:120px;height:120px;border-radius:14px;object-fit:cover"><div><h1>MYAPP</h1><p>Home automation &middot; Family family</p></div></div>
  <div class="hcard">
    <div style="display:flex;align-items:flex-start;justify-content:space-between;margin-bottom:.625rem">
      <div><div class="h-score">{health["score"]}%</div><div class="h-lbl">{health["label"]}</div><div class="h-sub">System health &middot; rolling average</div></div>
    </div>
    <div class="mgrid">{mini}</div>
  </div>
</div>
<div class="right">{form}</div>
</body>
</html>"""

def _setup_page(error="") -> str:
    err = f'<div style="background:rgba(239,68,68,.08);border:1px solid rgba(239,68,68,.25);color:#f87171;border-radius:8px;font-size:.78rem;padding:.5rem .75rem;margin-bottom:.875rem">{error}</div>' if error else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MYAPP Setup</title>
<style>{CSS}
body{{display:flex;align-items:center;justify-content:center;min-height:100vh;padding:2rem}}
.box{{background:var(--card);border:1px solid var(--cb);border-radius:var(--r);padding:2rem;max-width:460px;width:100%}}
h1{{font-size:1.1rem;font-weight:700;margin-bottom:.25rem}}
p{{font-size:.78rem;color:var(--t2);margin-bottom:1.5rem}}
.fl{{font-size:.72rem;color:var(--t2);margin-bottom:.3rem;font-weight:500;margin-top:.75rem}}
.fi{{width:100%;background:rgba(255,255,255,.07);border:1px solid var(--cb);border-radius:8px;color:var(--text);font-size:.85rem;padding:.5rem .7rem;outline:none;transition:border-color .15s}}
.fi:focus{{border-color:var(--acc);box-shadow:0 0 0 3px rgba(74,124,247,.1)}}
.sub{{width:100%;border:none;border-radius:8px;padding:.65rem;font-size:.875rem;font-weight:600;cursor:pointer;background:var(--acc);color:#fff;margin-top:1.25rem}}
.sub:hover{{background:var(--acch)}}
.hint{{font-size:.7rem;color:var(--t3);margin-top:.375rem}}
</style></head>
<body>
<div class="box">
  <h1>🦍 MYAPP Console Setup</h1>
  <p>First-run setup. Set passwords for all three accounts. Usernames are Apple IDs.</p>
  {err}
  <form method="post" action="/setup">
    <div class="fl">Admin Apple ID (username)</div>
    <input class="fi" name="admin_user" type="text" required>
    <div class="fl">Admin Password</div>
    <input class="fi" name="admin_pw" type="password" required minlength="8">
    <div style="border-top:1px solid var(--cb);margin:1.25rem 0"></div>
    <div class="fl">Adult2 Apple ID (username)</div>
    <input class="fi" name="adult2_user" type="text" placeholder="adult2@example.com" required>
    <div class="fl">Adult2 Password</div>
    <input class="fi" name="adult2_pw" type="password" required minlength="6">
    <div style="border-top:1px solid var(--cb);margin:1.25rem 0"></div>
    <div class="fl">Child1 Apple ID (username)</div>
    <input class="fi" name="child1_user" type="text" placeholder="child1@example.com" required>
    <div class="fl">Child1 Password</div>
    <input class="fi" name="child1_pw" type="password" required minlength="6">
    <button class="sub" type="submit">Complete Setup &rarr;</button>
    <div class="hint">Admin account always has full admin access regardless of RBAC settings.</div>
  </form>
</div>
</body></html>"""

_SECRET = _get_secret()
app = FastAPI(docs_url=None, redoc_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=_SECRET,
    session_cookie="myapp2_session",
    max_age=SESSION_HOURS * 3600,
    https_only=False,
    same_site="strict",
)
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
app.mount("/cmdb", StaticFiles(directory=str(Path.home() / "Automations-v2/cmdb/compiled/html"), html=True), name="cmdb")

_CONSOLE_AWAKE_SECS     = 5 * 60 + 60
_CONSOLE_AWAKE_DEBOUNCE = 60
_console_awake_lock = threading.Lock()
_console_awake_proc = None
_console_awake_last: float = 0.0

_LIVE_STATES_TTL   = 30
_live_states_cache: dict  = {}
_live_states_ts:    float = 0.0
_live_states_lock         = threading.Lock()

def _console_keep_awake_reset() -> None:
    """Kill any running hold and start a fresh one.
    Debounced: silently skips if called within _CONSOLE_AWAKE_DEBOUNCE seconds
    of the last successful reset -- eliminates burst subprocess spawning.
    Safe to call from any thread or the thread-pool executor; never raises."""
    import time as _t
    global _console_awake_proc, _console_awake_last
    try:
        now = _t.monotonic()
        with _console_awake_lock:
            if now - _console_awake_last < _CONSOLE_AWAKE_DEBOUNCE:
                return
            _console_awake_last = now
            if _console_awake_proc is not None and _console_awake_proc.poll() is None:
                _console_awake_proc.terminate()
            proc = subprocess.Popen(
                ["/usr/bin/caffeinate", "-s", "-t", str(_CONSOLE_AWAKE_SECS)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _console_awake_proc = proc
        threading.Thread(target=proc.wait, daemon=True).start()
    except Exception:
        pass

_cached_live_states_lock = threading.Lock()

def _cached_live_states(ctl) -> dict:
    """Return live_states() from a 12-second in-process cache.
    Safe to call from any thread or executor. First caller after TTL expiry
    fetches fresh (serialised); all others in the same window return instantly."""
    import time as _t
    global _live_states_cache, _live_states_ts
    if ctl is None:
        return {}
    now = _t.monotonic()
    with _live_states_lock:
        if now - _live_states_ts < _LIVE_STATES_TTL:
            return _live_states_cache
    with _cached_live_states_lock:
        with _live_states_lock:
            if _t.monotonic() - _live_states_ts < _LIVE_STATES_TTL:
                return _live_states_cache
        fresh = ctl.ServiceControl().live_states()
        with _live_states_lock:
            _live_states_cache = fresh
            _live_states_ts    = _t.monotonic()
        return fresh


def _live_states_warmer() -> None:
    import time as _t
    _t.sleep(10)
    while True:
        try:
            mod = _control_module()
            if mod:
                _cached_live_states(mod)
        except Exception:
            pass
        _t.sleep(_LIVE_STATES_TTL - 2)

_warmer_thread = threading.Thread(target=_live_states_warmer, daemon=True, name="live-states-warmer")
_warmer_thread.start()

@app.middleware("http")
async def _console_keep_awake_middleware(request: Request, call_next):
    path = request.url.path
    _SKIP = {"/login", "/login/forgot", "/login/forgot/verify", "/mobile",
             "/login/forgot/reset", "/setup", "/logout"}
    if not path.startswith("/static") and path not in _SKIP:
        if request.cookies.get("myapp2_session"):
            asyncio.get_running_loop().run_in_executor(None, _console_keep_awake_reset)
    return await call_next(request)


os.environ.setdefault("MYAPP_BASE", str(BASE))
for _p in (str(BASE), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import family_events as _family_events
_family_events.register(app, check=_check, user_access=_user_access, base=_base)
import sports_ui as _sports_ui
_sports_ui.register(app, _base, _check, _user_access, _load_contacts, _save_contacts,
                    _is_admin)

import family_files_ui as _family_files_ui
_family_files_ui.register(app, check=_check, is_admin=_is_admin)

import messaging as _messaging
_messaging.register(app, check=_check, user_access=_user_access, base=_base)
import webadmin2.usage_ui as _usage_ui
_usage_ui.register(app, check=_check, base=_base)

try:
    import contacts_console as _contacts_console
    _contacts_console.register(app, check=_check, user_access=_user_access, base=_base, is_admin=_is_admin)
except Exception as _ex:
    print(f"[contacts_console] not loaded, the old /contacts page stays: {_ex}", file=sys.stderr)

import system as _system
import nas_ui as _nas_ui
_system.register(app, check=_check, user_access=_user_access, base=_base, is_admin=_is_admin)
try:
    from webadmin2 import credentials_ui as _creds_ui
    _creds_ui.register(app, check=_check, user_access=_user_access, base=_base, is_admin=_is_admin)
except Exception as _e:
    import logging as _log
    _log.getLogger("uvicorn").warning(f"[credentials_ui] not loaded: {_e}")


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    u = _session_user(request)
    return RedirectResponse("/dashboard" if u else "/login")

@app.get("/setup", response_class=HTMLResponse)
async def setup_get(request: Request):
    if not _setup_allowed():
        return RedirectResponse("/login")
    return HTMLResponse(_setup_page())

@app.post("/setup", response_class=HTMLResponse)
async def setup_post(request: Request,
                     admin_user: str = Form(""), admin_pw: str = Form(""),
                     adult2_user:  str = Form(""), adult2_pw:  str = Form(""),
                     child1_user:  str = Form(""), child1_pw:  str = Form("")):
    if not _setup_allowed():
        return RedirectResponse("/login", status_code=303)
    for f in [admin_user, admin_pw, adult2_user, adult2_pw, child1_user, child1_pw]:
        if not f.strip():
            return HTMLResponse(_setup_page("All fields are required."))
    users = {
        admin_user.strip().lower(): {"hash": _hash_pw(admin_pw), "role": "admin", "display": "Admin", "must_change": False},
        adult2_user.strip().lower():  {"hash": _hash_pw(adult2_pw),  "role": "adult2",  "display": "Adult2",  "must_change": False},
        child1_user.strip().lower():  {"hash": _hash_pw(child1_pw),  "role": "child1",  "display": "Child1",  "must_change": False},
    }
    _save_users(users)
    return RedirectResponse("/login", status_code=303)



@app.get("/mobile", response_class=HTMLResponse)
async def mobile_view(request: Request):
    """Read-only mobile dashboard — mirrors pre-login health grid. No auth required."""
    settings = _load_settings()
    bg_cls, bg_sty = _bg_style("auth", settings)
    _ctl = _control_module()
    try:
        _live = await asyncio.get_running_loop().run_in_executor(
            None, lambda: _cached_live_states(_ctl))
    except Exception:
        _live = {}
    health     = _compute_health(_live)
    grade_col  = _grade_color(health["grade"])
    sys_state  = _read_json(SYSTEM_STATE_PATH, {"services": {}})
    svcs       = sys_state.get("services", {})
    import datetime, time as _time
    now_str = datetime.datetime.now().strftime("%H:%M")
    ts      = int(_time.time()) // 86400

    cards = ""
    for key, friendly, _ in SERVICES:
        svc  = svcs.get(key, {})
        st   = svc.get("status", "unknown")
        code = CONTROL_CODES.get(key)
        if code:
            _lv_cls = _live_view(_live.get(code))["cls"]
            if _lv_cls == "b-err":   dc = "d-err"
            elif _lv_cls == "b-ok":  dc = "d-ok"
            else: dc = "d-ok" if st == "ok" else "d-err" if st == "error" else "d-off"
        else:
            dc = "d-ok" if st == "ok" else "d-err" if st == "error" else "d-off"
        ag = _ago(svc.get("last_run"))
        cards += (
            f'<div class="mc">'
            f'<div class="mt"><span class="dot {dc}"></span>'
            f'<span class="mn">{friendly}</span></div>'
            f'<div class="ma">{ag}</div></div>'
        )

    try:
        _ct_st = _read_json(SYSTEM_STATE_PATH, {}).get("console_tunnel", {}).get("status", "")
    except Exception:
        _ct_st = ""
    _ct_dc = "d-ok" if _ct_st == "running" else "d-off"
    _ct_ag = "Active" if _ct_st == "running" else "Idle"
    cards += (
        f'<div class="mc">'
        f'<div class="mt"><span class="dot {_ct_dc}"></span>'
        f'<span class="mn">Console Tunnel</span></div>'
        f'<div class="ma">{_ct_ag}</div></div>'
    )

    try:
        import time as _mt
        _caf     = _read_json(BASE / "state" / "caffeinate_state.json", {})
        _caf_act = _caf.get("active", False)
        _caf_rem = 0
        if _caf_act:
            _caf_elapsed = _mt.time() - _caf.get("start_epoch", 0)
            _caf_total   = _caf.get("minutes", 0) * 60
            if _caf_elapsed >= _caf_total:
                _caf_act = False
            else:
                _caf_rem = max(1, int((_caf_total - _caf_elapsed) // 60))
    except Exception:
        _caf_act, _caf_rem = False, 0
    _caf_dc = "d-ok" if _caf_act else "d-off"
    _caf_ag = f"{_caf_rem}m" if _caf_act else "Idle"
    cards += (
        f'<div class="mc">'
        f'<div class="mt"><span class="dot {_caf_dc}"></span>'
        f'<span class="mn">&#x2615; Caffeinate</span></div>'
        f'<div class="ma">{_caf_ag}</div></div>'
    )

    try:
        _mb_ew    = _read_json(BASE / 'state' / 'ewelink_state.json', {})
        _mb_ew_ws = _mb_ew.get('ws_ok', False)
        _mb_ew_lk = any(
            d.get('params', {}).get('water') == 1
            for d in _mb_ew.get('devices', {}).values()
        )
    except Exception:
        _mb_ew_ws, _mb_ew_lk = False, False
    _mb_ew_dc = 'd-ok' if _mb_ew_ws else 'd-off'
    _mb_ew_ag = '&#9888; LEAK' if _mb_ew_lk else ('Connected' if _mb_ew_ws else 'Down')
    cards += (
        f'<div class="mc">'
        f'<div class="mt"><span class="dot {_mb_ew_dc}"></span>'
        f'<span class="mn">EWeLink</span></div>'
        f'<div class="ma">{_mb_ew_ag}</div></div>'
    )

    CSS = f"""
:root{{--bg:#0a0b0f;--card:rgba(13,15,20,0.92);--cb:rgba(255,255,255,0.07);
--text:#e2e4e9;--t2:#9ca3af;--t3:#4b5563;--acc:#4a7cf7;--r:10px}}
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{height:100%}}
body{{background:var(--bg);color:var(--text);
font-family:-apple-system,BlinkMacSystemFont,'SF Pro Display',system-ui,sans-serif;
min-height:100vh;background-size:cover;background-position:center;
padding:env(safe-area-inset-top,0) env(safe-area-inset-right,0)
        env(safe-area-inset-bottom,0) env(safe-area-inset-left,0)}}
.ov{{min-height:100vh;background:rgba(8,9,14,.82);padding:.875rem}}
.hcard{{background:var(--card);border:1px solid var(--cb);border-radius:var(--r);
padding:.65rem .8rem;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);
margin-bottom:.55rem}}
.hs{{font-size:2rem;font-weight:800;color:{grade_col};line-height:1}}
.hl{{font-size:.7rem;color:{grade_col};font-weight:600;margin-top:.1rem}}
.hb{{font-size:.58rem;color:var(--t3);margin-top:.05rem}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:.3rem;margin-top:.55rem}}
.mc{{background:rgba(255,255,255,.03);border:1px solid var(--cb);
border-radius:7px;padding:.32rem .42rem}}
.mt{{display:flex;align-items:center;gap:.28rem;margin-bottom:1px}}
.mn{{font-size:.63rem;font-weight:500;color:var(--text);
overflow:hidden;white-space:nowrap;text-overflow:ellipsis}}
.ma{{font-size:.57rem;color:var(--t3)}}
.dot{{width:6px;height:6px;border-radius:50%;display:inline-block;flex-shrink:0}}
.d-ok{{background:#22c55e;box-shadow:0 0 4px rgba(34,197,94,.6)}}
.d-err{{background:#ef4444;box-shadow:0 0 4px rgba(239,68,68,.6)}}
.d-warn{{background:#f59e0b;box-shadow:0 0 4px rgba(245,158,11,.6)}}
.d-off{{background:#374151}}
.foot{{text-align:center;font-size:.57rem;color:var(--t3);
margin-top:.7rem;padding-bottom:.5rem}}
.foot a{{color:var(--acc);text-decoration:none}}
"""

    return HTMLResponse(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>MYAPP</title>
<style>{CSS}</style>
</head>
<body class="{bg_cls}" style="{bg_sty}">
<div class="ov">
  <div class="hcard" style="display:flex;align-items:center;gap:.7rem">
    <img src="/static/logo.png?v={ts}" alt="MYAPP" style="width:46px;height:46px;border-radius:9px;object-fit:cover;flex-shrink:0">
    <div>
      <div class="hs">{health["score"]}%</div>
      <div class="hl">{health["label"]}</div>
      <div class="hb">System health &middot; rolling average</div>
    </div>
  </div>
  <div class="grid">{cards}</div>
  <div class="foot">Updated {now_str} &middot; auto-refresh 30 s</div>
</div>
<script>setTimeout(()=>location.reload(),30000)</script>
</body>
</html>""")

@app.get("/login", response_class=HTMLResponse)
async def login_get(request: Request):
    if not _load_users() and _setup_allowed():
        return RedirectResponse("/setup")
    if _session_user(request):
        return RedirectResponse("/dashboard")
    _ctl = _control_module()
    _live = await asyncio.get_running_loop().run_in_executor(
        None, lambda: _cached_live_states(_ctl))
    return HTMLResponse(_login_page(_live=_live))

LOGIN_MAX_FAILS    = 5
LOGIN_IP_MAX_FAILS = 20
LOGIN_WINDOW_SEC   = 15 * 60
_login_fails: dict = {}

def _login_client_ip(request: Request) -> str:
    return (request.headers.get("cf-connecting-ip")
            or (request.client.host if request.client else "?")).strip()

def _login_recent(key: str) -> list:
    import time as _t
    now = _t.time()
    lst = [x for x in _login_fails.get(key, []) if now - x < LOGIN_WINDOW_SEC]
    if lst:
        _login_fails[key] = lst
    else:
        _login_fails.pop(key, None)
    return lst

def _login_locked_secs(uname: str, ip: str) -> int:
    """Seconds left on a lock for this username or IP; 0 if not locked."""
    import time as _t
    now = _t.time()
    for key, limit in ((f"u:{uname}", LOGIN_MAX_FAILS), (f"i:{ip}", LOGIN_IP_MAX_FAILS)):
        lst = _login_recent(key)
        if len(lst) >= limit:
            return max(1, int(LOGIN_WINDOW_SEC - (now - lst[len(lst) - limit])))
    return 0

def _login_record_fail(uname: str, ip: str) -> None:
    import time as _t
    now = _t.time()
    if len(_login_fails) > 5000:
        for k in list(_login_fails):
            _login_recent(k)
    for key in (f"u:{uname[:200]}", f"i:{ip[:100]}"):
        _login_fails.setdefault(key, []).append(now)

@app.post("/login", response_class=HTMLResponse)
async def login_post(request: Request,
                     username: str = Form(""),
                     password: str = Form("")):
    users = _load_users()
    uname = username.strip().lower()
    user = users.get(uname)
    _ip   = _login_client_ip(request)
    _wait = _login_locked_secs(uname, _ip)
    if _wait:
        return HTMLResponse(_login_page(
            error=f"Too many failed sign-ins. Try again in {(_wait + 59) // 60} min.", username=username))
    if not user or not _verify_pw(password, user["hash"]):
        _login_record_fail(uname, _ip)
        return HTMLResponse(_login_page(error="Incorrect username or password.", username=username))
    _login_fails.pop(f"u:{uname}", None)
    if not user["hash"].startswith("scrypt:"):
        users[uname]["hash"] = _hash_pw(password)
        _save_users(users)
    request.session["user"] = {
        "username": uname,
        "role":     user["role"],
        "display":  user.get("display", user["role"].title()),
        "expires_at": (datetime.now() + timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds"),
    }
    return RedirectResponse("/dashboard", status_code=303)

@app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login")

@app.get("/login/forgot", response_class=HTMLResponse)
async def forgot_get():
    return HTMLResponse(_login_page(step="forgot_request"))

@app.post("/login/forgot", response_class=HTMLResponse)
async def forgot_post(username: str = Form("")):
    users = _load_users()
    uname = username.strip().lower()
    user  = users.get(uname)
    if not user:
        return HTMLResponse(_login_page(step="forgot_verify", username=uname,
                                        error="If that username exists, a PIN has been sent."))
    pin = str(100000 + int(secrets.token_hex(3), 16) % 900000)
    resets = _read_json(RESETS_PATH, {})
    resets[uname] = {
        "pin": pin,
        "expires": (datetime.now() + timedelta(minutes=15)).isoformat(timespec="seconds"),
        "token": None,
    }
    _write_json(RESETS_PATH, resets)
    _send_imessage(uname, f"MYAPP password reset PIN: {pin}\nValid for 15 minutes. Do not share.")
    return HTMLResponse(_login_page(step="forgot_verify", username=uname))

RESET_MAX_ATTEMPTS = 5

@app.post("/login/forgot/verify", response_class=HTMLResponse)
async def forgot_verify(username: str = Form(""), pin: str = Form("")):
    resets = _read_json(RESETS_PATH, {})
    uname  = username.strip().lower()
    rec    = resets.get(uname, {})
    if not rec:
        return HTMLResponse(_login_page(step="forgot_request", error="Reset session expired. Try again."))
    if datetime.fromisoformat(rec["expires"]) < datetime.now():
        return HTMLResponse(_login_page(step="forgot_request", error="PIN expired. Request a new one."))
    if pin.strip() != rec.get("pin"):
        tries = int(rec.get("attempts", 0)) + 1
        if tries >= RESET_MAX_ATTEMPTS:
            del resets[uname]
            _write_json(RESETS_PATH, resets)
            return HTMLResponse(_login_page(step="forgot_request",
                                            error="Too many incorrect PINs. Request a new PIN."))
        resets[uname]["attempts"] = tries
        _write_json(RESETS_PATH, resets)
        left = RESET_MAX_ATTEMPTS - tries
        return HTMLResponse(_login_page(step="forgot_verify", username=uname,
                                        error=f"Incorrect PIN. {left} attempt{'s' if left != 1 else ''} left."))
    token = secrets.token_hex(16)
    resets[uname]["token"] = token
    resets[uname]["pin"]   = None
    _write_json(RESETS_PATH, resets)
    return HTMLResponse(_login_page(step="forgot_reset", username=uname, token=token))

@app.post("/login/forgot/reset", response_class=HTMLResponse)
async def forgot_reset(username: str = Form(""), token: str = Form(""),
                        password: str = Form(""), confirm: str = Form("")):
    resets = _read_json(RESETS_PATH, {})
    uname  = username.strip().lower()
    rec    = resets.get(uname, {})
    if not rec or rec.get("token") != token:
        return HTMLResponse(_login_page(step="forgot_request", error="Reset session invalid. Try again."))
    if password != confirm:
        return HTMLResponse(_login_page(step="forgot_reset", username=uname, token=token, error="Passwords do not match."))
    if len(password) < 6:
        return HTMLResponse(_login_page(step="forgot_reset", username=uname, token=token, error="Password too short (min 6 chars)."))
    users = _load_users()
    if uname not in users:
        return RedirectResponse("/login")
    users[uname]["hash"] = _hash_pw(password)
    _save_users(users)
    del resets[uname]
    _write_json(RESETS_PATH, resets)
    return RedirectResponse("/login", status_code=303)


@app.get("/api/status")
async def api_status(request: Request):
    user = _check(request, "dashboard")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    sys_state = _read_json(SYSTEM_STATE_PATH, {"services": {}})
    services  = sys_state.get("services", {})
    result = []
    for key, friendly, _ in SERVICES:
        svc = services.get(key, {})
        st  = svc.get("status", "unknown")
        err = (svc.get("last_error") or "")[:80]
        result.append({"key": key, "name": friendly, "status": st,
                        "ago": _ago(svc.get("last_run")),
                        "error": err if st != "ok" else ""})
    result.sort(key=lambda x: (x["status"] != "error", x["key"]))
    health = _compute_health()
    return JSONResponse({"services": result, "health": health})


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    user = _check(request, "dashboard")
    if not user:            return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    import html as _h

    _ctl_early = _control_module()
    try:
        live = await asyncio.get_running_loop().run_in_executor(
            None, lambda: _cached_live_states(_ctl_early))
    except Exception:
        live = {}

    sys_state  = _read_json(SYSTEM_STATE_PATH, {"services": {}})
    svcs       = sys_state.get("services", {})
    health     = _compute_health(live)
    gc         = _grade_color(health["grade"])
    grp_scores = {g["name"]: g["score"] for g in health.get("groups", [])}

    show_ctl = False
    ctl      = None
    if _is_admin(user):
        ctl      = _control_module()
        show_ctl = ctl is not None

    def _sc(s):
        return "#22c55e" if s >= 90 else "#f59e0b" if s >= 75 else "#ef4444"

    def _card_state(key):
        svc     = svcs.get(key, {})
        st      = svc.get("status", "---")
        err     = (svc.get("last_error") or "")
        has_err = bool(err)
        ago     = _ago(svc.get("last_run", ""))
        code    = CONTROL_CODES.get(key)
        if code and _live_view(live.get(code))["cls"] == "b-err":
            dc = "d-err"
        elif st == "ok" and not has_err: dc = "d-ok"
        elif st == "error":              dc = "d-err"
        elif st == "warn" or has_err:    dc = "d-warn"
        else:                            dc = "d-off"
        return err, ago, dc

    group_cols = ""
    for g in SERVICE_GROUPS:
        gname  = g["name"]
        gscore = grp_scores.get(gname, 100)
        gcol   = _sc(gscore)

        grp_head = (
            '<div style="background:var(--card);border:1px solid var(--cb);border-radius:var(--r);'
            'padding:.55rem .75rem;display:flex;align-items:center;justify-content:space-between;margin-bottom:.3rem">'
            f'<span style="font-size:.67rem;font-weight:700;letter-spacing:.05em;color:var(--t2)">{gname.upper()}</span>'
            f'<span style="font-size:.95rem;font-weight:800;color:{gcol}">{gscore}%</span>'
            '</div>'
        )

        cards = ""
        for key, friendly, _w in g["services"]:
            err, ago, dc = _card_state(key)
            tip = _h.escape(err[:120]) if err else ""

            live_pill = ""
            if show_ctl:
                code = CONTROL_CODES.get(key)
                if code:
                    lv      = _live_view(live.get(code))
                    lv_cls  = lv["cls"]
                    lv_tip  = _h.escape(lv["title"])
                    lv_txt  = _h.escape(lv["text"])
                    live_pill = (
                        f'<span class="bdg {lv_cls}" data-livekey="{key}" '
                        f'style="font-size:.6rem;padding:.1rem .55rem;flex-shrink:0" '
                        f'title="{lv_tip}">{lv_txt}</span>'
                    )

            ctl_html = _ctl_div(key, friendly, ctl) if show_ctl else ""

            no_err_span = '<span style="color:var(--t3)">No error recorded</span>'
            err_line = (
                '<div style="font-size:.68rem;color:var(--err);margin-bottom:.3rem;word-break:break-all">'
                + (_h.escape(err[:140]) if err else no_err_span)
                + '</div>'
            )

            fn = _h.escape(friendly)
            cards += (
                f'<div class="svc-card" id="sc-{key}" data-tooltip="{tip}" data-cid="{key}" onclick="toggleCard(event)">'
                f'<div class="svc-main">'
                f'<span class="dot {dc}"></span>'
                f'<span class="svc-name" title="{fn}">{fn}</span>'
                f'<div class="svc-sub">{live_pill}<span class="svc-ago">{ago}</span></div>'
                f'</div>'
                f'<div class="svc-expand" id="sx-{key}" style="display:none;padding:.4rem .65rem .5rem;'
                f'border-top:1px solid var(--cb)">{err_line}{ctl_html}</div>'
                f'</div>'
            )

        group_cols += f'<div class="grp-col">{grp_head}{cards}</div>'

    try:
        _bpath = BASE / "state" / "f1_broadcast_state.json"
        _ps = json.loads(_bpath.read_text(encoding="utf-8")).get("plist_status", {}) if _bpath.exists() else {}
    except Exception:
        _ps = {}
    _f1_on   = _ps.get("active", False)
    _f1_dot  = "d-ok"   if _f1_on else "d-off"
    _f1_cls  = "b-info" if _f1_on else "b-muted"
    _f1_pill = "Active" if _f1_on else "Standby"
    _f1_sub  = (
        _h.escape("Round %s · %s fires" % (_ps.get("round", "?"), _ps.get("fire_count", "?")))
        if _f1_on else "No race weekend"
    )
    _f1_dtl = (
        _h.escape(_ps.get("next_fire_label", "") or "All elapsed")
        if _f1_on else "Plist unloaded"
    )
    _mon_head = (
        '<div style="background:var(--card);border:1px solid var(--cb);border-radius:var(--r);'
        'padding:.55rem .75rem;display:flex;align-items:center;'
        'justify-content:space-between;margin-bottom:.3rem">'
        '<span style="font-size:.67rem;font-weight:700;letter-spacing:.05em;color:var(--t2)">MONITOR</span>'
        '<span style="font-size:.67rem;color:var(--t3)">info only</span></div>'
    )
    _f1_card = (
        f'<div class="svc-card" id="sc-mon-f1" data-cid="mon-f1" onclick="toggleCard(event)">'
        f'<div class="svc-main">'
        f'<span class="dot {_f1_dot}"></span>'
        f'<span class="svc-name">F1 Broadcast</span>'
        f'<div class="svc-sub">'
        f'<span class="bdg {_f1_cls}" style="font-size:.6rem;padding:.1rem .55rem">{_f1_pill}</span>'
        f'<span class="svc-ago">{_f1_sub}</span></div></div>'
        f'<div class="svc-expand" id="sx-mon-f1" style="display:none;'
        f'padding:.4rem .65rem .5rem;border-top:1px solid var(--cb)">'
        f'<div style="font-size:.68rem;color:var(--t2)">{_f1_dtl}</div></div></div>'
    )
    try:
        _ss_path = BASE / "state" / "system_state.json"
        _ct_state = json.loads(_ss_path.read_text(encoding="utf-8")).get("console_tunnel", {}) if _ss_path.exists() else {}
    except Exception:
        _ct_state = {}
    _ct_running   = _ct_state.get("status") == "running"
    _ct_dot_cls   = "d-ct"                     if _ct_running else "d-off"
    _ct_pill      = "Active"                   if _ct_running else "Idle"
    _ct_bdg_cls   = "b-info"                   if _ct_running else "b-muted"
    _ct_status    = "console.example.com is live"  if _ct_running else "console.example.com is offline"
    _ct_btn = (
        '<button class="btn btn-sm" style="font-size:.65rem;padding:.2rem .55rem;margin-top:.35rem" '
        'data-name="Console Tunnel" onclick="event.stopPropagation();svcCtl(\'console_tunnel\',\'k\',this)">Kill</button>'
        if _ct_running else
        '<button class="btn btn-sm btn-g" style="font-size:.65rem;padding:.2rem .55rem;margin-top:.35rem" '
        'data-name="Console Tunnel" onclick="event.stopPropagation();svcCtl(\'console_tunnel\',\'x\',this)">Start</button>'
    )
    _ct_card = (
        f'<div class="svc-card" id="sc-mon-ct" data-cid="mon-ct" onclick="toggleCard(event)">'
        f'<div class="svc-main">'
        f'<span class="dot {_ct_dot_cls}"></span>'
        f'<span class="svc-name">Console Tunnel</span>'
        f'<div class="svc-sub">'
        f'<span class="bdg {_ct_bdg_cls}" style="font-size:.6rem;padding:.1rem .55rem">{_ct_pill}</span>'
        f'</div></div>'
        f'<div class="svc-expand" id="sx-mon-ct" style="display:none;'
        f'padding:.4rem .65rem .5rem;border-top:1px solid var(--cb)">'
        f'<div style="font-size:.68rem;color:var(--t2)">{_ct_status}</div>'
        f'<div class="svc-ctl">{_ct_btn}</div></div></div>'
    )

    try:
        _tl_live   = live.get("TL", {})
        _tl_pid    = _tl_live.get("pid")
        _tl_run    = _tl_live.get("state") == "running"
    except Exception:
        _tl_pid, _tl_run = None, False
    _tl_dot_cls = "d-ok"   if _tl_run else "d-off"
    _tl_pill    = "Running" if _tl_run else "Down"
    _tl_bdg_cls = "b-info" if _tl_run else "b-muted"
    _tl_pid_str = f"PID {_tl_pid}" if _tl_pid else "No process"
    _tl_btns = (
        '<button class="btn btn-sm" style="font-size:.65rem;padding:.2rem .55rem;margin-top:.35rem;margin-right:.3rem" '
        'data-name="Telemetry" onclick="event.stopPropagation();svcCtl(\'telemetry_server\',\'k\',this)">Kill</button>'
        '<button class="btn btn-sm btn-g" style="font-size:.65rem;padding:.2rem .55rem;margin-top:.35rem" '
        'data-name="Telemetry" onclick="event.stopPropagation();svcCtl(\'telemetry_server\',\'r\',this)">Restart</button>'
    )
    _tl_card = (
        f'<div class="svc-card" id="sc-mon-tl" data-cid="mon-tl" onclick="toggleCard(event)">'
        f'<div class="svc-main">'
        f'<span class="dot {_tl_dot_cls}"></span>'
        f'<span class="svc-name">Telemetry</span>'
        f'<div class="svc-sub">'
        f'<span class="bdg {_tl_bdg_cls}" style="font-size:.6rem;padding:.1rem .55rem">{_tl_pill}</span>'
        f'</div></div>'
        f'<div class="svc-expand" id="sx-mon-tl" style="display:none;'
        f'padding:.4rem .65rem .5rem;border-top:1px solid var(--cb)">'
        f'<div style="font-size:.68rem;color:var(--t2);margin-bottom:.3rem">'
        f'{_tl_pid_str} · <a href="http://192.0.2.71:9876/" target="_blank" '
        f'style="color:var(--acc);text-decoration:none">Open dashboard ↗</a></div>'
        f'<div class="svc-ctl">{_tl_btns}</div></div></div>'
    )
    try:
        _caff_path  = BASE / "state" / "caffeinate_state.json"
        _caff_state = json.loads(_caff_path.read_text(encoding="utf-8")) if _caff_path.exists() else {}
    except Exception:
        _caff_state = {}
    _caff_active = _caff_state.get("active", False)
    _caff_rem    = 0
    if _caff_active:
        import time as _time
        _caff_start   = _caff_state.get("start_epoch", 0)
        _caff_mins    = _caff_state.get("minutes", 0)
        _caff_elapsed = _time.time() - _caff_start
        _caff_total   = _caff_mins * 60
        if _caff_elapsed >= _caff_total:
            _caff_active = False
        else:
            _caff_rem = max(1, int((_caff_total - _caff_elapsed) // 60))
    _caff_dot  = "d-ok"   if _caff_active else "d-off"
    _caff_bdg  = "b-info" if _caff_active else "b-muted"
    _caff_pill = "Running" if _caff_active else "Idle"
    _caff_time_pill = (
        f'<span class="bdg b-acc" style="font-size:.6rem;padding:.1rem .55rem;margin-left:.3rem">'
        f'{_caff_rem}m left</span>'
        if _caff_active else ""
    )
    _caff_detail = (
        _h.escape(f"Started {_caff_state.get('minutes', '?')}m session · {_caff_rem}m remaining")
        if _caff_active else "Not running"
    )
    _caff_card = (
        f'<div class="svc-card" id="sc-mon-aw" data-cid="mon-aw" onclick="toggleCard(event)">'
        f'<div class="svc-main">'
        f'<span class="dot {_caff_dot}"></span>'
        f'<span class="svc-name">&#x2615; Caffeinate</span>'
        f'<div class="svc-sub">'
        f'<span class="bdg {_caff_bdg}" style="font-size:.6rem;padding:.1rem .55rem">{_caff_pill}</span>'
        f'{_caff_time_pill}'
        f'</div></div>'
        f'<div class="svc-expand" id="sx-mon-aw" style="display:none;'
        f'padding:.4rem .65rem .5rem;border-top:1px solid var(--cb)">'
        f'<div style="font-size:.68rem;color:var(--t2)">{_caff_detail}</div>'
        f'</div></div>'
    )
    _jk_dot   = "d-ok"
    _jk_bdg   = "b-info"
    _jk_pill  = "Active"
    _jk_dtl   = "JokeAPI (v2.jokeapi.dev) — no API key required"
    _jk_card  = (
        '<div class="svc-card" id="sc-mon-jk" data-cid="mon-jk" onclick="toggleCard(event)">'
        '<div class="svc-main">'
        f'<span class="dot {_jk_dot}"></span>'
        '<span class="svc-name">🎲 Joke on Demand</span>'
        '<div class="svc-sub">'
        f'<span class="bdg {_jk_bdg}" style="font-size:.6rem;padding:.1rem .55rem">{_jk_pill}</span>'
        '</div></div>'
        f'<div class="svc-expand" id="sx-mon-jk" style="display:none;'
        f'padding:.4rem .65rem .5rem;border-top:1px solid var(--cb)">'
        f'<div style="font-size:.68rem;color:var(--t2)">{_jk_dtl}</div></div></div>'
    )

    try:
        _ew_path  = BASE / "state" / "ewelink_state.json"
        _ew_state = json.loads(_ew_path.read_text(encoding="utf-8")) if _ew_path.exists() else {}
    except Exception:
        _ew_state = {}
    _ew_meta   = _ew_state.get("meta", {})
    _ew_ws_ok  = _ew_state.get("ws_ok", False)
    _ew_tok_ok = _ew_state.get("token_ok", False)
    _ew_err    = _ew_meta.get("error", "")
    _ew_upd    = _ew_meta.get("last_updated", "")
    _ew_devs   = _ew_state.get("devices", {})
    if _ew_ws_ok:
        _ew_dot, _ew_pill, _ew_bdg = "d-ok",   "Connected",   "b-ok"
    elif _ew_tok_ok:
        _ew_dot, _ew_pill, _ew_bdg = "d-warn",  "Reconnecting", "b-warn"
    elif _ew_err:
        _ew_dot, _ew_pill, _ew_bdg = "d-warn",  "Auth Error",  "b-warn"
    else:
        _ew_dot, _ew_pill, _ew_bdg = "d-off",   "Down",        "b-muted"
    _ew_leak_names = []
    _ew_any_water  = False
    for _dn, _ds in _ew_devs.items():
        _wv    = _ds.get("params", {}).get("water")
        _dname = _ds.get("name", _dn)
        if _wv is not None:
            _ew_any_water = True
            if _wv == 1:
                _ew_leak_names.append(_h.escape(str(_dname)))
    if _ew_leak_names:
        _ew_status_html = (
            '<span style="color:var(--red);font-weight:600">&#9888; Leak: '
            + ", ".join(_ew_leak_names) + '</span>'
        )
    elif _ew_any_water:
        _ew_status_html = '<span style="color:var(--t2)">All sensors clear</span>'
    else:
        _ew_status_html = '<span style="color:var(--t3)">Monitoring — no events yet</span>'
    _ew_leak_badge = (
        ' <span class="bdg" style="font-size:.6rem;padding:.1rem .55rem;'
        'background:var(--red);color:#fff;margin-left:.3rem">LEAK</span>'
        if _ew_leak_names else ""
    )
    _ew_err_html = (
        f'<div style="font-size:.68rem;color:var(--red);margin-top:.25rem">{_h.escape(_ew_err[:80])}</div>'
        if _ew_err else ""
    )
    _ew_card = (
        f'<div class="svc-card" id="sc-mon-ew" data-cid="mon-ew" onclick="toggleCard(event)">'
        f'<div class="svc-main">'
        f'<span class="dot {_ew_dot}"></span>'
        f'<span class="svc-name">EWeLink</span>'
        f'<div class="svc-sub">'
        f'<span class="bdg {_ew_bdg}" style="font-size:.6rem;padding:.1rem .55rem">{_ew_pill}</span>'
        f'{_ew_leak_badge}'
        f'</div></div>'
        f'<div class="svc-expand" id="sx-mon-ew" style="display:none;'
        f'padding:.4rem .65rem .5rem;border-top:1px solid var(--cb)">'
        f'<div style="font-size:.68rem">{_ew_status_html}</div>'
        f'{_ew_err_html}'
        f'<div style="font-size:.62rem;color:var(--t3);margin-top:.25rem">'
        f'Updated: {_h.escape(_ew_upd[:16] if _ew_upd else chr(8212))}</div>'
        f'</div></div>'
    )
    try:
        _tx_st = json.loads((BASE / "state" / "transcriber_status.json").read_text(encoding="utf-8"))
    except Exception:
        _tx_st = {}
    try:
        _tx_sw = json.loads((BASE / "state" / "transcriber_sweep.json").read_text(encoding="utf-8"))
    except Exception:
        _tx_sw = {}
    try:
        _tx_age = (datetime.now() - datetime.fromisoformat(_tx_st.get("updated", ""))).total_seconds()
    except Exception:
        _tx_age = None
    _tx_free = _tx_st.get("free_gb")
    if _tx_age is None or _tx_age > 300:
        _tx_dot, _tx_pill, _tx_bdg = "d-off", "Down", "b-muted"
    elif _tx_st.get("stuck"):
        _tx_dot, _tx_pill, _tx_bdg = "d-warn", "Stuck", "b-warn"
    elif isinstance(_tx_free, (int, float)) and _tx_free < 10:
        _tx_dot, _tx_pill, _tx_bdg = "d-warn", "Low disk", "b-warn"
    else:
        _tx_dot, _tx_pill, _tx_bdg = "d-ok", "Running", "b-ok"
    _tx_counts = _tx_st.get("counts", {}) or {}
    _tx_wait = _tx_counts.get("needs_review", 0) + _tx_counts.get("needs_details", 0)
    _tx_busy = sum(_tx_counts.get(k, 0) for k in ("queued", "extracting", "transcribing", "diarizing", "matching", "generating"))
    _tx_sweep = (_tx_sw.get("last_run", "") or "")[:16].replace("T", " ") or "never"
    _tx_card = (
        f'<div class="svc-card" id="sc-mon-tx" data-cid="mon-tx" onclick="toggleCard(event)">'
        f'<div class="svc-main"><span class="dot {_tx_dot}"></span><span class="svc-name">Transcriber</span>'
        f'<div class="svc-sub"><span class="bdg {_tx_bdg}" style="font-size:.6rem;padding:.1rem .55rem">{_tx_pill}</span>'
        + (f' <span class="bdg b-warn" style="font-size:.6rem;padding:.1rem .55rem">{_tx_wait} waiting</span>' if _tx_wait else "")
        + '</div></div>'
        f'<div class="svc-expand" id="sx-mon-tx" style="display:none;padding:.4rem .65rem .5rem;border-top:1px solid var(--cb)">'
        f'<div style="font-size:.68rem;color:var(--t2)">Working: {_tx_busy} &middot; waiting for you: {_tx_wait}{(" &middot; <b>stuck: " + str(int(_tx_st.get("stuck") or 0)) + "</b>") if _tx_st.get("stuck") else ""}<br>'
        f'Disk free: {_h.escape(str(_tx_free)) if _tx_free is not None else chr(8212)} GB<br>'
        f'Last OneDrive sweep: {_h.escape(_tx_sweep)}{" (" + _h.escape(_tx_sw.get("note", "")) + ")" if _tx_sw.get("note") else ""}<br>'
        f'Voice database copy: {_h.escape(str(_tx_st.get("voice_backup") or chr(8212)))}</div>'
        f'<div style="font-size:.68rem;margin-top:.3rem"><a href="http://192.0.2.71:5075/" target="_blank" rel="noopener">Open the transcriber</a></div>'
        f'<div style="font-size:.62rem;color:var(--t3);margin-top:.25rem">Updated: {_h.escape((_tx_st.get("updated", "") or chr(8212))[:16])}</div>'
        f'</div></div>'
    )
    _mon_col = '<div class="grp-col">' + _mon_head + _f1_card + _ct_card + _tl_card + _caff_card + _jk_card + _ew_card + _tx_card + '</div>'

    content = (
        f'<div style="display:flex;align-items:center;gap:1rem;margin-bottom:1.1rem;flex-wrap:wrap">'
        f'<div style="background:var(--card);border:1px solid var(--cb);border-radius:var(--r);'
        f'padding:.875rem 1.25rem;display:flex;align-items:center;gap:1rem">'
        f'<div style="font-size:2rem;font-weight:800;color:{gc};line-height:1">{health["score"]}%</div>'
        f'<div><div style="font-size:.8rem;font-weight:600;color:{gc}">{health["label"]}</div>'
        f'<div style="font-size:.68rem;color:var(--t3)">System health score</div></div></div>'
        '<div style="font-size:.7rem;color:var(--t2)">Click a card to expand &nbsp;&middot;&nbsp; hover for error</div>'
        f'</div><div class="grp-grid">{group_cols}{_mon_col}</div>'
    )

    extra = (
        "<style>"
        ".grp-grid{display:grid;grid-template-columns:repeat(5,1fr) 180px;gap:.6rem;align-items:start}"
        ".grp-col{display:flex;flex-direction:column;gap:.28rem}"
        ".svc-card{background:var(--card);border:1px solid var(--cb);border-radius:var(--r);"
        "cursor:pointer;transition:border-color .15s}"
        ".svc-card:hover{border-color:var(--acc)}"
        ".svc-card.open{border-color:var(--acc)}"
        ".svc-card{position:relative}.dot.d-ct{background:#0ea5e9}"
        ".svc-main{display:grid;grid-template-columns:auto 1fr;column-gap:.45rem;row-gap:.22rem;align-items:center;padding:.45rem .7rem}"
        ".svc-main .dot{grid-column:1;grid-row:1;align-self:center}"
        ".svc-name{grid-column:2;grid-row:1;min-width:0;font-size:.78rem;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
        ".svc-sub{grid-column:2;grid-row:2;display:flex;align-items:center;gap:.4rem;min-width:0;min-height:1.25rem}"
        ".svc-ago{margin-left:auto;padding-right:.25rem;font-size:.62rem;color:var(--t3);white-space:nowrap}"
        ".grp-col>div:first-child{gap:.4rem}"
        ".grp-col>div:first-child>span:first-child{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
        ".svc-card[data-tooltip]:not([data-tooltip='']):hover::after{"
        "content:attr(data-tooltip);position:absolute;bottom:calc(100% + 6px);left:0;"
        "background:#fde2e2;color:#7f1d1d;border:1px solid #f1a5a5;font-size:.68rem;font-weight:600;"
        "padding:.35rem .8rem;border-radius:14px;white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;max-width:280px;z-index:99;"
        "box-shadow:0 4px 14px rgba(0,0,0,.45);pointer-events:none;line-height:1.4}"
        "@media(max-width:1000px){.grp-grid{grid-template-columns:repeat(3,1fr)}}"
        "@media(max-width:700px){.grp-grid{grid-template-columns:repeat(2,1fr)}}"
        "@media(max-width:420px){.grp-grid{grid-template-columns:1fr}}"
        "</style>"
        "<script>"
        "function toggleCard(ev){"
        "ev.stopPropagation();"
        "var key=ev.currentTarget.dataset.cid;"
        "var el=document.getElementById('sx-'+key);"
        "var card=document.getElementById('sc-'+key);"
        "if(!el||!card)return;"
        "var open=el.style.display==='block';"
        "el.style.display=open?'none':'block';"
        "card.classList.toggle('open',!open);}"
        "</script>"
    )

    ctl_block = (_CTL_SCRIPT + extra) if show_ctl else extra
    return HTMLResponse(_base("Dashboard", "dashboard", content, user, ctl_block))


@app.get("/contacts", response_class=HTMLResponse)
async def contacts_get(request: Request):
    user = _check(request, "contacts")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    access = _user_access(user, "contacts")
    contacts_list = _load_contacts()
    rows = ""
    for i, c in enumerate(contacts_list):
        name   = c.get("friendly_name", "")
        full   = c.get("full_name", "")
        status = c.get("status", "whitelist")
        role   = c.get("role", "adult")
        ids    = ", ".join(c.get("identities", []))
        if access == "full":
            rows += f"""<tr>
              <td class="t2" style="font-size:.72rem">{full}</td>
              <td><input class="fc" id="fn_{i}" value="{name}" style="min-width:100px"></td>
              <td style="font-size:.72rem;color:var(--t2);max-width:160px;overflow:hidden">{ids}</td>
              <td><select class="fc" id="st_{i}">
                <option {"selected" if status=="whitelist" else ""} value="whitelist">Whitelist</option>
                <option {"selected" if status=="greylist"  else ""} value="greylist">Greylist</option>
                <option {"selected" if status=="blacklist" else ""} value="blacklist">Blacklist</option>
              </select></td>
              <td><select class="fc" id="ro_{i}">
                <option {"selected" if role=="adult" else ""} value="adult">Adult</option>
                <option {"selected" if role=="child" else ""} value="child">Child</option>
              </select></td>
              <td><input type="password" class="fc" id="pin_{i}" placeholder="Set PIN" maxlength="8" style="width:90px"></td>
            </tr>"""
        else:
            sc = "b-ok" if status=="whitelist" else "b-warn" if status=="greylist" else "b-err"
            rows += f"""<tr>
              <td class="t2" style="font-size:.72rem">{full}</td>
              <td>{name}</td>
              <td style="font-size:.72rem;color:var(--t2)">{ids}</td>
              <td><span class="bdg {sc}">{status}</span></td>
              <td>{role}</td>
              <td>—</td>
            </tr>"""
    save_btn = f'<button class="btn btn-p" onclick="saveAll()">💾 Save All</button>' if access == "full" else ""
    n = len(contacts_list)
    content = f"""
<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.75rem">
  <span style="font-size:.75rem;color:var(--t2)">{"Full admin view" if access=="full" else "Read-only view"}</span>
  {save_btn}
</div>
<div class="card"><div class="tbl-resp"><table class="tbl">
  <thead><tr><th>Full Name</th><th>Friendly Name</th><th>Identities</th><th>Status</th><th>Role</th><th>PIN</th></tr></thead>
  <tbody>{rows}</tbody>
</table></div></div>"""
    scripts = f"""<script>
async function saveAll(){{
  const contacts=[];
  for(let i=0;i<{n};i++){{
    const pin=document.getElementById('pin_'+i).value;
    contacts.push({{idx:i,
      friendly_name:document.getElementById('fn_'+i).value,
      status:document.getElementById('st_'+i).value,
      role:document.getElementById('ro_'+i).value,
      pin:pin||null}});
  }}
  const r=await api('/api/contacts/save-all',{{contacts}});
  if(r.ok){{toast('Saved');setTimeout(()=>location.reload(),800)}}else toast(r.error||'Error',false)
}}
</script>""" if access == "full" else ""
    return HTMLResponse(_base("Contacts", "contacts", content, user, scripts))

@app.post("/api/contacts/save-all")
async def api_contacts_save(request: Request):
    user = _check(request, "contacts", "full")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    updates = (await request.json()).get("contacts", [])
    contacts = _load_contacts()
    for u in updates:
        idx = u.get("idx")
        if idx is None or idx >= len(contacts):
            continue
        c = contacts[idx]
        c["friendly_name"] = u.get("friendly_name", c.get("friendly_name", ""))
        c["status"]        = u.get("status",        c.get("status", "whitelist"))
        c["role"]          = u.get("role",           c.get("role", "adult"))
        if u.get("pin"):
            c["pin"] = u["pin"]
    _save_contacts(contacts)
    return JSONResponse({"ok": True})


@app.get("/subscriptions", response_class=HTMLResponse)
async def subscriptions(request: Request):
    return RedirectResponse("/sports", status_code=302)


@app.get("/broadcasts", response_class=HTMLResponse)
async def broadcasts(request: Request, fragment: bool = False):
    user = _check(request, "broadcasts")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    contacts_list = _load_contacts()
    family = [c for c in contacts_list if c.get("status") == "whitelist"]
    headers = "".join(f"<th>{c.get('friendly_name','?')}</th>" for c in family)
    rows = ""
    for row in BROADCAST_ROWS:
        cells = ""
        for c in family:
            tag = next((t for t in c.get("tags",[]) if t in {"admin","adult2","child1"}), "")
            fid = next((f for f, t in row["format_ids"].items() if t == tag), None)
            if fid is None:
                cells += "<td><input type='checkbox' disabled></td>"
            else:
                bsubs   = c.get("broadcast_subscriptions", None)
                checked = "checked" if (bsubs is None or fid in bsubs) else ""
                cells  += f'<td><input type="checkbox" {checked} onclick="toggleBcast({fid},\'{c.get("friendly_name","").lower()}\',this.checked)"></td>'
        rows += f"<tr><td>{row['label']}</td>{cells}</tr>"
    content = f"""
<p style="font-size:.75rem;color:var(--t2);margin-bottom:.875rem">Scheduled push broadcasts. Greyed = not applicable.</p>
<div class="card"><div class="tbl-resp"><table class="tbl mtx">
  <thead><tr><th>Broadcast</th>{headers}</tr></thead>
  <tbody>{rows}</tbody>
</table></div></div>"""
    scripts = """<script>
async function toggleBcast(fid,name,checked){
  const r=await api('/api/broadcast/toggle',{fid,name,checked});
  toast(r.ok?'Saved':r.error,r.ok)
}
</script>"""
    if fragment:
        return HTMLResponse(content + scripts)
    return HTMLResponse(_base("Broadcasts", "broadcasts", content, user, scripts))

@app.post("/api/broadcast/toggle")
async def api_bcast_toggle(request: Request):
    user = _check(request, "broadcasts", "full")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    data    = await request.json()
    fid, name, checked = data.get("fid"), data.get("name","").lower(), data.get("checked", True)
    contacts = _load_contacts()
    for c in contacts:
        if c.get("friendly_name","").lower() == name:
            tag = next((t for t in c.get("tags",[]) if t in {"admin","adult2","child1"}), "")
            if "broadcast_subscriptions" not in c:
                c["broadcast_subscriptions"] = [b["id"] for b in BROADCAST_FORMATS if tag in b.get("tags",[])]
            bsubs = c["broadcast_subscriptions"]
            if checked and fid not in bsubs: bsubs.append(fid)
            elif not checked and fid in bsubs: bsubs.remove(fid)
            _save_contacts(contacts)
            return JSONResponse({"ok": True})
    return JSONResponse({"ok": False, "error": "Contact not found"})


SHOPPING_JSON    = BASE / "shared" / "shopping_config.json"
SHOPPING_BACKUPS = BASE / "backups" / "shopping_config"
_SORT_OK = ("biggest", "smallest", "cheapest")


def _clean_txt(value, limit):
    text = "".join(ch for ch in str(value if value is not None else "") if ch >= " " and ch != "\x7f" and ch not in '<>"')
    return text.strip()[:limit]


def _validate_tesco(shopping, club):
    """The whole save or nothing: returns cleaned (shopping, club) or raises ValueError.  Blank rows are dropped."""
    if not isinstance(shopping, list) or not isinstance(club, list):
        raise ValueError("lists expected")
    if len(shopping) > 100 or len(club) > 100:
        raise ValueError("too many items")
    shop, clb = [], []
    for it in shopping:
        if not isinstance(it, dict):
            raise ValueError("bad shopping row")
        desc = _clean_txt(it.get("description"), 80)
        if not desc:
            continue
        try:
            count = int(it.get("count") or 1)
        except (TypeError, ValueError):
            count = 1
        sort = _clean_txt(it.get("sortBy") or "biggest", 20).lower()
        shop.append({"description": desc, "mustInclude": _clean_txt(it.get("mustInclude"), 80),
                     "count": min(max(count, 1), 5), "sortBy": sort if sort in _SORT_OK else "biggest",
                     "maxPackSize": _clean_txt(it.get("maxPackSize"), 12),
                     "maxProductSize": _clean_txt(it.get("maxProductSize"), 12)})
    for it in club:
        if not isinstance(it, dict):
            raise ValueError("bad club row")
        desc = _clean_txt(it.get("description"), 80)
        if desc:
            clb.append({"description": desc, "match": _clean_txt(it.get("match"), 40)})
    return shop, clb


def _read_tesco():
    import logging
    try:
        newest = sorted(SHOPPING_BACKUPS.glob("shopping_config_*.json"), reverse=True)[:5]
    except Exception:
        newest = []
    for path in [SHOPPING_JSON] + newest:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return list(data["shopping"]), list(data["club"])
        except Exception as ex:
            logging.getLogger("webadmin2").error("%s unreadable: %s", path.name, ex)
    return [], []


def _write_tesco(shopping: list, club: list) -> bool:
    """Validate, keep a copy of the previous list, then replace the file in one step (never half-written)."""
    import fcntl, logging, os, tempfile
    from datetime import datetime as _dt
    try:
        shop, clb = _validate_tesco(shopping, club)
        SHOPPING_JSON.parent.mkdir(parents=True, exist_ok=True)
        SHOPPING_BACKUPS.mkdir(parents=True, exist_ok=True)
        with open(SHOPPING_JSON.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            meta = {}
            if SHOPPING_JSON.exists():
                current = SHOPPING_JSON.read_bytes()
                last = sorted(SHOPPING_BACKUPS.glob("shopping_config_*.json"))[-1:]

                def _lists(raw):
                    try:
                        d = json.loads(raw.decode("utf-8"))
                        return d["shopping"], d["club"]
                    except Exception:
                        return None
                if _lists(current) is not None and (not last or _lists(last[0].read_bytes()) != _lists(current)):
                    (SHOPPING_BACKUPS / f"shopping_config_{_dt.now():%Y%m%d_%H%M%S_%f}.json").write_bytes(current)
                    for old in sorted(SHOPPING_BACKUPS.glob("shopping_config_*.json"))[:-30]:
                        old.unlink()
                try:
                    meta = json.loads(current.decode("utf-8")).get("meta", {})
                except Exception:
                    meta = {}
            meta.update({"version": "1.0", "updated_at": _dt.now().isoformat(timespec="seconds"), "updated_by": "console"})
            fd, tmp = tempfile.mkstemp(dir=str(SHOPPING_JSON.parent), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"meta": meta, "shopping": shop, "club": clb}, f, indent=2, ensure_ascii=False)
            os.replace(tmp, SHOPPING_JSON)
        return True
    except Exception as ex:
        logging.getLogger("webadmin2").error("shopping save failed: %s", ex)
        return False


def _tesco_content(shopping, club, access):
    s_rows = ""
    for i, item in enumerate(shopping):
        if access in ("full","limited"):
            s_rows += f"""<tr>
              <td><input class="fc" value="{item['description']}" onblur="updS({i},'description',this.value)"></td>
              <td><input class="fc" value="{item['mustInclude']}" onblur="updS({i},'mustInclude',this.value)"></td>
              <td><input class="fc" type="number" min="1" max="5" value="{item['count']}" onblur="updS({i},'count',this.value)" style="width:55px"></td>
              <td><select class="fc" onchange="updS({i},'sortBy',this.value)">{''.join(f'<option {"selected" if item["sortBy"]==v else ""} value="{v}">{v}</option>' for v in ["biggest","smallest","cheapest"])}</select></td>
              <td><input class="fc" value="{item['maxPackSize']}" onblur="updS({i},'maxPackSize',this.value)"></td>
              <td><input class="fc" value="{item['maxProductSize']}" onblur="updS({i},'maxProductSize',this.value)"></td>
              <td>{"<button class='btn btn-d btn-sm' onclick='rmS("+str(i)+")'>✕</button>" if access=="full" else ""}</td></tr>"""
        else:
            s_rows += f"<tr><td>{item['description']}</td><td>{item['mustInclude']}</td><td>{item['count']}</td><td>{item['sortBy']}</td><td>{item['maxPackSize']}</td><td>{item['maxProductSize']}</td><td></td></tr>"
    c_rows = ""
    for i, item in enumerate(club):
        if access in ("full","limited"):
            c_rows += f"""<tr>
              <td><input class="fc" value="{item['description']}" onblur="updC({i},'description',this.value)"></td>
              <td><input class="fc" value="{item['match']}" onblur="updC({i},'match',this.value)"></td>
              <td>{"<button class='btn btn-d btn-sm' onclick='rmC("+str(i)+")'>✕</button>" if access=="full" else ""}</td></tr>"""
        else:
            c_rows += f"<tr><td>{item['description']}</td><td>{item['match']}</td><td></td></tr>"
    add_shop = f'<button class="btn btn-s btn-sm" onclick="addS()">+ Add Item</button>' if access in ("full","limited") else ""
    add_club = f'<button class="btn btn-s btn-sm" onclick="addC()">+ Add Item</button>' if access in ("full","limited") else ""
    return f"""
<div id="ts" class="tabs"><div class="tab active" data-tab="ts-s">🛒 Shopping ({len(shopping)})</div><div class="tab" data-tab="ts-c">💳 Clubcard ({len(club)})</div></div>
<div id="ts-s" class="pane active"><div class="card"><div class="tbl-resp"><table class="tbl">
  <thead><tr><th>Description</th><th>Must Include</th><th>Count</th><th>Sort</th><th>Max Pack</th><th>Max Size</th><th></th></tr></thead>
  <tbody id="sbody">{s_rows}</tbody>
</table></div><div style="padding:.875rem">{add_shop}</div></div></div>
<div id="ts-c" class="pane"><div class="card"><div class="tbl-resp"><table class="tbl">
  <thead><tr><th>Description</th><th>Match</th><th></th></tr></thead>
  <tbody id="cbody">{c_rows}</tbody>
</table></div><div style="padding:.875rem">{add_club}</div></div></div>"""

_TESCO_SCRIPT = r"""<style>
#ts.tabs{background:linear-gradient(135deg,rgba(34,89,107,.92),rgba(18,52,72,.88));border:1px solid rgba(94,200,224,.28);border-radius:14px;padding:.35rem 1rem 0;margin-bottom:.9rem;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);box-shadow:0 6px 24px rgba(0,0,0,.35)}
#ts .tab{color:rgba(255,255,255,.72)}
#ts .tab:hover,#ts .tab.active{color:#fff}
</style>
<script>
(function(){
var ACCESS=__ACCESS__, CAN_EDIT=(ACCESS==='full'||ACCESS==='limited'), CAN_DEL=(ACCESS==='full');
var S=__S__, C=__C__;
var SORTS=['biggest','smallest','cheapest'];
var saved=JSON.stringify([S,C]);
function esc(v){return String(v==null?'':v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;')}
function dirty(){return JSON.stringify([S,C])!==saved}
function field(t,i,f,v,extra){return '<input class="fc" data-t="'+t+'" data-i="'+i+'" data-f="'+f+'" value="'+esc(v)+'"'+(extra||'')+'>'}
function renderS(){
  if(!CAN_EDIT) return;
  var h='';
  S.forEach(function(it,i){
    var opts=SORTS.slice(); if(opts.indexOf(it.sortBy)<0) opts.unshift(it.sortBy);
    h+='<tr><td>'+field('S',i,'description',it.description)+'</td>'
      +'<td>'+field('S',i,'mustInclude',it.mustInclude)+'</td>'
      +'<td>'+field('S',i,'count',it.count,' type="number" min="1" max="5" style="width:55px"')+'</td>'
      +'<td><select class="fc" data-t="S" data-i="'+i+'" data-f="sortBy">'+opts.map(function(v){return '<option value="'+esc(v)+'"'+(it.sortBy===v?' selected':'')+'>'+esc(v)+'</option>'}).join('')+'</select></td>'
      +'<td>'+field('S',i,'maxPackSize',it.maxPackSize)+'</td>'
      +'<td>'+field('S',i,'maxProductSize',it.maxProductSize)+'</td>'
      +'<td>'+(CAN_DEL?'<button class="btn btn-d btn-sm" data-act="rmS" data-i="'+i+'">✕</button>':'')+'</td></tr>';
  });
  document.getElementById('sbody').innerHTML=h;
}
function renderC(){
  if(!CAN_EDIT) return;
  var h='';
  C.forEach(function(it,i){
    h+='<tr><td>'+field('C',i,'description',it.description)+'</td>'
      +'<td>'+field('C',i,'match',it.match)+'</td>'
      +'<td>'+(CAN_DEL?'<button class="btn btn-d btn-sm" data-act="rmC" data-i="'+i+'">✕</button>':'')+'</td></tr>';
  });
  document.getElementById('cbody').innerHTML=h;
}
function counts(){
  var a=document.querySelector('.tab[data-tab="ts-s"]'), b=document.querySelector('.tab[data-tab="ts-c"]');
  if(a) a.textContent='🛒 Shopping ('+S.length+')';
  if(b) b.textContent='💳 Clubcard ('+C.length+')';
}
function each(sel,fn){[].forEach.call(document.querySelectorAll(sel),fn)}
function refresh(){
  if(!CAN_EDIT) return;
  var d=dirty();
  each('.tssave',function(s){s.disabled=!d; s.style.opacity=d?'1':'.5'; s.textContent=d?'Save changes':'Saved'});
  each('.tsdiscard',function(x){x.style.display=d?'':'none'});
  each('.tsmsg',function(m){m.textContent=d?'You have unsaved changes':''});
  window.onbeforeunload=d?function(e){e.preventDefault();e.returnValue='';return ''}:null;
}
function focusLast(id){
  var rows=document.querySelectorAll('#'+id+' tr'), r=rows[rows.length-1];
  if(r){var inp=r.querySelector('input'); if(inp){inp.focus()}}
}
function onEdit(e){
  var el=e.target; if(!el||!el.getAttribute) return;
  var t=el.getAttribute('data-t'); if(!t) return;
  var i=parseInt(el.getAttribute('data-i')), f=el.getAttribute('data-f'), arr=(t==='S'?S:C);
  if(!arr[i]) return;
  arr[i][f]=(f==='count')?(parseInt(el.value)||1):el.value;
  refresh();
}
async function doSave(){
  each('.tssave',function(s){s.disabled=true; s.textContent='Saving...'});
  try{
    var r=await api('/api/tesco/save',{shopping:S,club:C});
    if(r&&r.ok){
      if(Array.isArray(r.shopping)) S=r.shopping;
      if(Array.isArray(r.club)) C=r.club;
      saved=JSON.stringify([S,C]); renderS(); renderC(); counts(); toast('Saved',true);
    } else { toast((r&&r.error)||'Error - not saved',false) }
  } catch(err){ toast('Error - not saved',false) }
  refresh();
}
function discard(){
  var o=JSON.parse(saved); S=o[0]; C=o[1]; renderS(); renderC(); refresh();
}
window.addS=function(){S.push({description:'',mustInclude:'',count:1,sortBy:'biggest',maxPackSize:'',maxProductSize:''});renderS();refresh();focusLast('sbody')};
window.addC=function(){C.push({description:'',match:''});renderC();refresh();focusLast('cbody')};
function footer(paneId){
  var pane=document.getElementById(paneId), f=pane?pane.querySelector('.card > div:last-child'):null;
  if(!f) return;
  f.style.display='flex'; f.style.alignItems='center'; f.style.gap='.6rem';
  var m=document.createElement('span'); m.className='tsmsg'; m.style.cssText='margin-left:auto;font-size:.78rem;color:var(--t2)';
  var x=document.createElement('button'); x.className='btn btn-s btn-sm tsdiscard'; x.textContent='Discard changes'; x.style.display='none';
  var s=document.createElement('button'); s.className='btn btn-s btn-sm tssave'; s.textContent='Saved';
  x.addEventListener('click',discard); s.addEventListener('click',doSave);
  f.appendChild(m); f.appendChild(x); f.appendChild(s);
}
document.addEventListener('click',function(e){
  var t=e.target.closest?e.target.closest('#ts .tab'):null; if(!t) return;
  var id=t.getAttribute('data-tab');
  setTimeout(function(){
    ['ts-s','ts-c'].forEach(function(p){var el=document.getElementById(p); if(el) el.classList.toggle('active',p===id)});
    each('#ts .tab',function(x){x.classList.toggle('active',x===t)});
  },0);
});
if(CAN_EDIT){
  footer('ts-s'); footer('ts-c');
  document.addEventListener('input',onEdit);
  document.addEventListener('change',onEdit);
  document.addEventListener('click',function(e){
    var b=e.target.closest?e.target.closest('[data-act]'):null; if(!b) return;
    var a=b.getAttribute('data-act'), i=parseInt(b.getAttribute('data-i'));
    if(a==='rmS'){S.splice(i,1);renderS();refresh()}
    else if(a==='rmC'){C.splice(i,1);renderC();refresh()}
  });
  document.addEventListener('keydown',function(e){
    if((e.metaKey||e.ctrlKey)&&(e.key==='s'||e.key==='S')){e.preventDefault(); if(dirty()) doSave()}
  });
  renderS(); renderC(); refresh();
}
})();
tabs('ts');
</script>"""


@app.get("/tesco", response_class=HTMLResponse)
async def tesco_auth(request: Request):
    user = _check(request, "tesco")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    access = _user_access(user, "tesco")
    shop, club = _read_tesco()
    sj, cj = json.dumps(shop), json.dumps(club)
    content = _tesco_content(shop, club, access)
    import re as _re
    _vals = {"ACCESS": json.dumps(access), "S": json.dumps(shop).replace("<", "\\u003c"), "C": json.dumps(club).replace("<", "\\u003c")}
    scripts = _re.sub(r"__(ACCESS|S|C)__", lambda m: _vals[m.group(1)], _TESCO_SCRIPT)
    return HTMLResponse(_base("Tesco", "tesco", content, user, scripts))

@app.post("/api/tesco/save")
async def api_tesco_save(request: Request):
    user = _check(request, "tesco", "full")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "bad request"}, 400)
    if not isinstance(data, dict) or "shopping" not in data or "club" not in data:
        return JSONResponse({"ok": False, "error": "shopping and club lists are required"}, 400)
    ok = _write_tesco(data["shopping"], data["club"])
    if not ok:
        return JSONResponse({"ok": False, "error": "not saved"})
    shop, club = _read_tesco()
    return JSONResponse({"ok": True, "shopping": shop, "club": club})


@app.get("/meraki", response_class=HTMLResponse)
async def meraki(request: Request):
    user = _check(request, "meraki")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    groups_raw = _read_json(MERAKI_GROUPS_PATH, {})
    groups = groups_raw.get("groups", groups_raw) if isinstance(groups_raw, dict) else {}
    cards = ""
    for group, gdata in groups.items():
        if group.startswith("_"): continue
        if isinstance(gdata, dict) and "devices" in gdata:
            devices   = gdata.get("devices", {})
            s_only    = gdata.get("status_only", {})
            unblk_pol = gdata.get("unblock_policy", "Normal")
        else:
            devices   = gdata if isinstance(gdata, dict) else {}
            s_only    = {}
            unblk_pol = "Normal"
        dev_rows = "".join(
            f'<tr><td>{n}</td><td style="font-size:.72rem;color:var(--t2)">{m}</td><td><span class="bdg b-info">blockable</span></td>'
            f'<td><button class="btn btn-d btn-sm" onclick="rmDev(\'{group}\',\'{n}\')">✕</button></td></tr>'
            for n, m in devices.items()
        )
        so_rows = "".join(
            f'<tr><td>{n}</td><td style="font-size:.72rem;color:var(--t2)">{m}</td><td><span class="bdg b-muted">status only</span></td>'
            f'<td><button class="btn btn-d btn-sm" onclick="rmDev(\'{group}\',\'{n}\')">✕</button></td></tr>'
            for n, m in s_only.items()
        )
        cards += f"""<div class="card">
          <div class="card-h">{group.title()} <span class="bdg b-muted" style="font-size:.68rem">unblock: {unblk_pol}</span></div>
          <div class="card-b">
            <table class="tbl" style="margin-bottom:.75rem">
              <thead><tr><th>Device</th><th>MAC</th><th>Type</th><th></th></tr></thead>
              <tbody>{dev_rows}{so_rows}</tbody>
            </table>
            <div style="display:flex;gap:.5rem;flex-wrap:wrap">
              <input class="fc" id="nm_{group}" placeholder="Device name" style="max-width:160px">
              <input class="fc" id="mc_{group}" placeholder="MAC address" style="max-width:160px">
              <select class="fc" id="tp_{group}" style="max-width:130px"><option value="blockable">Blockable</option><option value="status_only">Status only</option></select>
              <button class="btn btn-s btn-sm" onclick="addDev('{group}')">+ Add</button>
            </div>
          </div>
        </div>"""
    content = f'<div>{cards}</div>'
    scripts = """<script>
async function addDev(g){const n=document.getElementById('nm_'+g).value,m=document.getElementById('mc_'+g).value,t=document.getElementById('tp_'+g).value;if(!n||!m){toast('Name and MAC required',false);return}const r=await api('/api/meraki/device',{action:'add',group:g,name:n,mac:m,type:t});if(r.ok){toast('Added');location.reload()}else toast(r.error||'Error',false)}
async function rmDev(g,n){if(!confirm('Remove '+n+'?'))return;const r=await api('/api/meraki/device',{action:'remove',group:g,name:n});if(r.ok){toast('Removed');location.reload()}else toast(r.error,false)}
</script>"""
    return HTMLResponse(_base("Meraki Devices", "meraki", content, user, scripts))

@app.post("/api/meraki/device")
async def api_meraki(request: Request):
    user = _check(request, "meraki", "full")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    data   = await request.json()
    action = data.get("action")
    raw    = _read_json(MERAKI_GROUPS_PATH, {})
    groups = raw.get("groups", raw)
    if action == "add":
        g, n, m, t = data.get("group"), data.get("name"), data.get("mac"), data.get("type","blockable")
        if g not in groups: return JSONResponse({"ok": False, "error": "Group not found"})
        gd = groups[g]
        if isinstance(gd, dict) and "devices" in gd:
            if t == "status_only": gd.setdefault("status_only", {})[n] = m
            else: gd["devices"][n] = m
        else: groups[g][n] = m
    elif action == "remove":
        g, n = data.get("group"), data.get("name")
        if g in groups:
            gd = groups[g]
            if isinstance(gd, dict) and "devices" in gd:
                gd["devices"].pop(n, None); gd.get("status_only", {}).pop(n, None)
            else: gd.pop(n, None)
    else:
        return JSONResponse({"ok": False, "error": "Unknown action"})
    if "groups" in raw: raw["groups"] = groups
    else: raw = groups
    _write_json(MERAKI_GROUPS_PATH, raw)
    return JSONResponse({"ok": True})


@app.get("/nas", response_class=HTMLResponse)
async def nas_page(request: Request):
    user = _check(request, "nas")
    if not user:            return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    content = _nas_ui.build_page()
    return HTMLResponse(_base("NAS Control", "nas", content, user))

@app.post("/api/nas/fan")
async def api_nas_fan(request: Request):
    user = _check(request, "nas", "full")
    if not user or user == "forbidden":
        return JSONResponse({"success": False, "error": "Access denied"}, 403)
    data  = await request.json()
    level = data.get("level", "")
    return JSONResponse(await asyncio.to_thread(_nas_ui.handle_set_fan, level))

@app.post("/api/nas/shutdown")
async def api_nas_shutdown(request: Request):
    if not _is_admin(_check(request, "nas", "full")):
        return JSONResponse({"success": False, "error": "Access denied"}, 403)
    return JSONResponse(await asyncio.to_thread(_nas_ui.handle_shutdown))

@app.post("/api/nas/reboot")
async def api_nas_reboot(request: Request):
    if not _is_admin(_check(request, "nas", "full")):
        return JSONResponse({"success": False, "error": "Access denied"}, 403)
    return JSONResponse(await asyncio.to_thread(_nas_ui.handle_reboot))

@app.post("/api/nas/schedule/toggle")
async def api_nas_schedule_toggle(request: Request):
    user = _check(request, "nas", "full")
    body = await request.json()
    task_type = body.get("type", "")
    enabled   = bool(body.get("enabled", False))
    return JSONResponse(await asyncio.to_thread(_nas_ui.handle_toggle_schedule, task_type, enabled))

@app.post("/api/nas/wol")
async def api_nas_wol(request: Request):
    if not _is_admin(_check(request, "nas", "full")):
        return JSONResponse({"success": False, "error": "Access denied"}, 403)
    return JSONResponse(await asyncio.to_thread(_nas_ui.handle_wol))
@app.post("/api/nas/fanschedule/set")
async def api_nas_fanschedule_set(request: Request):
    if not _is_admin(_check(request, "nas", "full")):
        return JSONResponse({"success": False, "error": "Access denied"}, 403)
    body = await request.json()
    fan_level = str(body.get("fan_level", ""))
    time_str  = str(body.get("time", ""))
    return JSONResponse(await asyncio.to_thread(_nas_ui.handle_set_fan_schedule, fan_level, time_str))

@app.post("/api/nas/fanschedule/toggle")
async def api_nas_fanschedule_toggle(request: Request):
    if not _is_admin(_check(request, "nas", "full")):
        return JSONResponse({"success": False, "error": "Access denied"}, 403)
    body = await request.json()
    fan_level = str(body.get("fan_level", ""))
    enabled   = bool(body.get("enabled", False))
    time_str  = str(body.get("time", ""))
    return JSONResponse(await asyncio.to_thread(_nas_ui.handle_toggle_fan_schedule, fan_level, enabled, time_str))


@app.post("/api/joke")
async def api_joke(request: Request):
    user = _check(request, "api_joke")
    if not user:
        return JSONResponse({"error": "not authenticated"}, status_code=401)
    import httpx
    try:
        async with httpx.AsyncClient(timeout=5.0) as c:
            resp = await c.get(
                "https://v2.jokeapi.dev/joke/Any",
                params={"blacklistFlags": "racist,sexist"},
                headers={"Accept": "application/json"},
            )
        data = resp.json()
        if data.get("error"):
            return JSONResponse({"error": "JokeAPI returned an error"})
        if data.get("type") == "twopart":
            return JSONResponse({"joke": f"{data['setup']}\n\n{data['delivery']}"})
        return JSONResponse({"joke": data.get("joke", "")})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/adult2-privacy", response_class=HTMLResponse)
async def adult2_privacy(request: Request):
    user = _check(request, "adult2_privacy")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    access = _user_access(user, "adult2_privacy")
    raw   = _read_json(ADULT2_TERMS_PATH, {"terms": []})
    terms = raw.get("terms", []) if isinstance(raw, dict) else raw
    tags  = "".join(
        f'<span class="bdg b-muted" style="margin:.2rem">{t}'
        + (f' <a href="#" onclick="rmTerm(\'{t}\');return false" style="color:var(--t2);margin-left:.25rem">✕</a>' if access in ("full","limited") else "")
        + "</span>"
        for t in sorted(terms)
    )
    add_form = """<div style="display:flex;gap:.5rem;margin-top:.875rem">
      <input class="fc" id="new_term" placeholder="New keyword" onkeydown="if(event.key==='Enter')addTerm()" style="max-width:200px">
      <button class="btn btn-s btn-sm" onclick="addTerm()">+ Add</button>
    </div>""" if access in ("full","limited") else ""
    content = f"""<div class="card"><div class="card-b">
  <p style="font-size:.75rem;color:var(--t2);margin-bottom:.875rem">Keywords that mark Adult2's calendar entries as private (****). Case-insensitive partial match.</p>
  <div style="display:flex;flex-wrap:wrap;gap:.25rem">{tags or "<span style='color:var(--t3);font-size:.8rem'>No terms defined</span>"}</div>
  {add_form}
</div></div>"""
    scripts = """<script>
async function addTerm(){const t=document.getElementById('new_term').value.trim().toLowerCase();if(!t)return;const r=await api('/api/adult2-privacy/term',{action:'add',term:t});if(r.ok){toast('Added');location.reload()}else toast(r.error,false)}
async function rmTerm(t){const r=await api('/api/adult2-privacy/term',{action:'remove',term:t});if(r.ok){toast('Removed');location.reload()}else toast(r.error,false)}
</script>"""
    return HTMLResponse(_base("Adult2 Privacy", "adult2_privacy", content, user, scripts))

@app.post("/api/adult2-privacy/term")
async def api_adult2_term(request: Request):
    user = _check(request, "adult2_privacy", "limited")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    data   = await request.json()
    action = data.get("action")
    term   = data.get("term","").strip().lower()
    raw    = _read_json(ADULT2_TERMS_PATH, {"terms": []})
    terms  = raw.get("terms",[]) if isinstance(raw,dict) else raw
    if action == "add" and term not in terms: terms.append(term)
    elif action == "remove" and term in terms: terms.remove(term)
    _write_json(ADULT2_TERMS_PATH, {"terms": sorted(terms)})
    return JSONResponse({"ok": True})


@app.get("/logs", response_class=HTMLResponse)
async def logs(request: Request, log: str = "errors", group: str = ""):
    user = _check(request, "logs")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)

    _log_lookup = {k: (k, p, l) for k, p, l in LOG_FILES}
    if log not in _log_lookup:
        log = "errors"
    selected = _log_lookup[log]

    _standalone = {"master", "errors"}
    active_group = None
    if log not in _standalone:
        if group:
            for _gid, _gl, _gkeys in LOG_GROUPS:
                if _gid == group and log in _gkeys:
                    active_group = _gid
                    break
        if active_group is None:
            for _gid, _gl, _gkeys in LOG_GROUPS:
                if log in _gkeys:
                    active_group = _gid
                    break

    _sa = "display:inline-block;padding:.3rem .75rem;border-radius:6px;font-size:.75rem;font-weight:600;text-decoration:none;background:#4a7cf7;color:#fff;margin:.2rem .15rem"
    _si = "display:inline-block;padding:.3rem .75rem;border-radius:6px;font-size:.75rem;font-weight:500;text-decoration:none;background:#1e2028;color:#9ca3af;border:1px solid #2a2d35;margin:.2rem .15rem"

    top_nav = ""
    for _k, _lbl in [("master", "Master"), ("errors", "Errors")]:
        _sty = _sa if (log == _k and active_group is None) else _si
        top_nav += f'<a href="/logs?log={_k}" style="{_sty}">{_lbl}</a>'
    for _gid, _glabel, _gkeys in LOG_GROUPS:
        _first = next((k for k in _gkeys if k in _log_lookup), _gkeys[0])
        _sty = _sa if active_group == _gid else _si
        top_nav += f'<a href="/logs?log={_first}&group={_gid}" style="{_sty}">{_glabel}</a>'

    sub_nav = ""
    if active_group:
        for _gid, _gl, _gkeys in LOG_GROUPS:
            if _gid != active_group:
                continue
            for _k in _gkeys:
                if _k not in _log_lookup:
                    continue
                _lbl = _log_lookup[_k][2]
                _sty = _sa if _k == log else _si
                sub_nav += f'<a href="/logs?log={_k}&group={_gid}" style="{_sty}">{_lbl}</a>'
            break

    _mb_top = ".35rem" if sub_nav else "1rem"
    nav_html = f'<div style="display:flex;flex-wrap:wrap;gap:0;margin-bottom:{_mb_top}">{top_nav}</div>'
    if sub_nav:
        nav_html += f'<div style="display:flex;flex-wrap:wrap;gap:0;margin-bottom:1rem">{sub_nav}</div>'

    path = selected[1]
    _n_lines = 600 if selected[0] == "master" else LOG_LINES
    lines = []
    if path.exists():
        with open(path) as f:
            lines = f.readlines()
    if len(lines) < _n_lines:
        import glob as _glob
        rotated = sorted(_glob.glob(str(path) + ".*"), reverse=True)
        for _rp in rotated:
            if len(lines) >= _n_lines:
                break
            try:
                with open(_rp) as f:
                    lines = f.readlines() + lines
            except Exception:
                pass
    lines = lines[-_n_lines:]
    lines = list(reversed(lines))
    import html as _h
    text = _h.escape("".join(lines) or "(no log entries)", quote=False).replace("{", "&#123;").replace("}", "&#125;")
    content = f"""
{nav_html}
<div class="card">
  <div class="card-h">{selected[2]} <span style="font-size:.72rem;color:var(--t2)">Last {_n_lines} lines, newest first</span></div>
  <div style="padding:0">
    <pre style="font-size:.72rem;max-height:72vh;overflow-y:auto;background:rgba(0,0,0,.4);color:#adb5bd;padding:1rem;margin:0;border-radius:0 0 var(--r) var(--r);white-space:pre;overflow-x:auto">{text}</pre>
  </div>
</div>"""
    return HTMLResponse(_base("Logs", "logs", content, user))


@app.get("/services", response_class=HTMLResponse)
async def services(request: Request):
    user = _check(request, "services")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    sys_state = _read_json(SYSTEM_STATE_PATH, {"services": {}})
    svcs = sys_state.get("services", {})
    rows = ""
    for key, friendly, _ in SERVICES:
        svc  = svcs.get(key, {})
        st   = svc.get("status","—")
        lr   = svc.get("last_run","")
        err  = (svc.get("last_error") or "")
        dc   = "d-ok" if st == "ok" else "d-err" if st == "error" else "d-off"
        ago  = _ago(lr)
        rows += f"""<tr>
          <td><div style="display:flex;align-items:center;gap:.5rem"><span class="dot {dc}"></span>{friendly}</div></td>
          <td style="font-size:.72rem;color:var(--t2)">{key}</td>
          <td style="font-size:.72rem;color:var(--t2)">{ago}</td>
          <td style="font-size:.72rem;color:var(--err)">{err[:60]}</td>
          <td><button class="btn btn-g btn-sm" onclick="restart('{key}',this)">↺ Restart</button></td>
        </tr>"""
    content = f"""
<div class="card"><div class="tbl-resp"><table class="tbl">
  <thead><tr><th>Service</th><th>Script Key</th><th>Age</th><th>Last Error</th><th>Action</th></tr></thead>
  <tbody>{rows}</tbody>
</table></div></div>
<div id="restart-out" style="margin-top:.875rem"></div>"""
    scripts = """<script>
async function restart(name,btn){
  btn.disabled=true;btn.textContent='Restarting...';
  document.getElementById('restart-out').innerHTML='<div style="background:rgba(74,124,247,.1);border:1px solid rgba(74,124,247,.2);border-radius:8px;padding:.6rem .875rem;font-size:.78rem;color:#7aa2f7">Restarting '+name+'...</div>';
  const r=await api('/api/service/restart',{name});
  btn.disabled=false;btn.textContent='↺ Restart';
  const ok=r.ok;
  document.getElementById('restart-out').innerHTML='<div style="background:rgba('+(ok?'34,197,94':'239,68,68')+',.1);border:1px solid rgba('+(ok?'34,197,94':'239,68,68')+',.2);border-radius:8px;padding:.6rem .875rem;font-size:.78rem;color:'+(ok?'#4ade80':'#f87171')+'">'+r.message+'</div>';
}
</script>"""
    return HTMLResponse(_base("Services", "services", content, user, scripts))

@app.post("/api/service/state")
async def api_service_state(request: Request):
    user = _check(request, "dashboard")
    if not _is_admin(user):
        return JSONResponse({"ok": False, "states": {}}, 403)
    mod = _control_module()
    if mod is None:
        return JSONResponse({"ok": False, "states": {}})
    try:
        raw = await asyncio.get_running_loop().run_in_executor(None, lambda: _cached_live_states(mod))
    except Exception:
        return JSONResponse({"ok": False, "states": {}})
    return JSONResponse({"ok": True, "states": {k: _live_view(raw[c]) for k, c in CONTROL_CODES.items() if c in raw}})


@app.post("/api/service/control")
async def api_service_control(request: Request):
    user = _check(request, "dashboard")
    if not _is_admin(user):
        return JSONResponse({"ok": False, "message": "Access denied"}, 403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    key, action = str(body.get("key", "")), str(body.get("action", ""))
    code = CONTROL_CODES.get(key)
    mod = _control_module()
    if code is None or action not in ("k", "r", "x") or mod is None:
        return JSONResponse({"ok": False, "message": "Not available"}, 400)

    def work():
        try:
            ctl = mod.ServiceControl()
            return ctl.restart_verified(code) if action == "r" else ctl.dispatch(action, code)
        except Exception as ex:
            return f"⚠️ {type(ex).__name__}: {str(ex)[:80]}"
    text = await asyncio.get_running_loop().run_in_executor(None, work)
    return JSONResponse({"ok": mod.reply_ok(text), "message": text})


@app.post("/api/service/restart")
async def api_restart(request: Request):
    user = _check(request, "services", "full")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "message": "Access denied"}, 403)
    name   = (await request.json()).get("name","")
    def _do_restart():
        return subprocess.run(
            [sys.executable, str(BASE / "watchdog" / "myapp_watchdog.py"),
             "--mode","restart","--service",name],
            capture_output=True, text=True, timeout=30
        )
    result = await asyncio.get_running_loop().run_in_executor(None, _do_restart)
    msg = result.stdout.strip() or result.stderr.strip() or "No output"
    return JSONResponse({"ok": result.returncode == 0, "message": msg})


@app.get("/morning-report", response_class=HTMLResponse)
async def morning_report(request: Request, fragment: bool = False):
    user = _check(request, "morning_report")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    state     = _read_json(MORNING_RPT_PATH, {"send_days": list(range(7))})
    send_days = state.get("send_days", list(range(7)))
    last_sent = state.get("last_sent_at","Never")
    days      = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
    chks = "".join(
        f'<label style="display:inline-flex;align-items:center;gap:.35rem;margin:.25rem .75rem .25rem 0;font-size:.82rem;cursor:pointer">'
        f'<input type="checkbox" id="day{i}" value="{i}" {"checked" if i in send_days else ""}>'
        f'{d}</label>'
        for i, d in enumerate(days)
    )
    content = f"""
<div class="card"><div class="card-b">
  <p style="font-size:.75rem;color:var(--t2);margin-bottom:.875rem">Morning report fires at 07:00 on checked days.</p>
  <div style="margin-bottom:1rem">{chks}</div>
  <button class="btn btn-p btn-sm" onclick="saveDays()">Save</button>
</div></div>
<div class="card"><div class="card-b">
  <div style="font-size:.78rem;color:var(--t2)">Last sent: <strong style="color:var(--text)">{last_sent}</strong></div>
</div></div>"""
    scripts = """<script>
async function saveDays(){
  const days=Array.from(document.querySelectorAll('input[type=checkbox]:checked')).map(el=>parseInt(el.value));
  const r=await api('/api/morning-report/days',{days});
  toast(r.ok?'Saved':r.error,r.ok)
}
</script>"""
    if fragment:
        return HTMLResponse(content + scripts)
    return HTMLResponse(_base("Morning Report", "morning_report", content, user, scripts))

@app.post("/api/morning-report/days")
async def api_morning(request: Request):
    user = _check(request, "morning_report", "full")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    days  = (await request.json()).get("days", list(range(7)))
    state = _read_json(MORNING_RPT_PATH, {"send_days": list(range(7))})
    state["send_days"] = days
    _write_json(MORNING_RPT_PATH, state)
    return JSONResponse({"ok": True})


try:
    import file_mover as _fm
    _fm.register(app, _base, _check, _is_admin)
except Exception as _fmex:
    print(f"[file_mover] not loaded: {_fmex}", flush=True)

try:
    import putio_ui as _pu
    _pu.register(app, _base, _check, _is_admin)
except Exception as _puex:
    print(f"[putio_ui] not loaded: {_puex}", flush=True)

@app.get("/putio", response_class=HTMLResponse)
async def putio(request: Request):
    user = _check(request, "putio")
    if not user: return RedirectResponse("/login")
    return RedirectResponse("/files?tab=putiolog", status_code=302)


@app.get("/files", response_class=HTMLResponse)
async def files_page(request: Request, tab: str = "family"):
    user = _check(request, "files")
    if not user:            return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)

    top_html = (
        '<style>.files-top{display:flex;gap:.5rem;justify-content:flex-end;margin:0}</style>' +
        '<div class="files-top">' +
        '<a href="/files?tab=family"   class="btn ' + ('btn-p' if tab == 'family' else 'btn-g') + '" style="text-decoration:none">Family Files</a>' +
        '<a href="/files?tab=putiolog" class="btn ' + ('btn-g' if tab == 'family' else 'btn-p') + '" style="text-decoration:none">Downloads</a>' +
        '</div>' +
        '<script>(function(){var h=document.querySelector(".ph"),t=document.querySelector(".files-top");if(h&&t)h.appendChild(t)})()</script>'
    )

    if tab == "family":
        import family_files_ui as _ffu
        if not _is_admin(user):
            return HTMLResponse("<h3>Access denied</h3>", 403)
        html = _base("Files", "files", top_html + _ffu.CONTENT, user, _ffu.SCRIPT)
        html = html.replace('<meta http-equiv="refresh" content="900">', "").replace(" &middot; auto-refresh every 15 min", "")
        return HTMLResponse(html)

    tabs_html = (
        '<div style="display:flex;gap:.5rem;margin-bottom:1.25rem">' +
        '<a href="/files?tab=putiolog"  class="btn ' + ('btn-p' if tab == 'putiolog'  else 'btn-g') + '" style="text-decoration:none">⬇️ put.io Log</a>' +
        '<a href="/files?tab=filemoves" class="btn ' + ('btn-p' if tab == 'filemoves' else 'btn-g') + '" style="text-decoration:none">✅ Files Completed</a>' +
        '<a href="/files?tab=putio"     class="btn ' + ('btn-p' if tab == 'putio'     else 'btn-g') + '" style="text-decoration:none">⚙️ put.io Jobs</a>' +
        '<a href="/files?tab=filemover" class="btn ' + ('btn-p' if tab == 'filemover' else 'btn-g') + '" style="text-decoration:none">🗂 File Jobs</a>' +
        '</div>'
    )

    if tab == "filemover":
        try:
            import file_mover as _fm
            body = _fm.build_mover_content(_is_admin(user))
        except Exception as e:
            body = f'<div class="card"><div class="card-b"><p style="color:var(--red)">File Mover unavailable: {e}</p></div></div>'
    elif tab == "filemoves":
        try:
            import file_mover as _fm
            body = _fm.build_moves_content()
        except Exception as e:
            body = f'<div class="card"><div class="card-b"><p style="color:var(--red)">File Moves unavailable: {e}</p></div></div>'
    elif tab == 'putiolog':
        try:
            import putio_ui as _pu
            body = _pu.build_putio_log_content()
        except Exception as e:
            body = f'<div class="card"><div class="card-b"><p style="color:var(--red)">put.io log unavailable: {e}</p></div></div>'
    else:
        try:
            import putio_ui as _pu
            body = _pu.build_putio_jobs_content(_is_admin(user))
        except Exception as e:
            body = f'<div class="card"><div class="card-b"><p style="color:var(--red)">put.io config unavailable: {e}</p></div></div>'

    page_content = top_html + tabs_html + body
    return HTMLResponse(_base("Files", "files", page_content, user))


@app.get("/settings", response_class=HTMLResponse)
async def settings(request: Request):
    user = _check(request, "settings")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    if user.get("username") != "admin@example.com":
        return HTMLResponse("<h3>Access denied</h3>", 403)
    access = _user_access(user, "settings")
    settings_data = _load_settings()
    auth_on = "checked" if settings_data.get("auth_bg_enabled", True) else ""
    main_on = "checked" if settings_data.get("main_bg_enabled", True) else ""
    opacity = settings_data.get("bg_opacity", 40)
    opacity_c      = settings_data.get("card_opacity",    15)
    text_primary   = settings_data.get("text_primary",   "226,228,233")
    text_secondary = settings_data.get("text_secondary", "156,163,175")
    text_muted_v   = settings_data.get("text_muted",     "75,85,99")
    text_accent_v  = settings_data.get("text_accent",    "74,124,247")
    card_color  = settings_data.get("card_color",  "28,32,42")
    card_color2 = settings_data.get("card_color2", "20,24,35")
    auth_exists = "✅ Uploaded" if AUTH_BG.exists() else "❌ Not uploaded"
    main_exists = "✅ Uploaded" if MAIN_BG.exists() else "❌ Not uploaded"

    bg_section = f"""
<div class="card"><div class="card-h">Background Images</div><div class="card-b">
  <p style="font-size:.75rem;color:var(--t2);margin-bottom:1rem">
    Upload images to <code>webadmin2/static/auth_bg.jpg</code> (login page) and <code>webadmin2/static/main_bg.jpg</code> (console) directly on the server.
    Recommended size: 2624×1632 or similar 16:10 aspect ratio.
  </p>
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:1rem;margin-bottom:1rem">
    <div>
      <div style="font-size:.75rem;font-weight:600;margin-bottom:.375rem">Login Page Background</div>
      <div style="font-size:.72rem;color:var(--t2);margin-bottom:.5rem">{auth_exists}</div>
      <label style="display:flex;align-items:center;gap:.5rem;font-size:.8rem;cursor:pointer">
        <label class="tog"><input type="checkbox" id="auth_bg" {auth_on} onchange="saveBg()"><span class="tog-sl"></span></label>
        Enable background
      </label>
    </div>
    <div>
      <div style="font-size:.75rem;font-weight:600;margin-bottom:.375rem">Console Background</div>
      <div style="font-size:.72rem;color:var(--t2);margin-bottom:.5rem">{main_exists}</div>
      <label style="display:flex;align-items:center;gap:.5rem;font-size:.8rem;cursor:pointer">
        <label class="tog"><input type="checkbox" id="main_bg" {main_on} onchange="saveBg()"><span class="tog-sl"></span></label>
        Enable background
      </label>
    </div>
  </div>
  <div class="fg">
    <label class="fl">Background Opacity: <strong id="op_val">{opacity}%</strong></label>
    <input type="range" min="10" max="80" value="{opacity}" id="bg_opacity"
      oninput="document.getElementById('op_val').textContent=this.value+'%'" onchange="saveBg()">
    <div style="font-size:.68rem;color:var(--t3);margin-top:.3rem">Higher = more background visible. Lower = darker overlay.</div>
  </div>
  <div class="fg">
    <label class="fl">Card Opacity: <strong id="co_val">{opacity_c}%</strong></label>
    <input type="range" min="1" max="30" value="{opacity_c}" id="card_opacity"
      oninput="document.getElementById('co_val').textContent=this.value+'%'" onchange="saveBg()">
    <div style="font-size:.68rem;color:var(--t3);margin-top:.3rem">Higher = more opaque cards. Lower = more transparent (shows background through cards).</div>
    <div class="fg">
    <input type="hidden" class="cc-color1-val" value="{card_color}">
    <label class="fl">Card Colour (primary rows) — Graphite</label>
    <div style="display:flex;flex-wrap:wrap;gap:.25rem;margin-top:.3rem"><div class="cc-opt" data-color="22,24,30" title="Graphite 1" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(22,24,30);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="35,38,46" title="Graphite 2" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(35,38,46);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="52,55,64" title="Graphite 3" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(52,55,64);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="72,75,85" title="Graphite 4" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(72,75,85);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="100,103,113" title="Graphite 5" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(100,103,113);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="140,143,153" title="Graphite 6" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(140,143,153);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="185,188,195" title="Light" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(185,188,195);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="225,226,230" title="Near White" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(225,226,230);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div></div>
    <label class="fl" style="margin-top:.5rem">Teal scale</label>
    <div style="display:flex;flex-wrap:wrap;gap:.25rem;margin-top:.3rem"><div class="cc-opt" data-color="12,28,32" title="Teal 1" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(12,28,32);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="18,45,52" title="Teal 2" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(18,45,52);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="25,65,75" title="Teal 3" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(25,65,75);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="35,90,103" title="Teal 4" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(35,90,103);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="55,120,135" title="Teal 5" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(55,120,135);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="85,155,168" title="Teal 6" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(85,155,168);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="140,195,205" title="Light Teal" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(140,195,205);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc-opt" data-color="200,225,228" title="Near White Teal" onclick="selectCCopt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(200,225,228);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div></div>
    </div>
    <div class="fg">
    <input type="hidden" class="cc-color2-val" value="{card_color2}">
    <label class="fl">Card Colour (alternating rows) — Graphite</label>
    <div style="display:flex;flex-wrap:wrap;gap:.25rem;margin-top:.3rem"><div class="cc2-opt" data-color="22,24,30" title="Graphite 1" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(22,24,30);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="35,38,46" title="Graphite 2" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(35,38,46);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="52,55,64" title="Graphite 3" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(52,55,64);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="72,75,85" title="Graphite 4" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(72,75,85);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="100,103,113" title="Graphite 5" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(100,103,113);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="140,143,153" title="Graphite 6" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(140,143,153);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="185,188,195" title="Light" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(185,188,195);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="225,226,230" title="Near White" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(225,226,230);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div></div>
    <label class="fl" style="margin-top:.5rem">Teal scale</label>
    <div style="display:flex;flex-wrap:wrap;gap:.25rem;margin-top:.3rem"><div class="cc2-opt" data-color="12,28,32" title="Teal 1" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(12,28,32);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="18,45,52" title="Teal 2" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(18,45,52);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="25,65,75" title="Teal 3" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(25,65,75);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="35,90,103" title="Teal 4" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(35,90,103);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="55,120,135" title="Teal 5" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(55,120,135);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="85,155,168" title="Teal 6" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(85,155,168);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="140,195,205" title="Light Teal" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(140,195,205);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div><div class="cc2-opt" data-color="200,225,228" title="Near White Teal" onclick="selectCC2opt(this)" style="width:30px;height:30px;border-radius:7px;background:rgb(200,225,228);cursor:pointer;border:2px solid rgba(255,255,255,0.2);display:inline-block;margin:.2rem;box-shadow:0 2px 6px rgba(0,0,0,.5)"></div></div>
  </div>
</div></div>""" if access == "full" else ""

    pw_section = f"""
<div class="card"><div class="card-h">Change Password</div><div class="card-b">
  <form id="pwform" style="max-width:360px">
    <div class="fg"><label class="fl">Current Password</label><input class="fc" id="cur_pw" type="password"></div>
    <div class="fg"><label class="fl">New Password</label><input class="fc" id="new_pw" type="password"></div>
    <div class="fg"><label class="fl">Confirm New Password</label><input class="fc" id="con_pw" type="password"></div>
    <button class="btn btn-p btn-sm" type="button" onclick="changePw()">Update Password</button>
  </form>
</div></div>"""

    user_mgmt = ""
    if access == "full":
        users_data = _load_users()
        u_rows = "".join(
            f'<tr><td style="font-size:.8rem">{uname}</td><td><span class="bdg b-info">{u.get("role","?")}</span></td>'
            f'<td><input class="fc" id="npw_{i}" type="password" placeholder="New password" style="max-width:180px"></td>'
            f'<td><button class="btn btn-g btn-sm" onclick="resetPw(\'{uname}\',{i})">Reset</button></td></tr>'
            for i, (uname, u) in enumerate(users_data.items())
        )
        user_mgmt = f"""<div class="card"><div class="card-h">User Password Management</div><div class="card-b">
<table class="tbl"><thead><tr><th>Username</th><th>Role</th><th>New Password</th><th></th></tr></thead>
<tbody>{u_rows}</tbody></table></div></div>"""

    text_section = (
        '<div class="card"><div class="card-h">Text Colours</div><div class="card-b">'
        + '<p style="font-size:.72rem;color:var(--t2);margin-bottom:1rem">Changes apply immediately. Reload after saving.</p>'
        + '<div class="fg"><input type="hidden" class="tc-primary-val" value="'
        + text_primary
        + '"><label class="fl">Primary text (body, card content)</label>'
        + '<div style="display:flex;flex-wrap:wrap;margin-top:.3rem">'
        + '<div class="tc-p-sw" data-color="255,255,255" data-cls="tc-p-sw" title="White" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(255,255,255);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-p-sw" data-color="240,241,244" data-cls="tc-p-sw" title="Near white" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(240,241,244);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-p-sw" data-color="226,228,233" data-cls="tc-p-sw" title="Default" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(226,228,233);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-p-sw" data-color="200,202,208" data-cls="tc-p-sw" title="Soft" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(200,202,208);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-p-sw" data-color="170,172,178" data-cls="tc-p-sw" title="Medium" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(170,172,178);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-p-sw" data-color="140,142,148" data-cls="tc-p-sw" title="Dimmer" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(140,142,148);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div>'
        + '</div></div>'
        + '<div class="fg"><input type="hidden" class="tc-secondary-val" value="'
        + text_secondary
        + '"><label class="fl">Secondary text (nav links, labels)</label>'
        + '<div style="display:flex;flex-wrap:wrap;margin-top:.3rem">'
        + '<div class="tc-s-sw" data-color="185,190,200" data-cls="tc-s-sw" title="Bright" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(185,190,200);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-s-sw" data-color="156,163,175" data-cls="tc-s-sw" title="Default" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(156,163,175);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-s-sw" data-color="130,137,150" data-cls="tc-s-sw" title="Medium" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(130,137,150);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-s-sw" data-color="100,107,120" data-cls="tc-s-sw" title="Dimmer" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(100,107,120);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-s-sw" data-color="75,82,95" data-cls="tc-s-sw" title="Dark" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(75,82,95);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div>'
        + '</div></div>'
        + '<div class="fg"><input type="hidden" class="tc-muted-val" value="'
        + text_muted_v
        + '"><label class="fl">Muted text (hints, timestamps, section headers)</label>'
        + '<div style="display:flex;flex-wrap:wrap;margin-top:.3rem">'
        + '<div class="tc-m-sw" data-color="120,130,145" data-cls="tc-m-sw" title="Bright" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(120,130,145);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-m-sw" data-color="95,105,118" data-cls="tc-m-sw" title="Med-bright" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(95,105,118);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-m-sw" data-color="75,85,99" data-cls="tc-m-sw" title="Default" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(75,85,99);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-m-sw" data-color="55,65,78" data-cls="tc-m-sw" title="Darker" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(55,65,78);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-m-sw" data-color="40,50,63" data-cls="tc-m-sw" title="Very dark" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(40,50,63);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div>'
        + '</div></div>'
        + '<div class="fg"><input type="hidden" class="tc-accent-val" value="'
        + text_accent_v
        + '"><label class="fl">Accent colour (active nav, buttons, links)</label>'
        + '<div style="display:flex;flex-wrap:wrap;margin-top:.3rem">'
        + '<div class="tc-a-sw" data-color="74,124,247" data-cls="tc-a-sw" title="Blue (default)" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(74,124,247);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-a-sw" data-color="56,189,248" data-cls="tc-a-sw" title="Sky blue" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(56,189,248);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-a-sw" data-color="35,155,168" data-cls="tc-a-sw" title="Teal" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(35,155,168);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-a-sw" data-color="130,100,240" data-cls="tc-a-sw" title="Purple" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(130,100,240);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-a-sw" data-color="52,211,153" data-cls="tc-a-sw" title="Green" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(52,211,153);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div><div class="tc-a-sw" data-color="250,140,74" data-cls="tc-a-sw" title="Amber" onclick="selectTC(this)" style="width:28px;height:28px;border-radius:50%;background:rgb(250,140,74);cursor:pointer;border:2px solid rgba(255,255,255,.2);display:inline-block;margin:.15rem;box-shadow:0 2px 4px rgba(0,0,0,.4)"></div>'
        + '</div></div>'
        + '</div></div>'
    ) if access == "full" else ""
    content = bg_section + text_section

    scripts = """<script>
function selectCCopt(el){
  document.querySelectorAll(".cc-opt").forEach(function(e){e.style.border="2px solid rgba(255,255,255,0.2)"});
  el.style.border="3px solid #4a7cf7";
  document.querySelector(".cc-color1-val").value=el.dataset.color;
  saveBg();
}
function selectCC2opt(el){
  document.querySelectorAll(".cc2-opt").forEach(function(e){e.style.border="2px solid rgba(255,255,255,0.2)"});
  el.style.border="3px solid #4a7cf7";
  document.querySelector(".cc-color2-val").value=el.dataset.color;
  saveBg();
}
function selectTC(el){
  var cls=el.dataset.cls;
  document.querySelectorAll("."+cls).forEach(function(e){e.style.border="2px solid rgba(255,255,255,.2)"});
  el.style.border="3px solid #4a7cf7";
  var map={"tc-p-sw":"tc-primary-val","tc-s-sw":"tc-secondary-val","tc-m-sw":"tc-muted-val","tc-a-sw":"tc-accent-val"};
  document.querySelector("."+map[cls]).value=el.dataset.color;
  saveBg();
}
function selectColor(el){
  var els=document.querySelectorAll(".cc-opt");
  for(var i=0;i<els.length;i++){els[i].style.border="2px solid transparent";els[i].classList.remove("selected")}
  el.style.border="2px solid #4a7cf7";
  el.classList.add("selected");
  saveBg();
}
</script>
""" + f"""<script>
async function saveBg(){{
  const r=await api('/api/settings/save',{{
    auth_bg_enabled:document.getElementById('auth_bg')?.checked,
    main_bg_enabled:document.getElementById('main_bg')?.checked,
    bg_opacity:parseInt(document.getElementById('bg_opacity')?.value||40),
    card_opacity:parseInt(document.getElementById('card_opacity')?.value||88),
    card_color:document.querySelector('.cc-color1-val')?.value||'28,32,42',
    card_color2:document.querySelector('.cc-color2-val')?.value||'20,24,35',
    text_primary:document.querySelector('.tc-primary-val')?.value||'226,228,233',
    text_secondary:document.querySelector('.tc-secondary-val')?.value||'156,163,175',
    text_muted:document.querySelector('.tc-muted-val')?.value||'75,85,99',
    text_accent:document.querySelector('.tc-accent-val')?.value||'74,124,247'
  }});
  toast(r.ok?'Settings saved':'Error',r.ok)
}}
async function changePw(){{
  const cur=document.getElementById('cur_pw').value;
  const nw=document.getElementById('new_pw').value;
  const cn=document.getElementById('con_pw').value;
  if(nw!==cn){{toast('Passwords do not match',false);return}}
  const r=await api('/api/settings/change-password',{{current:cur,new_pw:nw}});
  toast(r.ok?'Password updated':'Error: '+r.error,r.ok);
  if(r.ok){{document.getElementById('cur_pw').value='';document.getElementById('new_pw').value='';document.getElementById('con_pw').value=''}}
}}
async function resetPw(uname,i){{
  const pw=document.getElementById('npw_'+i).value;
  if(!pw){{toast('Enter a password',false);return}}
  const r=await api('/api/settings/reset-user-password',{{username:uname,new_pw:pw}});
  toast(r.ok?'Password reset for '+uname:'Error: '+r.error,r.ok);
  if(r.ok)document.getElementById('npw_'+i).value='';
}}
</script>"""
    scripts += '<script>document.addEventListener("DOMContentLoaded",function(){[["tc-primary-val","tc-p-sw"],["tc-secondary-val","tc-s-sw"],["tc-muted-val","tc-m-sw"],["tc-accent-val","tc-a-sw"],["cc-color1-val","cc-opt"],["cc-color2-val","cc2-opt"]].forEach(function(pair){var v=document.querySelector("."+pair[0])?.value;if(!v)return;document.querySelectorAll("."+pair[1]).forEach(function(e){e.style.border=e.dataset.color===v?"3px solid #4a7cf7":"2px solid rgba(255,255,255,.2)";});});});</script>'
    return HTMLResponse(_base("Settings", "settings", content, user, scripts))

@app.post("/api/settings/save")
async def api_settings_save(request: Request):
    user = _check(request, "settings", "limited")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    if user.get("username") != "admin@example.com":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    data = await request.json()
    settings_data = _load_settings()
    if _user_access(user, "settings") == "full":
        settings_data["auth_bg_enabled"] = bool(data.get("auth_bg_enabled", True))
        settings_data["main_bg_enabled"] = bool(data.get("main_bg_enabled", True))
        settings_data["bg_opacity"]      = max(10, min(80, int(data.get("bg_opacity", 40))))
        settings_data["card_opacity"]   = max(1, min(30, int(data.get("card_opacity", 15))))
        settings_data["text_primary"]   = data.get("text_primary",   "226,228,233")
        settings_data["text_secondary"] = data.get("text_secondary", "156,163,175")
        settings_data["text_muted"]     = data.get("text_muted",     "75,85,99")
        settings_data["text_accent"]    = data.get("text_accent",    "74,124,247")
        allowed = ['22,24,30', '35,38,46', '52,55,64', '72,75,85', '100,103,113', '140,143,153', '185,188,195', '225,226,230', '12,28,32', '18,45,52', '25,65,75', '35,90,103', '55,120,135', '85,155,168', '140,195,205', '200,225,228']
        cc  = data.get("card_color",  "28,32,42")
        cc2 = data.get("card_color2", "20,24,35")
        settings_data["card_color"]  = cc  if cc  in allowed else "28,32,42"
        settings_data["card_color2"] = cc2 if cc2 in allowed else "20,24,35"
    _save_settings(settings_data)
    return JSONResponse({"ok": True})

@app.post("/api/settings/change-password")
async def api_change_pw(request: Request):
    user = _session_user(request)
    if not user:
        return JSONResponse({"ok": False, "error": "Not logged in"}, 403)
    data = await request.json()
    users = _load_users()
    uname = user["username"]
    u = users.get(uname)
    if not u or not _verify_pw(data.get("current",""), u["hash"]):
        return JSONResponse({"ok": False, "error": "Current password incorrect"})
    nw = data.get("new_pw","")
    if len(nw) < 6:
        return JSONResponse({"ok": False, "error": "New password too short (min 6 chars)"})
    users[uname]["hash"] = _hash_pw(nw)
    _save_users(users)
    return JSONResponse({"ok": True})

@app.post("/api/settings/reset-user-password")
async def api_reset_user_pw(request: Request):
    user = _check(request, "settings", "full")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    data  = await request.json()
    uname = data.get("username","").strip().lower()
    nw    = data.get("new_pw","")
    if len(nw) < 6:
        return JSONResponse({"ok": False, "error": "Password too short (min 6 chars)"})
    users = _load_users()
    if uname not in users:
        return JSONResponse({"ok": False, "error": "User not found"})
    users[uname]["hash"] = _hash_pw(nw)
    _save_users(users)
    return JSONResponse({"ok": True})



@app.get("/users", response_class=HTMLResponse)
@app.get("/admin/credentials", response_class=HTMLResponse)
async def users_page(request: Request):
    user = _check(request, "users")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    if user.get("username") != "admin@example.com":
        return HTMLResponse("<h3>Access denied</h3>", 403)

    pw_section = """
<div class="card"><div class="card-h">Change Password</div><div class="card-b">
  <form id="pwform" style="max-width:360px">
    <div class="fg"><label class="fl">Current Password</label><input class="fc" id="cur_pw" type="password"></div>
    <div class="fg"><label class="fl">New Password</label><input class="fc" id="new_pw" type="password"></div>
    <div class="fg"><label class="fl">Confirm New Password</label><input class="fc" id="con_pw" type="password"></div>
    <button class="btn btn-p btn-sm" type="button" onclick="changePw()">Update Password</button>
  </form>
</div></div>"""

    users_data = _load_users()
    u_rows = "".join(
        f'<tr><td style="font-size:.8rem">{uname}</td><td><span class="bdg b-info">{u.get("role","?")}</span></td>'
        f'<td><input class="fc" id="npw_{i}" type="password" placeholder="New password" style="max-width:180px"></td>'
        f'<td><button class="btn btn-g btn-sm" onclick="resetPw(\'{uname}\',{i})">Reset</button></td></tr>'
        for i, (uname, u) in enumerate(users_data.items())
    )
    user_mgmt = f"""<div class="card"><div class="card-h">User Password Management</div><div class="card-b">
<table class="tbl"><thead><tr><th>Username</th><th>Role</th><th>New Password</th><th></th></tr></thead>
<tbody>{u_rows}</tbody></table></div></div>"""

    content = pw_section + user_mgmt
    scripts = """<script>
async function changePw(){
  const cur=document.getElementById('cur_pw').value;
  const nw=document.getElementById('new_pw').value;
  const cn=document.getElementById('con_pw').value;
  if(nw!==cn){toast('Passwords do not match',false);return}
  const r=await api('/api/settings/change-password',{current:cur,new_pw:nw});
  toast(r.ok?'Password updated':'Error: '+r.detail,r.ok)
}
async function resetPw(uname,i){
  const pw=document.getElementById('npw_'+i).value;
  if(!pw){toast('Enter a password',false);return}
  const r=await api('/api/settings/reset-user-password',{username:uname,new_pw:pw});
  toast(r.ok?'Password reset':'Error',r.ok)
}
</script>"""
    return HTMLResponse(_base("Users", "users", content, user, scripts))

@app.get("/admin", response_class=HTMLResponse)
async def admin_redirect(request: Request):
    return RedirectResponse("/access-control")

@app.get("/access-control", response_class=HTMLResponse)
async def access_control(request: Request):
    user = _check(request, "access_control")
    if not user:       return RedirectResponse("/login")
    if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
    rbac = _load_rbac()
    PAGES = [p for p in DEFAULT_RBAC.keys() if p not in HARD_ADMIN_ONLY]
    ROLES = ["adult2", "child1"]
    LVLS  = ["none", "view", "limited", "full"]
    rows  = ""
    for page in PAGES:
        perms = rbac.get(page, {})
        cells = ""
        for role in ROLES:
            cur = perms.get(role, "none")
            opts = "".join(f'<option {"selected" if cur==l else ""} value="{l}">{l}</option>' for l in LVLS)
            cells += f'<td><select class="fc" id="ac_{page}_{role}" style="font-size:.72rem">{opts}</select></td>'
        rows += f"<tr><td style='font-size:.8rem'>{page.replace('_',' ').title()}</td>{cells}</tr>"
    hs_rows = "".join(
        f'<tr><td style="font-size:.8rem">{p.replace("_"," ").title()}</td>'
        f'<td><span class="bdg b-err">Admin only — hard stop</span></td>'
        f'<td><span class="bdg b-err">Admin only — hard stop</span></td></tr>'
        for p in HARD_ADMIN_ONLY
    )
    content = f"""
<div class="card"><div class="card-h">Page Access Control <span style="font-size:.72rem;color:var(--t2)">Admin always has full access</span></div>
<div class="tbl-resp"><table class="tbl">
  <thead><tr><th>Page</th><th>Adult2</th><th>Child1</th></tr></thead>
  <tbody>
    {rows}
    <tr><td colspan="3" style="padding:.75rem;font-size:.72rem;color:var(--t3)">Hard stops — cannot be changed</td></tr>
    {hs_rows}
  </tbody>
</table></div>
<div style="padding:.875rem"><button class="btn btn-p btn-sm" onclick="saveRbac()">💾 Save Access Control</button>
<span style="font-size:.72rem;color:var(--t2);margin-left:.75rem">none=no access, view=read-only, limited=create/edit, full=all including delete</span>
</div></div>"""
    scripts = f"""<script>
const PAGES = {json.dumps(PAGES)};
const ROLES = {json.dumps(ROLES)};
async function saveRbac(){{
  const rbac={{}};
  for(const p of PAGES){{rbac[p]={{}};for(const r of ROLES)rbac[p][r]=document.getElementById('ac_'+p+'_'+r).value}}
  const res=await api('/api/access-control/save',rbac);
  toast(res.ok?'Access control saved':'Error',res.ok)
}}
</script>"""
    return HTMLResponse(_base("Access Control", "access_control", content, user, scripts))

@app.post("/api/access-control/save")
async def api_rbac_save(request: Request):
    user = _check(request, "access_control", "full")
    if not user or user == "forbidden":
        return JSONResponse({"ok": False, "error": "Access denied"}, 403)
    data = await request.json()
    _save_rbac(data)
    return JSONResponse({"ok": True})


if __name__ == "__main__":
    uvicorn.run("app:app", host=BIND_HOST, port=BIND_PORT, reload=False, log_level="info")
