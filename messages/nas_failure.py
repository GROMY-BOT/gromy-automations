
from __future__ import annotations
from .broadcast_base import BroadcastBase, BroadcastMessage
from shared.myapp_logger import get_logger

log = get_logger("nas_failure", "handler")


class NasFailureBuilder(BroadcastBase):
    """
    Builds a NAS failure alert for Admin from an announcement payload.

    payload expected keys:
        mount      — display name of the mount (e.g. 'Media')
        attempts   — number of remount attempts made
        smb_share  — optional SMB path for context
    """

    def build_from_payload(self, payload: dict, contacts: list[dict]) -> list[BroadcastMessage]:
        mount    = payload.get("mount", "Unknown mount")
        attempts = payload.get("attempts", 2)

        message = (
            f"⚠️ MYAPP NAS — {mount} offline\n"
            f"Remount attempted {attempts}× — all failed.\n"
            f"Please check the NAS. Will not alert again today."
        )

        messages = []
        for contact in self.whitelist_contacts(contacts):
            if self.get_scope(contact, "admin_work_cal"):
                identity = self.first_identity(contact)
                if identity:
                    messages.append(BroadcastMessage(
                        recipient=identity, message=message,
                        format_id=7621, priority=1,
                    ))
        return messages

    def build(self, contacts: list[dict]) -> list[BroadcastMessage]:
        return []
