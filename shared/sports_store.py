#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Sports Store
shared/sports_store.py

Single source of truth for F1 and National Rugby subscription data.

Files managed here
------------------
  shared/subscription_registry.json    subscription definitions and settings
  state/f1_state.json                  F1 season schedule, results, standings, news
  state/rugby_state.json               National Rugby fixtures, rankings, news
  state/sports_dispatch.json           dispatch ledger (what was sent and when)

All writes are read-modify-write under an exclusive lock with atomic rename.
No contact name is hardcoded anywhere in this module.
"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import shared.queue_sqlite as queue_sqlite

BASE_DIR    = Path(os.environ.get("MYAPP_BASE", Path.home() / "Automations-v2"))
SHARED_DIR  = BASE_DIR / "shared"
STATE_DIR   = BASE_DIR / "state"

REGISTRY_PATH  = SHARED_DIR / "subscription_registry.json"
F1_PATH        = STATE_DIR  / "f1_state.json"
F1_RESULTS_PATH = STATE_DIR  / "f1_results.json"
F1_RESULTS_PATH = STATE_DIR  / "f1_results.json"
RUGBY_PATH     = STATE_DIR  / "rugby_state.json"
DISPATCH_PATH  = STATE_DIR  / "sports_dispatch.json"
CONTACTS_PATH  = SHARED_DIR / "contacts.json"
REVIEW_PATH    = STATE_DIR  / "family_events_review.json"

SA_TEAM_ID = 39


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
    """Exclusive lock + read; yields data; writes back atomically on clean exit."""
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



def _last_sunday(year: int, month: int) -> date:
    """The last Sunday of the given month."""
    import calendar
    last_day = calendar.monthrange(year, month)[1]
    sundays = [d for d in range(25, last_day + 1)
               if date(year, month, d).weekday() == 6]
    return date(year, month, max(sundays))


def is_bst(dt: datetime) -> bool:
    """True if dt falls within British Summer Time (last Sun March to last Sun October)."""
    y = dt.year
    try:
        bst_start = _last_sunday(y, 3)
        bst_end   = _last_sunday(y, 10)
    except Exception:
        return False
    d = dt.date()
    return bst_start <= d < bst_end


def utc_to_local(utc_dt: datetime) -> datetime:
    """Convert UTC datetime to local UK time (BST or GMT)."""
    return utc_dt + timedelta(hours=1 if is_bst(utc_dt) else 0)


def fmt_time_bst(utc_date: str, utc_time: str) -> str:
    """Return 'HH:MM BST' / 'HH:MM GMT' from UTC date (YYYY-MM-DD) and time (HH:MM:SS)."""
    try:
        dt = datetime.fromisoformat(f"{utc_date}T{utc_time}")
        local = utc_to_local(dt)
        suffix = "BST" if is_bst(dt) else "GMT"
        return local.strftime("%H:%M") + " " + suffix
    except Exception:
        return ""


def fmt_date_friendly(iso: str) -> str:
    """'2026-10-06' -> 'Sun 6 Oct'."""
    try:
        d = date.fromisoformat(iso)
        return d.strftime("%a %-d %b")
    except Exception:
        return iso



def load_registry() -> dict:
    r = read_json(REGISTRY_PATH, {"meta": {}, "settings": {}, "subscriptions": []})
    r.setdefault("settings", {})
    r.setdefault("subscriptions", [])
    return r


def save_registry(reg: dict) -> None:
    _atomic_write(REGISTRY_PATH, reg)


def sub_by_id(reg: dict, sub_id: str) -> Optional[dict]:
    return next((s for s in reg["subscriptions"] if s["id"] == sub_id), None)


def sub_by_code(reg: dict, code: int) -> Optional[dict]:
    return next((s for s in reg["subscriptions"]
                 if s.get("subscribe_code") == code or s.get("unsubscribe_code") == code), None)



def load_contacts() -> list:
    raw = read_json(CONTACTS_PATH, {})
    return raw if isinstance(raw, list) else raw.get("contacts", [])


def primary_identity(c: dict) -> Optional[str]:
    """First iMessage-capable handle: email preferred, then phone."""
    ids = c.get("identities") or []
    for i in ids:
        if "@" in i:
            return i
    return ids[0] if ids else None


