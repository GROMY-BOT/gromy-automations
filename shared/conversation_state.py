#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Conversation State
shared/conversation_state.py

NOTE: This file lives in Automations-sandbox/new_shared/ during sandbox review.
      On deployment it goes to Automations-v2/shared/conversation_state.py

Lightweight SQLite-backed per-sender conversation state for multi-step
command flows (e.g. +remind missing time follow-up).

"""

import json
import sqlite3
import time
from pathlib import Path
from typing import Optional

_DB_PATH = Path(__file__).parent.parent / "state" / "conversation_state.db"
_DEFAULT_TIMEOUT_SEC = 180



def _connect() -> sqlite3.Connection:
    """Return an open WAL-mode connection; create table on first run."""
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(_DB_PATH))
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS conv_state (
            sender  TEXT NOT NULL PRIMARY KEY,
            cmd     TEXT NOT NULL,
            step    TEXT NOT NULL,
            data    TEXT NOT NULL DEFAULT '{}',
            expires REAL NOT NULL
        )
        """
    )
    db.commit()
    return db



def get_state(sender: str) -> Optional[dict]:
    """
    Return the active conversation state for *sender*, or None if absent/expired.

    Returns a dict with keys: cmd, step, data (a dict).
    """
    sender = sender.strip().lower()
    with _connect() as db:
        row = db.execute(
            "SELECT cmd, step, data, expires FROM conv_state WHERE sender = ?",
            (sender,),
        ).fetchone()
    if row is None:
        return None
    cmd, step, data_json, expires = row
    if time.time() > expires:
        clear_state(sender)
        return None
    try:
        data = json.loads(data_json)
    except (json.JSONDecodeError, ValueError):
        data = {}
    return {"cmd": cmd, "step": step, "data": data}


def set_state(
    sender: str,
    cmd: str,
    step: str,
    data: dict,
    timeout_sec: int = _DEFAULT_TIMEOUT_SEC,
) -> None:
    """Create or replace conversation state for *sender*."""
    sender = sender.strip().lower()
    with _connect() as db:
        db.execute(
            """
            INSERT OR REPLACE INTO conv_state (sender, cmd, step, data, expires)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sender, cmd, step, json.dumps(data), time.time() + timeout_sec),
        )
        db.commit()


def clear_state(sender: str) -> None:
    """Remove conversation state for *sender* (idempotent)."""
    sender = sender.strip().lower()
    with _connect() as db:
        db.execute("DELETE FROM conv_state WHERE sender = ?", (sender,))
        db.commit()


def sweep_expired() -> int:
    """Delete all expired entries. Returns count removed."""
    with _connect() as db:
        cur = db.execute(
            "DELETE FROM conv_state WHERE expires < ?", (time.time(),)
        )
        db.commit()
        return cur.rowcount
