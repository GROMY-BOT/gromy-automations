#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Files activity log
shared/family_activity.py

"""
from __future__ import annotations

import fcntl
import json
import os
from datetime import datetime
from pathlib import Path

LOG = Path(os.environ.get("MYAPP_BASE", Path.home() / "Automations-v2")) / "state" / "family_files_activity.jsonl"
MAX_LINES = 5000


def log(action: str, item: str = "", detail: str = "", who: str = "System") -> None:
    """Best effort: a failed log line must never stop the change itself."""
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "who": who, "action": action,
                           "item": str(item)[:160], "detail": str(detail)[:240]}, ensure_ascii=False)
        with open(str(LOG) + ".lock", "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with open(LOG, "a") as f:
                f.write(line + "\n")
            if LOG.stat().st_size > MAX_LINES * 300:
                keep = LOG.read_text().splitlines()[-MAX_LINES:]
                tmp = LOG.with_suffix(".tmp")
                tmp.write_text("\n".join(keep) + "\n")
                os.replace(tmp, LOG)
    except OSError:
        pass


def recent(n: int = 300) -> list:
    try:
        lines = LOG.read_text().splitlines()[-n:]
    except FileNotFoundError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out