def is_eligible(sub_def: dict, contact: dict) -> bool:
    """Does this contact qualify for this subscription by status?"""
    el = sub_def.get("eligible", "family")
    status = contact.get("status", "")
    if el == "all":
        return status in ("whitelist", "greylist")
    if el == "family":
        return status == "whitelist"
    if el == "named":
        ident = primary_identity(contact)
        return ident in (sub_def.get("named") or [])
    return False


def is_subscribed(sub_def: dict, contact: dict) -> bool:
    """Has this contact opted in to this subscription?"""
    code = sub_def.get("subscribe_code")
    subs = contact.get("subscriptions") or []
    return code in subs


def get_subscribers(sub_id: str, reg: dict, contacts: list) -> list:
    """Return list of (contact, identity) for all eligible, opted-in contacts. No hardcoded names."""
    sub_def = sub_by_id(reg, sub_id)
    if not sub_def:
        return []
    out = []
    for c in contacts:
        if is_eligible(sub_def, c) and is_subscribed(sub_def, c):
            ident = primary_identity(c)
            if ident:
                out.append((c, ident))
    return out


def contact_chips(sub_def: dict, contacts: list) -> list:
    """For the console Subscribers tab: one dict per contact showing eligibility and opt-in state."""
    out = []
    for c in contacts:
        ident = primary_identity(c)
        if not ident:
            continue
        eligible = is_eligible(sub_def, c)
        subscribed = is_subscribed(sub_def, c)
        out.append({
            "name": c.get("friendly_name") or c.get("full_name") or "?",
            "identity": ident,
            "status": c.get("status", ""),
            "eligible": eligible,
            "subscribed": subscribed and eligible,
        })
    return out


def toggle_subscription(identity: str, sub_code: int, checked: bool) -> bool:
    """Atomic subscribe/unsubscribe by primary identity. Returns True if found."""
    with locked(CONTACTS_PATH, {"contacts": []}) as raw:
        contacts = raw if isinstance(raw, list) else raw.get("contacts", [])
        for c in contacts:
            if identity in (c.get("identities") or []):
                subs = list(c.get("subscriptions") or [])
                if checked and sub_code not in subs:
                    subs.append(sub_code)
                elif not checked and sub_code in subs:
                    subs.remove(sub_code)
                c["subscriptions"] = subs
                return True
    return False



def _empty_f1_state() -> dict:
    return {
        "meta": {"season": datetime.now().year, "last_updated": None,
                 "collector_version": "1.0", "last_known_round": 0,
                 "race_day_polling_active": False},
        "season_schedule": [],
        "last_result": None,
        "standings": None,
        "recent_news": [],
        "result_sent_rounds": [],
    }


def _empty_rugby_state() -> dict:
    return {
        "meta": {"season": datetime.now().year, "last_updated": None,
                 "collector_version": "1.0"},
        "fixtures": [],
        "rankings": None,
        "recent_news": [],
        "broadcast_lookup": {},
    }


def load_f1() -> dict:
    s = read_json(F1_PATH, _empty_f1_state())
    s.setdefault("meta", {})
    s.setdefault("season_schedule", [])
    s.setdefault("recent_news", [])
    s.setdefault("result_sent_rounds", [])
    return s


def load_f1_results() -> dict:
    s = read_json(F1_RESULTS_PATH, {"version": 1, "updated": None, "rounds": {}})
    s.setdefault("rounds", {})
    return s


def load_f1_results() -> dict:
    s = read_json(F1_RESULTS_PATH, {"version": 1, "updated": None, "rounds": {}})
    s.setdefault("rounds", {})
    return s


def load_rugby() -> dict:
    s = read_json(RUGBY_PATH, _empty_rugby_state())
    s.setdefault("meta", {})
    s.setdefault("fixtures", [])
    s.setdefault("recent_news", [])
    s.setdefault("broadcast_lookup", {})
    return s



def _empty_dispatch() -> dict:
    return {"meta": {"last_run": None}, "sent": {}}


def load_dispatch() -> dict:
    d = read_json(DISPATCH_PATH, _empty_dispatch())
    d.setdefault("sent", {})
    d.setdefault("meta", {})
    return d


