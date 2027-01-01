
from __future__ import annotations
import json
from abc import ABC, abstractmethod
from datetime import date
from pathlib import Path
from typing import Any

from shared.myapp_logger import get_logger

log = get_logger("handler_base", "handler")

BASE_DIR   = Path.home() / "Automations-v2"
STATE_DIR  = BASE_DIR / "state"
SHARED_DIR = BASE_DIR / "shared"

try:
    from shared.state_reader import read_state as _sr_read
except (ImportError, AttributeError):
    _sr_read = None



def _load_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("File not found: %s", path)
        return None
    except json.JSONDecodeError as exc:
        log.error("JSON decode error in %s: %s", path.name, exc)
        return None
    except Exception as exc:
        log.error("Unexpected error loading %s: %s", path.name, exc)
        return None



class HandlerBase(ABC):
    """
    Abstract base for all command handlers.

    Lifecycle:
        handler = TodayHandler()          # created once by orchestrator at startup
        reply   = handler.handle(sender, params)  # called per inbound message

    Contacts are loaded once at init and cached.  If contacts.json is updated
    at runtime the orchestrator should recreate the handler (or call reload_contacts).
    """

    def __init__(self) -> None:
        self._contacts_raw: dict[str, Any] = {}
        self.reload_contacts()

    def reload_contacts(self) -> None:
        """(Re)load contacts.json.  Call after any runtime update to that file."""
        data = _load_json(SHARED_DIR / "contacts.json")
        if data is None:
            log.error("contacts.json unavailable — handler will reject all senders")
            self._contacts_raw = {"contacts": []}
        else:
            self._contacts_raw = data


    def resolve_sender(self, identity: str) -> dict | None:
        """
        Match an inbound iMessage identity (Apple ID email or phone number)
        to a contact record in contacts.json.

        Returns the contact dict, or None if the sender is unknown.
        Unknown senders are handled upstream by the orchestrator — handlers
        should never receive an unknown sender, but we guard anyway.
        """
        needle = identity.strip().lower()
        for contact in self._contacts_raw.get("contacts", []):
            for known in contact.get("identities", []):
                if known.strip().lower() == needle:
                    return contact
        return None

    def get_scope(self, contact: dict, source: str) -> str | None:
        """
        Return the detail level for a data source given this contact's data_scope.

        data_scope is a list of {'source': str, 'level': str} dicts, e.g.:
            [
                {"source": "school",      "level": "condensed"},
                {"source": "work_cal",    "level": "full"},
                {"source": "personal_cal","level": "full"},
                {"source": "family_events","level": "full"}
            ]

        Returns 'full' | 'condensed' | 'condensed_no_header' | 'highlight' | None.
        None means this source is not in scope for this contact at all.

        NOTE: If contacts.json uses a different structure for data_scope, update
        this method to match — it is the single place that parses that field.
        """
        for entry in contact.get("data_scope", []):
            if entry.get("source") == source:
                return entry.get("detail", "full")
        return None

    def has_scope(self, contact: dict, source: str) -> bool:
        return self.get_scope(contact, source) is not None


    def load_state(self, filename: str) -> dict | None:
        """
        Load a state file by filename (e.g. 'school_state.json').

        Safety gate: returns None if:
          - file is missing or unreadable
          - meta.status is 'not_yet_run' (no data yet)

        Partial success (status='error' but data present) passes through
        so handlers can use available data even when one source failed.

        Handlers receiving None should either:
          - Omit the section silently if the data is optional
          - Return an error reply if the data is essential
        """
        path = STATE_DIR / filename

        if _sr_read is not None:
            try:
                result = _sr_read(str(path))
                data = result.data if hasattr(result, 'data') else result
            except Exception as exc:
                log.warning("state_reader failed for %s: %s — falling back", filename, exc)
                data = _load_json(path)
        else:
            data = _load_json(path)

        if data is None:
            return None

        status = data.get("meta", {}).get("status")
        if status == "not_yet_run":
            log.warning("%s meta.status=%r — no data yet", filename, status)
            return None
        if status == "error":
            has_data = any(
                isinstance(data.get(k), list) and len(data.get(k, [])) > 0
                for k in data if k != "meta"
            )
            if not has_data:
                log.warning("%s meta.status=error and no data — blocking", filename)
                return None
            log.info("%s meta.status=error but data present — passing through", filename)

        return data

    def events_from(self, state: dict | None) -> list[dict]:
        """
        Extract the events list from a loaded state dict.
        State files use 'events' as the primary key; 'items' as fallback.
        Returns [] if state is None or key is absent.
        """
        if state is None:
            return []
        events = state.get("events") or state.get("items") or []
        return events if isinstance(events, list) else []


    @abstractmethod
    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        """
        Process a command for the given sender and return a formatted iMessage string.

        sender_identity : Apple ID email or phone number as it arrived in chat.db
        params          : inline parameters extracted at Level 1 routing
                          (e.g. {'timeframe': 'tomorrow', 'date': date(2026, 9, 25)})

        Must not raise — catch and return self.error_response() on unexpected failures.
        """
        ...


    @staticmethod
    def error_response() -> str:
        return "Sorry, something went wrong 😕 Try again or send help"

    @staticmethod
    def no_data_response(label: str = "data") -> str:
        """Used when a required state file is unavailable."""
        return f"⚠️ {label} is unavailable right now — try again shortly"
