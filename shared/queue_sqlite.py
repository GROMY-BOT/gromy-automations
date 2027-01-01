"""
shared/queue_sqlite.py
======================
SQLite-backed message queue for MYAPP-SVR v2.

Replaces state/message_queue.json (REC-05).  All reads and writes are
atomic; WAL mode allows multiple concurrent readers while a writer commits.

DB file:   state/message_queue.db
Table:     messages

Columns
-------
  id               TEXT PRIMARY KEY   – UUID (required)
  recipient        TEXT               – Apple ID or E.164 phone
  message          TEXT               – iMessage body
  priority         INTEGER            – 1 direct reply · 2 broadcast · 3 scheduled
  queued_at        TEXT               – ISO 8601 timestamp
  send_after       TEXT               – ISO 8601 timestamp
  source           TEXT               – e.g. "reply", "broadcast", "contacts_console"
  status           TEXT               – "pending" | "sent" | "failed" | "cancelled"
  announcement_key TEXT               – nullable
  sent_at          TEXT               – nullable; set when status → sent/failed
  format_id        INTEGER            – nullable; used by sports / event-reminders
  extra            TEXT               – JSON blob for any other fields

PRAGMAs
-------
  journal_mode = WAL         concurrent readers + one writer
  synchronous  = NORMAL      safe with WAL; avoids full-fsync overhead
  busy_timeout = 5000        wait up to 5 s before returning SQLITE_BUSY

Public API
----------
  enqueue(entries)           Insert list of dicts; silently skips duplicate IDs
  dequeue_batch(limit)       Pending entries ready to send, ordered by priority/queued_at
  mark_result(id, status, sent_at)   Update one entry
  mark_results(results)      Bulk update {id: {"status", "sent_at"}}
  cancel(id)                 Set pending → cancelled
  pending_entries()          All non-sent/failed/cancelled (display)
  sent_entries(limit)        Most recent sent (display)
  failed_entries(limit)      Most recent failed (display)
  get_status(id)             Status of one entry, or None if not found
  ready_count()              Pending entries where send_after <= now
  all_ids()                  Set of all IDs (reconciliation); None on error
  entries_by_id()            {id: entry_dict} for all entries; {} on error
  purge_old(days)            Delete old sent/failed; returns count
  migrate_from_json(path)    One-shot import from message_queue.json
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set

_HERE = Path(__file__).parent
_BASE = _HERE.parent
DB_PATH = _BASE / "state" / "message_queue.db"

_COLS = (
    "id", "recipient", "message", "priority", "queued_at", "send_after",
    "source", "status", "announcement_key", "sent_at", "format_id",
)
_ALL_COLS = _COLS + ("extra",)

_DDL = """
CREATE TABLE IF NOT EXISTS messages (
    id               TEXT PRIMARY KEY NOT NULL,
    recipient        TEXT NOT NULL DEFAULT '',
    message          TEXT NOT NULL DEFAULT '',
    priority         INTEGER NOT NULL DEFAULT 3,
    queued_at        TEXT NOT NULL DEFAULT '',
    send_after       TEXT NOT NULL DEFAULT '',
    source           TEXT NOT NULL DEFAULT 'unknown',
    status           TEXT NOT NULL DEFAULT 'pending',
    announcement_key TEXT,
    sent_at          TEXT,
    format_id        INTEGER,
    extra            TEXT
);
CREATE INDEX IF NOT EXISTS idx_status_send_after ON messages (status, send_after);
CREATE INDEX IF NOT EXISTS idx_status_sent_at    ON messages (status, sent_at);
"""



def _connect() -> sqlite3.Connection:
    """
    Open a WAL-mode connection.  Called per-operation so separate processes
    get separate connections (safe with WAL).  The DB file is created if it
    does not exist; the state/ directory is created if needed.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(_DDL)
    return conn


@contextmanager
def _db():
    """Context manager: open, yield, commit on success, rollback on error, close."""
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()