def mark_sent(key: str, format_id: int, recipients: int, mode: str,
              message: str = "") -> None:
    """Record that a sports message was sent (or dry-run) in the dispatch ledger."""
    with locked(DISPATCH_PATH, _empty_dispatch()) as led:
        led.setdefault("sent", {})[key] = {
            "sent_at": now_iso(),
            "format_id": format_id,
            "recipients": recipients,
            "mode": mode,
            "message_preview": message[:120] if message else "",
        }
        led.setdefault("meta", {})["last_run"] = now_iso()


def already_sent(key: str) -> bool:
    d = load_dispatch()
    return key in d.get("sent", {})


def recent_sent(days: int = 30) -> list:
    """Return sent items from the last N days, newest first."""
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    d = load_dispatch()
    items = [(k, v) for k, v in d.get("sent", {}).items()
             if v.get("sent_at", "") >= cutoff]
    return sorted(items, key=lambda x: x[1].get("sent_at", ""), reverse=True)



def queue_append(entries: list) -> None:
    """Add messages to the SQLite message queue (state/message_queue.db)."""
    queue_sqlite.enqueue(entries)


def build_queue_entry(identity: str, message: str, format_id: int,
                      send_after: Optional[str] = None, priority: int = 3) -> dict:
    """Build one queue entry in the format queue_drain expects."""
    import uuid
    return {
        "id": str(uuid.uuid4()),
        "recipient": identity,
        "message": message,
        "priority": priority,
        "queued_at": now_iso(),
        "send_after": send_after or now_iso(),
        "source": "broadcast",
        "status": "pending",
        "announcement_key": None,
        "sent_at": None,
        "format_id": format_id,
    }



FIXTURE_DEFAULT = {
    "who": ["admin", "adult2", "child1"],
    "send_to": "Cal",
    "cal_alert": 30,
    "msg_reminders": [],
    "show_as": "Busy",
    "subscription": "",
    "msg_text": "",
    "quiet": "hold",
    "repeats_yearly": False,
    "all_day": False,
    "owner": None,
    "to": [],
    "rsvp": {"admin": "None", "adult2": "None", "child1": "None"},
    "cancelled": False,
    "legacy": {},
    "imported": False,
    "orig": None,
    "upstream": None,
    "created_by": "sports",
    "updated_by": "sports",
}


def _review_fingerprint(fields: dict) -> str:
    keys = ("title", "start_date", "start_time", "end_date", "end_time", "location", "notes")
    return hashlib.md5(json.dumps({k: fields.get(k) for k in keys}, sort_keys=True).encode()).hexdigest()


def push_to_review(key: str, source: str, proposed_fields: dict) -> str:
    """
    Add or update one item in the Family Events To Review queue.
    Returns 'new' | 'updated' | 'already_pending' | 'already_approved' | 'rejected'.
    """
    fp = _review_fingerprint(proposed_fields)
    now = now_iso()
    with locked(REVIEW_PATH, {"items": []}) as rv:
        rv.setdefault("items", [])
        idx = {i["key"]: i for i in rv["items"]}
        existing = idx.get(key)
        if existing is None:
            rv["items"].append({
                "key": key, "source": source, "kind": "new", "status": "pending",
                "proposed": proposed_fields, "fingerprint": fp,
                "first_seen": now, "last_seen": now,
                "entry_id": None, "changes": [],
            })
            return "new"
        existing["last_seen"] = now
        if existing["status"] == "pending":
            if existing["fingerprint"] != fp:
                existing["proposed"] = proposed_fields
                existing["fingerprint"] = fp
                return "updated"
            return "already_pending"
        if existing["status"] == "approved":
            return "already_approved"
        if existing["status"] == "rejected":
            return "rejected"
    return "unknown"


