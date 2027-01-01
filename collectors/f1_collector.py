#!/usr/bin/env python3
"""
MYAPP-SVR v2 -- F1 Collector
collectors/f1_collector.py

Polls Jolpica-F1 API (no key required) and the official F1 RSS feed.
Writes state/f1_state.json.

Scheduled via plist every 10 minutes.  The collector self-throttles:
- Between race weekends: only the 06:00 UTC run does a full update.
- On race weekends: all runs do a lightweight result check.
- On race day: polls Jolpica result endpoint until the new result arrives.

Usage:
  python3 collectors/f1_collector.py             # normal run
  python3 collectors/f1_collector.py --dry-run   # print what would change, write nothing
  python3 collectors/f1_collector.py --force     # full update regardless of throttle
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent.parent
os.environ.setdefault("MYAPP_BASE", str(BASE))
sys.path.insert(0, str(BASE))

from shared.sports_store import (
    F1_PATH, load_f1, is_bst, utc_to_local, fmt_time_bst, fmt_date_friendly,
    locked, now_iso, _atomic_write, read_json,
)

try:
    from shared.myapp_logger import get_logger
    log = get_logger("f1_collector", "collector")
except Exception:
    import logging
    log = logging.getLogger("f1_collector")

try:
    from shared.state_reader import write_system_status
except Exception:
    def write_system_status(*a, **k): pass

SERVICE         = "f1_collector"
JOLPICA         = "https://api.jolpi.ca/ergast/f1"
F1_RSS          = "https://www.formula1.com/en/latest/all.xml"
TIMEOUT         = 20
MAX_NEWS        = 15
SKY_EPG_SID     = 3835
SEASON          = datetime.now().year

_RETRY_ATTEMPTS   = 3
_RETRY_DELAY_S    = 5
_TRANSIENT_ERRNOS = {50, 51, 54, 60, 64, 65}

_LONDON = ZoneInfo("Europe/London")


def _get(url: str, timeout: int = TIMEOUT) -> Optional[dict]:
    """GET a JSON URL, return parsed dict or None on failure."""
    req = urllib.request.Request(url, headers={"User-Agent": "MYAPP-SVR-v2/1.0"})
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            _transient = isinstance(exc.reason, OSError) and exc.reason.errno in _TRANSIENT_ERRNOS
            if _transient and attempt < _RETRY_ATTEMPTS - 1:
                log.warning("GET %s attempt %d/%d failed (%s) — retrying in %ds",
                            url, attempt + 1, _RETRY_ATTEMPTS, exc.reason, _RETRY_DELAY_S)
                time.sleep(_RETRY_DELAY_S)
            else:
                log.warning(f"GET {url} failed: {exc}")
                return None
        except Exception as e:
            log.warning(f"GET {url} failed: {e}")
            return None
    return None


def _get_rss(url: str, timeout: int = TIMEOUT) -> list:
    """Fetch RSS and return list of {'title', 'link', 'published'} dicts."""
    req = urllib.request.Request(url, headers={"User-Agent": "MYAPP-SVR-v2/1.0"})
    raw = None
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", errors="replace")
            break
        except urllib.error.URLError as exc:
            _transient = isinstance(exc.reason, OSError) and exc.reason.errno in _TRANSIENT_ERRNOS
            if _transient and attempt < _RETRY_ATTEMPTS - 1:
                log.warning("RSS %s attempt %d/%d failed (%s) — retrying in %ds",
                            url, attempt + 1, _RETRY_ATTEMPTS, exc.reason, _RETRY_DELAY_S)
                time.sleep(_RETRY_DELAY_S)
            else:
                log.warning(f"RSS {url} failed: {exc}")
                return []
        except Exception as e:
            log.warning(f"RSS {url} failed: {e}")
            return []
    if raw is None:
        return []
    items = []
    for m in re.finditer(r"<item>(.*?)</item>", raw, re.S):
        block = m.group(1)
        def tag(t):
            m2 = re.search(fr"<{t}[^>]*><!\\[CDATA\\[(.+?)\\]\\]></{t}>|<{t}[^>]*>(.+?)</{t}>", block, re.S)
            return (m2.group(1) or m2.group(2) or "").strip() if m2 else ""
        items.append({"title": tag("title"), "link": tag("link"), "published": tag("pubDate")})
    return items[:MAX_NEWS]



def _jolpica(path: str) -> Optional[dict]:
    return _get(f"{JOLPICA}/{path}")


def _utc_to_uk(date_str: str, time_str: str) -> str:
    """Convert a UTC date + time to UK local time using Europe/London.
    Returns e.g. '20:00 GMT' (winter) or '15:00 BST' (summer).
    The stored field is still named time_bst for backward compatibility,
    but the label in the value is now correct year-round."""
    try:
        t = time_str.rstrip("Z")[:5]
        dt_utc = datetime.fromisoformat(f"{date_str}T{t}:00").replace(tzinfo=timezone.utc)
        dt_uk  = dt_utc.astimezone(_LONDON)
        label  = "BST" if int(dt_uk.utcoffset().total_seconds()) == 3600 else "GMT"
        return f"{dt_uk.strftime('%H:%M')} {label}"
    except Exception:
        return f"{time_str[:5]} GMT"


def _sessions_from_api(r: dict, race_date: str, race_time: str, is_sprint: bool) -> dict:
    """Build sessions dict directly from Jolpica API keys."""
    def make(obj):
        if not obj:
            return None
        d = obj.get("date", "")
        t = obj.get("time", "00:00:00Z").rstrip("Z")
        return {"date": d, "time_utc": t[:5],
                "time_bst": _utc_to_uk(d, t), "approximate": False}

    s = {}
    fp1 = make(r.get("FirstPractice"))
    if fp1:
        s["fp1"] = fp1
    if is_sprint:
        sq = make(r.get("SprintQualifying"))
        if sq:
            s["sprint_qualifying"] = sq
        sprint = make(r.get("Sprint"))
        if sprint:
            s["sprint"] = sprint
    else:
        fp2 = make(r.get("SecondPractice"))
        if fp2:
            s["fp2"] = fp2
        fp3 = make(r.get("ThirdPractice"))
        if fp3:
            s["fp3"] = fp3
    qual = make(r.get("Qualifying"))
    if qual:
        s["qualifying"] = qual
    t = race_time
    s["race"] = {"date": race_date, "time_utc": t[:5],
                 "time_bst": _utc_to_uk(race_date, t), "approximate": False}
    return s


def _parse_schedule(data: dict) -> list:
    """Parse Jolpica season schedule into our format."""
    races = []
    try:
        for r in data["MRData"]["RaceTable"]["Races"]:
            round_no  = int(r.get("round", 0))
            race_date = r.get("date", "")
            race_time = (r.get("time") or "14:00:00Z").rstrip("Z")
            is_sprint = "Sprint" in r
            circuit   = r.get("Circuit", {})
            loc       = circuit.get("Location", {})
            sessions  = _sessions_from_api(r, race_date, race_time, is_sprint)
            races.append({
                "round":             round_no,
                "name":              r.get("raceName", ""),
                "circuit":           circuit.get("circuitName", ""),
                "locality":          loc.get("locality", ""),
                "country":           loc.get("country", ""),
                "race_date":         race_date,
                "race_time_utc":     race_time,
                "is_sprint_weekend": is_sprint,
                "sessions":          sessions,
                "broadcast":         {"channel_primary": "Sky Sports F1",
                                      "channel_secondary": "",
                                      "highlights_time_bst": "", "notes": ""},
                "pushed_to_events":  False,
                "status":            "upcoming",
            })
    except (KeyError, TypeError) as e:
        log.warning(f"Schedule parse error: {e}")
    return races


def _parse_result(data: dict) -> Optional[dict]:
    """Parse the last result from Jolpica."""
    try:
        race    = data["MRData"]["RaceTable"]["Races"][0]
        rd_no   = int(race.get("round", 0))
        results = race.get("Results", [])
        full      = []
        fl_driver = ""
        for r in results:
            drv  = r.get("Driver", {})
            con  = r.get("Constructor", {})
            name = f"{drv.get('givenName','')} {drv.get('familyName','')}".strip()
            full.append({
                "position": int(r.get("position", 0)),
                "driver":   name,
                "team":     con.get("name", ""),
                "laps":     r.get("laps", ""),
                "status":   r.get("status", ""),
            })
            if r.get("FastestLap", {}).get("rank") == "1":
                fl_driver = name
        return {
            "round":              rd_no,
            "name":               race.get("raceName", ""),
            "date":               race.get("date", ""),
            "winner":             full[0]["driver"] if full else "",
            "team":               full[0]["team"] if full else "",
            "p2":                 full[1]["driver"] if len(full) > 1 else "",
            "p3":                 full[2]["driver"] if len(full) > 2 else "",
            "fastest_lap_driver": fl_driver,
            "full_result":        full[:10],
            "result_fetched_at":  now_iso(),
        }
    except (KeyError, IndexError, TypeError) as e:
        log.warning(f"Result parse error: {e}")
        return None


def _parse_qual(data: dict, round_no: int) -> Optional[list]:
    """Parse qualifying result. Returns list of {driver, team, q1, q2, q3} or None."""
    try:
        races = data["MRData"]["RaceTable"]["Races"]
        if not races or int(races[0].get("round", 0)) != round_no:
            return None
        out = []
        for q in races[0].get("QualifyingResults", []):
            drv  = q.get("Driver", {})
            con  = q.get("Constructor", {})
            name = f"{drv.get('givenName','')} {drv.get('familyName','')}".strip()
            out.append({
                "position": int(q.get("position", 0)),
                "driver":   name,
                "team":     con.get("name", ""),
                "q1": q.get("Q1", ""),
                "q2": q.get("Q2", ""),
                "q3": q.get("Q3", ""),
            })
        return out or None
    except (KeyError, TypeError):
        return None


def _parse_standings(data: dict) -> Optional[dict]:
    """Parse WDC standings."""
    try:
        sl      = data["MRData"]["StandingsTable"]["StandingsLists"][0]
        drivers = []
        for d in sl.get("DriverStandings", []):
            drv  = d.get("Driver", {})
            con  = (d.get("Constructors") or [{}])[0]
            name = f"{drv.get('givenName','')} {drv.get('familyName','')}".strip()
            drivers.append({"position": int(d.get("position", 0)),
                            "driver": name,
                            "team": con.get("name", ""),
                            "points": int(d.get("points", 0))})
        return {"fetched_at": now_iso(), "drivers": drivers[:10], "constructors": []}
    except (KeyError, IndexError, TypeError):
        return None


def _parse_con_standings(data: dict) -> list:
    """Parse WCC standings."""
    try:
        sl = data["MRData"]["StandingsTable"]["StandingsLists"][0]
        return [{"position": int(c.get("position", 0)),
                 "team": c.get("Constructor", {}).get("name", ""),
                 "points": int(c.get("points", 0))}
                for c in sl.get("ConstructorStandings", [])[:10]]
    except (KeyError, IndexError, TypeError):
        return []



def _detect_result_signal(news: list) -> bool:
    """True if the RSS feed has a recent race-result article."""
    keywords = ("race result", "race report", "wins the", "grand prix result",
                "takes victory", "wins in", "race winner")
    for item in news[:5]:
        title = item.get("title", "").lower()
        if any(k in title for k in keywords):
            return True
    return False


def _detect_qual_signal(news: list, round_no: int) -> bool:
    """True if the RSS feed has a qualifying result article for the current round."""
    keywords = ("qualifying result", "qualifying report", "takes pole", "pole position")
    for item in news[:5]:
        title = item.get("title", "").lower()
        if any(k in title for k in keywords):
            return True
    return False



def _current_race_weekend(schedule: list, today: date) -> Optional[dict]:
    """The current or upcoming race, or None if off-season."""
    upcoming = [r for r in schedule
                if date.fromisoformat(r["race_date"]) >= today - timedelta(days=2)]
    return upcoming[0] if upcoming else None


def _is_race_day(race: dict, today: date) -> bool:
    try:
        return date.fromisoformat(race["race_date"]) == today
    except Exception:
        return False


def _is_race_weekend_active(race: dict, today: date) -> bool:
    try:
        race_date = date.fromisoformat(race["race_date"])
        return race_date - timedelta(days=2) <= today <= race_date
    except Exception:
        return False



_EPG_INCLUDE = ["practice", "qualifying", "sprint", "grand prix", "chequered flag"]
_EPG_EXCLUDE = ["ted's", "paddock uncut", "press conf", "f1 show", "notebook"]


def _epg_label(title: str) -> str:
    """Friendly label from an EPG title."""
    tl = title.lower()
    for n in ("1", "2", "3"):
        if f"practice {n}" in tl:
            return f"Practice {n}"
    if "sprint quali" in tl:
        return "Sprint Qualifying"
    if "sprint" in tl:
        return "Sprint"
    if "qualifying" in tl:
        return "Qualifying"
    if "grand prix sunday" in tl:
        return "Build-up"
    if "chequered flag" in tl:
        return "Chequered Flag"
    if "grand prix" in tl:
        return "Race"
    return title.replace("Live ", "").strip()


def _fetch_epg_sessions(race_date_str: str) -> list:
    """Fetch live Sky broadcast sessions for a race weekend from awk.epgsky.com.
    Covers Thu-Sun (race_date -3 to race_date). Returns [] on any failure."""
    import urllib.request as _ur
    try:
        race_dt = date.fromisoformat(race_date_str)
    except ValueError:
        return []
    sessions = []
    seen: set = set()
    for delta in range(-3, 1):
        day = race_dt + timedelta(days=delta)
        url = (f"https://awk.epgsky.com/hawk/linear/schedule"
               f"/{day:%Y%m%d}/{SKY_EPG_SID}")
        try:
            req  = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            data = json.loads(_ur.urlopen(req, timeout=5).read())
            events = data.get("schedule", [{}])[0].get("events", [])
        except Exception:
            continue
        for ev in events:
            title = ev.get("t", "")
            tl    = title.lower()
            eid   = ev.get("eid", "")
            if eid in seen or "live" not in tl:
                continue
            if any(x in tl for x in _EPG_EXCLUDE):
                continue
            if not any(x in tl for x in _EPG_INCLUDE):
                continue
            seen.add(eid)
            start_dt = datetime.fromtimestamp(ev.get("st", 0))
            end_dt   = start_dt + timedelta(seconds=ev.get("d", 0))
            sessions.append({
                "title":        title,
                "label":        _epg_label(title),
                "date":         start_dt.strftime("%Y-%m-%d"),
                "start_bst":    start_dt.strftime("%H:%M"),
                "end_bst":      end_dt.strftime("%H:%M"),
                "duration_min": ev.get("d", 0) // 60,
            })
    return sessions



def _update_official_results(now: datetime, dry_run: bool, active: bool) -> None:
    """Full session classifications via Jolpica -> state/f1_results.json. Never raises."""
    try:
        from shared import f1_official
        f1_official.update(now, SEASON, dry_run=dry_run, active=active, logger=log)
    except Exception as e:
        log.warning(f"official results update failed: {type(e).__name__}: {e}")



def run(dry_run: bool = False, force: bool = False) -> dict:
    now   = datetime.now()
    today = now.date()
    state = load_f1()
    meta  = state.setdefault("meta", {})
    season_schedule = state.get("season_schedule", [])
    res   = {"updated": [], "errors": [], "dry_run": dry_run}

    race                = _current_race_weekend(season_schedule, today)
    race_weekend_active = race and _is_race_weekend_active(race, today)
    race_day_active     = race and _is_race_day(race, today)
    full_update = force or (now.hour == 6 and now.minute < 15) or not season_schedule

    _update_official_results(now, dry_run, bool(race_weekend_active or full_update))

    if not full_update and not race_weekend_active:
        log.info("Off-race-weekend throttle: skipping full update")
        write_system_status(SERVICE, "ok")
        return res

    log.info(f"F1 collector: full={full_update} race_weekend={race_weekend_active} "
             f"race_day={race_day_active}")
    sched_data = _jolpica(f"{SEASON}.json")
    if sched_data:
        new_schedule = _parse_schedule(sched_data)
        if new_schedule:
            old_idx = {r["round"]: r for r in season_schedule}
            merged  = []
            for r in new_schedule:
                old = old_idx.get(r["round"])
                if old:
                    r["broadcast"]        = old.get("broadcast", r["broadcast"])
                    r["pushed_to_events"] = old.get("pushed_to_events", False)
                    r["status"]           = old.get("status", "upcoming")
                    r["epg_sessions"]     = old.get("epg_sessions", [])
                    for _k, _v in old.items():
                        if _k not in r:
                            r[_k] = _v
                merged.append(r)
            if not dry_run:
                state["season_schedule"] = merged
            res["updated"].append("season_schedule")
            if not dry_run:
                _epg_cutoff = (today + timedelta(days=14)).isoformat()
                for _er in state.get("season_schedule", []):
                    if (_er.get("status") == "completed"
                            or _er.get("race_date", "") > _epg_cutoff):
                        continue
                    _epg = _fetch_epg_sessions(_er["race_date"])
                    if _epg:
                        _er["epg_sessions"] = _epg
                        log.info(f"EPG: {len(_epg)} sessions for round {_er['round']}")
            race = _current_race_weekend(
                merged if not dry_run else season_schedule, today)
        else:
            res["errors"].append("schedule_parse_empty")
    else:
        res["errors"].append("schedule_fetch_failed")

    news_items = _get_rss(F1_RSS)
    if news_items:
        if not dry_run:
            state["recent_news"] = news_items[:MAX_NEWS]
        res["updated"].append("news")
        result_signal = _detect_result_signal(news_items)
        qual_signal   = _detect_qual_signal(
            news_items,
            state.get("meta", {}).get("last_known_round", 0) + 1)
    else:
        result_signal = False
        qual_signal   = False

    last_known_round = meta.get("last_known_round", 0)
    if race_day_active or result_signal:
        result_data = _jolpica("current/last/results.json")
        if result_data:
            parsed = _parse_result(result_data)
            if parsed and parsed["round"] > last_known_round:
                log.info(f"New race result: round {parsed['round']} -- {parsed['name']}")
                if not dry_run:
                    state["last_result"] = parsed
                    meta["last_known_round"] = parsed["round"]
                res["updated"].append("result")
                standings_data = _jolpica("current/driverStandings.json")
                con_data       = _jolpica("current/constructorStandings.json")
                if standings_data:
                    standings = _parse_standings(standings_data) or {}
                    if con_data:
                        standings["constructors"] = _parse_con_standings(con_data)
                    if not dry_run:
                        state["standings"] = standings
                    res["updated"].append("standings")
    elif full_update:
        standings_data = _jolpica("current/driverStandings.json")
        con_data       = _jolpica("current/constructorStandings.json")
        if standings_data:
            standings = _parse_standings(standings_data) or {}
            if con_data:
                standings["constructors"] = _parse_con_standings(con_data)
            if not dry_run:
                state["standings"] = standings
            res["updated"].append("standings")

    if race and (qual_signal or race_weekend_active):
        current_round = race.get("round")
        qual_data = _jolpica(f"{SEASON}/{current_round}/qualifying.json")
        if qual_data:
            qual_result = _parse_qual(qual_data, current_round)
            if qual_result:
                log.info(f"Qualifying result for round {current_round}: "
                         f"{qual_result[0].get('driver')}")
                if not dry_run:
                    for r in state.get("season_schedule", []):
                        if r.get("round") == current_round:
                            r["qualifying_result"] = qual_result
                            break
                res["updated"].append("qualifying")

    if not dry_run and race:
        for r in state.get("season_schedule", []):
            rd = date.fromisoformat(r["race_date"])
            if r.get("status") in ("upcoming", "race_weekend") and rd < today:
                r["status"] = "completed"
            elif race_weekend_active and r["round"] == race["round"]:
                r["status"] = "race_weekend"

    if not dry_run:
        meta["last_updated"] = now_iso()
        meta["race_day_polling_active"] = bool(race_day_active)
        _atomic_write(F1_PATH, state)
        log.info(f"f1_state.json updated: {res['updated']}")
    else:
        log.info(f"[dry-run] Would update: {res['updated']} | Errors: {res['errors']}")
        print(f"[dry-run] updated={res['updated']} errors={res['errors']}")
        if state.get("standings"):
            d = state["standings"].get("drivers", [])
            if d:
                print(f"  WDC leader: {d[0]['driver']} {d[0]['points']} pts")
        if state.get("last_result"):
            r = state["last_result"]
            print(f"  Last result: {r.get('name')} -- {r.get('winner')}")
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="MYAPP F1 collector")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force",   action="store_true",
                    help="Full update regardless of throttle")
    args = ap.parse_args()
    try:
        res = run(dry_run=args.dry_run, force=args.force)
    except Exception as ex:
        log.exception("F1 collector failed")
        write_system_status(SERVICE, "error", error=str(ex)[:200])
        return 1
    write_system_status(SERVICE, "ok")
    try:
        from shared.f1_plist_manager import manage_broadcast_plist
        f1_data = json.loads(F1_PATH.read_text(encoding="utf-8"))
        manage_broadcast_plist(f1_data.get("season_schedule", []),
                               dry_run=args.dry_run)
    except Exception as ex:
        log.warning("Broadcast plist manager: %s", ex)
    return 0


if __name__ == "__main__":
    sys.exit(main())
