from __future__ import annotations

import json
import os
import tempfile
from datetime import date
from pathlib import Path
from typing import Optional

from .handler_base import HandlerBase
from shared.myapp_logger import get_logger

log = get_logger("f1_handler", "handler")

F1_MENU_PROMPT = "🏎 F1 — What would you like?\nnext · results · standings · schedule · live"
F1_NO_DATA     = "🏎 F1 — No data available yet"
F1_OFFSEASON   = "🏎 F1 — The cars are sleeping 💤\nSee you next season."

GREYLIST_LIVE_LIMIT = 20

_BASE = Path(os.environ.get("MYAPP_BASE", Path.home() / "Automations-v2"))
_LIVE_PATH = _BASE / "state" / "f1_live_session.json"
_LIVE_LABELS = {"Race", "Sprint"}


def _sub_footer(contact: dict, whitelist_id: int, greylist_id: int) -> str:
    subs   = contact.get("subscriptions", [])
    tier   = contact.get("status", "greylist")
    fmt_id = whitelist_id if tier == "whitelist" else greylist_id
    if fmt_id in subs:
        return f"Reply u{fmt_id} to unsubscribe"
    return f"Reply s{fmt_id} to subscribe"


def _load_live() -> dict:
    try:
        return json.loads(_LIVE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_live(data: dict) -> None:
    try:
        tmp = _LIVE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_LIVE_PATH)
    except Exception as e:
        log.warning(f"Failed to save live session: {e}")


class F1MenuHandler(HandlerBase):
    """F1 menu (6701)."""
    def handle(self, sender_identity: str, params=None) -> str:
        if self.resolve_sender(sender_identity) is None:
            return self.error_response()
        return F1_MENU_PROMPT


