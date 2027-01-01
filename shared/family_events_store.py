#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Events store
shared/family_events_store.py

"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Optional

import shared.queue_sqlite as queue_sqlite
from shared import fe_attachments as fa

BASE_DIR   = Path(os.environ.get("MYAPP_BASE", Path.home() / "Automations-v2"))
SHARED_DIR = BASE_DIR / "shared"
STATE_DIR  = BASE_DIR / "state"

CONFIG_PATH    = SHARED_DIR / "family_events_config.json"
REVIEW_PATH    = STATE_DIR / "family_events_review.json"
SYNC_PATH      = STATE_DIR / "family_events_sync.json"
REMINDERS_PATH = STATE_DIR / "family_events_reminders.json"
CONTACTS_PATH  = SHARED_DIR / "contacts.json"

SECTIONS = ["bank", "school", "schoolholidays", "birthdays", "anniversaries", "reminders", "tv", "parties",
            "bookings", "other"]
PERSONAL = "personal"
SECTION_NAMES = {
    "bank": "Bank holidays", "school": "School", "schoolholidays": "School holidays", "birthdays": "Birthdays",
    "anniversaries": "Anniversaries", "reminders": "Reminders", "tv": "TV", "parties": "Parties",
    "bookings": "Bookings", "other": "Other", PERSONAL: "Personal",
}
SECTION_PREFIX = {"bank": "BH", "school": "SC", "schoolholidays": "SH", "birthdays": "BD", "anniversaries": "AN",
                  "reminders": "RM", "tv": "TV", "parties": "PT", "bookings": "BK", "other": "OT", PERSONAL: "PE"}
EVENT_TYPES = ["Meal / Dining", "Party", "Holiday / Travel", "Air Travel", "School", "School Holiday",
               "Sport / Activity", "Concert / Show", "Medical", "Meeting", "Shopping",
               "Family", "Bank Holiday", "Other", "Reminder"]
REC_TYPES   = ["Bank Holiday", "Anniversary", "Birthday", "Renewal", "Subscription", "Other"]
ALL_TYPES   = ["Birthday", "Anniversary", "Renewal", "Subscription", "Reminder", "Meal / Dining",
               "Concert / Show", "Holiday / Travel", "Air Travel", "Party", "School", "School Holiday", "Bank Holiday",
               "Sport / Activity", "Medical", "Meeting", "Shopping", "Family", "Other"]
TYPE_SECTION = {
    "Bank Holiday": "bank", "School": "school", "School Holiday": "schoolholidays", "Birthday": "birthdays",
    "Anniversary": "anniversaries", "Renewal": "reminders", "Subscription": "reminders", "Reminder": "reminders",
    "Party": "parties", "Meal / Dining": "bookings", "Concert / Show": "bookings", "Holiday / Travel": "bookings", "Air Travel": "bookings",
    "Sport / Activity": "other", "Medical": "other", "Meeting": "other", "Shopping": "other",
    "Family": "other", "Other": "other",
}
YEARLY_TYPES = {"Birthday", "Anniversary", "Renewal", "Subscription"}


def section_for(type_: str) -> str:
    return TYPE_SECTION.get(type_, "other")
SHOW_AS     = ["Free", "Busy", "Out of Office"]
SEND_TO     = ["Cal", "Msg", "Both"]
WHO_KEYS    = ["admin", "adult2", "child1"]
NAME_OF     = {"admin": "Admin", "adult2": "Adult2", "child1": "Child1", "family": "Family"}
FAMILY_KEY  = "family"
ROLE_OWNER  = {"admin": "admin", "adult2": "adult2", "child1": "child1", "child1": "child1"}

OUTLOOK_ALERTS = [0, 5, 10, 15, 30, 45, 60, 90, 120, 180, 240, 300, 360, 420, 480,
                  540, 600, 660, 720, 1080, 1440, 2880, 4320, 5760, 10080, 20160]

UNIT_MIN = {"minute": 1, "hour": 60, "day": 1440, "week": 10080}
OWNERS = ["admin", "adult2", "child1"]
LIMITS = {"title": 2000, "location": 200, "notes": 1000, "msg_text": 2000}

QUIET_START_HOUR = 7
QUIET_END_HOUR   = 22
EVENING_SEND     = time(21, 0)


def cm(n: int, u: str = "minute") -> dict:
    return {"k": "b", "n": n, "u": u}


def cc(day: str, t: str) -> dict:
    return {"k": "c", "day": day, "t": t}


def cd(n: int, u: str, t: str = "12:00") -> dict:
    """Day-based reminder: n days (or weeks) before the day, sent at time t.  (1 day before at 12:00 is stored
    as the older kind cc("prior", "12:00"), so reminders already sent are never sent again.)"""
    return {"k": "d", "n": n, "u": u, "t": t}



def _r_compact(r: dict) -> str:
    """Serialise a TYPE_DEFAULTS reminder dict to compact prompt notation.
    e.g. {k:c,day:prior,t:09:00}  or  {k:b,n:1,u:day}"""
    k = r.get("k")
    if k == "c":
        return "{k:c,day:" + r["day"] + ",t:" + r["t"] + "}"
    if k == "d":
        return "{k:d,n:" + str(r["n"]) + ",u:" + r["u"] + ",t:" + r["t"] + "}"
    if k == "b":
        return "{k:b,n:" + str(r["n"]) + ",u:" + r["u"] + "}"
    return str(r)


SECTION_DEFAULTS = {
    "bank":      {"send_to": "Cal",  "cal": 1440, "msg": []},
    "school":    {"send_to": "Msg",  "cal": None, "msg": [cm(1, "day")]},
    "schoolholidays": {"send_to": "Both", "cal": 1440, "msg": [cc("prior", "12:00")]},
    "birthdays": {"send_to": "Both", "cal": 1440, "msg": [cc("prior", "12:00")]},
    "anniversaries": {"send_to": "Both", "cal": 1440, "msg": [cc("prior", "12:00")]},
    "reminders": {"send_to": "Msg",  "cal": None, "msg": [cm(1, "day")]},
    "tv":        {"send_to": "Msg",  "cal": None, "msg": [cm(1, "hour")]},
    "parties":   {"send_to": "Both", "cal": 60,   "msg": [cm(1, "day")]},
    "bookings":  {"send_to": "Both", "cal": 60,   "msg": [cm(2, "hour")]},
    "other":     {"send_to": "Msg",  "cal": None, "msg": [cm(1, "hour")]},
    PERSONAL:    {"send_to": "Msg",  "cal": None, "msg": [cm(1, "hour")]},
}

