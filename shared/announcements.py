"""
shared/announcements.py

Universal notification queue for MYAPP-SVR v2.
Importable by any collector, handler, or delivery script across the system.
Replaces pending_messages.json and all inline queue_announcement() helpers.

State file: state/announcements_sent.json

Schema per entry:
  key         — unique identifier: source|category|name|date
  type        — announcement type (new_team_selection, mount_failure, ...)
  source      — script that created the entry (plex_collector, nas_monitor, ...)
  detected_at — date entry was first created (YYYY-MM-DD)
  tags        — drive recipient resolution in delivery layer via contacts.json
  payload     — structured data; delivery layer composes message text from type + payload
  status      — pending | sent
  sent_at     — ISO timestamp set by delivery layer on send; null until then

Cross-layer write by design:
  collectors  → register_pending()
  delivery    → mark_sent()
  periodic    → purge_old()

Tags, not addresses:
  Never hardcode recipient phone numbers or emails in collectors or handlers.
  Tags are matched against contacts.json by the delivery layer at send time.
  Adding a contact to a notification type is a contacts.json change only.

Payload contract:
  Collectors never write message text.
  Delivery layer composes message from type + payload at send time.

Migration note:
  nas_monitor.py     — replace inline pending_messages.json writes with register_pending()
  school_collector.py — replace pending_notifications dict with register_pending()
  plex_collector.py  — replace queue_announcement() inline helper with this module
"""

import json
import fcntl
import logging
import os
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path



_HERE              = Path(__file__).parent
_ROOT              = _HERE.parent
ANNOUNCEMENTS_FILE = _ROOT / "state" / "announcements_sent.json"
_LOCK_FILE         = ANNOUNCEMENTS_FILE.with_suffix(".lock")


try:
    from shared.myapp_logger import get_logger
    log = get_logger("announcements", "shared")
except ImportError:
    try:
        from myapp_logger import get_logger
        log = get_logger("announcements", "shared")
    except ImportError:
        log = logging.getLogger("announcements")


def _ensure_state_file():
    """Create state/announcements_sent.json with empty structure if absent."""
    ANNOUNCEMENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not ANNOUNCEMENTS_FILE.exists():
        ANNOUNCEMENTS_FILE.write_text(json.dumps({"announcements": []}, indent=2))


def _read_state() -> dict:
    """Read and parse announcements JSON from disk (call under .lock)."""
    if not ANNOUNCEMENTS_FILE.exists():
        return {"announcements": []}
    try:
        return json.loads(ANNOUNCEMENTS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"announcements": []}


def _write_state(data: dict) -> None:
    """Atomic write: mkstemp → fchmod → write → fsync → os.replace (call under .lock).

    Uses a temp file in the same directory so os.replace is a same-filesystem
    rename (atomic). The caller holds an exclusive flock on _LOCK_FILE, not on
    the target file, so the lock survives the inode swap performed by os.replace.
    """
    payload = json.dumps(data, indent=2).encode()
    fd, tmp = tempfile.mkstemp(dir=ANNOUNCEMENTS_FILE.parent)
    try:
        os.fchmod(fd, 0o644)
        os.write(fd, payload)
        os.fsync(fd)
        os.close(fd)
        os.replace(tmp, ANNOUNCEMENTS_FILE)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise



def check_announced(key: str) -> bool:
    """
    Return True if key already exists in announcements_sent.json with any
    status (pending or sent). Use before register_pending() to avoid duplicates.

    Pending  → already queued, delivery has not sent it yet.
    Sent     → already delivered within the 30-day retention window.

    After purge_old() removes a sent entry (30+ days old), check_announced()
    returns False again — allowing the same event to be re-announced if it recurs.
    """
    try:
        if not ANNOUNCEMENTS_FILE.exists():
            return False
        data = json.loads(ANNOUNCEMENTS_FILE.read_text())
        return any(a["key"] == key for a in data.get("announcements", []))
    except Exception as e:
        log.error(f"check_announced failed for key '{key}': {e}")
        return False


