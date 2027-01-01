#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Queue Drain
delivery/queue_drain.py

"""

import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/London")
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import shared.queue_sqlite as queue_sqlite
from shared.myapp_logger import get_logger
from shared.state_reader import write_system_status
from shared.imessage_send import send_imessage as _send_imessage, send_imessage_file

log = get_logger("queue_drain", "delivery")

POLL_SECS    = 5
RETRY_WAIT   = 10
PURGE_DAYS   = 30
SERVICE_NAME = "queue_drain"
SAVE_AFTER_EACH_MESSAGE = True



def send_imessage(handle: str, message: str) -> bool:
    """
    Send an iMessage via osascript → Messages.app (shared/imessage_send.py: the handle and the message are
    passed as arguments, every call has a timeout).  On failure: wait RETRY_WAIT seconds and retry once.
    Returns True on success, False if both attempts fail.
    """
    return _send_imessage(handle, message, log=log, retry_wait=RETRY_WAIT)



def _result(status: str) -> dict:
    return {"status": status, "sent_at": datetime.now(tz=TZ).isoformat(timespec="seconds")}



def drain_once() -> int:
    """
    One drain pass: send all pending entries whose send_after has passed.
    Returns number of messages sent.
    """
    batch = queue_sqlite.dequeue_batch()
    if not batch:
        return 0

    sent_count = 0
    results: dict = {}

    for entry in batch:
        entry_id  = entry["id"]
        recipient = entry.get("recipient", "")
        message   = entry.get("message", "")
        source    = entry.get("source", "?")

        if not recipient or not message:
            log.warning(f"Skipping malformed entry id={entry_id}")
            results[entry_id] = _result("failed")
            if SAVE_AFTER_EACH_MESSAGE:
                queue_sqlite.mark_results(results)
                results = {}
            continue

        log.info(f"Sending [{source}]  {recipient} ({len(message)} chars)")

        ok = send_imessage(recipient, message)
        results[entry_id] = _result("sent" if ok else "failed")
        if ok:
            for path in entry.get("attachments") or []:
                if send_imessage_file(recipient, path, log=log, retry_wait=RETRY_WAIT):
                    log.info(f"   Sent file to {recipient}")
                else:
                    log.error(f"   File not sent to {recipient}: {Path(path).name}")

        if ok:
            sent_count += 1
            log.info(f"   Sent to {recipient}")
        else:
            log.error(f"   Failed to {recipient}  marked failed")

        if SAVE_AFTER_EACH_MESSAGE:
            queue_sqlite.mark_results(results)
            results = {}

    if results:
        queue_sqlite.mark_results(results)

    purged = queue_sqlite.purge_old(PURGE_DAYS)
    if purged:
        log.debug(f"Purged {purged} old queue entries")

    return sent_count



def run_daemon() -> None:
    log.info(f"Queue drain daemon started (poll={POLL_SECS}s purge={PURGE_DAYS}d)")
    write_system_status(service_name=SERVICE_NAME, status="ok")

    consecutive_errors = 0
    heartbeat_ticks    = 0
    HEARTBEAT_EVERY    = 12

    while True:
        try:
            sent = drain_once()
            if sent:
                log.info(f"Drain cycle: {sent} message(s) sent")
            if consecutive_errors:
                write_system_status(service_name=SERVICE_NAME, status="ok", error=None)
                consecutive_errors = 0
            heartbeat_ticks += 1
            if heartbeat_ticks >= HEARTBEAT_EVERY:
                write_system_status(service_name=SERVICE_NAME, status="ok")
                heartbeat_ticks = 0
        except Exception as e:
            consecutive_errors += 1
            msg = f"Drain cycle error: {e}"
            log.error(msg, exc_info=True)
            if consecutive_errors >= 3:
                try:
                    write_system_status(
                        service_name = SERVICE_NAME,
                        status       = "error",
                        error        = msg,
                    )
                except Exception:
                    pass
        time.sleep(POLL_SECS)



def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="MYAPP queue drain daemon")
    parser.add_argument(
        "--mode",
        choices=["daemon", "once"],
        default="daemon",
        help="daemon = run continuously (default); once = single drain pass and exit",
    )
    args = parser.parse_args()

    if args.mode == "once":
        sent = drain_once()
        print(f"Sent {sent} message(s)")
        return

    run_daemon()


if __name__ == "__main__":
    main()
