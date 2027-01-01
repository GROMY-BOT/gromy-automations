"""Queueing a message for the live bot to send.

The queue (state/message_queue.db — SQLite WAL, migrated REC-05 8 Nov 2026). Previously a JSON object {"messages": [...]}. queue_drain polls it every 5 seconds
and sends every entry whose status is "pending" and whose send_after has passed, through Messages.app. An entry here therefore
REALLY sends, within seconds.

Entry shape (copied from a real entry):
  id (uuid4), recipient, message, priority (int), queued_at, send_after (ISO strings, no zone), source, status ("pending"),
  announcement_key (null), sent_at (null).  `format_id` is left out: only some real entries carry one.

Queueing is now via shared/queue_sqlite.py (SQLite WAL, INSERT OR IGNORE). No file-level lock needed.

Quiet hours: like the other producers, a message made outside 07:00 to 22:00 is held until 07:00 (send_after), because the
drain itself does not enforce the window.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import uuid
from typing import Dict, List

_BASE = __import__('pathlib').Path(__file__).parent.parent.parent
if str(_BASE) not in sys.path:
    sys.path.insert(0, str(_BASE))
import shared.queue_sqlite as queue_sqlite

QUIET_START_HOUR = 7
QUIET_END_HOUR = 22
SOURCE = "contacts_console"
PRIORITY = 2
FMT = "%Y-%m-%dT%H:%M:%S"


def send_after_for(now: dt.datetime) -> dt.datetime:
    """Now if it is between 07:00 and 22:00, otherwise the next 07:00."""
    if QUIET_START_HOUR <= now.hour < QUIET_END_HOUR:
        return now.replace(microsecond=0)
    day = now.date() if now.hour < QUIET_START_HOUR else now.date() + dt.timedelta(days=1)
    return dt.datetime.combine(day, dt.time(QUIET_START_HOUR, 0, 0))


def make_entry(recipient: str, message: str, now: dt.datetime) -> Dict[str, object]:
    return {
        "id": str(uuid.uuid4()),
        "recipient": recipient,
        "message": message,
        "priority": PRIORITY,
        "queued_at": now.replace(microsecond=0).strftime(FMT),
        "send_after": send_after_for(now).strftime(FMT),
        "source": SOURCE,
        "status": "pending",
        "announcement_key": None,
        "sent_at": None,
    }


def queue_append(entries: List[dict]) -> None:
    """Add entries to the SQLite message queue (state/message_queue.db)."""
    queue_sqlite.enqueue(entries)