def register_pending(key: str, type_: str, source: str, tags: list, payload: dict):
    """
    Append a new pending announcement to announcements_sent.json.
    Silently skips if key already exists (any status) — dedup enforced under lock.

    Args:
        key     — unique key: "source|category|name|date"
                  e.g. "school|fixture|girls-u12a vs example school|2026-10-01"
        type_   — announcement type string, matched by delivery layer
                  e.g. "new_team_selection", "mount_failure", "putio_error"
        source  — calling script name, e.g. "school_collector", "nas_monitor"
        tags    — recipient tags; delivery layer resolves to contacts via contacts.json
                  e.g. ["admin", "adult2", "child1"] or ["admin", "alert"]
        payload — structured dict; delivery layer builds message text from type + payload
                  e.g. {"fixture": "Girls-U99A vs Example School", "date": "2026-10-01"}
    """
    try:
        _ensure_state_file()
        with open(_LOCK_FILE, "w") as _lf:
            fcntl.flock(_lf, fcntl.LOCK_EX)
            try:
                data = _read_state()
                existing_keys = {a["key"] for a in data["announcements"]}
                if key in existing_keys:
                    log.info(f"Announcement already exists, skipping: {key}")
                    return
                data["announcements"].append({
                    "key":         key,
                    "type":        type_,
                    "source":      source,
                    "detected_at": str(date.today()),
                    "tags":        tags,
                    "payload":     payload,
                    "status":      "pending",
                    "sent_at":     None,
                })
                _write_state(data)
                log.info(f"Queued announcement: {key} | type={type_} | source={source} | tags={tags}")
            finally:
                fcntl.flock(_lf, fcntl.LOCK_UN)
    except Exception as e:
        log.error(f"register_pending failed for key '{key}': {e}")


def mark_sent(key: str):
    """
    Update a pending announcement to status=sent and record sent_at timestamp.
    Called by the delivery layer after successfully dispatching an iMessage.

    Only transitions pending → sent. No-op if key not found or already sent.
    """
    try:
        _ensure_state_file()
        with open(_LOCK_FILE, "w") as _lf:
            fcntl.flock(_lf, fcntl.LOCK_EX)
            try:
                data    = _read_state()
                updated = False
                for entry in data["announcements"]:
                    if entry["key"] == key and entry["status"] == "pending":
                        entry["status"]  = "sent"
                        entry["sent_at"] = datetime.now().isoformat()
                        updated = True
                        break
                if updated:
                    _write_state(data)
                    log.info(f"Marked sent: {key}")
                else:
                    log.warning(f"mark_sent: key not found or not pending — {key}")
            finally:
                fcntl.flock(_lf, fcntl.LOCK_UN)
    except Exception as e:
        log.error(f"mark_sent failed for key '{key}': {e}")


def purge_old(days: int = 30):
    """
    Remove sent entries older than `days` days from announcements_sent.json.
    Pending entries are never purged regardless of age.

    30-day default: long enough to survive multi-day system outages without
    re-sending announcements that were already delivered before the outage.

    After purge, check_announced() returns False for that key — allowing the
    same event type to be re-announced if it recurs in the future.
    """
    try:
        if not ANNOUNCEMENTS_FILE.exists():
            return
        with open(_LOCK_FILE, "w") as _lf:
            fcntl.flock(_lf, fcntl.LOCK_EX)
            try:
                data   = _read_state()
                cutoff = date.today() - timedelta(days=days)
                before = len(data["announcements"])
                data["announcements"] = [
                    a for a in data["announcements"]
                    if not (
                        a["status"] == "sent"
                        and a.get("sent_at")
                        and datetime.fromisoformat(a["sent_at"]).date() < cutoff
                    )
                ]
                removed = before - len(data["announcements"])
                if removed:
                    _write_state(data)
                    log.info(f"Purged {removed} sent announcement(s) older than {days} days (cutoff={cutoff})")
                else:
                    log.debug(f"purge_old: nothing to purge (cutoff={cutoff})")
            finally:
                fcntl.flock(_lf, fcntl.LOCK_UN)
    except Exception as e:
        log.error(f"purge_old failed: {e}")