TYPE_DEFAULTS: dict = {
    "Birthday":         [cc("prior", "09:00")],
    "Anniversary":      [cc("prior", "09:00")],
    "Renewal":          [cd(21, "day", "09:00"), cd(7, "day", "09:00"), cc("prior", "09:00")],
    "Subscription":     [cd(21, "day", "09:00"), cd(7, "day", "09:00"), cc("prior", "09:00")],
    "Reminder":         [cc("prior", "09:00"), cc("same", "09:00"), cm(1, "hour")],
    "Meal / Dining":    [cc("prior", "09:00"), cc("same", "07:00"), cm(3, "hour")],
    "Concert / Show":   [cc("prior", "09:00"), cc("same", "09:00"), cm(3, "hour")],
    "Holiday / Travel": [cd(14, "day", "09:00"), cd(7, "day", "07:00"), cc("prior", "07:00")],
    "Air Travel":       [cm(1, "day"), cm(3, "hour")],
    "Party":            [cm(1, "day"), cm(2, "hour")],
    "School":           [cc("prior", "07:00"), cm(1, "hour")],
    "School Holiday":   [cd(7, "day", "09:00"), cc("prior", "17:00")],
    "Bank Holiday":     [cd(7, "day", "09:00"), cc("prior", "09:00")],
    "Sport / Activity": [cc("prior", "07:00"), cm(1, "hour")],
    "Medical":          [cc("prior", "09:00"), cc("same", "07:00"), cm(2, "hour")],
    "Meeting":          [cm(15, "minute")],
    "Shopping":         [cm(1, "hour")],
    "Family":           [cc("prior", "07:00"), cm(2, "hour")],
    "Other":            [cc("prior", "09:00"), cm(1, "hour")],
}


DEFAULT_SETTINGS = {
    "default_end_hours": 2,
    "max_msg_reminders": 3,
    "max_msg_reminders_subscription": 2,
    "max_total_reminders": 5,
    "quiet_start": QUIET_START_HOUR,
    "quiet_end": QUIET_END_HOUR,
    "prior_day_clock": "12:00",
    "calendar_backend": "outlook",
    "calendars": {"default": "Calendar"},
    "dispatcher_mode": "dry-run",
    "state_exclude_sources": ["school", "spond"],
    "review_notify": False,
    "bot_review_notify": True,
    "archive_after_days": 14,
    "format_ids": {"reminder": {"admin": 7701, "adult2": 7702, "child1": 7703},
                   "subscription_reminder": 7711, "review_notice": 7721},
}

DEFAULT_SUBSCRIPTIONS = [
    {"id": "f1", "name": "F1 race weekends", "description": "Practice, qualifying, sprint and race times.",
     "elig": "family", "named": [], "opt_in_format_ids": [6711, 6712],
     "default_msg": [cm(1, "hour")], "quiet": "evening", "message_text": ""},
    {"id": "rugby", "name": "Rugby (Nationals)", "description": "National test match kick-offs.",
     "elig": "family", "named": [], "opt_in_format_ids": [7111, 7112],
     "default_msg": [cm(2, "hour")], "quiet": "evening", "message_text": ""},
]

EMOJI = {"Meal / Dining": "🍽️", "Party": "🎉", "Holiday / Travel": "🏨", "Air Travel": "✈️", "School": "🎒",
         "School Holiday": "🏖️", "Sport / Activity": "🏅", "Concert / Show": "🎭",
         "Medical": "🏥", "Meeting": "📅", "Shopping": "🛒", "Family": "👪",
         "Bank Holiday": "🏦", "Birthday": "🎂", "Anniversary": "💍", "Renewal": "🔁",
         "Subscription": "💳", "Reminder": "⏰", "Other": "📌"}

EDITABLE_FIELDS = ["title", "type", "start_date", "start_time", "end_date", "end_time",
                   "all_day", "repeats_yearly", "location", "notes", "who",
                   "send_to", "show_as", "cal_alert", "msg_reminders", "quiet", "msg_text", "to", "timezone", "end_timezone"]
FIELD_LABELS = {"title": "Title", "type": "Type", "start_date": "Date", "start_time": "Start time",
                "end_date": "End date", "end_time": "End time", "all_day": "All day",
                "repeats_yearly": "Repeats yearly", "location": "Location", "notes": "Notes",
                "who": "Who gets it", "send_to": "Send to",
                "show_as": "Show as", "cal_alert": "Calendar alert",
                "msg_reminders": "Message reminders", "quiet": "Quiet hours",
                "msg_text": "Message text", "to": "Who gets it", "timezone": "Start timezone", "end_timezone": "End timezone"}



