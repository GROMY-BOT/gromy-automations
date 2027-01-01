#!/usr/bin/env python3
"""
MYAPP-SVR v2 — F1 Broadcast Plist Manager
shared/f1_plist_manager.py

Called by f1_collector at the end of each run. Computes the exact local fire times
for the current or next race weekend, writes a StartCalendarInterval plist, and
reloads it via launchctl. Between weekends the plist is unloaded and deleted
entirely — nothing runs.

A hash of the computed fire times is stored in f1_broadcast_state.json so the plist
is only reloaded when the schedule actually changes, not on every 10-min collector run.

Dashboard: writes a plist_status block to f1_broadcast_state.json for the Services row
(active / fire_count / next_fire_label).

Fire time logic:
    6751  TV Guide          07:05 local on weekend start day
    6811  Race Day Morning  07:05 local on race day
    6761  Session Reminder  T-35 and T-25 per confirmed (non-approximate) session
    6771  Race Reminder     same slots as 6761 for race/sprint (runner distinguishes)
          Night-before rule: if session before 07:00 local, fire at 20:05 + 21:05
          local the evening before instead
    6781/6791/6801  Results  session_start + 3 offsets per session type
                             (runner checks 'final' status and is idempotent)

All fire times are in Europe/London local time (Mac is set to Europe/London).
StartCalendarInterval fires in the Mac's local timezone, so no UTC conversion is
needed in the plist itself — we compute in UTC then convert to local for the entries.
"""
from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

BASE      = Path(__file__).resolve().parent.parent
STATE_DIR = BASE / "state"

LONDON = ZoneInfo("Europe/London")
UTC    = ZoneInfo("UTC")

PLIST_LABEL = "com.myapp.v2.broadcast.f1"
PLIST_PATH  = Path.home() / "Library" / "LaunchAgents" / f"{PLIST_LABEL}.plist"
RUNNER_PATH = str(BASE / "watchdog" / "f1_broadcast_runner.py")
LOG_PATH    = str(BASE / "logs" / "watchdog" / "f1_broadcast_runner.log")

BROADCAST_STATE_PATH = STATE_DIR / "f1_broadcast_state.json"

_SESSION_DURATION: dict[str, int] = {
    "fp1":               60,
    "fp2":               60,
    "fp3":               60,
    "qualifying":        60,
    "sprint_qualifying": 45,
    "sprint":            45,
    "race":             110,
}

RESULT_MAX_WINDOW_MINS = 240
QUIET_END_HOUR         = 22

log = logging.getLogger("f1_plist_manager")


def _result_offsets(key: str) -> list[int]:
    """Result-check offsets (minutes after session start) for the session type.
    Fires every 30 min starting ~15 min after expected session end, up to
    RESULT_MAX_WINDOW_MINS. Bounded to prevent eternal scanning; QUIET_END_HOUR
    filtering in _compute_fire_times further trims late-night entries.
    Runner checks actual 'final' status and is idempotent — safe to fire early."""
    dur    = _SESSION_DURATION.get(key, 75)
    first  = dur + 15
    result = []
    t = first
    while t <= RESULT_MAX_WINDOW_MINS:
        result.append(t)
        t += 30
    return result or [first]



def _plist_xml(fires: list[tuple[int, int, int, int, int]]) -> str:
    """
    Build the full plist XML from a sorted list of (year, month, day, hour, minute)
    local-time tuples.
    """
    items = ""
    for (y, mo, d, h, mi) in fires:
        items += (
            "        <dict>\n"
            f"            <key>Year</key><integer>{y}</integer>\n"
            f"            <key>Month</key><integer>{mo}</integer>\n"
            f"            <key>Day</key><integer>{d}</integer>\n"
            f"            <key>Hour</key><integer>{h}</integer>\n"
            f"            <key>Minute</key><integer>{mi}</integer>\n"
            "        </dict>\n"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"'
        ' "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        '<dict>\n'
        '    <key>Label</key>\n'
        f'    <string>{PLIST_LABEL}</string>\n'
        '    <key>ProgramArguments</key>\n'
        '    <array>\n'
        '        <string>/opt/homebrew/bin/python3</string>\n'
        f'        <string>{RUNNER_PATH}</string>\n'
        '    </array>\n'
        '    <key>StartCalendarInterval</key>\n'
        '    <array>\n'
        + items +
        '    </array>\n'
        '    <key>StandardOutPath</key>\n'
        f'    <string>{LOG_PATH}</string>\n'
        '    <key>StandardErrorPath</key>\n'
        f'    <string>{LOG_PATH}</string>\n'
        '    <key>RunAtLoad</key>\n'
        '    <false/>\n'
        '    <key>WorkingDirectory</key>\n'
        f'    <string>{BASE}</string>\n'
        '    <key>EnvironmentVariables</key>\n'
        '    <dict>\n'
        '        <key>MYAPP_BASE</key>\n'
        f'        <string>{BASE}</string>\n'
        '        <key>PATH</key>\n'
        '        <string>/opt/homebrew/bin:/usr/bin:/bin</string>\n'
        '    </dict>\n'
        '</dict>\n'
        '</plist>\n'
    )



