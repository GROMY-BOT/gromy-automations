#!/usr/bin/env python3
"""
MYAPP-SVR v2 — iMessage Bot
delivery/imessage_bot.py

"""

import argparse
import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

BASE    = Path(__file__).parent.parent
CHAT_DB = Path.home() / "Library" / "Messages" / "chat.db"

sys.path.insert(0, str(BASE))
from shared.myapp_logger import get_logger
from shared.state_reader  import write_system_status
from orchestrator.orchestrator import get_orchestrator
from shared.imessage_send import send_imessage as _send_imessage

log = get_logger("imessage_bot", "delivery")

POLL_SECS    = 3
BOT_STATE    = BASE / "state"         / "imessage_bot_state.json"
REQUESTS_DIR = BASE / "logs"          / "requests"
SERVICE_NAME = "imessage_bot"



def send_imessage(handle: str, message: str) -> bool:
    """
    Send an iMessage via osascript → Messages.app (shared/imessage_send.py: the handle and the message are
    passed as arguments, every call has a timeout, one retry after 10 s).
    Returns True on success.
    """
    return _send_imessage(handle, message, log=log)



def _current_max_rowid() -> int:
    """Return the current highest rowid in chat.db (used on first-run init)."""
    try:
        con = sqlite3.connect(f"file:{CHAT_DB}?mode=ro", uri=True)
        cur = con.cursor()
        cur.execute("SELECT MAX(rowid) FROM message")
        row = cur.fetchone()
        con.close()
        return row[0] or 0
    except Exception as e:
        log.error(f"chat.db max rowid error: {e}")
        return 0


def fetch_new_messages(last_rowid: int) -> list[dict]:
    """
    Return all inbound messages with rowid > last_rowid.
    Passes ALL senders — orchestrator handles validation.
    Opens chat.db read-only to avoid locking Messages.app.
    """
    try:
        con = sqlite3.connect(f"file:{CHAT_DB}?mode=ro", uri=True)
        cur = con.cursor()
        cur.execute("""
            SELECT m.rowid, m.text, h.id, m.date, m.cache_has_attachments
            FROM   message m
            JOIN   handle  h ON m.handle_id = h.rowid
            WHERE  m.rowid > ?
              AND  m.is_from_me  = 0
              AND  ((m.text IS NOT NULL AND m.text != '') OR m.cache_has_attachments = 1)
            ORDER BY m.rowid ASC
        """, (last_rowid,))
        rows = cur.fetchall()
        con.close()

        messages = []
        for rowid, text, handle_id, msg_date, has_files in rows:
            messages.append({
                "rowid":  rowid,
                "text":   (text or "").replace("\ufffc", "").strip(),
                "files":  bool(has_files),
                "handle": handle_id,
                "date":   msg_date,
            })
        return messages

    except Exception as e:
        log.error(f"chat.db read error: {e}")
        return None



FILES_BEFORE_NS = 5 * 60 * 10**9
FILES_TOGETHER_NS = 60 * 10**9
DOWNLOAD_TRIES, DOWNLOAD_WAIT = 8, 2.0


def _attachment_rows(rowid: int) -> list[tuple]:
    """(filename, total_bytes, transfer_state) for this message or, if it has none, the last ones sent just before
    it by the same person in the same chat."""
    con = sqlite3.connect(f"file:{CHAT_DB}?mode=ro", uri=True)
    try:
        rows = con.execute("""
            SELECT m.rowid, m.date, a.filename, a.total_bytes, a.transfer_state
            FROM   message cur
            JOIN   chat_message_join cc ON cc.message_id = cur.rowid
            JOIN   chat_message_join c  ON c.chat_id = cc.chat_id
            JOIN   message m            ON m.rowid = c.message_id
            JOIN   message_attachment_join j ON j.message_id = m.rowid
            JOIN   attachment a         ON a.rowid = j.attachment_id
            WHERE  cur.rowid = ? AND m.is_from_me = 0 AND m.handle_id = cur.handle_id
              AND  m.rowid <= cur.rowid AND m.date >= cur.date - ?
            ORDER BY m.rowid DESC
        """, (rowid, FILES_BEFORE_NS)).fetchall()
    finally:
        con.close()
    rows = [r for r in rows if r[2] and not r[2].endswith(".pluginPayloadAttachment")]
    if not rows:
        return []
    own = [r for r in rows if r[0] == rowid]
    chosen = own or [r for r in rows if rows[0][1] - r[1] <= FILES_TOGETHER_NS]
    return [r[2:] for r in reversed(chosen)]


def _downloaded(filename: str, total: int, state: int) -> bool:
    try:
        size = Path(filename).expanduser().stat().st_size
    except OSError:
        return False
    return size > 0 and (state == 5 or (total > 0 and size >= total))


def fetch_attachments(rowid: int) -> list[str]:
    """Paths of the files meant by "File it", giving a slow download a few seconds. One that never arrives is
    still returned, as a path that cannot be opened, so the sender is told."""
    rows: list = []
    for attempt in range(DOWNLOAD_TRIES):
        rows = _attachment_rows(rowid)
        if rows and all(_downloaded(*r) for r in rows):
            break
        if attempt < DOWNLOAD_TRIES - 1:
            time.sleep(DOWNLOAD_WAIT)
    return [r[0] if _downloaded(*r) else str(Path("/not-downloaded") / Path(r[0]).name) for r in rows]



