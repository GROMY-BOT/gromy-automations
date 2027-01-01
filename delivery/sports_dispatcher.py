#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Sports Dispatcher
delivery/sports_dispatcher.py

"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

BASE = Path(__file__).resolve().parent.parent
os.environ.setdefault("MYAPP_BASE", str(BASE))
sys.path.insert(0, str(BASE))

import shared.sports_store as ss

try:
    from shared.myapp_logger import get_logger
    log = get_logger("sports_dispatcher", "delivery")
except Exception:
    import logging
    log = logging.getLogger("sports_dispatcher")

try:
    from shared.state_reader import write_system_status
except Exception:
    def write_system_status(*a, **k): pass

SERVICE = "sports_dispatcher"


def _in_quiet_hours(now: datetime, start: int = 7, end: int = 22) -> bool:
    return not (start <= now.hour < end)



def _f1_weekend_ahead_due(race: dict, now: datetime) -> bool:
    """Send the Weekend Ahead message on Thursday/Friday before the race."""
    try:
        race_date = date.fromisoformat(race["race_date"])
        send_day = race_date - timedelta(days=2)
        return now.date() == send_day and now.hour >= 6
    except Exception:
        return False


def _f1_qual_result_due(race: dict, now: datetime) -> bool:
    """True if a qualifying result exists and hasn't been dispatched."""
    if not race.get("qualifying_result"):
        return False
    race_date = date.fromisoformat(race.get("race_date", "9999-12-31"))
    return now.date() in (race_date - timedelta(days=1), race_date)


def _f1_race_result_due(state: dict, race: dict, now: datetime) -> bool:
    """True if a new race result exists that hasn't been dispatched."""
    last_result = state.get("last_result")
    if not last_result:
        return False
    if last_result.get("round") != race.get("round"):
        return False
    sent = state.get("result_sent_rounds", [])
    return last_result["round"] not in sent



def _dispatch(dispatch_key: str, sub_id: str, format_id: int,
              message: str, subscribers: list, mode: str,
              now: datetime) -> int:
    """Queue the message to all subscribers and mark it sent. Returns number sent."""
    if mode == "off":
        return 0
    entries = []
    stamp = now.isoformat(timespec="seconds")
    for _contact, identity in subscribers:
        if mode == "live":
            entries.append({
                "id": str(uuid.uuid4()),
                "recipient": identity,
                "message": message,
                "priority": 3,
                "queued_at": stamp,
                "send_after": stamp,
                "source": "broadcast",
                "status": "pending",
                "announcement_key": None,
                "sent_at": None,
                "format_id": format_id,
            })
    if entries:
        ss.queue_append(entries)
    ss.mark_sent(dispatch_key, format_id, len(subscribers), mode, message)
    log.warning(f"[{mode}] {dispatch_key} → {len(subscribers)} subscriber(s) (fmt {format_id})")
    if mode == "dry-run":
        print(f"\n[dry-run] {dispatch_key} (fmt {format_id}) → {len(subscribers)} subscriber(s)")
        for line in message.split("\n"):
            print(f"  {line}")
    return len(subscribers)



def run(mode_override: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now()
    reg = ss.load_registry()
    settings = reg.get("settings", {})
    mode = mode_override or settings.get("dispatch_mode", "dry-run")
    max_per_run = settings.get("max_per_run", 25)
    res = {"mode": mode, "sent": 0, "skipped": 0}

    if mode == "off":
        log.info("Sports dispatcher: off")
        return res

    contacts = ss.load_contacts()
    f1_state = ss.load_f1()
    quiet_start = settings.get("quiet_start", 7)
    quiet_end   = settings.get("quiet_end", 22)

    log.info(f"Sports dispatcher: mode={mode} contacts={len(contacts)}")


    for sub_def in reg.get("subscriptions", []):
        if not sub_def.get("active"):
            continue
        sub_id = sub_def["id"]
        sport  = sub_def.get("sport", "")

        if sport == "f1":
            schedule = f1_state.get("season_schedule", [])
            standings = f1_state.get("standings")
            today_race = next((r for r in schedule if not ss.already_sent(f"f1_weekend_{r['round']}")
                               and _f1_weekend_ahead_due(r, now)), None)

            if sub_id == "f1_race_weekend" and today_race:
                key = f"f1_weekend_{today_race['round']}"
                if not ss.already_sent(key):
                    subs = ss.get_subscribers(sub_id, reg, contacts)
                    if subs and res["sent"] < max_per_run:
                        msg = ss.fmt_f1_weekend_ahead(today_race, standings)
                        fid = sub_def["format_ids"]["weekend_ahead"]
                        n   = _dispatch(key, sub_id, fid, msg, subs, mode, now)
                        res["sent"] += n

            if sub_id == "f1_race_weekend":
                for race in schedule:
                    if not race.get("qualifying_result"):
                        continue
                    if not _f1_qual_result_due(race, now):
                        continue
                    key = f"f1_qual_{race['round']}"
                    if ss.already_sent(key):
                        continue
                    subs = ss.get_subscribers(sub_id, reg, contacts)
                    if subs and res["sent"] < max_per_run:
                        msg = ss.fmt_f1_qualifying(race, race["qualifying_result"])
                        fid = sub_def["format_ids"]["qualifying_result"]
                        n   = _dispatch(key, sub_id, fid, msg, subs, mode, now)
                        res["sent"] += n

            if sub_id == "f1_race_weekend":
                current_race = next(
                    (r for r in schedule if r.get("round") ==
                     f1_state.get("meta", {}).get("last_known_round", 0)), None)
                if current_race and _f1_race_result_due(f1_state, current_race, now):
                    key = f"f1_result_{current_race['round']}"
                    if not ss.already_sent(key):
                        subs = ss.get_subscribers(sub_id, reg, contacts)
                        if subs and res["sent"] < max_per_run:
                            msg = ss.fmt_f1_race_result(current_race, f1_state["last_result"])
                            fid = sub_def["format_ids"]["race_result"]
                            n   = _dispatch(key, sub_id, fid, msg, subs, mode, now)
                            res["sent"] += n
                            if mode == "live" and n > 0:
                                with ss.locked(ss.F1_PATH, ss._empty_f1_state()) as st:
                                    st.setdefault("result_sent_rounds", [])
                                    if current_race["round"] not in st["result_sent_rounds"]:
                                        st["result_sent_rounds"].append(current_race["round"])

            if sub_id == "f1_standings" and standings:
                last_known = f1_state.get("meta", {}).get("last_known_round", 0)
                if last_known > 0:
                    key = f"f1_standings_{last_known}"
                    if not ss.already_sent(key):
                        current_race = next((r for r in schedule if r.get("round") == last_known), {})
                        race_name    = current_race.get("name", f"Round {last_known}")
                        subs = ss.get_subscribers(sub_id, reg, contacts)
                        if subs and res["sent"] < max_per_run:
                            result_key = f"f1_result_{last_known}"
                            if ss.already_sent(result_key) or mode == "dry-run":
                                msg = ss.fmt_f1_standings(race_name, standings)
                                fid = sub_def["format_ids"]["standings"]
                                n   = _dispatch(key, sub_id, fid, msg, subs, mode, now)
                                res["sent"] += n

    log.info(f"Sports dispatcher ({mode}): {res}")
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="MYAPP Sports dispatcher")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    try:
        res = run("dry-run" if args.dry_run else None)
    except Exception as ex:
        log.exception("Sports dispatcher failed")
        write_system_status(SERVICE, "error", error=str(ex)[:200])
        return 1
    write_system_status(SERVICE, "ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