def build_f1_event_proposal(race: dict, session_type: str = "race") -> dict:
    """Build a Family Events entry proposal from a race in the season_schedule."""
    name = race.get("name", "F1 Race")
    circuit = race.get("circuit", "")
    locality = race.get("locality", "")
    country = race.get("country", "")
    location_parts = [x for x in (circuit, locality, country) if x]
    broadcast = race.get("broadcast", {})
    channel = broadcast.get("channel_primary", "Sky Sports F1")
    secondary = broadcast.get("channel_secondary", "")
    notes_parts = []
    if channel:
        notes_parts.append(f"📺 {channel}" + (f" · {secondary}" if secondary else ""))
    if broadcast.get("notes"):
        notes_parts.append(broadcast["notes"])
    sessions = race.get("sessions", {})
    if session_type == "race":
        sess = sessions.get("race", {})
        title = f"🏎️ F1: {name}"
        cal_alert = 30
    elif session_type == "qualifying":
        sess = sessions.get("qualifying", {})
        title = f"🏎️ F1: {name} — Qualifying"
        cal_alert = 15
    else:
        sess = sessions.get("fp1", {})
        title = f"🏎️ F1: {name} — Practice"
        cal_alert = 15
    start_date = sess.get("date", race.get("race_date", ""))
    start_time = sess.get("time_bst", "")
    if start_time and " " in start_time:
        start_time = start_time.split()[0]
    return {
        **FIXTURE_DEFAULT,
        "section": "tv",
        "type": "Sport / Activity",
        "title": title,
        "start_date": start_date,
        "start_time": start_time,
        "end_date": start_date,
        "end_time": "",
        "location": ", ".join(location_parts),
        "notes": "\n".join(notes_parts),
        "source": "f1",
        "cal_alert": cal_alert,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }


def build_rugby_event_proposal(fixture: dict) -> dict:
    """Build a Family Events entry proposal from a rugby fixture."""
    home  = fixture.get("home_team", "")
    away  = fixture.get("away_team", "")
    comp  = fixture.get("competition", "")
    sa_home = fixture.get("sa_is_home", False)
    sa_str  = "Countryland"
    opp     = away if sa_home else home
    title   = f"🏉 {sa_str} vs {opp}"
    venue   = fixture.get("venue", "")
    country = fixture.get("country", "")
    location_parts = [x for x in (venue, country) if x]
    kickoff_bst = fixture.get("kickoff_bst", "")
    start_date, start_time = "", ""
    if kickoff_bst:
        try:
            dt = datetime.fromisoformat(kickoff_bst)
            start_date = dt.strftime("%Y-%m-%d")
            start_time = dt.strftime("%H:%M")
        except Exception:
            pass
    broadcast = fixture.get("broadcast", {})
    channel   = broadcast.get("channel_primary", "")
    secondary = broadcast.get("channel_secondary", "")
    notes_parts = []
    if comp:
        notes_parts.append(f"🏆 {comp}")
    if channel:
        notes_parts.append(f"📺 {channel}" + (f" · {secondary}" if secondary else ""))
    if broadcast.get("notes"):
        notes_parts.append(broadcast["notes"])
    return {
        **FIXTURE_DEFAULT,
        "section": "tv",
        "type": "Sport / Activity",
        "title": title,
        "start_date": start_date,
        "start_time": start_time,
        "end_date": start_date,
        "end_time": "",
        "location": ", ".join(location_parts),
        "notes": "\n".join(notes_parts),
        "source": "rugby_nat",
        "cal_alert": 60,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }



def _gap(pts_a: int, pts_b: int) -> str:
    diff = pts_a - pts_b
    return f"+{diff}" if diff >= 0 else str(diff)