def _to_row(entry: dict) -> tuple:
    """Convert an entry dict to an INSERT values tuple."""
    extra = {k: v for k, v in entry.items() if k not in _COLS}
    return (
        entry["id"],
        entry.get("recipient", ""),
        entry.get("message", ""),
        int(entry.get("priority", 3)),
        entry.get("queued_at", ""),
        entry.get("send_after", ""),
        entry.get("source", "unknown"),
        entry.get("status", "pending"),
        entry.get("announcement_key"),
        entry.get("sent_at"),
        entry.get("format_id"),
        json.dumps(extra) if extra else None,
    )


def _to_dict(row) -> dict:
    """Convert a sqlite3.Row (or mapping) to an entry dict, expanding the extra blob."""
    d = dict(row)
    extra_raw = d.pop("extra", None)
    if extra_raw:
        try:
            d.update(json.loads(extra_raw))
        except (json.JSONDecodeError, TypeError):
            pass
    return d



def enqueue(entries: List[dict]) -> None:
    """
    Insert one or more entries.  Duplicate IDs (INSERT OR IGNORE) are silently
    skipped — the same safety as the old protocol which would just append a
    duplicate JSON object.
    """
    if not entries:
        return
    placeholders = ", ".join(["?"] * len(_ALL_COLS))
    sql = f"INSERT OR IGNORE INTO messages ({', '.join(_ALL_COLS)}) VALUES ({placeholders})"
    with _db() as conn:
        conn.executemany(sql, [_to_row(e) for e in entries])


def dequeue_batch(limit: int = 50) -> List[dict]:
    """
    Return up to `limit` pending entries whose send_after <= now,
    ordered by priority ASC then queued_at ASC.  Does NOT change status —
    the caller (queue_drain) calls mark_result / mark_results after sending.
    """
    now = datetime.now().isoformat(timespec="seconds")
    sql = """
        SELECT * FROM messages
        WHERE  status NOT IN ('sent', 'failed', 'cancelled')
          AND  send_after <= ?
        ORDER  BY priority ASC, queued_at ASC
        LIMIT  ?
    """
    with _db() as conn:
        rows = conn.execute(sql, (now, limit)).fetchall()
    return [_to_dict(r) for r in rows]


def mark_result(entry_id: str, status: str, sent_at: Optional[str] = None) -> None:
    """Update a single entry's status and sent_at."""
    ts = sent_at or datetime.now().isoformat(timespec="seconds")
    sql = """
        UPDATE messages
        SET    status  = ?,
               sent_at = ?
        WHERE  id = ?
          AND  status NOT IN ('sent', 'failed', 'cancelled')
    """
    with _db() as conn:
        conn.execute(sql, (status, ts, entry_id))


def mark_results(results: Dict[str, dict]) -> None:
    """
    Bulk update from queue_drain.  results = {id: {"status", "sent_at"}}.
    Uses executemany for efficiency.
    """
    if not results:
        return
    rows = [(r["status"], r.get("sent_at") or datetime.now().isoformat(timespec="seconds"), eid)
            for eid, r in results.items()]
    sql = """
        UPDATE messages
        SET    status  = ?,
               sent_at = ?
        WHERE  id = ?
          AND  status NOT IN ('sent', 'failed', 'cancelled')
    """
    with _db() as conn:
        conn.executemany(sql, rows)


def cancel(entry_id: str) -> None:
    """Set a pending entry to 'cancelled'.  No-op if already sent/failed/cancelled."""
    sql = """
        UPDATE messages
        SET    status = 'cancelled'
        WHERE  id = ?
          AND  status NOT IN ('sent', 'failed', 'cancelled')
    """
    with _db() as conn:
        conn.execute(sql, (entry_id,))


def pending_entries() -> List[dict]:
    """All non-sent/failed/cancelled entries (for the messaging console pending tab)."""
    sql = """
        SELECT * FROM messages
        WHERE  status NOT IN ('sent', 'failed', 'cancelled')
        ORDER  BY send_after ASC
    """
    with _db() as conn:
        rows = conn.execute(sql).fetchall()
    return [_to_dict(r) for r in rows]