def _load_bot_state() -> dict:
    if not BOT_STATE.exists():
        return None
    try:
        with open(BOT_STATE) as f:
            return json.load(f)
    except Exception:
        return None


def _save_bot_state(state: dict) -> None:
    """Write the state file ATOMICALLY (temp file, flushed to disk, then renamed), so a crash or power cut can never
    leave it empty or half-written (an empty file used to be read as a first run and skip every message sent while down)."""
    BOT_STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=BOT_STATE.name + ".", suffix=".tmp", dir=str(BOT_STATE.parent))
        with os.fdopen(fd, "w") as f:
            json.dump(state, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, BOT_STATE)
        tmp = None
    except Exception as e:
        log.error(f"Failed to save bot state: {e}")
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _init_bot_state() -> dict:
    """
    First-run: set last_rowid to current max so we don't replay old messages.
    """
    max_rowid = _current_max_rowid()
    if not max_rowid:
        log.critical("First run, but chat.db could not be read, so the starting point is unknown. Refusing to start: "
                     "it would try to answer every message ever received.")
        raise RuntimeError("cannot initialise the iMessage bot: chat.db is not readable")
    state = {
        "last_rowid":   max_rowid,
        "started_at":   datetime.now().isoformat(timespec="seconds"),
        "messages_seen": 0,
        "replies_sent":  0,
    }
    _save_bot_state(state)
    log.info(f"First run — initialised last_rowid={max_rowid}")
    return state



def _append_analytics(handle: str, text: str, replied: bool) -> None:
    """
    Append one JSON line to logs/requests/YYYY-MM-DD.jsonl.
    request_analytics.py aggregates these at midnight.
    """
    REQUESTS_DIR.mkdir(parents=True, exist_ok=True)
    today   = datetime.now().strftime("%Y-%m-%d")
    logfile = REQUESTS_DIR / f"{today}.jsonl"
    entry   = json.dumps({
        "ts":      datetime.now().isoformat(timespec="seconds"),
        "handle":  handle,
        "text":    text[:80],
        "replied": replied,
    })
    try:
        with open(logfile, "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(entry + "\n")
            fcntl.flock(f, fcntl.LOCK_UN)
    except Exception as e:
        log.error(f"Failed to append analytics: {e}")



def run_daemon() -> None:
    log.info("iMessage bot starting…")

    state = _load_bot_state()
    if state is None:
        state = _init_bot_state()
    else:
        log.info(f"Resuming from last_rowid={state['last_rowid']}")

    orch = get_orchestrator()

    write_system_status(service_name=SERVICE_NAME, status="ok")
    log.info(f"iMessage bot running (poll={POLL_SECS}s)")

    consecutive_errors = 0

    while True:
        try:
            messages = fetch_new_messages(state["last_rowid"])
            if messages is None:
                raise RuntimeError("chat.db could not be read (see the error above)")

            for msg in messages:
                rowid  = msg["rowid"]
                handle = msg["handle"]
                text   = msg["text"]

                state["last_rowid"]    = rowid
                state["messages_seen"] = state.get("messages_seen", 0) + 1
                _save_bot_state(state)

                log.info(f"Inbound: {handle!r} → {text!r}" + (" [with file]" if msg.get("files") else ""))

                if not text:
                    continue

                try:
                    reply = orch.file_request(handle, text, lambda: fetch_attachments(rowid))
                    if reply is None:
                        reply = orch.process_message(handle, text)
                    log.debug(f"Orchestrator returned for {handle}: reply={'<none>' if reply is None else f'{len(reply)} chars'}")
                except BaseException as e:
                    log.error(f"Orchestrator error for {handle}: {type(e).__name__}: {e}", exc_info=True)
                    reply = None

                replied = False
                if reply:
                    ok = send_imessage(handle, reply)
                    if ok:
                        state["replies_sent"] = state.get("replies_sent", 0) + 1
                        replied = True
                        log.info(f"Replied to {handle} ({len(reply)} chars)")
                    else:
                        log.error(f"Failed to send reply to {handle}")

                _append_analytics(handle, text, replied)

            if messages:
                _save_bot_state(state)

            if consecutive_errors:
                write_system_status(service_name=SERVICE_NAME, status="ok", error=None)
                consecutive_errors = 0

        except BaseException as e:
            consecutive_errors += 1
            msg = f"Poll loop error: {type(e).__name__}: {e}"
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
    parser = argparse.ArgumentParser(description="MYAPP v2 iMessage bot")
    parser.add_argument(
        "--mode",
        choices=["daemon", "status"],
        default="daemon",
        help="daemon = run continuously (default); status = print state and exit",
    )
    args = parser.parse_args()

    if args.mode == "status":
        state = _load_bot_state()
        print(json.dumps(state or {}, indent=2))
        return

    run_daemon()


if __name__ == "__main__":
    main()
