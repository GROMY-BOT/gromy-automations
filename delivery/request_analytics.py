#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Request Analytics
delivery/request_analytics.py

Midnight batch: aggregates yesterday's per-message JSONL request log
into logs/analytics/imessage_analytics.log.

The orchestrator reads the analytics log to power subscription nudges
(e.g. "You've asked for F1 results 6 times — reply s6721 to subscribe").

Input
─────
  logs/requests/YYYY-MM-DD.jsonl  — one JSON line per inbound message:
"""

import fcntl
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger

log = get_logger("request_analytics", "delivery")

CONTACTS_PATH  = BASE / "shared"  / "contacts.json"
REQUESTS_DIR   = BASE / "logs"    / "requests"
ANALYTICS_PATH = BASE / "logs"    / "analytics" / "imessage_analytics.log"
SCRUB_DAYS     = 30



def _build_handle_map() -> dict[str, str]:
    """
    Return {identity_lower: role} where role is admin/adult2/child1/greylist/unknown.
    """
    handle_map = {}
    try:
        with open(CONTACTS_PATH) as f:
            raw = json.load(f)
        contacts = raw if isinstance(raw, list) else raw.get("contacts", [])
        for c in contacts:
            role = next(
                (t for t in c.get("tags", []) if t in {"admin", "adult2", "child1"}),
                c.get("status", "unknown"),
            )
            for identity in c.get("identities", []):
                handle_map[identity.lower()] = role
    except Exception as e:
        log.error(f"Failed to load contacts for analytics: {e}")
    return handle_map



_COMMAND_KEYWORDS: list[tuple[str, str]] = [
    ("today's timetable", "today"), ("this week's timetable", "week"),
    ("timetable today", "timetable"), ("timetable tomorrow", "timetable"),
    ("full timetable", "timetable"), ("timetable", "timetable"),
    ("next train home", "train"), ("train home", "train"),
    ("train london", "train"), ("train work", "train"), ("train delay", "train"),
    ("sports events", "sports"), ("school sports", "sports"),
    ("team sheet", "team"), ("squad", "team"),
    ("upcoming fixtures", "fixtures"), ("next fixture", "fixtures"),
    ("fixtures", "fixtures"), ("sports", "sports"), ("events", "events"),
    ("my day", "today"), ("today", "today"),
    ("tomorrow", "tomorrow"),
    ("next week", "nextweek"), ("this week", "week"), ("my week", "week"),
    ("meeting details", "meeting"), ("next meeting", "meeting"),
    ("f1 results", "f1"), ("f1 standings", "f1"), ("f1 schedule", "f1"),
    ("next f1", "f1"), ("f1", "f1"),
    ("rugby results", "rugby"), ("rugby schedule", "rugby"),
    ("next rugby", "rugby"), ("rugby", "rugby"),
    ("piano", "piano"), ("lamda", "lamda"),
    ("tesco", "tesco"), ("club", "tesco_club"),
    ("cal", "cal"), ("plex", "plex"),
    ("kids status", "meraki"), ("kidson", "meraki"), ("kidsoff", "meraki"),
    ("block", "meraki"), ("unblock", "meraki"),
    ("bank holiday", "holiday"), ("holidays", "holiday"),
    ("status", "status"), ("errors", "errors"), ("admin", "admin"),
    ("help", "help"),
]


def _extract_command(text: str) -> str:
    """Best-effort: extract command name from raw message text."""
    lower = text.lower().strip()
    if len(lower) == 5 and lower[0] in "su" and lower[1:].isdigit():
        return "subscribe" if lower[0] == "s" else "unsubscribe"
    for phrase, cmd in _COMMAND_KEYWORDS:
        p = phrase.lower()
        if lower == p or lower.startswith(p + " ") or lower.endswith(" " + p):
            return cmd
    return lower.split()[0][:20] if lower else "unknown"



def aggregate_yesterday() -> int:
    """
    Aggregate yesterday's JSONL request log → analytics log.
    Returns number of lines appended.
    """
    yesterday   = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    jsonl_path  = REQUESTS_DIR / f"{yesterday}.jsonl"

    if not jsonl_path.exists():
        log.info(f"No request log for {yesterday} — nothing to aggregate")
        return 0

    handle_map = _build_handle_map()

    counts: defaultdict = defaultdict(int)
    lines_read = 0

    try:
        with open(jsonl_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry   = json.loads(line)
                    handle  = entry.get("handle", "").lower()
                    text    = entry.get("text", "")
                    role    = handle_map.get(handle, "unknown")
                    command = _extract_command(text)
                    counts[(yesterday, role, command)] += 1
                    lines_read += 1
                except Exception:
                    continue
    except Exception as e:
        log.error(f"Failed to read {jsonl_path}: {e}")
        return 0

    if not counts:
        log.info(f"No valid entries in {yesterday} log")
        return 0

    ANALYTICS_PATH.parent.mkdir(parents=True, exist_ok=True)
    appended = 0
    try:
        with open(ANALYTICS_PATH, "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            for (date_str, role, command), count in sorted(counts.items()):
                f.write(f"{date_str}|{role}|{command}|{count}\n")
                appended += 1
            fcntl.flock(f, fcntl.LOCK_UN)
    except Exception as e:
        log.error(f"Failed to write analytics log: {e}")
        return 0

    log.info(
        f"Aggregated {yesterday}: {lines_read} messages → "
        f"{appended} command lines"
    )
    return appended



def scrub_old_logs() -> None:
    """Delete raw JSONL request files older than SCRUB_DAYS."""
    if not REQUESTS_DIR.exists():
        return
    cutoff = datetime.now() - timedelta(days=SCRUB_DAYS)
    removed = 0
    for f in REQUESTS_DIR.glob("*.jsonl"):
        try:
            file_date = datetime.strptime(f.stem, "%Y-%m-%d")
            if file_date < cutoff:
                f.unlink()
                removed += 1
                log.debug(f"Scrubbed: {f.name}")
        except ValueError:
            continue
    if removed:
        log.info(f"Scrubbed {removed} old request log file(s)")



def main() -> None:
    log.info("Request analytics starting")
    aggregate_yesterday()
    scrub_old_logs()
    log.info("Request analytics done")


if __name__ == "__main__":
    main()
