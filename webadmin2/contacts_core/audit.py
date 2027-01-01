"""Append-only change log (JSONL). The console had none. Never records PIN or identity values."""
from __future__ import annotations

import datetime as dt
import logging
from typing import List, Optional

from .jsonio import append_jsonl, read_jsonl

log = logging.getLogger("contacts_shadow.audit")


class Audit:
    def __init__(self, path):
        self.path = path

    def record(self, actor: str, action: str, contact_id: Optional[str], name: Optional[str], changes: Optional[List[dict]] = None, note: str = "") -> None:
        entry = {"ts": dt.datetime.now().isoformat(timespec="seconds"), "actor": actor, "action": action,
                 "contact_id": contact_id, "name": name,
                 "changes": [{k: v for k, v in c.items() if k in ("field", "label", "kind", "summary", "added", "removed")}
                             for c in (changes or [])]}
        if note:
            entry["note"] = note
        try:
            append_jsonl(self.path, entry)
        except Exception as exc:
            log.warning("audit append failed: %s", exc)

    def list(self, limit: int = 200) -> List[dict]:
        return list(reversed(read_jsonl(self.path, limit)))