class F1NextHandler(HandlerBase):
    """F1 next race (6711/6712)."""
    def handle(self, sender_identity: str, params=None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if contact is None:
                return self.error_response()
            state    = self.load_state("f1_state.json")
            schedule = state.get("season_schedule", [])
            today    = date.today().isoformat()
            upcoming = [r for r in schedule
                        if r.get("race_date", "") >= today
                        and r.get("status") != "completed"]
            if not upcoming:
                return F1_OFFSEASON
            r        = upcoming[0]
            sess     = r.get("sessions", {})
            race_bst = (sess.get("race") or {}).get("time_bst", "")
            qual_bst = (sess.get("qualifying") or {}).get("time_bst", "")
            sprint_t = r.get("is_sprint_weekend", False)
            label    = " (Sprint Weekend 🏃)" if sprint_t else ""
            lines    = [
                f"🏎 F1 — Next Race{label}", "",
                f"🏁 {r.get('name', '')}",
                f"📍 {r.get('circuit', '')}",
                f"📅 {r.get('race_date', '')}",
            ]
            if qual_bst:
                lines.append(f"🕐 Qualifying: {qual_bst}")
            if race_bst:
                lines.append(f"🕐 Race: {race_bst}")
            return "\n".join(lines)
        except Exception as exc:
            log.exception("F1NextHandler: %s", exc)
            return self.error_response()


def _official_results_text(state):
    """f1 results from the official F1 archive (state/f1_results.json), or None to use the old path.
    Shows the most recently FINISHED session. If its results are not published yet it says so and shows
    the last session that is available, instead of silently showing an older one."""
    try:
        from shared import f1_official
        store = f1_official.load_store()
        if not store.get("rounds"):
            return None
        ended = f1_official.ended_sessions(store, f1_official.now_local())
        if not ended:
            return None
        names = {r.get("round"): r.get("name") for r in (state or {}).get("season_schedule", [])}

        def title(item):
            return f"🏎 {names.get(item['round']) or item.get('meeting') or 'F1'} — {item['name']}"

        def rows(item):
            is_race = item["name"] in ("Race", "Sprint")
            out = []
            for e in (item["session"].get("entries") or [])[: (5 if is_race else 10)]:
                if is_race:
                    tail = "DNF" if e.get("retired") else ("leader" if e.get("pos") == 1 else (e.get("gap") or ""))
                else:
                    tail = e.get("best_lap") or ""
                out.append(f"P{e.get('pos') or '?'} {e.get('code') or '?'}  {tail}".rstrip())
            return out

        latest = ended[0]
        if latest["status"] == "final":
            return "\n".join([title(latest), ""] + rows(latest))
        if latest["status"] == "provisional":
            as_of = (latest["session"].get("as_of") or "")[11:16]
            note = f"⚠️ Provisional (as at {as_of}) — official results to follow" if as_of else "⚠️ Provisional — official results to follow"
            return "\n".join([title(latest), note, ""] + rows(latest))
        lines = [title(latest), "⏳ Results not published yet (usually 30+ min after a session)"]
        prev = next((x for x in ended[1:] if x["status"] in ("final", "provisional")), None)
        if prev:
            lines += ["", f"Last available: {prev['name']}"] + rows(prev)
        return "\n".join(lines)
    except Exception as exc:
        try:
            log.exception("official results text failed: %s", exc)
        except Exception:
            pass
        return None


class F1ResultsHandler(HandlerBase):
    """F1 last race results (6721/6722)."""
    def handle(self, sender_identity: str, params=None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if contact is None:
                return self.error_response()
            state    = self.load_state("f1_state.json")
            schedule = state.get("season_schedule", [])
            official = _official_results_text(state)
            if official:
                return official

            session_label_order = ["Race", "Sprint", "Qualifying",
                                   "Sprint Qualifying", "Practice 3",
                                   "Practice 2", "Practice 1"]
            latest_race   = None
            latest_label  = None
            latest_data   = None
            for race in reversed(schedule):
                sr = race.get("session_results", {})
                for label in session_label_order:
                    entry = sr.get(label, {})
                    if entry.get("status") in ("confirmed", "done") and entry.get("top10"):
                        latest_race  = race
                        latest_label = label
                        latest_data  = entry["top10"]
                        break
                if latest_data:
                    break

            if not latest_data:
                result = state.get("last_result")
                if not result:
                    return F1_NO_DATA
                lines = [f"🏎 {result.get('name','Last Race')} — Race Result", "",
                         f"🥇 {result.get('winner','?')} ({result.get('team','?')})",
                         f"🥈 {result.get('p2','?')}",
                         f"🥉 {result.get('p3','?')}"]
                fl = result.get("fastest_lap_driver")
                if fl:
                    lines.append(f"⚡ Fastest: {fl}")
                return "\n".join(lines)

            race_name = latest_race.get("name", "")
            is_race = latest_label in ("Race", "Sprint")
            top_n   = 5 if is_race else 10
            lines   = [f"🏎 {race_name} — {latest_label}", ""]
            for d in latest_data[:top_n]:
                pos = d.get("position","?")
                drv = d.get("driver","?")
                if is_race:
                    pos_s = str(pos).rjust(2)
                    gap   = d.get("gap","")
                    lines.append(f"P{pos_s.strip()} {drv}  {gap}")
                else:
                    pos_s = str(pos).rjust(2)
                    lines.append(f"P{pos_s.strip()} {drv}  {d.get('best_lap','')}")
            return "\n".join(lines)
        except Exception as exc:
            log.exception("F1ResultsHandler: %s", exc)
            return self.error_response()


class F1StandingsHandler(HandlerBase):
    """F1 championship standings (6731/6732)."""
    def handle(self, sender_identity: str, params=None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if contact is None:
                return self.error_response()
            state   = self.load_state("f1_state.json")
            drivers = state.get("standings", {}).get("drivers", [])
            if not drivers:
                return F1_NO_DATA
            lines = ["🏎 F1 — Championship Standings", ""]
            for d in drivers[:5]:
                surname = d.get("driver","?").split()[-1]
                lines.append(f"P{d.get('position','?')} {surname} — {d.get('points',0)}")
            constructors = state.get("standings", {}).get("constructors", [])
            if constructors:
                lines += ["", "Constructors"]
                for c in constructors[:3]:
                    lines.append(f"P{c.get('position','?')} {c.get('team','?')} — {c.get('points',0)}")
            return "\n".join(lines)
        except Exception as exc:
            log.exception("F1StandingsHandler: %s", exc)
            return self.error_response()


class F1ScheduleHandler(HandlerBase):
    """F1 upcoming schedule (6741) / off-season (6742)."""
    def handle(self, sender_identity: str, params=None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()
            state    = self.load_state("f1_state.json")
            schedule = state.get("season_schedule", [])
            today    = date.today().isoformat()
            upcoming = [r for r in schedule
                        if r.get("race_date", "") >= today
                        and r.get("status") != "completed"][:5]
            if not upcoming:
                return F1_OFFSEASON
            lines = ["🏎 F1 — Upcoming Races", ""]
            for r in upcoming:
                try:
                    rd = date.fromisoformat(r["race_date"])
                    date_fmt = rd.strftime("%-d %b")
                except Exception:
                    date_fmt = r["race_date"]
                name = r["name"].replace(" Grand Prix", "")
                lines.append(f"🏁 {date_fmt}  {name}")
            return "\n".join(lines)
        except Exception as exc:
            log.exception("F1ScheduleHandler: %s", exc)
            return self.error_response()


class F1LiveStandingsHandler(HandlerBase):
    """Live timing on demand (6751/6752): a short snapshot of F1's live timing hub, cached for 15 seconds.
    Any session: Race and Sprint show the top 5 with gaps, lap count, track status and flags; practice and
    qualifying show the top 10 with best laps and time left. The reply says how current the data is, and says
    plainly if the hub cannot be reached. Greylist: max GREYLIST_LIVE_LIMIT requests per live session.
    """
    def handle(self, sender_identity: str, params=None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if contact is None:
                return self.error_response()
            try:
                from shared import f1_live
            except Exception as exc:
                log.warning("f1 live: live timing module not available: %s", exc)
                return "🏎 Live timing is unavailable right now."

            snap = f1_live.get_snapshot()
            if not snap:
                return "🏎 Live timing is unavailable right now — try again in a minute."
            now = f1_live.now_local()
            info = f1_live.session_info(snap)

            if (f1_live.live_state(snap, now) in ("live", "suspended", "break")
                    and contact.get("status", "greylist") == "greylist"):
                if not f1_live.allow_request(sender_identity, info["key"], GREYLIST_LIVE_LIMIT):
                    return (f"🏎 You've reached the {GREYLIST_LIVE_LIMIT}-request "
                            f"limit for this session.")

            schedule = (self.load_state("f1_state.json") or {}).get("season_schedule", [])
            names = {r.get("round"): r.get("name") for r in schedule}
            return f1_live.format_live(snap, race_name=names.get(info["round"]), now=now)
        except Exception as exc:
            log.exception("F1LiveStandingsHandler: %s", exc)
            return self.error_response()

class F1TVHandler(HandlerBase):
    """F1 TV guide — current race weekend broadcast schedule (6761)."""
    def handle(self, sender_identity: str, params=None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()
            state    = self.load_state("f1_state.json")
            schedule = state.get("season_schedule", [])
            today    = date.today().isoformat()
            from datetime import timedelta
            cutoff   = (date.today() + timedelta(days=7)).isoformat()
            race = next(
                (r for r in schedule
                 if r.get("race_date","") >= today
                 and r.get("race_date","") <= cutoff
                 and r.get("status") != "completed"), None
            )
            if not race:
                return "No race on this week. Check back closer to the next race weekend."
            epg = race.get("epg_sessions", [])
            if not epg:
                return "Broadcast times not yet available for " + race.get("name","")
            now_str = today
            lines   = ["📺 F1 TV", race.get("name",""), ""]
            shown   = 0
            for s in epg:
                if s.get("date","") < now_str:
                    continue
                if s.get("label") in ("Build-up", "Chequered Flag"):
                    continue
                try:
                    from datetime import date as _d
                    sd = _d.fromisoformat(s["date"])
                    date_fmt = sd.strftime("%-d %b")
                except Exception:
                    date_fmt = s["date"]
                lines.append(date_fmt + "  " + s["label"] + "  " + s["start_bst"] + "–" + s["end_bst"])
                shown += 1
            lines += ["", "🇬🇧 Times"]
            if shown == 0:
                return "All sessions for this weekend have aired. Check back closer to the next race."
            return "\n".join(lines)
        except Exception as exc:
            log.exception("F1TVHandler: %s", exc)
            return self.error_response()