def _parse_utc(race: dict, key: str) -> Optional[datetime]:
    """Parse a session's UTC datetime. Handles both HH:MM and HH:MM:SS in time_utc."""
    s = race["sessions"].get(key)
    if not s:
        return None
    d = s.get("date", "")
    t = s.get("time_utc", "")
    if not d or not t:
        return None
    try:
        return datetime.fromisoformat(f"{d}T{t[:5]}:00").replace(tzinfo=UTC)
    except ValueError:
        return None


def _to_local_tuple(dt_utc: datetime) -> tuple[int, int, int, int, int]:
    """Convert a UTC datetime to a (year, month, day, hour, minute) London-time tuple."""
    dl = dt_utc.astimezone(LONDON)
    return (dl.year, dl.month, dl.day, dl.hour, dl.minute)


def _compute_fire_times(race: dict) -> set[tuple[int, int, int, int, int]]:
    """
    Compute all StartCalendarInterval fire times for the race weekend.
    Returns a set of (year, month, day, hour, minute) London-time tuples.

    Past fire times are included — launchd silently skips them, and keeping the
    full set means the hash is stable throughout the weekend (only changes when
    the collector updates a session time, e.g. approximate → confirmed).
    """
    fires: set[tuple] = set()

    race_date = date.fromisoformat(race["race_date"])
    session_dates = [
        date.fromisoformat(s["date"])
        for s in race["sessions"].values()
        if "date" in s
    ]
    weekend_start = min(session_dates) if session_dates else race_date - timedelta(days=3)

    fires.add(_to_local_tuple(
        datetime(weekend_start.year, weekend_start.month, weekend_start.day,
                 7, 5, tzinfo=LONDON).astimezone(UTC)
    ))

    fires.add(_to_local_tuple(
        datetime(race_date.year, race_date.month, race_date.day,
                 7, 5, tzinfo=LONDON).astimezone(UTC)
    ))

    for key, s in race["sessions"].items():
        session_utc = _parse_utc(race, key)
        if not session_utc:
            continue

        session_local  = session_utc.astimezone(LONDON)
        is_approximate = s.get("approximate", True)

        if not is_approximate:
            if session_local.hour >= 7:
                fires.add(_to_local_tuple(session_utc - timedelta(minutes=35)))
                fires.add(_to_local_tuple(session_utc - timedelta(minutes=25)))
            else:
                prev = session_local.date() - timedelta(days=1)
                fires.add(_to_local_tuple(
                    datetime(prev.year, prev.month, prev.day,
                             20, 5, tzinfo=LONDON).astimezone(UTC)
                ))
                fires.add(_to_local_tuple(
                    datetime(prev.year, prev.month, prev.day,
                             21, 5, tzinfo=LONDON).astimezone(UTC)
                ))

        for offset in _result_offsets(key):
            fire_utc   = session_utc + timedelta(minutes=offset)
            fire_local = fire_utc.astimezone(LONDON)
            if fire_local.hour < QUIET_END_HOUR:
                fires.add(_to_local_tuple(fire_utc))

    return fires


def _fires_hash(fires: set[tuple]) -> str:
    """16-char SHA-256 of the fire time set — for change detection."""
    raw = json.dumps(sorted(fires))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]



def _launchctl(*args: str) -> bool:
    """Run launchctl with the given args. Returns True on returncode 0."""
    try:
        r = subprocess.run(
            ["launchctl", *args],
            capture_output=True, text=True, timeout=10
        )
        return r.returncode == 0
    except Exception:
        return False


def _unload() -> None:
    """Unload and delete the broadcast plist. Safe to call when not loaded."""
    if PLIST_PATH.exists():
        _launchctl("unload", str(PLIST_PATH))
    PLIST_PATH.unlink(missing_ok=True)