def fmt_f1_weekend_ahead(race: dict, standings: Optional[dict]) -> str:
    """Format 6711 — Weekend Ahead."""
    name      = race.get("name", "F1")
    circuit   = race.get("circuit", "")
    country   = race.get("country", "")
    race_date = race.get("race_date", "")
    sessions  = race.get("sessions", {})
    broadcast = race.get("broadcast", {})
    channel   = broadcast.get("channel_primary", "Sky Sports F1")
    secondary = broadcast.get("channel_secondary", "")
    hl_time   = broadcast.get("highlights_time_bst", "")
    sprint    = race.get("is_sprint_weekend", False)
    lines = [f"🏎️  F1: {name}"]
    if circuit or country:
        lines.append(f"📍 {', '.join(x for x in (circuit, country) if x)}")
    race_bst = sessions.get("race", {}).get("time_bst", "")
    if race_date:
        lines.append(f"📅 Race {fmt_date_friendly(race_date)}" + (f" · {race_bst}" if race_bst else ""))
    tv_line = f"📺 {channel}" if channel else ""
    if secondary:
        tv_line += f" · {secondary}"
        if hl_time:
            tv_line += f" highlights {hl_time}"
    if tv_line:
        lines.append(tv_line)
    lines.append("")
    order = (["fp1", "qual_sprint", "sprint", "race"] if sprint
             else ["fp1", "fp2", "fp3", "qualifying", "race"])
    labels = {"fp1": "FP1", "fp2": "FP2", "fp3": "FP3", "qualifying": "Qual",
              "qual_sprint": "Qual", "sprint": "Sprint", "race": "Race"}
    sess_lines = []
    for sk in order:
        s = sessions.get(sk)
        if not s:
            continue
        d = fmt_date_friendly(s.get("date", ""))
        t = s.get("time_bst", "")
        if t and " " in t:
            t = t.split()[0]
        if d and t:
            sess_lines.append(f"  {labels.get(sk, sk):<7} {d}  {t}")
    lines.extend(sess_lines)
    if standings:
        drivers = standings.get("drivers", [])
        if len(drivers) >= 2:
            lines.append("")
            wdc = " · ".join(f"{d['driver'].split()[-1]} {d['points']}" for d in drivers[:3])
            lines.append(f"🏆 WDC: {wdc}")
    return "\n".join(lines)


def fmt_f1_qualifying(race: dict, qual_result: list) -> str:
    """Format 6713 — Qualifying Result."""
    name = race.get("name", "F1")
    race_bst = race.get("sessions", {}).get("race", {}).get("time_bst", "")
    channel  = race.get("broadcast", {}).get("channel_primary", "Sky Sports F1")
    lines = [f"🏎️  {name} — Qualifying"]
    for pos, driver_info in enumerate(qual_result[:5], 1):
        emoji = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"][pos - 1]
        name_ = driver_info.get("driver", "")
        team_ = driver_info.get("team", "")
        time_ = driver_info.get("q3") or driver_info.get("q2") or driver_info.get("q1") or ""
        lines.append(f"{emoji} {name_} ({team_})  {time_}")
    lines.append("")
    race_date = race.get("race_date", "")
    if race_date:
        lines.append(f"Race {fmt_date_friendly(race_date)}" + (f" · {race_bst}" if race_bst else "") +
                     (f" · {channel}" if channel else ""))
    return "\n".join(lines)


def fmt_f1_race_result(race: dict, result: dict) -> str:
    """Format 6721 — Race Result."""
    name = race.get("name", result.get("name", "F1"))
    lines = [f"🏎️  {name} — Result"]
    full = result.get("full_result") or []
    emojis = {1: "🥇", 2: "🥈", 3: "🥉"}
    for r in full[:8]:
        pos  = int(r.get("position", 0))
        drv  = r.get("driver", "")
        team = r.get("team", "")
        emoji = emojis.get(pos, f"{pos}.")
        lines.append(f"{emoji} {drv} ({team})")
    fl = result.get("fastest_lap_driver")
    if fl:
        lines.append(f"\n⚡ Fastest: {fl}")
    return "\n".join(lines)


def fmt_f1_standings(race_name: str, standings: dict) -> str:
    """Format 6731 — Standings Update."""
    drivers = standings.get("drivers", [])
    constructors = standings.get("constructors", [])
    lines = [f"🏆 F1 Standings — After {race_name}", "Drivers:"]
    for d in drivers[:5]:
        gap = f"  (↓{drivers[0]['points'] - d['points']})" if d != drivers[0] else ""
        lines.append(f"  {d['position']}. {d['driver'].split()[-1]:<18} {d['points']}{gap}")
    if constructors:
        lines.append("\nConstructors:")
        for c in constructors[:3]:
            lines.append(f"  {c['position']}. {c['team']:<22} {c['points']}")
    return "\n".join(lines)


