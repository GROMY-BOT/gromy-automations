#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Broadcast Runner
watchdog/broadcast_runner.py

Runs a broadcast builder, filters results by each contact's
broadcast_subscriptions list, and queues approved messages via the
shared message queue (same protocol as the orchestrator and queue_drain).

Usage:
    python3 broadcast_runner.py --mode morning    # daily 07:00
    python3 broadcast_runner.py --mode weekly     # Sunday 18:00

Called by:
    com.myapp.v2.broadcast.morning  — LaunchAgents, daily 07:00
    com.myapp.v2.broadcast.weekly   — LaunchAgents, Sunday 18:00
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
import uuid
from pathlib import Path

BASE      = Path(__file__).resolve().parent.parent
STATE_DIR = BASE / "state"
SHARED    = BASE / "shared"
LOG_DIR   = BASE / "logs" / "watchdog"

sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger
from shared.state_reader import write_system_status
from shared.family_events_store import queue_append

log = get_logger("broadcast_runner", "watchdog")



def _load_contacts() -> list[dict]:
    data = json.loads((SHARED / "contacts.json").read_text(encoding="utf-8"))
    return data.get("contacts", [])


def _identity_map(contacts: list[dict]) -> dict[str, dict]:
    """Map every identity string to its contact record."""
    m: dict[str, dict] = {}
    for c in contacts:
        for ident in c.get("identities", []):
            m[ident] = c
    return m



def _run(mode: str) -> None:
    log.info("─── Broadcast runner starting (%s) ───", mode)

    contacts = _load_contacts()
    service_name = f"broadcast_{mode}"

    if mode == "morning":
        from messages.morning_reminder import MorningReminderBuilder
        builder = MorningReminderBuilder()
    elif mode == "weekly":
        from messages.weekly_summary import WeeklySummaryBuilder
        builder = WeeklySummaryBuilder()
    else:
        log.error("Unknown mode: %s", mode)
        sys.exit(1)

    try:
        messages = builder.build(contacts)
    except Exception as exc:
        log.exception("Builder failed: %s", exc)
        write_system_status(service_name, "error", str(exc))
        return

    if not messages:
        log.info("Builder returned no messages")
        write_system_status(service_name, "ok")
        log.info("─── Done (nothing to send) ───")
        return

    imap    = _identity_map(contacts)
    entries = []
    skipped = 0

    for msg in messages:
        contact = imap.get(msg.recipient)
        if contact is None:
            log.warning("No contact for identity %s — skipping", msg.recipient)
            skipped += 1
            continue

        if msg.format_id not in contact.get("broadcast_subscriptions", []):
            log.info(
                "%-10s not subscribed to format %d — skipping",
                contact.get("friendly_name", "?"), msg.format_id,
            )
            skipped += 1
            continue

        entries.append({
            "id":        str(uuid.uuid4()),
            "recipient": msg.recipient,
            "message":   msg.message,
            "priority":  getattr(msg, "priority", 0),
            "source":    f"broadcast_runner_{mode}",
            "status":    "pending",
            "queued_at": datetime.now().isoformat(),
        })
        log.info(
            "Queued  format %d for %-10s (%d chars)",
            msg.format_id, contact.get("friendly_name", "?"), len(msg.message),
        )

    queued = len(entries)

    if entries:
        try:
            queue_append(entries)
            log.info("Queued %d message(s); skipped %d", queued, skipped)
            write_system_status(service_name, "ok")
        except Exception as exc:
            log.exception("Queue write failed: %s", exc)
            write_system_status(service_name, "error", str(exc))
    else:
        log.info("No eligible recipients (skipped %d)", skipped)
        write_system_status(service_name, "ok")

    log.info("─── Done ───")



def main() -> None:
    p = argparse.ArgumentParser(description="MYAPP broadcast runner")
    p.add_argument(
        "--mode",
        choices=["morning", "weekly"],
        required=True,
        help="Which broadcast to run",
    )
    args = p.parse_args()
    _run(args.mode)


if __name__ == "__main__":
    main()