def _load_bcast() -> dict:
    if BROADCAST_STATE_PATH.exists():
        try:
            return json.loads(BROADCAST_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"version": 1, "updated": "", "rounds": {}}


def _save_bcast(state: dict) -> None:
    state["updated"] = datetime.now().isoformat(timespec="seconds")
    tmp = BROADCAST_STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(BROADCAST_STATE_PATH)



def _next_fire(fires: set[tuple]) -> tuple[str, str]:
    """
    Find the next upcoming fire time in Europe/London.
    Returns (iso_str, human_label) — ("", "All elapsed") when none remain.
    """
    now_local = datetime.now(LONDON)
    future = sorted(
        t for t in fires
        if datetime(*t, tzinfo=LONDON) > now_local
    )
    if not future:
        return "", "All elapsed"
    y, mo, d, h, mi = future[0]
    dt = datetime(y, mo, d, h, mi, tzinfo=LONDON)
    return dt.isoformat(timespec="minutes"), dt.strftime("%a %d %b %H:%M")



def manage_broadcast_plist(schedule: list[dict], dry_run: bool = False) -> None:
    """
    Called by f1_collector at the end of each run.

    Active/upcoming race weekend found:
        - Compute exact fire times for the weekend
        - If hash unchanged and plist file exists → skip (no launchctl call)
        - If changed or new → write plist and reload via launchctl
        - Update plist_status in f1_broadcast_state.json

    No active/upcoming weekend (>8 days to next race):
        - Unload and delete the plist
        - Nothing fires between race weekends
    """
    now_local = datetime.now(LONDON)
    today     = now_local.date()
    bcast     = _load_bcast()

    target: Optional[dict] = None
    for race in schedule:
        try:
            race_date = date.fromisoformat(race["race_date"])
        except (KeyError, ValueError):
            continue
        session_dates = [
            date.fromisoformat(s["date"])
            for s in race["sessions"].values()
            if "date" in s
        ]
        if not session_dates:
            continue
        weekend_start = min(session_dates)
        weekend_end   = race_date + timedelta(days=1)

        if weekend_start <= today <= weekend_end:
            target = race
            break
        if race_date > today and (race_date - today).days <= 8:
            if target is None:
                target = race
            break

    if not target:
        if PLIST_PATH.exists():
            if not dry_run:
                _unload()
                log.info("No race weekend within 8 days — broadcast plist unloaded")
            else:
                log.info("[DRY-RUN] Would unload broadcast plist — no race weekend")
        else:
            log.info("No race weekend within 8 days — plist already absent")

        bcast.setdefault("plist_status", {}).update({
            "active":  False,
            "reason":  "No race weekend within 8 days",
            "updated": now_local.isoformat(timespec="seconds"),
        })
        if not dry_run:
            _save_bcast(bcast)
        return

    fires    = _compute_fire_times(target)
    new_hash = _fires_hash(fires)
    old_hash = bcast.get("plist_status", {}).get("plist_hash", "")
    sorted_fires = sorted(fires)

    if new_hash == old_hash and PLIST_PATH.exists():
        log.info("Broadcast plist unchanged (hash %s) — no reload needed", new_hash)
    else:
        xml = _plist_xml(sorted_fires)
        if dry_run:
            log.info("[DRY-RUN] Would write broadcast plist — %d fire times (hash %s)",
                     len(fires), new_hash)
            for (y, mo, d, h, mi) in sorted_fires:
                log.info("  %04d-%02d-%02d %02d:%02d London", y, mo, d, h, mi)
        else:
            _launchctl("unload", str(PLIST_PATH))
            PLIST_PATH.write_text(xml, encoding="utf-8")
            ok = _launchctl("load", str(PLIST_PATH))
            if ok:
                log.info("Broadcast plist loaded — %d fire times (hash %s)",
                         len(fires), new_hash)
            else:
                log.warning("Broadcast plist written but launchctl load failed")

    next_iso, next_label = _next_fire(fires)
    bcast.setdefault("plist_status", {}).update({
        "active":          True,
        "round":           target["round"],
        "race_name":       target["name"],
        "fire_count":      len(fires),
        "next_fire_local": next_iso,
        "next_fire_label": next_label,
        "plist_hash":      new_hash,
        "updated":         now_local.isoformat(timespec="seconds"),
    })
    if not dry_run:
        _save_bcast(bcast)
    else:
        log.info("[DRY-RUN] plist_status: round=%d fires=%d next=%s",
                 target["round"], len(fires), next_label)
