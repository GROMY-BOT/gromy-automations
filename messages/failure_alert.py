
from __future__ import annotations
from datetime import datetime
from zoneinfo import ZoneInfo

from .broadcast_base import BroadcastBase, BroadcastMessage
from shared.message_utils import fmt_time
from shared.myapp_logger import get_logger

log = get_logger("failure_alert", "handler")
TZ = ZoneInfo("Europe/London")


class FailureAlertBuilder(BroadcastBase):
    """
    payload expected keys:
        service     — script name (e.g. 'school_collector')
        error       — brief error description
        last_run    — ISO datetime string or None
        status      — e.g. 'error'
    """

    def build_from_payload(self, payload: dict, contacts: list[dict]) -> list[BroadcastMessage]:
        service  = payload.get("service", "unknown")
        error    = payload.get("error", "unknown error")
        last_run = payload.get("last_run")
        status   = payload.get("status", "error")

        run_str = ""
        if last_run:
            try:
                dt = datetime.fromisoformat(last_run).astimezone(TZ)
                run_str = f"\nLast run: {fmt_time(dt)}"
            except ValueError:
                run_str = f"\nLast run: {last_run}"

        message = (
            f"⚠️ MYAPP — {service} failure\n"
            f"Error: {error}{run_str}\n"
            f"Status: {status}"
        )

        messages = []
        for contact in self.whitelist_contacts(contacts):
            if self.get_scope(contact, "admin_work_cal"):
                identity = self.first_identity(contact)
                if identity:
                    messages.append(BroadcastMessage(
                        recipient=identity, message=message,
                        format_id=7641, priority=1,
                    ))
        return messages

    def build(self, contacts: list[dict]) -> list[BroadcastMessage]:
        return []
