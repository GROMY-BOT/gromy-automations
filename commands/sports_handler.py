
from __future__ import annotations
from datetime import date, timedelta

from .handler_base import HandlerBase
from .message_utils import fmt_weekday, today_in_london, fmt_time, event_emoji
from .section_builders import _attendee_filter, _event_line
from .fixture_builders import (
    is_fixture,
    fmt_fixture_condensed,
    fixture_date,
    _normalise_school_fixture,
)
from shared.myapp_logger import get_logger

log = get_logger("sports_handler", "handler")

SPORTS_PROMPT = "🎽 Sports — School, Club or Events?"

SCHOOL_WINDOW_DAYS = 10

SCHOOL_SPORT_TAGS = frozenset({
    "fixture", "school-sport", "sport-coaching", "locker-27",
})

SPORT_EVENT_TYPES = frozenset({
    "sport", "child1-sport", "townsville", "school-sport", "fixture",
})


def _flat_tags(ev: dict) -> list:
    """Return event tags as a flat list — handles both flat list (v2) and dict (v1)."""
    tags = ev.get("tags", [])
    if isinstance(tags, dict):
        return tags.get("type", [])
    return tags


class SportsHandler(HandlerBase):

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if contact is None:
                return self.error_response()

            sub = (
                (params or {}).get("view")
                or (params or {}).get("sub")
                or ""
            ).lower().strip()

            if not sub:
                return SPORTS_PROMPT
            elif sub in ("school", "school sports"):
                return self._school_view(contact)
            elif sub in ("club", "townsville", "sport_a", "spond"):
                return self._club_view(contact)
            elif sub in ("events", "my sports", "sports events"):
                return self._events_view(contact)
            else:
                log.warning("Unrecognised sports sub %r", sub)
                return SPORTS_PROMPT

        except Exception as exc:
            log.exception("Unhandled error in SportsHandler: %s", exc)
            return self.error_response()


    def _school_view(self, contact: dict) -> str:
        today = today_in_london()
        end   = today + timedelta(days=SCHOOL_WINDOW_DAYS)

        school_events = self.events_from(self.load_state("school_state.json"))

        candidates = []
        for ev in school_events:
            d = fixture_date(ev)
            if d is None or not (today <= d <= end):
                continue
            tags = _flat_tags(ev)
            if any(t in SCHOOL_SPORT_TAGS for t in tags):
                candidates.append(ev)

        candidates.sort(key=lambda e: (
            fixture_date(e) or date.max,
            e.get("time_start") or e.get("start") or "",
        ))

        if not candidates:
            return (
                f"🎽 School Sports — Upcoming\n\n"
                f"Nothing sporting in the next {SCHOOL_WINDOW_DAYS} days 🛋"
            )

        parts = ["🎽 School Sports — Upcoming", ""]
        current_date = None

        for ev in candidates:
            d = fixture_date(ev)
            if d != current_date:
                if current_date is not None:
                    parts.append("")
                parts.append(fmt_weekday(d))
                current_date = d

            tags  = _flat_tags(ev)
            item  = ev.get("item") or ev.get("summary") or ev.get("name") or "Sport"
            emoji = event_emoji(tags, item)
            time_val = ev.get("time_start") or ev.get("start")
            time_str = f", {fmt_time(time_val)}" if time_val and not ev.get("all_day") else ""

            if is_fixture(ev):
                parts.append(fmt_fixture_condensed(ev))
            else:
                parts.append(f"{emoji} {item}{time_str}")

        return "\n".join(parts).rstrip()


    def _club_view(self, contact: dict) -> str:
        from datetime import date as _date
        today = today_in_london()

        spond_state = self.load_state("spond_state.json")
        events = (spond_state or {}).get("events", [])

        candidates = []
        for ev in events:
            raw = ev.get("date", "")
            try:
                d = _date.fromisoformat(raw)
            except (ValueError, TypeError):
                continue
            if d >= today:
                candidates.append((d, ev))

        candidates.sort(key=lambda x: (x[0], x[1].get("start_time") or ""))

        if not candidates:
            return "🏀 Club Sports — Upcoming\n\nNo upcoming club fixtures found"

        SPORT_MAP = {
            "sport_a": "🏀", "sport_b": "🏑", "football": "⚽",
            "rugby": "🏉", "swimming": "🏊", "cricket": "🏏",
            "tennis": "🎾", "athletics": "🏃",
        }

        parts = ["🏀 Club Sports — Upcoming", ""]
        current_date = None

        for d, ev in candidates:
            if d != current_date:
                if current_date is not None:
                    parts.append("")
                parts.append(fmt_weekday(d))
                current_date = d

            sport   = (ev.get("sport") or "sport").title()
            ha      = (ev.get("home_away") or "").title()
            opp     = ev.get("opponent") or "?"
            squad   = ev.get("team_name") or ""
            status  = ev.get("child1_status_emoji") or ""
            emoji   = SPORT_MAP.get((ev.get("sport") or "").lower(), "🎽")

            parts.append(f"{emoji} {sport} — {squad} vs {opp} {status}".rstrip())

            meet  = ev.get("meet_time")
            start = ev.get("start_time")
            if meet and start:
                parts.append(f"⏱ Meet {meet} · Start {start}")
            elif start:
                parts.append(f"🕐 {start}")

        return "\n".join(parts).rstrip()


    def _events_view(self, contact: dict) -> str:
        today = today_in_london()
        end   = today + timedelta(days=SCHOOL_WINDOW_DAYS)

        family_events = self.events_from(self.load_state("family_events_state.json"))
        person        = _resolve_person(contact)

        candidates = []
        for ev in _attendee_filter(family_events, person):
            d = fixture_date(ev)
            if d is None or not (today <= d <= end):
                continue
            tags = set(_flat_tags(ev))
            if tags & SPORT_EVENT_TYPES:
                candidates.append(ev)

        candidates.sort(key=lambda e: (
            fixture_date(e) or date.max,
            e.get("start") or e.get("time_start") or "",
        ))

        if not candidates:
            return (
                f"🎽 Events Sports — Upcoming\n\n"
                f"Nothing sporting in the next {SCHOOL_WINDOW_DAYS} days 🛋"
            )

        parts = ["🎽 Events Sports — Upcoming", ""]
        current_date = None

        for ev in candidates:
            d = fixture_date(ev)
            if d != current_date:
                if current_date is not None:
                    parts.append("")
                parts.append(fmt_weekday(d))
                current_date = d
            parts.append(_event_line(ev, show_time=True, show_location=True))

        return "\n".join(parts).rstrip()


def _resolve_person(contact: dict) -> str:
    name = (contact.get("friendly_name") or "").lower()
    if name == "adult2":
        return "adult2"
    if name in ("child1", "child1"):
        return "child1"
    return "admin"