def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return copy.deepcopy(default) if default is not None else {}


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@contextmanager
def locked(path: Path, default: Any = None):
    """Exclusive lock + read; yields the data; writes it back on clean exit only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = open(str(path) + ".lock", "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = read_json(path, default if default is not None else {})
        yield data
        _atomic_write(path, data)
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        finally:
            lock.close()


def queue_append(entries: list) -> None:
    """Add messages to the SQLite message queue (state/message_queue.db)."""
    queue_sqlite.enqueue(entries)



def empty_config() -> dict:
    return {"meta": {"schema": 1, "created": now_iso(), "updated": now_iso(), "seq": {}},
            "settings": copy.deepcopy(DEFAULT_SETTINGS),
            "subscriptions": copy.deepcopy(DEFAULT_SUBSCRIPTIONS),
            "entries": []}


def _fill_config(cfg: dict) -> dict:
    """Make sure every expected key exists (forward compatible)."""
    cfg.setdefault("meta", {"schema": 1, "created": now_iso(), "updated": now_iso()})
    cfg["meta"].setdefault("seq", {})
    st = cfg.setdefault("settings", {})
    for k, v in DEFAULT_SETTINGS.items():
        if k not in st:
            st[k] = copy.deepcopy(v)
    cfg.setdefault("subscriptions", copy.deepcopy(DEFAULT_SUBSCRIPTIONS))
    cfg.setdefault("entries", [])
    return cfg


def load_config() -> dict:
    return _fill_config(read_json(CONFIG_PATH, empty_config()))


@contextmanager
def edit_config():
    with locked(CONFIG_PATH, empty_config()) as cfg:
        _fill_config(cfg)
        yield cfg
        cfg["meta"]["updated"] = now_iso()


def load_contacts() -> list:
    raw = read_json(CONTACTS_PATH, {})
    return raw if isinstance(raw, list) else raw.get("contacts", [])



def next_id(cfg: dict, section: str) -> str:
    prefix = SECTION_PREFIX.get(section, "FE")
    used = {e["id"] for e in cfg["entries"]}
    seq = cfg["meta"]["seq"].get(prefix, 0)
    while True:
        seq += 1
        cand = f"{prefix}-{seq:03d}"
        if cand not in used:
            cfg["meta"]["seq"][prefix] = seq
            return cand



def pdate(s) -> Optional[date]:
    if isinstance(s, datetime):
        return s.date()
    if isinstance(s, date):
        return s
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def ptime(s) -> Optional[time]:
    if isinstance(s, datetime):
        return s.time().replace(second=0, microsecond=0)
    if isinstance(s, time):
        return s.replace(second=0, microsecond=0)
    if not s:
        return None
    m = re.match(r"^\s*(\d{1,2}):(\d{2})", str(s))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return time(h, mi) if 0 <= h < 24 and 0 <= mi < 60 else None


def tstr(t: Optional[time]) -> str:
    return t.strftime("%H:%M") if t else ""


def occurrence_dates(e: dict, frm: date, to: date) -> list:
    """Start dates of an entry that fall in [frm, to].  Yearly entries repeat on day/month."""
    sd = pdate(e.get("start_date"))
    if not sd:
        return []
    if not e.get("repeats_yearly"):
        return [sd] if frm <= sd <= to else []
    out = []
    for y in range(frm.year, to.year + 1):
        try:
            d = date(y, sd.month, sd.day)
        except ValueError:
            continue
        if frm <= d <= to:
            out.append(d)
    return out


def start_dt(e: dict, occ: Optional[date] = None) -> Optional[datetime]:
    d = occ or pdate(e.get("start_date"))
    if not d:
        return None
    t = ptime(e.get("start_time")) if not e.get("all_day") else None
    dt = datetime.combine(d, t or time(0, 0))
    tz = e.get("timezone")
    if tz and tz not in ("Europe/London", "UTC"):
        try:
            from zoneinfo import ZoneInfo
            dt = dt.replace(tzinfo=ZoneInfo(tz)).astimezone(ZoneInfo("Europe/London")).replace(tzinfo=None)
        except Exception:
            pass
    return dt


def end_dt(e: dict, occ: Optional[date] = None) -> Optional[datetime]:
    sd = pdate(e.get("start_date"))
    ed = pdate(e.get("end_date")) or sd
    if not sd:
        return None
    d0 = occ or sd
    ed_occ = d0 + (ed - sd) if ed else d0
    if e.get("all_day"):
        return datetime.combine(ed_occ, time(23, 59))
    t = ptime(e.get("end_time"))
    if t is None:
        s = start_dt(e, d0)
        return s + timedelta(hours=DEFAULT_SETTINGS["default_end_hours"]) if s else None
    dt = datetime.combine(ed_occ, t)
    tz = e.get("end_timezone") or e.get("timezone")
    if tz and tz not in ("Europe/London", "UTC"):
        try:
            from zoneinfo import ZoneInfo
            dt = dt.replace(tzinfo=ZoneInfo(tz)).astimezone(ZoneInfo("Europe/London")).replace(tzinfo=None)
        except Exception:
            pass
    return dt


def apply_default_end(e: dict, hours: int = 2) -> bool:
    """Timed entry with a start but no end gets start + hours (rolls the end date past midnight)."""
    if e.get("all_day") or not ptime(e.get("start_time")) or ptime(e.get("end_time")):
        return False
    s = start_dt(e)
    if not s:
        return False
    end = s + timedelta(hours=hours)
    e["end_time"] = tstr(end.time())
    ed = pdate(e.get("end_date")) or s.date()
    e["end_date"] = (end.date() if end.date() > ed else ed).isoformat()
    return True


def set_end_to_start(e: dict) -> bool:
    """A message-only entry with a start time but no end time ends when it starts (no calendar block to fill)."""
    if e.get("all_day") or not ptime(e.get("start_time")) or ptime(e.get("end_time")):
        return False
    e["end_time"] = tstr(ptime(e["start_time"]))
    e["end_date"] = e.get("end_date") or e.get("start_date") or ""
    return True



def snap_alert(minutes: int) -> int:
    return min(OUTLOOK_ALERTS, key=lambda m: (abs(m - minutes), m))


def alert_label(minutes: Optional[int]) -> str:
    if minutes is None:
        return "No alert"
    if minutes == 0:
        return "At the start (0 minutes)"
    if minutes < 60:
        return f"{minutes} minutes before"
    if minutes % 10080 == 0:
        n = minutes // 10080
        return f"{n} week{'s' if n != 1 else ''} before"
    if minutes % 1440 == 0:
        n = minutes // 1440
        return f"{n} day{'s' if n != 1 else ''} before"
    h = minutes / 60
    return f"{h:g} hour{'s' if h != 1 else ''} before"


def reminder_text(r: dict) -> str:
    if r.get("k") == "b":
        n, u = r["n"], r["u"]
        return f"{n} {u}{'' if n == 1 else 's'} before"
    if r.get("k") == "d":
        return f"{r['t']}, {r['n']} {r['u']}{'' if r['n'] == 1 else 's'} before"
    return f"{r['t']} on the day" if r.get("day") == "same" else f"{r['t']} the day before"


def reminder_minutes(r: dict) -> int:
    return r["n"] * UNIT_MIN[r["u"]]


def clean_reminder(r: dict, warns: list, errs: list) -> Optional[dict]:
    if not isinstance(r, dict):
        return None
    _text = str(r.get("text") or "").strip()[:2000] or None
    _to = [k for k in (r.get("to") or []) if k in _valid_who_keys() and k != FAMILY_KEY] or None
    def _with_text(d: dict) -> dict:
        if _text:
            d["text"] = _text
        if _to:
            d["to"] = _to
        return d
    if r.get("k") == "b":
        try:
            n = int(r.get("n"))
        except (TypeError, ValueError):
            errs.append("A message reminder has no amount.")
            return None
        u = str(r.get("u", "")).rstrip("s")
        if u not in UNIT_MIN:
            errs.append("A message reminder has no unit.")
            return None
        if n < 0 or n > 9999:
            errs.append("A message reminder amount is out of range.")
            return None
        return _with_text(cm(n, u))
    if r.get("k") == "d":
        t = ptime(r.get("t"))
        u = str(r.get("u", "")).rstrip("s")
        try:
            n = int(r.get("n"))
        except (TypeError, ValueError):
            errs.append("A day-based message reminder has no amount.")
            return None
        if not t or u not in ("day", "week"):
            errs.append("A day-based message reminder needs days or weeks and a time.")
            return None
        if n < 1 or n > 60:
            errs.append("A day-based message reminder amount is out of range.")
            return None
        return _with_text(cd(n, u, tstr(t)))
    if r.get("k") == "c":
        t = ptime(r.get("t"))
        day = r.get("day")
        if not t or day not in ("same", "prior"):
            errs.append("A message reminder has no time.")
            return None
        return _with_text(cc(day, tstr(t)))
    errs.append("Unknown reminder type.")
    return None



def sub_by_id(cfg: dict, sid: str) -> Optional[dict]:
    return next((s for s in cfg["subscriptions"] if s["id"] == sid), None)


def contact_key(c: dict) -> Optional[str]:
    for k in WHO_KEYS:
        if k in (c.get("tags") or []):
            return k
    return None


def contact_name(c: dict) -> str:
    return c.get("friendly_name") or c.get("full_name") or "?"


def is_family(c: dict) -> bool:
    return c.get("status") == "whitelist"


def eligible(sub: dict, c: dict) -> bool:
    el = sub.get("elig", "family")
    if el == "family+grey":
        return c.get("status") in ("whitelist", "greylist")
    if el == "named":
        return contact_name(c) in (sub.get("named") or [])
    return is_family(c)


def is_subscribed(sub: dict, c: dict) -> bool:
    return bool(set(c.get("subscriptions") or []) & set(sub.get("opt_in_format_ids") or []))


def sub_recipients(sub: dict, contacts: list) -> dict:
    """Split contacts into: receiving now, eligible but not subscribed, subscribed but no longer eligible."""
    get, not_sub, lost = [], [], []
    for c in contacts:
        el, sb = eligible(sub, c), is_subscribed(sub, c)
        if el and sb:
            get.append(c)
        elif el:
            not_sub.append(c)
        elif sb:
            lost.append(c)
    return {"get": get, "not_subscribed": not_sub, "no_longer_eligible": lost}


def contact_choices(contacts: list) -> list:
    """People Admin may pick as recipients on his own tab: family and grey list."""
    return [{"name": contact_name(c), "status": c.get("status")} for c in contacts
            if c.get("status") in ("whitelist", "greylist") and primary_identity(c)]


def extended_who(contacts: list) -> list:
    """Greylist contacts with fe_enabled=True — secondary row in Family Events who picker."""
    return [
        {"k": c["fe_key"], "n": c.get("friendly_name") or c.get("full_name") or "?",
         "emoji": c.get("emoji") or "\U0001f9d1"}
        for c in contacts
        if c.get("fe_enabled") and c.get("fe_key") and c.get("status") == "greylist"
    ]


def _valid_who_keys(contacts: Optional[list] = None) -> list:
    """All valid who-keys: core family plus fe_enabled greylist contacts."""
    if contacts is None:
        try:
            contacts = load_contacts()
        except Exception:
            return list(WHO_KEYS) + [FAMILY_KEY]
    ext = [c["fe_key"] for c in contacts if c.get("fe_enabled") and c.get("fe_key")]
    return WHO_KEYS + [FAMILY_KEY] + [k for k in ext if k not in WHO_KEYS]


def recipients(e: dict, cfg: dict, contacts: list) -> list:
    """Contacts who receive MESSAGES for this entry."""
    if e.get("section") == PERSONAL:
        if e.get("owner") == "admin":
            names = {n.lower() for n in e.get("to") or []}
            return [c for c in contacts if contact_name(c).lower() in names
                    and c.get("status") in ("whitelist", "greylist")]
        return [c for c in contacts if contact_key(c) in (e.get("who") or []) and is_family(c)]
    out = []
    for k in e.get("who") or []:
        if k in WHO_KEYS:
            c = next((c for c in contacts if contact_key(c) == k and is_family(c)), None)
        else:
            c = next((c for c in contacts if c.get("fe_key") == k and c.get("fe_enabled")), None)
        if c:
            out.append(c)
    return out


def recipient_names(e: dict, cfg: dict, contacts: list) -> list:
    return [contact_name(c) for c in recipients(e, cfg, contacts)]


def primary_identity(c: dict) -> Optional[str]:
    ids = c.get("identities") or []
    for i in ids:
        if "@" in i:
            return i
    return ids[0] if ids else None



def blank_entry(section: str = "other") -> dict:
    d = SECTION_DEFAULTS.get(section, SECTION_DEFAULTS["other"])
    return {
        "id": "", "section": section, "owner": None, "title": "", "type": "Other",
        "start_date": "", "start_time": "", "end_date": "", "end_time": "", "all_day": False,
        "repeats_yearly": False, "location": "", "notes": "",
        "who": list(WHO_KEYS), "to": [], "send_to": d["send_to"], "show_as": "",
        "cal_alert": d["cal"], "msg_reminders": copy.deepcopy(d["msg"]), "quiet": "hold",
        "msg_text": "", "attachments": [], "attach_reminder": None,
        "timezone": None, "end_timezone": None,
        "source": "manual", "import_key": None, "imported": False, "orig": None,
        "upstream": None, "cancelled": False, "legacy": {},
        "created_at": now_iso(), "updated_at": now_iso(), "created_by": "", "updated_by": "",
    }


def default_show_as(e: dict) -> str:
    """v1 behaviour: yearly and all-day entries are Free, timed entries Busy."""
    return "Free" if (e.get("repeats_yearly") or e.get("all_day") or not e.get("start_time")) else "Busy"


def snapshot(e: dict) -> dict:
    return copy.deepcopy({k: e.get(k) for k in EDITABLE_FIELDS})


def changed_fields(e: dict) -> list:
    """Human labels of the fields that differ from the imported version."""
    if not e.get("orig"):
        return []
    seen, out = set(), []
    for k in EDITABLE_FIELDS:
        if json.dumps(e.get(k), sort_keys=True) != json.dumps(e["orig"].get(k), sort_keys=True):
            lab = FIELD_LABELS[k]
            if lab not in seen:
                seen.add(lab)
                out.append(lab)
    return out


def clean_entry(raw: dict, cfg: dict, base: Optional[dict] = None) -> tuple:
    """Return (entry, errors, warnings).  Coerces types, applies defaults, validates."""
    settings = cfg["settings"]
    errs: list = []
    warns: list = []
    e = copy.deepcopy(base) if base else blank_entry(raw.get("section", "other"))
    for k, v in raw.items():
        if k in e:
            e[k] = v
    sec = e.get("section")
    if sec not in SECTIONS + [PERSONAL]:
        errs.append("Unknown section.")
        sec = "other"
        e["section"] = "other"

    e["title"] = re.sub(r"\s+", " ", str(e.get("title") or "")).strip()
    e["location"] = str(e.get("location") or "").strip()
    e["notes"] = str(e.get("notes") or "").strip()
    e["msg_text"] = str(e.get("msg_text") or "").strip()
    for fld, mx in LIMITS.items():
        if len(e[fld]) > mx:
            errs.append(f"{fld.replace('_', ' ').capitalize()} is too long (at most {mx} characters).")
    e["all_day"] = bool(e.get("all_day"))
    e["repeats_yearly"] = bool(e.get("repeats_yearly"))
    if e["type"] not in ALL_TYPES:
        e["type"] = "Other"
    if e["type"] in YEARLY_TYPES:
        e["all_day"] = True
        e["repeats_yearly"] = True
    if e["send_to"] not in SEND_TO:
        e["send_to"] = SECTION_DEFAULTS[sec]["send_to"]
    if e["quiet"] not in ("hold", "evening"):
        e["quiet"] = "hold"

    sd, ed = pdate(e.get("start_date")), pdate(e.get("end_date"))
    st, et = ptime(e.get("start_time")), ptime(e.get("end_time"))
    e["start_date"] = sd.isoformat() if sd else ""
    e["end_date"] = (ed or sd).isoformat() if (ed or sd) else ""
    if e["all_day"]:
        e["start_time"] = e["end_time"] = ""
    else:
        e["start_time"], e["end_time"] = tstr(st), tstr(et)
    if e["show_as"] not in SHOW_AS:
        e["show_as"] = default_show_as(e)

    tz = e.get("timezone")
    if tz:
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(tz)
        except Exception:
            warns.append(f"Unknown timezone '{tz}' — ignored.")
            e["timezone"] = None
    etz = e.get("end_timezone")
    if etz:
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(etz)
        except Exception:
            warns.append(f"Unknown end timezone '{etz}' — ignored.")
            e["end_timezone"] = None
    else:
        e["end_timezone"] = None
    if not e["all_day"] and e.get("start_time") and e.get("end_time") and e.get("end_timezone"):
        s_, n_ = start_dt(e), end_dt(e)
        if s_ and n_ and n_ < s_:
            warns.append("The end is before the start once the two time zones are applied - check the zones and times.")

    who = [k for k in (e.get("who") or []) if k in _valid_who_keys()]
    e["who"] = list(dict.fromkeys(who))
    personal = sec == PERSONAL
    if FAMILY_KEY in e["who"]:
        if personal or all(k in e["who"] for k in WHO_KEYS):
            e["who"] = [k for k in e["who"] if k != FAMILY_KEY]
        elif (e["who"] == [FAMILY_KEY] and e.get("send_to") != "Cal"
              and not any(r.get("to") for r in (e.get("msg_reminders") or []) + [e.get("attach_reminder")]
                          if isinstance(r, dict))):
            warns.append("Family only goes in the calendar (nobody is named for messages), so Send to is now Calendar.")
            e["send_to"] = "Cal"
    if personal:
        if e.get("owner") not in OWNERS:
            errs.append("A personal entry needs an owner.")
        else:
            if e["owner"] == "admin":
                e["who"] = [e["owner"]]
            elif base is None and "who" not in raw:
                e["who"] = [e["owner"]]
            if e["send_to"] != "Msg":
                warns.append("Personal entries are messages only.")
            e["send_to"] = "Msg"
            if e["owner"] == "admin":
                known = {contact_name(c).lower(): c for c in load_contacts()
                         if c.get("status") in ("whitelist", "greylist")}
                names, bad = [], []
                for n in e.get("to") or []:
                    c = known.get(str(n).strip().lower())
                    if c:
                        if contact_name(c) not in names:
                            names.append(contact_name(c))
                    else:
                        bad.append(str(n))
                if bad:
                    errs.append(f"Not a family or grey list contact: {', '.join(bad)}.")
                if not names:
                    errs.append("Choose who gets it.")
                e["to"] = names
            else:
                e["to"] = []
    else:
        e["owner"] = None
        e["to"] = []

    ca = e.get("cal_alert")
    if ca in ("", None, "none"):
        ca = None
    else:
        try:
            ca = int(ca)
        except (TypeError, ValueError):
            ca = None
    if personal:
        if ca is not None:
            warns.append("Calendar alerts are not available on personal tabs.")
        ca = None
    if ca is not None and ca not in OUTLOOK_ALERTS:
        snapped = snap_alert(ca)
        warns.append(f"Calendar alert changed to {alert_label(snapped)}, the nearest time the calendar offers.")
        ca = snapped
    e["cal_alert"] = ca

    msgs, seen = [], set()
    for r in e.get("msg_reminders") or []:
        c = clean_reminder(r, warns, errs)
        if c:
            key = json.dumps(c, sort_keys=True)
            if key in seen:
                warns.append("A duplicate message reminder was removed.")
                continue
            seen.add(key)
            msgs.append(c)
    e["msg_reminders"] = msgs
    ar = e.get("attach_reminder")
    ar = clean_reminder(ar, warns, errs) if isinstance(ar, dict) and e["send_to"] != "Cal" else None
    if ar:
        ar["to"] = ar.get("to") or []
    e["attach_reminder"] = ar
    cap = settings["max_msg_reminders"]
    if len(msgs) > cap:
        errs.append(f"At most {cap} message reminders are allowed.")
    if len(msgs) + (1 if ca is not None else 0) > settings["max_total_reminders"]:
        errs.append(f"At most {settings['max_total_reminders']} reminders in total.")
    fires = sorted(reminder_minutes(m) for m in msgs if m["k"] == "b")
    for a, b in zip(fires, fires[1:]):
        if 0 < b - a < 5:
            warns.append("Two message reminders are within a few minutes of each other.")
            break

    if not e["title"]:
        errs.append("Add a title.")
    if not sd:
        errs.append("Add a date.")
    if not e["who"] and not (personal and e.get("owner") == "admin"):
        errs.append("Choose who gets it.")
    if sd and ed and ed < sd:
        errs.append("The end date is before the start date.")
    if sd and (ed or sd) == sd and st and et and et < st and not e["all_day"]:
        errs.append("The end time is before the start time.")
    if e["send_to"] in ("Msg", "Both") and not msgs and not (ar and ar["to"]):
        warns.append("Messages are selected but there is no message reminder.")
    if not errs:
        if e["send_to"] == "Msg":
            set_end_to_start(e)
        elif apply_default_end(e, settings.get("default_end_hours", 2)):
            warns.append(f"No end time given, so it ends {settings.get('default_end_hours', 2)} hours after it starts.")
    e["updated_at"] = now_iso()
    return e, errs, warns



def norm_title(t: str) -> str:
    t = re.sub(r"\s+'$", "", str(t or "")).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def dedupe_key(e: dict) -> str:
    sd = pdate(e.get("start_date"))
    if e.get("repeats_yearly") and sd:
        return f"{norm_title(e.get('title'))}|--{sd.month:02d}-{sd.day:02d}"
    return f"{norm_title(e.get('title'))}|{sd.isoformat() if sd else ''}"


def _same_scope(x: dict, e: dict) -> bool:
    """Personal entries only ever collide with the same person's personal entries; shared ones with shared ones.
    (So an upload never reveals somebody else's private entry.)"""
    if (x.get("section") == PERSONAL) != (e.get("section") == PERSONAL):
        return False
    return x.get("section") != PERSONAL or x.get("owner") == e.get("owner")


def find_duplicate(cfg: dict, e: dict) -> Optional[dict]:
    """Same title + date (or day/month for yearly).  A yearly entry also covers a dated one."""
    k = dedupe_key(e)
    for x in cfg["entries"]:
        if x.get("cancelled") or not _same_scope(x, e):
            continue
        if dedupe_key(x) == k:
            return x
        if x.get("repeats_yearly") != e.get("repeats_yearly") and norm_title(x["title"]) == norm_title(e.get("title")):
            a, b = pdate(x.get("start_date")), pdate(e.get("start_date"))
            if a and b and (a.month, a.day) == (b.month, b.day):
                return x
    return None



class StoreError(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def _set_attachments(e: dict, wanted: Optional[list]) -> None:
    """Apply the form's attachment list (None = leave as it is); with no files, no reminder may ask to send one."""
    if wanted is not None:
        try:
            e["attachments"] = fa.resolve(e["id"], e.get("attachments") or [], wanted)
        except fa.AttachmentError as ex:
            raise StoreError([str(ex)]) from None
    if not e.get("attachments") and e.get("attach_reminder"):
        e["attach_reminder"] = {**e["attach_reminder"], "to": []}


def purge_expired_attachments(today: Optional[date] = None, outbox: Optional[Path] = None) -> int:
    """Forget the attachments of entries that ended more than 7 days ago, then delete the files. updated_at is not
    touched, so reminder timing is unaffected. Returns the number of files deleted."""
    today = today or date.today()
    if any(e.get("attachments") and fa.expired(e, today) for e in load_config()["entries"]):
        with edit_config() as cfg:
            for e in cfg["entries"]:
                if e.get("attachments") and fa.expired(e, today):
                    for r in e["attachments"]:
                        fa.path_of(e["id"], r).unlink(missing_ok=True)
                    e["attachments"] = []
                    _set_attachments(e, None)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(str(CONFIG_PATH) + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return fa.sweep(load_config().get("entries", []), outbox)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def add_entry(raw: dict, actor: str = "", *, imported: bool = False,
              attachments: Optional[list] = None) -> dict:
    with edit_config() as cfg:
        e, errs, warns = clean_entry(raw, cfg)
        if errs:
            raise StoreError(errs)
        e["id"] = raw.get("id") or next_id(cfg, e["section"])
        if any(x["id"] == e["id"] for x in cfg["entries"]):
            raise StoreError([f"ID {e['id']} already exists."])
        e["attachments"] = []
        _set_attachments(e, attachments)
        e["created_by"] = e["updated_by"] = actor
        e["created_at"] = now_iso()
        for k in ("source", "import_key", "legacy"):
            if raw.get(k):
                e[k] = raw[k]
        e["imported"] = imported
        if imported:
            e["orig"] = snapshot(e)
        cfg["entries"].append(e)
        out = copy.deepcopy(e)
        out["_warnings"] = warns
        return out


def update_entry(eid: str, raw: dict, actor: str = "", *, attachments: Optional[list] = None) -> dict:
    with edit_config() as cfg:
        cur = next((x for x in cfg["entries"] if x["id"] == eid), None)
        if not cur:
            raise StoreError(["Entry not found."])
        merged = {k: v for k, v in raw.items() if k in EDITABLE_FIELDS or k == "attach_reminder"}
        e, errs, warns = clean_entry(merged, cfg, base=cur)
        if errs:
            raise StoreError(errs)
        for k in ("id", "section", "owner", "source", "import_key", "imported", "orig",
                  "upstream", "legacy", "created_at", "created_by", "cancelled"):
            e[k] = cur[k]
        _set_attachments(e, attachments)
        if (e["type"] != cur.get("type") and not cur.get("imported") and not cur.get("import_key")
                and cur["section"] not in (PERSONAL, "tv")):
            e["section"] = section_for(e["type"])
        e["updated_by"] = actor
        cfg["entries"][cfg["entries"].index(cur)] = e
        out = copy.deepcopy(e)
        out["_warnings"] = warns
        return out


def _get(cfg: dict, eid: str) -> dict:
    cur = next((x for x in cfg["entries"] if x["id"] == eid), None)
    if not cur:
        raise StoreError(["Entry not found."])
    return cur


def cancel_entry(eid: str, actor: str = "") -> dict:
    with edit_config() as cfg:
        cur = _get(cfg, eid)
        cur["cancelled"] = True
        cur["updated_at"] = now_iso()
        cur["updated_by"] = actor
        return copy.deepcopy(cur)


def restore_entry(eid: str, actor: str = "") -> dict:
    with edit_config() as cfg:
        cur = _get(cfg, eid)
        cur["cancelled"] = False
        cur["updated_at"] = now_iso()
        cur["updated_by"] = actor
        return copy.deepcopy(cur)


def revert_entry(eid: str) -> dict:
    """Put an edited import back to what was imported (accepting any pending upstream change)."""
    with edit_config() as cfg:
        cur = _get(cfg, eid)
        if not cur.get("orig"):
            raise StoreError(["Nothing to revert."])
        src = (cur.get("upstream") or {}).get("fields") or cur["orig"]
        for k in EDITABLE_FIELDS:
            cur[k] = copy.deepcopy(src.get(k))
        cur["orig"] = snapshot(cur)
        cur["upstream"] = None
        cur["updated_at"] = now_iso()
        return copy.deepcopy(cur)


def dismiss_upstream(eid: str) -> dict:
    with edit_config() as cfg:
        cur = _get(cfg, eid)
        if cur.get("upstream"):
            cur["orig"] = copy.deepcopy(cur["upstream"]["fields"])
        cur["upstream"] = None
        return copy.deepcopy(cur)


def delete_entry(eid: str, actor: str = "") -> dict:
    """Permanently remove an entry. Only allowed once it is cancelled, so the writer has already removed its Calendar item."""
    with edit_config() as cfg:
        cur = _get(cfg, eid)
        if not cur.get("cancelled"):
            raise StoreError(["Cancel the entry first, then delete it."])
        cfg["entries"] = [x for x in cfg["entries"] if x["id"] != eid]
        return copy.deepcopy(cur)


def upsert_import(raw: dict, cfg: dict) -> str:
    """Apply an automatic import to an OPEN config (inside edit_config).
    Returns 'added' | 'updated' | 'flagged' | 'unchanged' | 'skipped'.
    Edited entries are never overwritten: an upstream change is flagged for review."""
    key = raw.get("import_key")
    cur = next((x for x in cfg["entries"] if key and x.get("import_key") == key), None)
    if cur is None:
        if find_duplicate(cfg, raw):
            return "skipped"
        e, errs, _ = clean_entry(raw, cfg)
        if errs:
            return "skipped"
        e["id"] = next_id(cfg, e["section"])
        e["imported"] = True
        e["import_key"] = key
        e["source"] = raw.get("source", "import")
        e["orig"] = snapshot(e)
        e["created_by"] = e["source"]
        cfg["entries"].append(e)
        return "added"
    new, errs, _ = clean_entry(raw, cfg, base=blank_entry(cur["section"]))
    if errs:
        return "skipped"
    new_snap = snapshot(new)
    if json.dumps(new_snap, sort_keys=True) == json.dumps(cur.get("orig"), sort_keys=True):
        return "unchanged"
    if not changed_fields(cur):
        for k in EDITABLE_FIELDS:
            cur[k] = copy.deepcopy(new_snap[k])
        cur["orig"] = new_snap
        cur["updated_at"] = now_iso()
        cur["upstream"] = None
        return "updated"
    diff = [FIELD_LABELS[k] for k in EDITABLE_FIELDS
            if json.dumps(new_snap[k], sort_keys=True) != json.dumps(cur["orig"].get(k), sort_keys=True)]
    cur["upstream"] = {"fields": new_snap, "changes": sorted(set(diff)), "seen": now_iso()}
    return "flagged"



def fmt_day(d: date) -> str:
    return d.strftime("%a ") + str(d.day) + d.strftime(" %b")


def when_phrase(fire: datetime, start: datetime) -> str:
    mins = round((start - fire).total_seconds() / 60)
    if mins <= 0:
        return "Starting now"
    if start.date() == fire.date():
        if mins < 60:
            return f"In {mins} minutes"
        if mins < 90:
            return "In 1 hour"
        return f"In {round(mins / 60)} hours" if mins < 720 else "Today"
    days = (start.date() - fire.date()).days
    return "Tomorrow" if days == 1 else f"In {days} days"


def auto_message(e: dict, fire: datetime, start: datetime) -> str:
    """Emoji for the type, title, when, time, and place if there is one."""
    when = when_phrase(fire, start)
    lines = [f"{EMOJI.get(e.get('type'), '📌')} {e['title']}"]
    if e.get("all_day"):
        lines.append(f"{when}: {fmt_day(start.date())}")
    else:
        lines.append(f"{when} at {start.strftime('%H:%M')}")
    if e.get("location"):
        lines.append(f"📍 {e['location']}")
    return "\n".join(lines)


def file_reminder(e: dict) -> Optional[dict]:
    """The attachment reminder, marked '_file', when the entry has files and somebody is chosen; else None."""
    ar = e.get("attach_reminder")
    return {**ar, "_file": True} if ar and ar.get("to") and e.get("attachments") else None


def render_message(e: dict, fire: datetime, start: datetime, reminder: Optional[dict] = None) -> str:
    """Per-reminder text with fallback chain; blank builds the automatic message.

    Fallback: r[i].text -> r[i-1].text -> ... -> msg_text -> auto_message
    """
    reminders = e.get("msg_reminders", [])
    rem_text = None
    if reminder and reminder.get("_file"):
        rem_text = (reminder.get("text") or "").strip() or None
        reminders = []
    for i, r in enumerate(reminders):
        try:
            ft = fire_time(r, start)
            ft_n = ft.replace(tzinfo=None) if ft.tzinfo else ft
            fi_n = fire.replace(tzinfo=None) if (hasattr(fire, "tzinfo") and fire.tzinfo) else fire
            if abs((ft_n - fi_n).total_seconds()) < 120:
                for j in range(i, -1, -1):
                    t = (reminders[j].get("text") or "").strip()
                    if t:
                        rem_text = t
                        break
                break
        except Exception:
            pass

    txt = rem_text or (e.get("msg_text") or "").strip()
    if not txt:
        return auto_message(e, fire, start)
    rep = {"title": e.get("title", ""), "time": "" if e.get("all_day") else start.strftime("%H:%M"),
           "date": fmt_day(start.date()), "place": e.get("location", ""), "when": when_phrase(fire, start)}
    return re.sub(r"\{(\w+)\}", lambda m: rep.get(m.group(1), m.group(0)), txt)


def fire_time(r: dict, start: datetime) -> datetime:
    if r["k"] == "b":
        return start - timedelta(minutes=reminder_minutes(r))
    if r["k"] == "d":
        back = r["n"] * (7 if r["u"] == "week" else 1)
        return datetime.combine(start.date() - timedelta(days=back), ptime(r["t"]))
    t = ptime(r["t"])
    d = start.date() - (timedelta(days=1) if r["day"] == "prior" else timedelta(0))
    return datetime.combine(d, t)


def apply_quiet(fire: datetime, start: datetime, mode: str, lo_h: int = QUIET_START_HOUR,
                hi_h: int = QUIET_END_HOUR) -> datetime:
    """Move a reminder that falls outside the 07:00-22:00 send window.
    hold    -> wait until 07:00 (unless that is after the event starts)
    evening -> the latest 21:00 before the reminder time"""
    lo, hi = time(lo_h, 0), time(hi_h, 0)
    if lo <= fire.time() < hi:
        return fire
    if mode == "hold":
        d = fire.date() + (timedelta(days=1) if fire.time() >= hi else timedelta(0))
        held = datetime.combine(d, lo)
        if held < start:
            return held
    d = fire.date() if fire.time() >= hi else fire.date() - timedelta(days=1)
    return datetime.combine(d, EVENING_SEND)


def zone_pair(e: dict):
    """(start_tz, end_tz) IANA names for an entry that carries end_timezone (set by the form since 1.10.0), else None.
    Old entries (end_timezone missing) keep the old behaviour: the calendar gets UK clock times, no zones."""
    if e.get("all_day") or e.get("end_timezone") is None:
        return None
    return (e.get("timezone") or "Europe/London", e.get("end_timezone") or "Europe/London")


def sync_hash(e: dict) -> str:
    d = {k: e.get(k) for k in ("title", "start_date", "start_time", "end_date", "end_time",
                               "all_day", "location", "notes", "who", "send_to", "show_as",
                               "cal_alert", "repeats_yearly")}
    zp = zone_pair(e)
    if zp and zp != ("Europe/London", "Europe/London"):
        d["zones"] = list(zp)
    if e.get("attachments"):
        d["files"] = sorted(a["file"] for a in e["attachments"])
    return hashlib.md5(json.dumps(d, sort_keys=True).encode()).hexdigest()



def get_msg_only_events(contact_key: str, fe_state,
                        today=None) -> list:
    """Return Msg-only Family Events for one contact.

    Filters events from family_events_state.json to entries where:
      - action == "Msg"  (Cal and Both arrive via ICS scrape — no duplicates)
      - contact_key is in the flat tags list
      - end_date >= today  (suppress past events)

    FE event dicts are returned as-is; section_builders._event_line /
    _event_date already handle the FE field names (title, start_date,
    start_time ...).  Returns [] when fe_state is None so callers can guard
    with a data_scope gate without special-casing.
    """
    if fe_state is None:
        return []
    from datetime import date as _date
    _today = today or _date.today()
    out = []
    for ev in (fe_state.get("events") or []):
        if ev.get("action") != "Msg":
            continue
        tags = ev.get("tags") or []
        if contact_key not in tags:
            continue
        end = ev.get("end_date") or ev.get("start_date") or ""
        try:
            if _date.fromisoformat(end) < _today:
                continue
        except (ValueError, TypeError):
            pass
        out.append(ev)
    return out

SOURCE_FIELDS = ["title", "start_date", "start_time", "end_date", "end_time", "all_day", "location", "notes"]


def fingerprint(fields: dict) -> str:
    keys = ("title", "start_date", "start_time", "end_date", "end_time", "location", "notes")
    return hashlib.md5(json.dumps({k: fields.get(k) for k in keys}, sort_keys=True).encode()).hexdigest()


def load_review() -> dict:
    r = read_json(REVIEW_PATH, {"items": []})
    r.setdefault("items", [])
    return r


def review_counts() -> dict:
    return {"pending": sum(1 for i in load_review()["items"] if i["status"] == "pending")}


def approve_review(key: str, edits: Optional[dict], actor: str = "") -> dict:
    """Approve a proposed fixture (optionally edited) -> becomes a real entry."""
    with locked(REVIEW_PATH, {"items": []}) as rv:
        rv.setdefault("items", [])
        it = next((i for i in rv["items"] if i["key"] == key and i["status"] == "pending"), None)
        if not it:
            raise StoreError(["That item is not waiting for review."])
        if it["kind"] == "changed" and it.get("entry_id"):
            upstream = {k: it["proposed"].get(k) for k in SOURCE_FIELDS}
            ent = update_entry(it["entry_id"], {**upstream, **(edits or {})}, actor)
            with edit_config() as cfg:
                cur = _get(cfg, it["entry_id"])
                cur["orig"] = snapshot(cur)
        else:
            raw = {**it["proposed"], **(edits or {})}
            if it["source"] in ("ai", "ai_multi") and raw.get("section") not in (PERSONAL, "tv"):
                raw["section"] = section_for(raw.get("type"))
            raw["import_key"] = key
            raw["source"] = it["source"]
            ent = add_entry(raw, actor, imported=True)
        it["status"] = "approved"
        it["entry_id"] = ent["id"]
        it["fingerprint_approved"] = it["fingerprint"]
        it["decided_at"] = now_iso()
        return ent


def reject_review(key: str) -> None:
    with locked(REVIEW_PATH, {"items": []}) as rv:
        it = next((i for i in rv.get("items", []) if i["key"] == key and i["status"] == "pending"), None)
        if not it:
            raise StoreError(["That item is not waiting for review."])
        it["status"] = "rejected"
        it["decided_at"] = now_iso()
