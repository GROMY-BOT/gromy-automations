#!/usr/bin/env python3
"""
MYAPP-SVR v2 — F1 Broadcast Runner
watchdog/f1_broadcast_runner.py

Runs every 5 minutes via launchd. Checks what F1 broadcast messages are due,
compares against state/f1_broadcast_state.json (idempotency guard), and queues
anything that hasn't been sent yet.

Subscription codes (R25):
    6751  TV Guide          — race weekend schedule (first morning of weekend)
    6761  Session Reminder  — 30 min before any session (confirmed times only)
    6771  Race Reminder     — 30 min before race / sprint only
    6781  Practice Results  — when FP1/FP2/FP3 status == 'final'
    6791  Qualifying Results — when Q / SQ status == 'final'
    6801  Race/Sprint Results — when Race / Sprint status == 'final'
    6811  Race Day Morning  — 07:00-11:59 BST on race day

Quiet hours: no sends outside 07:00-22:00 BST. Results wait for next run
within the window; time-based sends (reminders) that miss their window are skipped.

Night-before rule: for sessions starting before 07:00 BST, the session
reminder fires the night before between 20:00-22:59 BST.

Called by:
    com.myapp.v2.broadcast.f1  — LaunchAgents, every 5 minutes (StartInterval 300)
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

BASE      = Path(__file__).resolve().parent.parent
STATE_DIR = BASE / "state"
SHARED    = BASE / "shared"

sys.path.insert(0, str(BASE))

from shared.myapp_logger            import get_logger
from shared.f1_hub                  import fetch_snapshot, snapshot_is_finished, snapshot_session
from shared.state_reader            import write_system_status
from shared.family_events_store     import queue_append
from messages.f1_broadcast_builder  import (
    BroadcastMessage,
    FORMAT_TV_GUIDE, FORMAT_REMINDER_ALL, FORMAT_REMINDER_RACE,
    FORMAT_PRACTICE, FORMAT_QUALIFYING, FORMAT_RACE, FORMAT_RACE_MORNING,
    PRACTICE_SESSIONS, QUALI_SESSIONS, RACE_SESSIONS, SESSION_ORDER,
    build_tv_guide, build_session_reminder,
    build_practice_results, build_qualifying_results,
    build_race_results, build_race_day_morning,
    _short_name,
)

log    = get_logger("f1_broadcast_runner", "watchdog")
LONDON = ZoneInfo("Europe/London")
UTC    = ZoneInfo("UTC")

QUIET_START      = 7
QUIET_END        = 22
REMINDER_MIN_WIN = 25
REMINDER_MAX_WIN = 35
NIGHT_WIN_START  = 20
NIGHT_WIN_END    = 23
RESULTS_MAX_DAYS_BACK = 2

BROADCAST_STATE_PATH = STATE_DIR / "f1_broadcast_state.json"
SERVICE_NAME         = "broadcast_f1"



def _empty_round_state() -> dict:
    return {
        "tv_guide_sent":         False,
        "race_day_morning_sent": False,
        "reminders_sent":        [],
        "night_reminders_sent":  [],
        "results_sent":          [],
        "results_prov_hash":     {},
    }


def _load_broadcast_state() -> dict:
    if BROADCAST_STATE_PATH.exists():
        try:
            return json.loads(BROADCAST_STATE_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            log.warning("Could not read broadcast state: %s — starting fresh", exc)
    return {"version": 1, "updated": "", "rounds": {}}


def _save_broadcast_state(state: dict) -> None:
    state["updated"] = datetime.now().isoformat(timespec="seconds")
    tmp = BROADCAST_STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(BROADCAST_STATE_PATH)



def _load_contacts() -> list[dict]:
    data = json.loads((SHARED / "contacts.json").read_text(encoding="utf-8"))
    return data.get("contacts", [])


def _load_f1_state() -> dict:
    return json.loads((STATE_DIR / "f1_state.json").read_text(encoding="utf-8"))


def _load_f1_results() -> dict:
    path = STATE_DIR / "f1_results.json"
    if not path.exists():
        return {"rounds": {}}
    return json.loads(path.read_text(encoding="utf-8"))



def _get_recipients(contacts: list[dict], format_id: int) -> list[str]:
    """Return primary identity for each contact subscribed to format_id."""
    out: list[str] = []
    for c in contacts:
        if c.get("status") == "blacklist":
            continue
        if (format_id in c.get("broadcast_subscriptions", [])
                or format_id in c.get("subscriptions", [])):
            ids = c.get("identities", [])
            if ids:
                out.append(ids[0])
    return out


def _session_utc_dt(race: dict, session_key: str) -> Optional[datetime]:
    """Parse a session's exact UTC datetime from the schedule."""
    s = race["sessions"].get(session_key)
    if not s:
        return None
    date_str = s.get("date", "")
    time_str = s.get("time_utc", "")
    if not date_str or not time_str:
        return None
    try:
        return datetime.fromisoformat(f"{date_str}T{time_str[:5]}:00").replace(tzinfo=UTC)
    except ValueError:
        return None