def fmt_rugby_preview(fixture: dict, rankings: Optional[dict], days_to_go: int) -> str:
    """Format 7111 (7-day) or 7113 (1-day) — Rugby Preview."""
    home  = fixture.get("home_team", "")
    away  = fixture.get("away_team", "")
    comp  = fixture.get("competition", "")
    round_label = fixture.get("round_label", "")
    venue = fixture.get("venue", "")
    country = fixture.get("country", "")
    kickoff_bst = fixture.get("kickoff_bst", "")
    broadcast = fixture.get("broadcast", {})
    channel   = broadcast.get("channel_primary", "TBC")
    secondary = broadcast.get("channel_secondary", "")
    kickoff_str = ""
    friendly_date = ""
    if kickoff_bst:
        try:
            dt = datetime.fromisoformat(kickoff_bst)
            bst = is_bst(dt)
            suffix = "BST" if bst else "GMT"
            kickoff_str = dt.strftime(f"%H:%M {suffix}")
            friendly_date = dt.strftime("%a %-d %b")
        except Exception:
            pass
    label = "Tomorrow" if days_to_go == 1 else f"In {days_to_go} days"
    lines = []
    if days_to_go == 1:
        lines.append(f"🏉 Tomorrow: {home} vs {away}")
    else:
        lines.append(f"🏉 Countryland vs {away if fixture.get('sa_is_home') else home}")
    comp_round = " · ".join(x for x in (comp, round_label) if x)
    if comp_round:
        lines.append(f"🏆 {comp_round}")
    if friendly_date or kickoff_str:
        lines.append(f"📅 {' · '.join(x for x in (friendly_date, kickoff_str) if x)}")
    if venue or country:
        lines.append(f"📍 {', '.join(x for x in (venue, country) if x)}")
    tv_line = f"📺 {channel}" if channel else ""
    if secondary:
        tv_line += f" · {secondary}"
    if tv_line:
        lines.append(tv_line)
    if rankings:
        top5 = rankings.get("top_5", [])
        sa   = next((r for r in top5 if "countryland" in r.get("team", "").lower()), None)
        opp_name = (away if fixture.get("sa_is_home") else home).lower()
        opp  = next((r for r in top5 if opp_name in r.get("team", "").lower()), None)
        parts = []
        if sa:
            parts.append(f"SA {sa['pos']}nd" if sa['pos'] == 2 else
                         f"SA {sa['pos']}rd" if sa['pos'] == 3 else
                         f"SA No.{sa['pos']}")
        if opp:
            parts.append(f"{opp_name.title().split()[0]} No.{opp['pos']}")
        if parts:
            lines.append(f"\n🌍 Rankings: {' · '.join(parts)}")
    squad = fixture.get("squad_preview")
    if squad and days_to_go == 1:
        lines.append(f"\n📋 SA XV: {', '.join(squad[:15])}")
    return "\n".join(lines)


def fmt_rugby_result(fixture: dict, rankings: Optional[dict]) -> str:
    """Format 7121 — Rugby Result."""
    result = fixture.get("result", {})
    home   = fixture.get("home_team", "")
    away   = fixture.get("away_team", "")
    home_score = result.get("home_score", "?")
    away_score = result.get("away_score", "?")
    comp   = fixture.get("competition", "")
    lines  = [f"🏉 {home} {home_score} — {away_score} {away}"]
    if comp:
        lines.append(f"🏆 {comp}")
    tries = result.get("sa_tries", [])
    if tries:
        lines.append(f"\n🎯 SA tries: {', '.join(tries)}")
    conversions = result.get("sa_conversions", 0)
    penalties   = result.get("sa_penalties", 0)
    if conversions or penalties:
        scoring = []
        if conversions:
            scorer = result.get("sa_kicker", "")
            scoring.append(f"Con: {scorer} {conversions}" if scorer else f"Con: {conversions}")
        if penalties:
            scorer = result.get("sa_kicker", "")
            scoring.append(f"Pen: {scorer} {penalties}" if scorer else f"Pen: {penalties}")
        lines.append("   " + " · ".join(scoring))
    if rankings:
        sa = next((r for r in rankings.get("top_5", [])
                   if "countryland" in r.get("team", "").lower()), None)
        if sa:
            lines.append(f"\n🌍 SA ranking: No.{sa['pos']} ({sa.get('pts', '')} pts)")
    return "\n".join(lines)
