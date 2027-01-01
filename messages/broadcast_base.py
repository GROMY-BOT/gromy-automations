
from __future__ import annotations
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shared.myapp_logger import get_logger

log = get_logger("broadcast_base", "handler")

BASE_DIR   = Path.home() / "Automations-v2"
STATE_DIR  = BASE_DIR / "state"
SHARED_DIR = BASE_DIR / "shared"

try:
    from shared.state_reader import read_state as _sr_read
except (ImportError, AttributeError):
    _sr_read = None


@dataclass
class BroadcastMessage:
    recipient:  str
    message:    str
    format_id:  int
    priority:   int = 0


class BroadcastBase:
    """
    Abstract base for all broadcast builders.
    Provides state loading and contact data_scope utilities.
    Subclasses implement build().
    """


    def load_state(self, filename: str) -> dict | None:
        path = STATE_DIR / filename
        if _sr_read is not None:
            try:
                result = _sr_read(str(path))
                data = result.data if hasattr(result, 'data') else result
            except Exception:
                data = _load_json(path)
        else:
            data = _load_json(path)

        if data is None:
            return None
        status = data.get("meta", {}).get("status")
        if status in ("error", "not_yet_run"):
            log.warning("%s meta.status=%r — skipping for broadcast", filename, status)
            return None
        return data

    def events_from(self, state: dict | None) -> list[dict]:
        if state is None:
            return []
        events = state.get("events") or state.get("items") or []
        return events if isinstance(events, list) else []

    def load_contacts(self) -> list[dict]:
        data = _load_json(SHARED_DIR / "contacts.json")
        return (data or {}).get("contacts", [])


    @staticmethod
    def get_scope(contact: dict, source: str) -> str | None:
        for entry in contact.get("data_scope", []):
            if entry.get("source") == source:
                return entry.get("detail", "full")
        return None

    @staticmethod
    def first_identity(contact: dict) -> str | None:
        identities = contact.get("identities", [])
        return identities[0] if identities else None

    @staticmethod
    def whitelist_contacts(contacts: list[dict]) -> list[dict]:
        return [c for c in contacts if c.get("status") == "whitelist"]

    def build_from_fixture(self, payload: dict, contacts: list[dict]) -> list["BroadcastMessage"]:
        """The orchestrator's announcement pipeline always calls this. Builders that define their own
        build_from_fixture() (fixture / team-selection alerts) override it; the others are bridged here:
          build_from_payload(payload, contacts) -> list[BroadcastMessage]   (NAS / failure alerts), or
          build_for_contact(contact, payload) -> str | None                  (Spond cancellation)."""
        if hasattr(self, "build_from_payload"):
            return self.build_from_payload(payload, contacts)
        if hasattr(self, "build_for_contact"):
            out = []
            for contact in self.whitelist_contacts(contacts):
                identity = self.first_identity(contact)
                text = self.build_for_contact(contact, payload) if identity else None
                if text:
                    out.append(BroadcastMessage(recipient=identity, message=text, format_id=0))
            return out
        raise NotImplementedError(f"{type(self).__name__} defines none of build_from_fixture / build_from_payload / build_for_contact")


    def build(self, contacts: list[dict]) -> list[BroadcastMessage]:
        raise NotImplementedError



def _load_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception as exc:
        log.warning("Could not load %s: %s", path.name, exc)
        return None


BROADCAST_PRIVATE = "🔒 Private appointment"
INTERACTIVE_PRIVATE = "🔒 ****"
