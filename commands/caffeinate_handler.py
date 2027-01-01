
from __future__ import annotations

import json
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import sys
BASE_DIR = Path.home() / "Automations-v2"
sys.path.insert(0, str(BASE_DIR))
import shared.queue_sqlite as queue_sqlite

from commands.handler_base import HandlerBase
from shared.myapp_logger import get_logger

log = get_logger("caffeinate_handler", "handler")


MAX_MINUTES    = 240
CONFIRM_SEC    = 60
CAFFEINATE_BIN = "/usr/bin/caffeinate"
STATE_FILE     = BASE_DIR / "state" / "caffeinate_state.json"


_lock:         threading.Lock          = threading.Lock()
_proc:         Optional[subprocess.Popen] = None
_start_epoch:  float                   = 0.0
_minutes:      int                     = 0
_sender:       str                     = ""


def _is_running() -> bool:
    """Return True if the caffeinate process is alive."""
    with _lock:
        return _proc is not None and _proc.poll() is None


def _remaining_minutes() -> int:
    """
    Return whole minutes remaining (floored), 0 if not running or elapsed.
    """
    with _lock:
        if _proc is None or _proc.poll() is not None:
            return 0
        elapsed = time.time() - _start_epoch
        remaining = _minutes * 60 - elapsed
        return max(1, int(remaining // 60)) if remaining > 0 else 0


def _start_process(minutes: int, sender: str = "") -> None:
    """
    Kill any existing caffeinate, start a new one for `minutes` minutes.
    D26: caffeinate -s -t <seconds> only.
    Writes state file after starting.
    sender stored at module level so _reap_proc can notify on natural exit.
    """
    global _proc, _start_epoch, _minutes, _sender
    _stop_process()
    secs = minutes * 60
    try:
        proc = subprocess.Popen(
            [CAFFEINATE_BIN, "-s", "-t", str(secs)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with _lock:
            _proc        = proc
            _start_epoch = time.time()
            _minutes     = minutes
            _sender      = sender
        threading.Thread(target=_reap_proc, args=(proc,), daemon=True).start()
        log.info("Caffeinate started: %d min (%d s), pid %d", minutes, secs, proc.pid)
        _write_state(active=True, pid=proc.pid)
    except Exception as exc:
        log.error("Caffeinate could not start: %s", exc)
        raise


def _stop_process() -> bool:
    """
    Terminate the running caffeinate process, if any.
    Returns True if something was running, False if already idle.
    """
    global _proc, _start_epoch, _minutes
    with _lock:
        proc = _proc
        _proc = None
        _start_epoch = 0.0
        _minutes = 0
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            log.info("Caffeinate terminated (pid %d)", proc.pid)
        except Exception as exc:
            log.warning("Caffeinate terminate error: %s", exc)
        _write_state(active=False)
        return True
    _write_state(active=False)
    return False


def _reap_proc(proc: subprocess.Popen) -> None:
    """Wait for process to exit naturally, then update state and notify sender."""
    proc.wait()
    with _lock:
        global _proc
        is_current = (_proc is proc)
        if is_current:
            _proc = None
    if not is_current:
        log.info("Caffeinate process replaced — reaper exiting silently (pid %d)", proc.pid)
        return
    _write_state(active=False)
    log.info("Caffeinate process exited naturally (pid %d)", proc.pid)
    with _lock:
        notify_recipient = _sender
    if notify_recipient:
        try:
            _enqueue_notification(notify_recipient, "☕ Caffeinate ended.")
        except Exception as exc:
            log.warning("Could not enqueue caffeinate-ended notification: %s", exc)


def _enqueue_notification(recipient: str, message: str) -> None:
    """Enqueue a priority-2 message via SQLite message queue (state/message_queue.db)."""
    entry = {
        "id":               str(uuid.uuid4()),
        "recipient":        recipient,
        "message":          message,
        "priority":         2,
        "queued_at":        datetime.now().isoformat(timespec="seconds"),
        "send_after":       datetime.now().isoformat(timespec="seconds"),
        "source":           "announcement",
        "status":           "pending",
        "announcement_key": None,
        "sent_at":          None,
    }
    queue_sqlite.enqueue([entry])
    log.info("Caffeinate-ended notification queued for %s", recipient)


def _write_state(active: bool, pid: Optional[int] = None) -> None:
    """Persist caffeinate state for webadmin2 Monitor tile."""
    try:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with _lock:
            start = _start_epoch
            mins  = _minutes
        data: dict = {
            "active": active,
            "meta":   {"updated": now},
        }
        if active and start:
            data["start_epoch"] = start
            data["minutes"]     = mins
            if pid is not None:
                data["pid"] = pid
        STATE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as exc:
        log.warning("Could not write caffeinate state: %s", exc)




class CaffeinateHandler(HandlerBase):
    """
    Handles all AW (caffeinate) sub-commands routed from orchestrator.py.
    Admin-only: access denied for all other senders.
    """

    def handle(self, sender_identity: str, params: dict | None = None):
        contact = self.resolve_sender(sender_identity)
        if not contact or contact.get("friendly_name", "").lower() != "admin":
            log.warning("CaffeinateHandler: access denied for %s", sender_identity)
            return self.error_response()

        sub     = (params or {}).get("sub", "status")
        minutes = (params or {}).get("minutes")
        log.debug("CaffeinateHandler: sub=%r minutes=%r sender=%s", sub, minutes, sender_identity)

        if sub == "stop":
            return self._do_stop()
        if sub == "invalid_restart":
            return "🛑 Invalid."
        if sub == "start":
            return self._do_start(minutes, sender_identity)
        if sub == "prompt":
            return self._do_prompt()
        if sub == "status":
            return self._do_status()

        log.warning("CaffeinateHandler: unknown sub=%r", sub)
        return "☕ Unknown caffeinate command."


    def _do_stop(self) -> str:
        was_running = _stop_process()
        return "☕ Caffeinate stopped." if was_running else "☕ Not running."

    def _do_start(self, minutes, sender_identity: str = "") -> str:
        if minutes is None:
            return self._do_prompt()
        try:
            mins = int(minutes)
        except (TypeError, ValueError):
            return "🛑 Invalid."
        if mins <= 0 or mins > MAX_MINUTES:
            return "🛑 Invalid."
        replacing = _is_running()
        try:
            _start_process(mins, sender=sender_identity)
        except Exception:
            return "⚠️ Could not start caffeinate."
        try:
            from shared.nas_wol import handle_wol
            threading.Thread(target=handle_wol, daemon=True).start()
        except Exception:
            pass
        if replacing:
            return f"☕ Replaced. Mac staying awake for {mins} minutes."
        return f"☕ Mac staying awake for {mins} minutes."

    def _do_status(self) -> str:
        if not _is_running():
            return "☕ Not running."
        rem = _remaining_minutes()
        return f"☕ Active — {rem}m remaining."

    def _do_prompt(self):
        """Ask how many minutes; return (message, pending_ctx) tuple."""
        pending_ctx = {
            "cmd":         "caffeinate",
            "step":        "minutes",
            "data":        {},
            "timeout_sec": CONFIRM_SEC,
        }
        return ("☕ How many minutes? (60s timeout)", pending_ctx)
