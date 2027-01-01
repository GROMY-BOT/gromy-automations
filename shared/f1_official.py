#!/usr/bin/env python3
"""
MYAPP-SVR v2 -- official F1 session results (Jolpica API)
shared/f1_official.py

Data source (v2.0.0): Jolpica (api.jolpi.ca) -- open Ergast fork, no auth required.
  Schedule:       GET https://api.jolpi.ca/ergast/f1/{year}.json
  Race results:   GET https://api.jolpi.ca/ergast/f1/{year}/{round}/results.json
  Qualifying:     GET https://api.jolpi.ca/ergast/f1/{year}/{round}/qualifying.json
  Sprint:         GET https://api.jolpi.ca/ergast/f1/{year}/{round}/sprint.json
  Sprint Qly:     GET https://api.jolpi.ca/ergast/f1/{year}/{round}/sprintqualifying.json

Previous source (v1.x): livetiming.formula1.com/static archive.
Returned HTTP 401 from ~15 Oct 2026 regardless of User-Agent.

Provisional results (hub path unchanged): the live timing hub is still accessible.
While a session has ended but Jolpica has no result yet, update() takes one short
snapshot from the hub and, ONLY when the hub says the session is over, stores the
order as "provisional". Jolpica typically publishes within 30-60 minutes of session end.

Practice sessions (Practice 1/2/3): hub-only. Broadcast system sends practice as
"Timing snapshot" using provisional hub data; no final follow-up needed.

Store: state/f1_results.json -- same format as v1.x. Existing final results kept.
New results written with source "jolpica". Entry schema identical; F1ResultsHandler
needs no changes.

Command line (run from anywhere):
  python3 shared/f1_official.py --update [--no-hub]    one update now
  python3 shared/f1_official.py --status               what is stored
  python3 shared/f1_official.py --backfill [--round N] fetch every published round
  python3 shared/f1_official.py --refetch Qualifying --round 18  re-fetch one session

Python 3.9 compatible.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("f1_official")

JOLPICA_BASE = "https://api.jolpi.ca/ergast/f1/"
USER_AGENT   = "MYAPP-home/1.0 (personal family project)"
TIMEOUT      = 20
RESULTS_PATH = Path(__file__).resolve().parent.parent / "state" / "f1_results.json"

GRACE_MIN      = 3
CATCHUP_DAYS   = 14
WINDOW_DAYS    = 4
BACKFILL_PAUSE = 0.4

_JOLPICA_ENDPOINTS = {
    "Race":              "results",
    "Qualifying":        "qualifying",
    "Sprint":            "sprint",
    "Sprint Qualifying": "sprintqualifying",
}

_SESSION_SCHEDULE_MAP = [
    ("Practice 1",        "FirstPractice",    60),
    ("Practice 2",        "SecondPractice",   60),
    ("Practice 3",        "ThirdPractice",    60),
    ("Sprint Qualifying", "SprintQualifying", 30),
    ("Qualifying",        "Qualifying",       60),
    ("Sprint",            "Sprint",           45),
    ("Race",              None,              120),
]



def _jolpica_get(url: str):
    """(status, parsed). 200 + JSON; other HTTP status on error; 0 on network
    error; -1 on bad JSON."""
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        log.warning(f"Jolpica: {type(e).__name__}: {e} ({url})")
        return 0, None
    try:
        return 200, json.loads(raw.decode("utf-8"))
    except ValueError:
        log.warning(f"Jolpica: not JSON ({url})")
        return -1, None


def fetch_schedule(year: int):
    """Fetch the full race schedule for the year from Jolpica.
    Returns a list of race dicts or None on failure."""
    status, data = _jolpica_get(f"{JOLPICA_BASE}{year}.json?limit=30")
    if status != 200 or not isinstance(data, dict):
        return None
    races = (data.get("MRData") or {}).get("RaceTable", {}).get("Races")
    return races if isinstance(races, list) else None



def _offset(text) -> timedelta:
    try:
        text = str(text or "00:00:00")
        sign = -1 if text.startswith("-") else 1
        parts = text.lstrip("+-").split(":")
        secs = int(parts[2]) if len(parts) > 2 else 0
        return sign * timedelta(hours=int(parts[0]), minutes=int(parts[1]), seconds=secs)
    except Exception:
        return timedelta(0)


def session_utc(sess: dict):
    """(start, end) as naive UTC datetimes, or (None, None).
    Used by the hub provisional pass (same hub data format as v1.x)."""
    try:
        off = _offset(sess.get("GmtOffset"))
        return (datetime.fromisoformat(sess["StartDate"]) - off,
                datetime.fromisoformat(sess["EndDate"]) - off)
    except Exception:
        return None, None


def utc_to_local(naive_utc: datetime) -> datetime:
    """Naive UTC -> naive local time of this machine."""
    return naive_utc.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _from_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")


def _jolpica_datetime(date_str: str, time_str: str):
    """Parse Jolpica date + time strings (both UTC) into a naive UTC datetime,
    or None on failure."""
    try:
        t = (time_str or "00:00:00Z").rstrip("Z")
        return datetime.fromisoformat(f"{date_str}T{t}")
    except Exception:
        return None



def _safe_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _parse_jolpica_race(results: list) -> list:
    """Jolpica Race.Results or Sprint.SprintResults -> entries list."""
    out = []
    for r in results:
        if not isinstance(r, dict):
            continue
        pos    = _safe_int(r.get("position"))
        drv    = r.get("Driver") or {}
        con    = r.get("Constructor") or {}
        status = str(r.get("status") or "")
        retired = not (status == "Finished" or status.startswith("+"))

        time_info = r.get("Time") or {}
        if pos == 1:
            gap = "leader"
        elif isinstance(time_info, dict) and time_info.get("time"):
            gap = time_info["time"]
        else:
            gap = status

        fl      = r.get("FastestLap") or {}
        fl_time = fl.get("Time") or {}
        best_lap = fl_time.get("time", "") if isinstance(fl_time, dict) else ""

        e = {
            "pos":         pos,
            "number":      str(r.get("number") or ""),
            "code":        drv.get("code") or "",
            "name":        f"{drv.get('givenName', '')} {drv.get('familyName', '')}".strip(),
            "team":        con.get("name") or "",
            "team_colour": "",
            "best_lap":    best_lap,
            "best_lap_no": _safe_int(fl.get("lap")),
            "gap":         gap,
            "interval":    "",
            "laps":        _safe_int(r.get("laps")),
            "pit_stops":   None,
            "retired":     retired,
            "speeds":      {"I1": None, "I2": None, "FL": None, "ST": None},
        }
        out.append(e)
    out.sort(key=lambda e: (e["pos"] is None, e["pos"] if e["pos"] is not None else 999))
    return out


def _parse_jolpica_qualifying(results: list) -> list:
    """Jolpica QualifyingResults or SprintQualifyingResults -> entries list.
    Shows best lap only (Q3 if available, else Q2, else Q1). No parts array."""
    out = []
    for r in results:
        if not isinstance(r, dict):
            continue
        pos  = _safe_int(r.get("position"))
        drv  = r.get("Driver") or {}
        con  = r.get("Constructor") or {}
        best = str(r.get("Q3") or r.get("Q2") or r.get("Q1") or "")
        e = {
            "pos":         pos,
            "number":      str(r.get("number") or ""),
            "code":        drv.get("code") or "",
            "name":        f"{drv.get('givenName', '')} {drv.get('familyName', '')}".strip(),
            "team":        con.get("name") or "",
            "team_colour": "",
            "best_lap":    best,
            "best_lap_no": None,
            "gap":         "",
            "interval":    "",
            "laps":        None,
            "pit_stops":   None,
            "retired":     False,
            "speeds":      {"I1": None, "I2": None, "FL": None, "ST": None},
        }
        out.append(e)
    out.sort(key=lambda e: (e["pos"] is None, e["pos"] if e["pos"] is not None else 999))
    return out



def _val(x):
    if isinstance(x, dict):
        return x.get("Value")
    return x


def _speed(x):
    v = _val(x)
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _parts(car: dict):
    raw = car.get("BestLapTimes")
    if isinstance(raw, dict):
        raw = [raw[k] for k in sorted(raw, key=lambda k: int(k) if str(k).isdigit() else 0)]
    if not isinstance(raw, list):
        return []
    return [(_val(p) or "") for p in raw]


def _stat(car: dict, keys):
    stats = car.get("Stats")
    if isinstance(stats, dict):
        stats = [stats[k] for k in sorted(stats, key=lambda k: int(k) if str(k).isdigit() else 0)]
    if not isinstance(stats, list):
        return ""
    for item in reversed(stats):
        if isinstance(item, dict):
            for k in keys:
                if item.get(k):
                    return item[k]
    return ""


def parse_classification(timing: dict, drivers: dict):
    """Hub TimingData + DriverList -> entries list. Used by provisional pass."""
    lines = (timing or {}).get("Lines")
    if not isinstance(lines, dict):
        return []
    out = []
    for key, c in lines.items():
        if not isinstance(c, dict):
            continue
        num = str(c.get("RacingNumber") or key)
        try:
            pos = int(c.get("Position"))
        except (TypeError, ValueError):
            pos = None
        d        = drivers.get(num) or {}
        best     = c.get("BestLapTime")
        parts    = _parts(c)
        best_val = _val(best) or ""
        if not best_val and parts:
            best_val = [p for p in parts if p][-1] if any(parts) else ""
        speeds = c.get("Speeds") or {}
        e = {
            "pos":         pos,
            "number":      num,
            "code":        d.get("Tla") or num,
            "name":        d.get("FullName") or d.get("BroadcastName") or "",
            "team":        d.get("TeamName") or "",
            "team_colour": d.get("TeamColour") or "",
            "best_lap":    best_val,
            "best_lap_no": best.get("Lap") if isinstance(best, dict) else None,
            "gap":         _val(c.get("TimeDiffToFastest")) or _val(c.get("GapToLeader"))
                           or _stat(c, ("TimeDiffToFastest",)) or "",
            "interval":    _val(c.get("TimeDiffToPositionAhead"))
                           or _val(c.get("IntervalToPositionAhead"))
                           or _stat(c, ("TimeDifftoPositionAhead",
                                        "TimeDiffToPositionAhead")) or "",
            "laps":        c.get("NumberOfLaps"),
            "pit_stops":   c.get("NumberOfPitStops"),
            "retired":     bool(c.get("Retired")),
            "speeds":      {k: _speed(speeds.get(k)) for k in ("I1", "I2", "FL", "ST")},
        }
        if parts:
            e["parts"] = parts
        if c.get("KnockedOut"):
            e["knocked_out"] = True
        out.append(e)
    out.sort(key=lambda e: (e["pos"] is None,
                            e["pos"] if e["pos"] is not None else 0,
                            e["number"]))
    return out



def _empty_store():
    return {"version": 1, "updated": None, "rounds": {}}


def load_store(path=None) -> dict:
    p = Path(path or RESULTS_PATH)
    try:
        with open(p) as f:
            d = json.load(f)
    except FileNotFoundError:
        return _empty_store()
    except (ValueError, OSError) as e:
        log.error(f"{p} unreadable ({e}); keeping it as {p.name}.bad and starting fresh")
        try:
            os.replace(p, str(p) + ".bad")
        except OSError:
            pass
        return _empty_store()
    if not isinstance(d, dict) or not isinstance(d.get("rounds"), dict):
        return _empty_store()
    return d


def save_store(store: dict, path=None) -> None:
    p = Path(path or RESULTS_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    store["updated"] = datetime.now().isoformat(timespec="seconds")
    tmp = Path(str(p) + ".tmp")
    with open(tmp, "w") as f:
        json.dump(store, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


@contextmanager
def _lock(path: Path):
    lock_path = Path(str(path) + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    got = True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        got = False
    try:
        yield got
    finally:
        if got:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)



def _sessions_of(store: dict):
    for rk in sorted(
            store["rounds"],
            key=lambda k: (int(k.split("-")[0]) if "-" in str(k) else 0,
                           int(k.split("-")[-1]) if k.split("-")[-1].isdigit() else 0)):
        r = store["rounds"][rk]
        for name, s in r.get("sessions", {}).items():
            yield r, name, s


def _pending(store: dict, now: datetime):
    out = []
    for r, name, s in _sessions_of(store):
        if s.get("status") == "final" or not s.get("end_utc"):
            continue
        end = utc_to_local(_from_iso(s["end_utc"]))
        if timedelta(minutes=GRACE_MIN) <= now - end <= timedelta(days=CATCHUP_DAYS):
            out.append((r, name, s))
    return out


def _merge_jolpica_schedule(store: dict, races: list, now: datetime,
                             year: int, backfill: bool) -> bool:
    """Merge Jolpica schedule into the store. Returns True if anything changed."""
    changed = False
    for race in races:
        try:
            rno = int(race.get("round"))
        except (TypeError, ValueError):
            continue
        key      = f"{year}-{rno}"
        existing = key in store["rounds"]

        if not backfill and not existing:
            rd = race.get("date", "")
            rt = race.get("time", "00:00:00Z")
            race_dt = _jolpica_datetime(rd, rt)
            if race_dt is None:
                continue
            race_local = utc_to_local(race_dt)
            if abs(race_local - now) > timedelta(days=WINDOW_DAYS + 4):
                continue

        rnd     = store["rounds"].setdefault(key, {"sessions": {}})
        circuit = race.get("Circuit") or {}
        loc     = circuit.get("Location") or {}
        info = {
            "year":          year,
            "round":         rno,
            "name":          race.get("raceName"),
            "official_name": race.get("raceName"),
            "location":      loc.get("locality"),
            "country":       loc.get("country"),
            "key":           rno,
        }
        for k, v in info.items():
            if rnd.get(k) != v:
                rnd[k] = v
                changed = True

        for sess_name, jolpica_key, duration_min in _SESSION_SCHEDULE_MAP:
            if jolpica_key is None:
                date_str = race.get("date", "")
                time_str = race.get("time", "00:00:00Z")
            else:
                sub = race.get(jolpica_key)
                if not sub:
                    continue
                date_str = sub.get("date", "")
                time_str = sub.get("time", "00:00:00Z")

            start_dt = _jolpica_datetime(date_str, time_str)
            if start_dt is None:
                continue
            end_dt = start_dt + timedelta(minutes=duration_min)

            s = rnd["sessions"].setdefault(sess_name, {
                "status":  "waiting",
                "source":  "jolpica",
                "entries": [],
                "path":    "jolpica",
            })
            fields = {
                "name":      sess_name,
                "start_utc": _iso(start_dt),
                "end_utc":   _iso(end_dt),
                "path":      s.get("path") or "jolpica",
            }
            for k, v in fields.items():
                if s.get(k) != v:
                    s[k] = v
                    changed = True
    return changed



def _fetch_jolpica_results(session: dict, round_no: int, sess_name: str,
                            year: int, lg) -> str:
    """Fetch official results from Jolpica for one session.
    Returns 'final', 'not_yet', or 'unparsed'."""
    endpoint = _JOLPICA_ENDPOINTS.get(sess_name)
    if not endpoint:
        return "not_yet"

    url = f"{JOLPICA_BASE}{year}/{round_no}/{endpoint}.json?limit=30"
    status, data = _jolpica_get(url)
    if status != 200 or not isinstance(data, dict):
        return "not_yet"

    races = ((data.get("MRData") or {})
             .get("RaceTable", {})
             .get("Races") or [])
    if not races:
        return "not_yet"

    race = races[0]

    if sess_name == "Race":
        entries = _parse_jolpica_race(race.get("Results") or [])
    elif sess_name == "Qualifying":
        entries = _parse_jolpica_qualifying(race.get("QualifyingResults") or [])
    elif sess_name == "Sprint":
        entries = _parse_jolpica_race(race.get("SprintResults") or [])
    elif sess_name == "Sprint Qualifying":
        raw = race.get("SprintQualifyingResults") or race.get("QualifyingResults") or []
        entries = _parse_jolpica_qualifying(raw)
    else:
        return "not_yet"

    if not entries:
        return "not_yet"

    session.update({
        "status":     "final",
        "source":     "jolpica",
        "entries":    entries,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    })
    for k in ("as_of", "hub_status", "hub", "hub_misses"):
        session.pop(k, None)
    return "final"



PROVISIONAL_HOURS = 12
HUB_MAX_MISSES    = 6


def _provisional_pass(store: dict, now: datetime, lg, snapshot_fn,
                       min_gap: int, summary: dict) -> bool:
    cands = []
    for r, name, s in _sessions_of(store):
        if s.get("status") == "final" or not s.get("end_utc") or s.get("hub") == "moved_on":
            continue
        if s.get("status") == "provisional" and s.get("hub_status") in SETTLED_STATES:
            continue
        end = utc_to_local(_from_iso(s["end_utc"]))
        if timedelta(0) <= now - end <= timedelta(hours=PROVISIONAL_HOURS):
            cands.append((r, name, s))
    if not cands:
        return False
    last = store.get("hub_last")
    if min_gap and last:
        try:
            if (now - datetime.fromisoformat(last)).total_seconds() < min_gap:
                return False
        except ValueError:
            pass
    try:
        try:
            from shared import f1_hub
        except ImportError:
            import f1_hub
    except ImportError as e:
        lg.warning(f"F1 hub client not available ({e}); provisional results skipped")
        return False
    store["hub_last"] = now.isoformat(timespec="seconds")
    try:
        snap = (snapshot_fn or f1_hub.fetch_snapshot)()
    except Exception as e:
        lg.warning(f"F1 hub snapshot failed: {type(e).__name__}: {e}")
        snap = None
    if not snap:
        lg.info("F1 hub: no snapshot this time")
        return True
    sess   = f1_hub.snapshot_session(snap)
    status = f1_hub.snapshot_status(snap)
    hub_start, _ = session_utc(sess.get("info") or {})
    for r, name, s in cands:
        if sess.get("name") == name and str(sess.get("round")) == str(r.get("round")):
            if status not in f1_hub.FINISHED:
                lg.info(f"F1 hub: Rd{r['round']} {name} is "
                        f"{status or 'not finished'} on the hub; not a result yet")
                continue
            entries = parse_classification(
                snap.get("TimingData") or {}, snap.get("DriverList") or {})
            if not entries:
                lg.warning(f"F1 hub: no usable classification for Rd{r['round']} {name}")
                continue
            s.update({"status": "provisional", "source": "f1-hub", "entries": entries,
                      "as_of": now.isoformat(timespec="seconds"), "hub_status": status})
            s.pop("hub_misses", None)
            summary.setdefault("provisional", []).append(f"{r['round']} {name}")
            lg.info(f"Provisional result stored from the hub: Rd{r['round']} {name} "
                    f"P1={entries[0]['code']} ({len(entries)} cars, hub status {status})")
        else:
            cand_start = _from_iso(s["start_utc"]) if s.get("start_utc") else None
            s["hub_misses"] = int(s.get("hub_misses") or 0) + 1
            if ((hub_start and cand_start and hub_start > cand_start)
                    or s["hub_misses"] >= HUB_MAX_MISSES):
                s["hub"] = "moved_on"
    return True


SETTLED_STATES = ("Finalised", "Finalized", "Ends")



_PRUNE_DAYS     = 90
_DROP_SESSIONS  = {"Practice 1", "Practice 2", "Practice 3"}
_QUALI_SESSIONS = {"Qualifying", "Sprint Qualifying"}
_RACE_SESSIONS  = {"Race", "Sprint"}


def _prune_entry_quali(e: dict, rank: int) -> dict:
    if rank < 5:
        return e
    return {k: v for k, v in e.items()
            if k not in ("best_lap", "best_lap_no", "speeds", "gap", "interval")}


def _prune_entry_race(e: dict) -> dict:
    return {k: v for k, v in e.items()
            if k not in ("gap", "interval", "speeds", "best_lap_no", "pit_stops")}


def _prune_round(r: dict, now: datetime) -> bool:
    race_s = r.get("sessions", {}).get("Race") or r.get("sessions", {}).get("Sprint")
    if not race_s:
        return False
    race_end_str = race_s.get("end_utc")
    if not race_end_str:
        return False
    try:
        race_end = _from_iso(race_end_str).replace(tzinfo=None)
    except Exception:
        return False
    if (now - race_end).days < _PRUNE_DAYS:
        return False
    changed  = False
    sessions = r.get("sessions", {})
    to_delete = []
    for sname, s in sessions.items():
        if s.get("pruned"):
            continue
        if sname in _DROP_SESSIONS:
            to_delete.append(sname)
            changed = True
        elif sname in _QUALI_SESSIONS:
            entries = s.get("entries", [])
            if entries:
                s["entries"] = [_prune_entry_quali(e, i) for i, e in enumerate(entries)]
                s["pruned"]  = True
                changed      = True
        elif sname in _RACE_SESSIONS:
            entries = s.get("entries", [])
            if entries:
                s["entries"] = [_prune_entry_race(e) for e in entries]
                s["pruned"]  = True
                changed      = True
    for sname in to_delete:
        del sessions[sname]
    return changed


def prune_store(store: dict, now: datetime) -> int:
    pruned = 0
    for r in store.get("rounds", {}).values():
        if _prune_round(r, now):
            pruned += 1
    return pruned



def update(now: datetime, year: int, dry_run: bool = False, active: bool = True,
           logger=None, store_path=None, backfill: bool = False, round_no=None,
           hub: bool = True, hub_min_gap: int = 240, snapshot_fn=None) -> dict:
    """One pass. active=True means a race weekend is on or the daily refresh;
    otherwise only chase sessions that already ended without a result."""
    lg      = logger or log
    p       = Path(store_path or RESULTS_PATH)
    summary = {"new_final": [], "waiting": [], "checked": 0}

    if not (active or backfill or _pending(load_store(p), now)):
        summary["skipped"] = "idle"
        return summary

    races = fetch_schedule(year)
    if races is None:
        lg.warning("official F1 results: season schedule not available")
        summary["error"] = "schedule"
        return summary

    with _lock(p) as got:
        if not got:
            summary["skipped"] = "locked"
            return summary
        store   = load_store(p)
        changed = _merge_jolpica_schedule(store, races, now, year, backfill)

        for r, name, s in list(_sessions_of(store)):
            if s.get("status") == "final" or not s.get("path"):
                continue
            if round_no is not None and r.get("round") != round_no:
                continue
            if not backfill:
                end = utc_to_local(_from_iso(s["end_utc"])) if s.get("end_utc") else None
                if (end is None
                        or now - end < timedelta(minutes=GRACE_MIN)
                        or now - end > timedelta(days=CATCHUP_DAYS)):
                    continue
            summary["checked"] += 1
            result = _fetch_jolpica_results(s, r["round"], name, r.get("year", year), lg)
            if result == "final":
                changed = True
                summary["new_final"].append(f"{r['round']} {name}")
                top = s["entries"][0]
                lg.info(f"Official result stored: Rd{r['round']} {name} "
                        f"P1={top['code']} ({len(s['entries'])} cars)")
            else:
                summary["waiting"].append(f"{r['round']} {name}: {result}")
            if backfill:
                time.sleep(BACKFILL_PAUSE)

        if hub and not backfill and round_no is None:
            if _provisional_pass(store, now, lg, snapshot_fn, hub_min_gap, summary):
                changed = True

        pruned = prune_store(store, now)
        if pruned:
            lg.info(f"F1 store: pruned {pruned} round(s)")
            changed = True

        if changed and not dry_run:
            save_store(store, p)

    return summary


def refetch(round_no: int, session_name: str, year: int = None,
            logger=None, store_path=None) -> str:
    """Re-fetch one session from Jolpica (e.g. after a parser fix).
    Returns 'final', 'not_yet', 'unparsed', 'unknown session', 'no path yet', or 'locked'."""
    lg   = logger or log
    p    = Path(store_path or RESULTS_PATH)
    year = year or datetime.now().year
    with _lock(p) as got:
        if not got:
            return "locked"
        store = load_store(p)
        rkey  = next(
            (k for k in store["rounds"]
             if str(k).endswith(f"-{round_no}") or k == str(round_no)), None)
        if rkey is None:
            return "unknown session"
        s = store["rounds"][rkey].get("sessions", {}).get(session_name)
        if s is None:
            return "unknown session"
        if not s.get("path"):
            return "no path yet"
        old    = dict(s)
        r_year = store["rounds"][rkey].get("year", year)
        result = _fetch_jolpica_results(s, round_no, session_name, r_year, lg)
        if result == "final":
            save_store(store, p)
        else:
            s.clear()
            s.update(old)
        return result



def now_local() -> datetime:
    return datetime.now()


def ended_sessions(store: dict, now: datetime):
    """Every session that has ended, newest first."""
    out = []
    for r, name, s in _sessions_of(store):
        if not s.get("end_utc"):
            continue
        end = utc_to_local(_from_iso(s["end_utc"]))
        if end > now:
            continue
        st     = s.get("status")
        status = ("final"       if st == "final"
                  else "provisional" if st == "provisional" and s.get("entries")
                  else "waiting")
        out.append({"round": r.get("round"), "meeting": r.get("name"), "name": name,
                    "status": status, "session": s, "ended": end})
    out.sort(key=lambda x: x["ended"], reverse=True)
    return out


def latest_session(store: dict, now: datetime):
    ended = ended_sessions(store, now)
    return ended[0] if ended else None



def _cli():
    ap = argparse.ArgumentParser(
        description="Official F1 session results (Jolpica source)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--update",   action="store_true")
    g.add_argument("--status",   action="store_true")
    g.add_argument("--backfill", action="store_true")
    g.add_argument("--refetch", metavar="SESSION",
                   help="re-fetch one session, e.g. --refetch Qualifying --round 18")
    ap.add_argument("--round",  type=int)
    ap.add_argument("--no-hub", action="store_true",
                    help="skip the live timing hub snapshot")
    ap.add_argument("--year",   type=int, default=datetime.now().year)
    ap.add_argument("--store",  default=None)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if a.status:
        st = load_store(a.store)
        for r, name, s in _sessions_of(st):
            print(f"Rd{r['round']:>2} {name:<18} {s.get('status'):<8} "
                  f"rows={len(s.get('entries', [])):<3} "
                  f"ends={s.get('end_utc')} fetched={s.get('fetched_at')}")
        print("updated:", st.get("updated"))
        return
    if a.refetch:
        if a.round is None:
            ap.error("--refetch needs --round")
        print(f"refetch Rd{a.round} {a.refetch}:",
              refetch(a.round, a.refetch, year=a.year, store_path=a.store))
        return
    res = update(datetime.now(), a.year, active=True, store_path=a.store,
                 backfill=a.backfill, round_no=a.round,
                 hub=not a.no_hub, hub_min_gap=0)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    _cli()