def sent_entries(limit: int = 30) -> List[dict]:
    """Most recent sent entries (for the messaging console sent tab)."""
    sql = """
        SELECT * FROM messages
        WHERE  status = 'sent'
        ORDER  BY sent_at DESC
        LIMIT  ?
    """
    with _db() as conn:
        rows = conn.execute(sql, (limit,)).fetchall()
    return [_to_dict(r) for r in rows]


def failed_entries(limit: int = 30) -> List[dict]:
    """Most recent failed entries (for the messaging console failed tab)."""
    sql = """
        SELECT * FROM messages
        WHERE  status = 'failed'
        ORDER  BY queued_at DESC
        LIMIT  ?
    """
    with _db() as conn:
        rows = conn.execute(sql, (limit,)).fetchall()
    return [_to_dict(r) for r in rows]


def get_status(entry_id: str) -> Optional[str]:
    """Return the status of one entry, or None if not found."""
    sql = "SELECT status FROM messages WHERE id = ?"
    with _db() as conn:
        row = conn.execute(sql, (entry_id,)).fetchone()
    return row["status"] if row else None


def ready_count() -> int:
    """
    Count pending entries whose send_after <= now.
    Used by service_control_handler to show how many messages are queued.
    """
    now = datetime.now().isoformat(timespec="seconds")
    sql = """
        SELECT COUNT(*) FROM messages
        WHERE  status NOT IN ('sent', 'failed', 'cancelled')
          AND  send_after <= ?
    """
    with _db() as conn:
        row = conn.execute(sql, (now,)).fetchone()
    return row[0] if row else 0


def all_ids() -> Optional[Set[str]]:
    """
    Return a set of all IDs currently in the queue.
    Used by event_reminder_dispatcher for reconciliation.
    Returns None if the DB cannot be read (caller treats None as "assume nothing missing").
    """
    try:
        sql = "SELECT id FROM messages"
        with _db() as conn:
            rows = conn.execute(sql).fetchall()
        return {r["id"] for r in rows}
    except Exception:
        return None


def entries_by_id() -> Dict[str, dict]:
    """
    Return all entries keyed by ID.
    Used by event_reminder_dispatcher to check status of previously queued reminders.
    Returns {} on error.
    """
    try:
        sql = "SELECT * FROM messages"
        with _db() as conn:
            rows = conn.execute(sql).fetchall()
        return {r["id"]: _to_dict(r) for r in rows}
    except Exception:
        return {}


def purge_old(days: int = 30) -> int:
    """
    Delete sent/failed entries older than `days` days.
    Called by queue_drain at the end of each drain cycle (same as before).
    Returns the number of rows deleted.
    """
    cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    sql = """
        DELETE FROM messages
        WHERE  status IN ('sent', 'failed')
          AND  sent_at IS NOT NULL
          AND  sent_at < ?
    """
    with _db() as conn:
        cur = conn.execute(sql, (cutoff,))
        return cur.rowcount


def migrate_from_json(json_path: Path) -> int:
    """
    One-shot import of an existing message_queue.json into the SQLite DB.
    Skips entries that already exist (by ID).  Returns the count imported.
    Called once during the cutover, then the JSON file is left in place as
    a read-only archive until manually removed.
    """
    if not json_path.exists():
        return 0
    try:
        with open(json_path) as f:
            data = json.load(f)
        entries = data.get("messages", []) if isinstance(data, dict) else data
    except (json.JSONDecodeError, OSError) as exc:
        raise RuntimeError(f"Cannot read {json_path}: {exc}") from exc

    valid = [e for e in entries if e.get("id")]
    if not valid:
        return 0

    placeholders = ", ".join(["?"] * len(_ALL_COLS))
    sql = f"INSERT OR IGNORE INTO messages ({', '.join(_ALL_COLS)}) VALUES ({placeholders})"
    with _db() as conn:
        cur = conn.executemany(sql, [_to_row(e) for e in valid])
        return cur.rowcount
