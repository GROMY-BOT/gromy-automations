#!/usr/bin/env python3
"""
MYAPP-SVR v2 — F1 Broadcast Message Builders
messages/f1_broadcast_builder.py

Builds the 7 R25 F1 broadcast message types for use by f1_broadcast_runner.py.

Format IDs:
    6751  TV Guide          — race weekend schedule
    6761  Session Reminder  — 30 min before any session
    6771  Race Reminder     — 30 min before race/sprint only
    6781  Practice Results  — after FP1/FP2/FP3 confirmed (top 5)
    6791  Qualifying Results — after Q/SQ confirmed (top 10)
    6801  Race/Sprint Results — after race/sprint confirmed (top 10)
    6811  Race Day Morning  — race day brief with standings
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

BASE      = Path(__file__).resolve().parent.parent
STATE_DIR = BASE / "state"


FORMAT_TV_GUIDE      = 6751
FORMAT_REMINDER_ALL  = 6761
FORMAT_REMINDER_RACE = 6771
FORMAT_PRACTICE      = 6781
FORMAT_QUALIFYING    = 6791
FORMAT_RACE          = 6801
FORMAT_RACE_MORNING  = 6811


SESSION_LABELS: dict[str, str] = {
    "fp1":               "FP1",
    "fp2":               "FP2",
    "fp3":               "FP3",
    "sprint_qualifying": "Sprint Qualifying",
    "qualifying":        "Qualifying",
    "sprint":            "Sprint",
    "race":              "Race",
}

TV_GUIDE_LABELS: dict[str, str] = {
    "fp1":               "FP1   ",
    "fp2":               "FP2   ",
    "fp3":               "FP3   ",
    "sprint_qualifying": "SQ    ",
    "qualifying":        "Q     ",
    "sprint":            "Sprint",
    "race":              "🏁    ",
}

SESSION_ORDER = ["fp1", "fp2", "fp3", "sprint_qualifying", "sprint", "qualifying", "race"]

PRACTICE_SESSIONS = {"Practice 1", "Practice 2", "Practice 3"}
QUALI_SESSIONS    = {"Qualifying", "Sprint Qualifying"}
RACE_SESSIONS     = {"Race", "Sprint"}



@dataclass
class BroadcastMessage:
    recipient: str
    message:   str
    format_id: int
    priority:  int = field(default=0)



def _short_name(full_name: str) -> str:
    """'Australian Grand Prix' → 'Australian GP'"""
    return full_name.replace("Grand Prix", "GP")


def _format_results(entries: list[dict], n: int) -> str:
    """
    Format top-N result entries for iMessage.
    P1: shows best_lap time.  P2+: shows cumulative gap from leader.
    Handles empty gap (lapped / no time set) gracefully.
    """
    lines: list[str] = []
    for e in entries[:n]:
        pos   = str(e.get("pos", "?"))
        code  = e.get("code", "???")
        gap   = (e.get("gap") or "").strip()
        btime = (e.get("best_lap") or "").strip()
        value = gap if gap else (btime if btime else "—")
        lines.append(f"{pos:<2} {code}  {value}")
    return "\n".join(lines)



def build_tv_guide(race: dict, recipients: list[str]) -> list[BroadcastMessage]:
    """6751 — TV Guide: race weekend schedule grid."""
    name     = _short_name(race["name"])
    locality = race.get("locality", "")
    channel  = race.get("broadcast", {}).get("channel_primary", "Sky Sports F1") or "Sky Sports F1"
    sessions = race.get("sessions", {})

    lines = [f"🏎️ {name}", f"This Weekend — {locality}", ""]
    if channel:
        lines += [f"📺 {channel}", ""]

    for key in SESSION_ORDER:
        s = sessions.get(key)
        if not s:
            continue
        date_str = s.get("date", "")
        time_bst = s.get("time_bst", "")
        try:
            day = datetime.strptime(date_str, "%Y-%m-%d").strftime("%a")
        except ValueError:
            day = "   "
        label = TV_GUIDE_LABELS.get(key, key.upper()[:6])
        lines.append(f"{label}  {day}  {time_bst}")

    lines += ["", "u6751 to unsubscribe"]
    msg = "\n".join(lines)
    return [BroadcastMessage(r, msg, FORMAT_TV_GUIDE) for r in recipients]


def build_session_reminder(
    race:        dict,
    session_key: str,
    recipients:  list[str],
    format_id:   int,
    night_before: bool = False,
) -> list[BroadcastMessage]:
    """
    6761 — Session Reminder (any session)
    6771 — Race/Sprint Reminder (race / sprint only)

    night_before=True: replaces '30 mins' with 'tomorrow' wording.
    """
    name     = _short_name(race["name"])
    s        = race["sessions"].get(session_key, {})
    time_bst = s.get("time_bst", "")
    label    = SESSION_LABELS.get(session_key, session_key.title())
    emoji    = "🏁" if session_key in ("race", "sprint") else "⏰"
    unsub    = f"u{format_id} to unsubscribe"

    if format_id == FORMAT_REMINDER_RACE:
        timing = f"Race Scheduled Start: {time_bst} (tomorrow)" if night_before else f"Race Scheduled Start: {time_bst}"
    else:
        timing = f"{label} tomorrow\n🕐 {time_bst}" if night_before else f"{label} in 30 mins\n🕐 {time_bst}"
    msg = f"{emoji} {name}\n{timing}\n\n{unsub}"
    return [BroadcastMessage(r, msg, format_id) for r in recipients]


def build_practice_results(
    race:         dict,
    session_name: str,
    entries:      list[dict],
    recipients:   list[str],
    provisional:  bool = False,
) -> list[BroadcastMessage]:
    """6781 — Practice results, top 5."""
    name    = _short_name(race["name"])
    results = _format_results(entries, 5)
    label   = " · Timing snapshot" if provisional else ""
    msg     = f"🏎️ {name} — {session_name}{label}\n\n{results}\n\nu6781 to unsubscribe"
    return [BroadcastMessage(r, msg, FORMAT_PRACTICE) for r in recipients]


def build_qualifying_results(
    race:         dict,
    session_name: str,
    entries:      list[dict],
    recipients:   list[str],
    provisional:  bool = False,
) -> list[BroadcastMessage]:
    """6791 — Qualifying / Sprint Qualifying results, top 10."""
    name    = _short_name(race["name"])
    results = _format_results(entries, 10)
    label   = " · Provisional" if provisional else " · Official Results"
    msg     = f"🟡 {name} — {session_name}{label}\n\n{results}\n\nu6791 to unsubscribe"
    return [BroadcastMessage(r, msg, FORMAT_QUALIFYING) for r in recipients]


def build_race_results(
    race:         dict,
    session_name: str,
    entries:      list[dict],
    recipients:   list[str],
    provisional:  bool = False,
) -> list[BroadcastMessage]:
    """6801 — Race / Sprint results, top 10."""
    name    = _short_name(race["name"])
    results = _format_results(entries, 10)
    emoji   = "🏆" if session_name == "Race" else "⚡"
    label   = " · Provisional" if provisional else " · Official Results"
    msg     = f"{emoji} {name} — {session_name}{label}\n\n{results}\n\nu6801 to unsubscribe"
    return [BroadcastMessage(r, msg, FORMAT_RACE) for r in recipients]


def build_race_day_morning(race: dict, recipients: list[str]) -> list[BroadcastMessage]:
    """6811 — Race day morning brief: location, race time, top-5 standings."""
    name     = _short_name(race["name"])
    locality = race.get("locality", "")
    country  = race.get("country", "")
    location = ", ".join(p for p in [locality, country] if p)
    time_bst = race.get("sessions", {}).get("race", {}).get("time_bst", "")

    try:
        f1 = json.loads((STATE_DIR / "f1_state.json").read_text(encoding="utf-8"))
        drivers = f1.get("standings", {}).get("drivers", [])[:5]
    except Exception:
        drivers = []

    lines = [f"🌅 Race Day — {name}", location, f"🕐 Race: {time_bst}", ""]

    if drivers:
        lines.append("🏆 Standings")
        for d in drivers:
            pos     = d.get("position", "?")
            surname = d.get("driver", "").split()[-1] if d.get("driver") else "?"
            pts     = d.get("points", 0)
            lines.append(f"{pos}  {surname:<12}  {pts} pts")

    lines += ["", "u6811 to unsubscribe"]
    msg = "\n".join(lines)
    return [BroadcastMessage(r, msg, FORMAT_RACE_MORNING) for r in recipients]
