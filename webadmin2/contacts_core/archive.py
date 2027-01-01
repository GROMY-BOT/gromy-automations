"""Read-only archive of deleted contacts (last state, PIN removed). Contacts can never be undeleted."""
from __future__ import annotations

import copy
import re
from typing import List, Optional

from .errors import NotFound
from .jsonio import atomic_write_json, file_lock, read_json


class Archive:
    def __init__(self, path):
        self.path = path

    def _read(self) -> dict:
        data = read_json(self.path, {"deleted": []})
        if not isinstance(data, dict) or not isinstance(data.get("deleted"), list):
            return {"deleted": []}
        return data

    def list(self) -> List[dict]:
        return copy.deepcopy(self._read()["deleted"])

    def get(self, contact_id: str) -> dict:
        for e in self._read()["deleted"]:
            if e.get("contact_id") == contact_id:
                return copy.deepcopy(e)
        raise NotFound("No archived contact %s" % contact_id)

    def append(self, entry: dict) -> None:
        with file_lock(self.path):
            data = self._read()
            data["deleted"].append(entry)
            atomic_write_json(self.path, data)

    def remove(self, contact_id: str) -> None:
        """Only used to roll back a delete whose second step failed."""
        with file_lock(self.path):
            data = self._read()
            data["deleted"] = [e for e in data["deleted"] if e.get("contact_id") != contact_id]
            atomic_write_json(self.path, data)

    def max_suffix(self) -> int:
        best = 0
        for e in self._read()["deleted"]:
            m = re.fullmatch(r"\d{8}-(\d{4})", str(e.get("contact_id", "")))
            if m:
                best = max(best, int(m.group(1)))
        return best
