
from __future__ import annotations
from datetime import datetime
from zoneinfo import ZoneInfo

from .broadcast_base import BroadcastBase, BroadcastMessage
from shared.message_utils import fmt_time
from shared.myapp_logger import get_logger

log = get_logger("watchdog_alert", "handler")

TZ = ZoneInfo("Europe/London")


class WatchdogAlertBuilder(BroadcastBase):
    """
    Builds a single combined watchdog alert for a check cycle.

    restarted       — list of service names successfully restarted
    failed_restart  — list of service names that could not be restarted
    check_time      — datetime of the check cycle (defaults to now)
    """

    def build_for_cycle(
        self,
        contacts: list[dict],
        restarted: list[str],
        failed_restart: list[str],
        check_time: datetime | None = None,
    ) -> list[BroadcastMessage]:

        if not restarted and not failed_restart:
            return []

        now     = check_time or datetime.now(tz=TZ)
        time_str = fmt_time(now)

        lines = [f"🖥 MYAPP Watchdog — {time_str}", ""]

        if restarted:
            lines.append("✅ Restarted:")
            for svc in restarted:
                lines.append(f"  • {_display(svc)}")

        if failed_restart:
            if restarted:
                lines.append("")
            lines.append("❌ Failed to restart:")
            for svc in failed_restart:
                lines.append(f"  • {_display(svc)}")

        message = "\n".join(lines)

        messages = []
        for contact in self.whitelist_contacts(contacts):
            if self.get_scope(contact, "admin_work_cal"):
                identity = self.first_identity(contact)
                if identity:
                    messages.append(BroadcastMessage(
                        recipient=identity, message=message,
                        format_id=7631, priority=2,
                    ))
        return messages

    def build(self, contacts: list[dict]) -> list[BroadcastMessage]:
        return []


def _display(service_name: str) -> str:
    return service_name.replace("_", " ").title()
