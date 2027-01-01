#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Files "Review" list and reminder
shared/family_review.py

"""
from __future__ import annotations

import fcntl
import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

STATE = Path(os.environ.get("MYAPP_BASE", Path.home() / "Automations-v2")) / "state" / "family_files_review.json"
RECIPIENT = "admin@example.com"
SHOW_FOR = timedelta(hours=48)
GAP = timedelta(hours=24)
SETTLE = timedelta(minutes=30)
LATEST = timedelta(hours=20)
FROM_HOUR, TO_HOUR = 8, 21
MESSAGE = ("\U0001F4C1 MYAPP - new files have been read into Family Files.\n"
           "They are listed under Review for 48 hours. Nothing needs doing.")


def _load() -> dict:
    try:
        d = json.loads(STATE.read_text())
    except FileNotFoundError:
        d = {}
    d.setdefault("files", {})
    d.setdefault("last_reminder", None)
    return d


@contextmanager
def _edit():
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(str(STATE) + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            d = _load()
            yield d
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1))
            os.replace(tmp, STATE)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _stamp(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def parsed(key: str, now: datetime | None = None) -> None:
    """A file has been read. Only the first time counts, so reading it again never brings it back."""
    with _edit() as d:
        d["files"].setdefault(key, {"at": _stamp(now or datetime.now()), "reviewed": False, "told": False})


def baseline(keys: list) -> None:
    """Files already in the library when this started are not new."""
    with _edit() as d:
        for k in keys:
            d["files"].setdefault(k, {"at": _stamp(datetime.now()), "reviewed": True, "told": True})


def reviewed(keys: list) -> None:
    with _edit() as d:
        for k in keys:
            if k in d["files"]:
                d["files"][k]["reviewed"] = True


def rename(old: str, new: str) -> None:
    with _edit() as d:
        if old in d["files"]:
            d["files"][new] = d["files"].pop(old)


def pending(now: datetime | None = None) -> dict:
    """{key: hours left in the Review list}"""
    now = now or datetime.now()
    out = {}
    for k, f in _load()["files"].items():
        left = datetime.fromisoformat(f["at"]) + SHOW_FOR - now
        if not f["reviewed"] and left > timedelta(0):
            out[k] = max(1, int(left.total_seconds() // 3600))
    return out


def _send(entry: dict) -> None:
    from shared import queue_sqlite
    queue_sqlite.enqueue([entry])


def remind(live_keys: set, now: datetime | None = None, send=_send) -> bool:
    """Queue the one reminder if it is due. True if queued."""
    now = now or datetime.now()
    waiting = pending(now)
    with _edit() as d:
        due = [k for k, f in d["files"].items() if not f["told"] and k in waiting and k in live_keys]
        if not due or not FROM_HOUR <= now.hour < TO_HOUR:
            return False
        if d["last_reminder"] and now - datetime.fromisoformat(d["last_reminder"]) < GAP:
            return False
        times = [datetime.fromisoformat(d["files"][k]["at"]) for k in due]
        if now - max(times) < SETTLE and now - min(times) < LATEST:
            return False
        send({"id": str(uuid.uuid4()), "recipient": RECIPIENT, "message": MESSAGE, "priority": 3,
              "queued_at": _stamp(now), "send_after": _stamp(now), "source": "broadcast", "status": "pending",
              "announcement_key": None, "sent_at": None, "format_id": None})
        for k in due:
            d["files"][k]["told"] = True
        d["last_reminder"] = _stamp(now)
    return True
