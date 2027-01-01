
from __future__ import annotations
from datetime import date, timedelta

from .handler_base import HandlerBase
from .message_utils import fmt_weekday, fmt_date_range, today_in_london
from .section_builders import (
    child1_condensed,
    child1_full,
    family_events_for,
)
from shared.myapp_logger import get_logger

log = get_logger("events_handler", "handler")



def _events_range(today: date) -> tuple[date, date]:
    """
    Mon–Thu: today → this Sunday.
    Fri–Sun: today → Sunday after next.
    """
    dow = today.weekday()
    days_to_end = 6 - dow if dow <= 3 else 13 - dow
    return today, today + timedelta(days=days_to_end)


def _date_list(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]



class EventsHandler(HandlerBase):
    """
    Handles: 'events'

    Shows upcoming family / school / Spond events across the rolling window.
    No work calendar — this is the social and family view.
    """

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if contact is None:
                log.error("resolve_sender returned None")
                return self.error_response()

            today = today_in_london()
            start, end = _events_range(today)
            return self._build(contact, start, end)

        except Exception as exc:
            log.exception("Unhandled error in EventsHandler.handle: %s", exc)
            return self.error_response()


    def _build(self, contact: dict, start: date, end: date) -> str:
        header = f"📅 Events — {fmt_date_range(start, end)}"

        scope_school    = self.get_scope(contact, "school")
        scope_child1_cal  = self.get_scope(contact, "child1_personal_cal")

        school_events        = self.events_from(self.load_state("school_state.json")           if scope_school else None)
        spond_events         = self.events_from(self.load_state("spond_state.json"))
        family_events        = self.events_from(self.load_state("family_events_state.json"))
        child1_personal_events = self.events_from(self.load_state("child1_personal_cal_state.json") if scope_child1_cal else None)

        merged_school = school_events + spond_events

        if self.has_scope(contact, "work_cal") or contact.get("friendly_name", "").lower() == "admin":
            person = "admin"
            view   = "adult"
        elif self.has_scope(contact, "adult2_cal") or contact.get("friendly_name", "").lower() == "adult2":
            person = "adult2"
            view   = "adult"
        elif scope_school == "full":
            person = "child1"
            view   = "child1"
        else:
            log.error("No recognised scope for contact %s", contact.get("friendly_name"))
            return self.error_response()

        days = _date_list(start, end)
        parts = [header, ""]
        any_content = False

        for day in days:
            if view == "adult":
                day_content = self._day_adult(day, merged_school, family_events, child1_personal_events, person)
            else:
                day_content = self._day_child1(day, merged_school, child1_personal_events)

            if day_content:
                parts.append(fmt_weekday(day))
                parts.append(day_content)
                parts.append("")
                any_content = True

        if not any_content:
            parts.append("Nothing coming up 🛋")

        return "\n".join(parts).rstrip()


    def _day_adult(
        self,
        day: date,
        merged_school: list,
        family_events: list,
        child1_personal_events: list,
        person: str,
    ) -> str:
        """
        Adult day view — Child1 condensed block + this person's family events.
        Returns "" if nothing on.
        """
        blocks = []

        child1 = child1_condensed(merged_school, child1_personal_events, day, with_header=False)
        if child1:
            blocks.append(child1)

        fam = family_events_for(family_events, day, person, with_header=False)
        if fam:
            blocks.append(fam)

        return "\n".join(blocks)

    def _day_child1(
        self,
        day: date,
        merged_school: list,
        child1_personal_events: list,
    ) -> str:
        """
        Child1 full day view — all school + Spond events with times.
        Returns "" if nothing on.
        """
        content = child1_full(merged_school, child1_personal_events, day)
        return "" if content == "Nothing on" else content