def _queue_messages(messages: list[BroadcastMessage], dry_run: bool) -> None:
    now_iso = datetime.now().isoformat(timespec="seconds")
    entries = [
        {
            "recipient": m.recipient,
            "message":   m.message,
            "priority":  m.priority,
            "source":    "f1_broadcast_runner",
            "queued_at": now_iso,
            "status":    "pending",
            "id":        str(uuid.uuid4()),
        }
        for m in messages
    ]
    if dry_run:
        for e in entries:
            log.info("[DRY-RUN] Would queue %d chars for %s", len(e["message"]), e["recipient"])
            log.info("[DRY-RUN] Preview:\n%s", e["message"])
    else:
        queue_append(entries)


def _entries_hash(entries: list[dict]) -> str:
    """Fingerprint top-10 positions/drivers — detects penalty-driven position changes."""
    import hashlib
    key = "|".join(f"{e.get('pos','?')}:{e.get('code','?')}" for e in entries[:10])
    return hashlib.md5(key.encode()).hexdigest()[:12]



def _run(dry_run: bool = False) -> None:
    log.info("─── F1 broadcast runner starting (dry_run=%s) ───", dry_run)

    now_london = datetime.now(LONDON)
    now_utc    = datetime.now(UTC)
    today      = now_london.date()
    in_quiet   = now_london.hour < QUIET_START or now_london.hour >= QUIET_END
    in_night   = NIGHT_WIN_START <= now_london.hour < NIGHT_WIN_END

    f1_state = _load_f1_state()
    schedule = f1_state.get("season_schedule", [])
    results  = _load_f1_results()
    contacts = _load_contacts()
    bcast    = _load_broadcast_state()

    try:
        hub_snap = fetch_snapshot(topics=["SessionStatus","SessionInfo"], timeout=10)
    except Exception as e:
        log.warning("Hub snapshot failed (%s) -- treating session as finished", e)
        hub_snap = None

    active: list[dict] = []
    for race in schedule:
        try:
            rdate = date.fromisoformat(race["race_date"])
        except (KeyError, ValueError):
            continue
        if abs((rdate - today).days) <= 7:
            active.append(race)

    if not active:
        log.info("No rounds active this week")
        write_system_status(SERVICE_NAME, "ok")
        log.info("─── Done ───")
        return

    to_send: list[BroadcastMessage] = []
    state_dirty = False

    for race in active:
        round_num = str(race["round"])
        race_date = date.fromisoformat(race["race_date"])
        round_st  = bcast["rounds"].setdefault(round_num, _empty_round_state())

        session_dates = [
            date.fromisoformat(s["date"])
            for s in race["sessions"].values()
            if "date" in s
        ]
        weekend_start = min(session_dates) if session_dates else race_date - timedelta(days=3)

        if (not round_st["tv_guide_sent"]
                and weekend_start <= today <= race_date
                and not in_quiet):
            recip = _get_recipients(contacts, FORMAT_TV_GUIDE)
            if recip:
                to_send.extend(build_tv_guide(race, recip))
                log.info("TV Guide queued — round %s (%d recipients)", round_num, len(recip))
            round_st["tv_guide_sent"] = True
            state_dirty = True

        if (not round_st["race_day_morning_sent"]
                and today == race_date
                and QUIET_START <= now_london.hour < 12):
            recip = _get_recipients(contacts, FORMAT_RACE_MORNING)
            if recip:
                to_send.extend(build_race_day_morning(race, recip))
                log.info("Race Day Morning queued — round %s (%d recipients)", round_num, len(recip))
            round_st["race_day_morning_sent"] = True
            state_dirty = True

        for key in SESSION_ORDER:
            s = race["sessions"].get(key)
            if not s:
                continue
            if s.get("approximate", True):
                continue

            session_utc = _session_utc_dt(race, key)
            if not session_utc:
                continue

            session_london  = session_utc.astimezone(LONDON)
            is_race_session = key in ("race", "sprint")
            mins_until      = (session_utc - now_utc).total_seconds() / 60

            if (REMINDER_MIN_WIN <= mins_until <= REMINDER_MAX_WIN
                    and key not in round_st["reminders_sent"]
                    and not in_quiet):
                recip_all = _get_recipients(contacts, FORMAT_REMINDER_ALL)
                if recip_all:
                    to_send.extend(
                        build_session_reminder(race, key, recip_all, FORMAT_REMINDER_ALL)
                    )
                    log.info("Session reminder %s queued (%d recipients)", key, len(recip_all))
                if is_race_session:
                    recip_race = _get_recipients(contacts, FORMAT_REMINDER_RACE)
                    if recip_race:
                        to_send.extend(
                            build_session_reminder(race, key, recip_race, FORMAT_REMINDER_RACE)
                        )
                        log.info("Race reminder %s queued (%d recipients)", key, len(recip_race))
                round_st["reminders_sent"].append(key)
                state_dirty = True

            elif (session_london.hour < QUIET_START
                    and session_london.date() == today + timedelta(days=1)
                    and key not in round_st.get("night_reminders_sent", [])
                    and in_night):
                recip_all = _get_recipients(contacts, FORMAT_REMINDER_ALL)
                if recip_all:
                    to_send.extend(
                        build_session_reminder(race, key, recip_all, FORMAT_REMINDER_ALL, night_before=True)
                    )
                    log.info("Night-before reminder %s queued (%d recipients)", key, len(recip_all))
                if is_race_session:
                    recip_race = _get_recipients(contacts, FORMAT_REMINDER_RACE)
                    if recip_race:
                        to_send.extend(
                            build_session_reminder(race, key, recip_race, FORMAT_REMINDER_RACE, night_before=True)
                        )
                round_st.setdefault("night_reminders_sent", []).append(key)
                state_dirty = True

        if not in_quiet:
            if isinstance(round_st["results_sent"], list):
                round_st["results_sent"] = {s: ["provisional", "final"] for s in round_st["results_sent"]}
                state_dirty = True

            results_key = f"{race['race_date'][:4]}-{race['round']}"
            round_res   = results.get("rounds", {}).get(results_key, {})

            _race_dt    = date.fromisoformat(race["race_date"][:10])
            _days_since = (now_london.date() - _race_dt).days
            _stale      = _days_since > RESULTS_MAX_DAYS_BACK
            if _stale:
                for _sn, _sd in round_res.get("sessions", {}).items():
                    if _sd.get("status") in ("provisional", "final") and _sd.get("entries"):
                        _sent = round_st["results_sent"].setdefault(_sn, [])
                        for _stage in ("provisional", "final"):
                            if _stage not in _sent:
                                _sent.append(_stage)
                                state_dirty = True
                log.warning(
                    "Round %s results stale (%d days since race %s) — marked sent silently",
                    round_num, _days_since, race["race_date"],
                )

            for session_name, sdata in round_res.get("sessions", {}).items():
                if _stale:
                    continue
                status  = sdata.get("status")
                if status not in ("provisional", "final"):
                    continue
                entries = sdata.get("entries", [])
                if not entries:
                    continue

                sent_for = round_st["results_sent"].get(session_name, [])

                if session_name in PRACTICE_SESSIONS:
                    if "provisional" not in sent_for and (hub_snap is None or snapshot_is_finished(hub_snap) or snapshot_session(hub_snap).get("name","").lower() != session_name.lower()):
                        recip = _get_recipients(contacts, FORMAT_PRACTICE)
                        if recip:
                            to_send.extend(build_practice_results(race, session_name, entries, recip, provisional=True))
                            log.info("Practice results %s (provisional) queued (%d recipients)", session_name, len(recip))
                        round_st["results_sent"].setdefault(session_name, []).append("provisional")
                        if "final" not in round_st["results_sent"][session_name]:
                            round_st["results_sent"][session_name].append("final")
                        state_dirty = True

                elif session_name in QUALI_SESSIONS:
                    if status == "provisional" and "provisional" not in sent_for and (hub_snap is None or snapshot_is_finished(hub_snap) or snapshot_session(hub_snap).get("name","").lower() != session_name.lower()):
                        recip = _get_recipients(contacts, FORMAT_QUALIFYING)
                        if recip:
                            to_send.extend(build_qualifying_results(race, session_name, entries, recip, provisional=True))
                            log.info("Qualifying results %s (provisional) queued (%d recipients)", session_name, len(recip))
                        round_st["results_sent"].setdefault(session_name, []).append("provisional")
                        round_st.setdefault("results_prov_hash", {})[session_name] = _entries_hash(entries)
                        state_dirty = True
                    elif status == "final" and "final" not in sent_for:
                        recip = _get_recipients(contacts, FORMAT_QUALIFYING)
                        if recip:
                            prov_hash = round_st.get("results_prov_hash", {}).get(session_name)
                            if prov_hash and prov_hash == _entries_hash(entries):
                                name     = _short_name(race["name"])
                                conf_msg = (f"🏁 {name} — {session_name}\n"
                                            f"✅ Official results confirmed\n"
                                            f"No changes from provisional")
                                to_send.extend([BroadcastMessage(r, conf_msg, FORMAT_QUALIFYING) for r in recip])
                                log.info("Qualifying results %s (confirmed — no change) queued (%d recipients)", session_name, len(recip))
                            else:
                                to_send.extend(build_qualifying_results(race, session_name, entries, recip, provisional=False))
                                log.info("Qualifying results %s (official) queued (%d recipients)", session_name, len(recip))
                        round_st["results_sent"].setdefault(session_name, []).append("final")
                        state_dirty = True

                elif session_name in RACE_SESSIONS:
                    if status == "provisional" and "provisional" not in sent_for and (hub_snap is None or snapshot_is_finished(hub_snap) or snapshot_session(hub_snap).get("name","").lower() != session_name.lower()):
                        recip = _get_recipients(contacts, FORMAT_RACE)
                        if recip:
                            to_send.extend(build_race_results(race, session_name, entries, recip, provisional=True))
                            log.info("Race/Sprint results %s (provisional) queued (%d recipients)", session_name, len(recip))
                        round_st["results_sent"].setdefault(session_name, []).append("provisional")
                        round_st.setdefault("results_prov_hash", {})[session_name] = _entries_hash(entries)
                        state_dirty = True
                    elif status == "final" and "final" not in sent_for:
                        recip = _get_recipients(contacts, FORMAT_RACE)
                        if recip:
                            prov_hash = round_st.get("results_prov_hash", {}).get(session_name)
                            if prov_hash and prov_hash == _entries_hash(entries):
                                name     = _short_name(race["name"])
                                conf_msg = (f"🏁 {name} — {session_name}\n"
                                            f"✅ Official results confirmed\n"
                                            f"No changes from provisional")
                                to_send.extend([BroadcastMessage(r, conf_msg, FORMAT_RACE) for r in recip])
                                log.info("Race/Sprint results %s (confirmed — no change) queued (%d recipients)", session_name, len(recip))
                            else:
                                to_send.extend(build_race_results(race, session_name, entries, recip, provisional=False))
                                log.info("Race/Sprint results %s (official) queued (%d recipients)", session_name, len(recip))
                        round_st["results_sent"].setdefault(session_name, []).append("final")
                        state_dirty = True

    if to_send:
        try:
            _queue_messages(to_send, dry_run)
            if not dry_run:
                log.info("Queued %d message(s) total", len(to_send))
        except Exception as exc:
            log.exception("Queue write failed: %s", exc)
            write_system_status(SERVICE_NAME, "error", str(exc))
            return
    else:
        log.info("Nothing to send this run")

    if state_dirty and not dry_run:
        _save_broadcast_state(bcast)

    write_system_status(SERVICE_NAME, "ok")
    log.info("─── Done (sent=%d) ───", len(to_send))



def main() -> None:
    p = argparse.ArgumentParser(description="MYAPP F1 broadcast runner")
    p.add_argument("--dry-run", action="store_true",
                   help="Print what would be sent without queuing or updating state")
    args = p.parse_args()
    try:
        _run(dry_run=args.dry_run)
    except Exception as exc:
        log.exception("F1 broadcast runner crashed: %s", exc)
        write_system_status(SERVICE_NAME, "error", str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
