#!/usr/bin/env python3

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
import fcntl
import tempfile
import uuid
from pathlib import Path

ROOT        = Path(__file__).resolve().parents[2]
CLOUDFLARED = "/opt/homebrew/bin/cloudflared"
TUNNEL_NAME = "myapp-console"
DURATION    = 3600

STATE_FILE  = ROOT / "state"  / "system_state.json"
PID_FILE    = Path.home() / ".cloudflared" / "tunnel_sub.pid"
LOG_FILE    = ROOT / "logs" / "online-agent" / "ct_runner.log"

LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  [CT_RUNNER]  %(levelname)-8s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("ct_runner")

_proc: subprocess.Popen | None = None



def _write_state(status: str, exit_code: int) -> None:
    lockpath = STATE_FILE.with_suffix(".lock")
    try:
        with open(lockpath, "w") as _lf:
            fcntl.flock(_lf, fcntl.LOCK_EX)
            try:
                data: dict = {}
                if STATE_FILE.exists():
                    try:
                        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                    except (json.JSONDecodeError, OSError):
                        pass
                data["console_tunnel"] = {
                    "status":    status,
                    "last_exit": exit_code,
                    "last_run":  time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
                payload = json.dumps(data, indent=2).encode()
                fd, tmp = tempfile.mkstemp(dir=STATE_FILE.parent)
                try:
                    os.fchmod(fd, 0o644)
                    os.write(fd, payload)
                    os.fsync(fd)
                    os.close(fd)
                    os.replace(tmp, STATE_FILE)
                except Exception:
                    os.close(fd)
                    os.unlink(tmp)
                    raise
            finally:
                fcntl.flock(_lf, fcntl.LOCK_UN)
    except Exception as ex:
        log.warning("state write failed: %s", ex)



def _queue_shutdown_msg() -> None:
    """Queue an iMessage to Admin: tunnel auto-closed after 1hr."""
    try:
        sys.path.insert(0, str(ROOT))
        from shared import family_events_store as fe
        contacts = fe.load_contacts()
        admin    = next((c for c in contacts if fe.contact_key(c) == "admin"), None)
        who      = fe.primary_identity(admin) if admin else None
        if not who:
            log.warning("could not find Admin contact — skipping shutdown notification")
            return
        now   = time.strftime("%Y-%m-%dT%H:%M:%S")
        entry = {
            "id":               str(uuid.uuid4()),
            "recipient":        who,
            "message":          "🔒 Console tunnel auto-closed (1hr limit). Send xCT to reopen.",
            "priority":         3,
            "queued_at":        now,
            "send_after":       now,
            "source":           "broadcast",
            "status":           "pending",
            "announcement_key": None,
            "sent_at":          None,
        }
        fe.queue_append([entry])
        log.info("shutdown notification queued to %s", who)
    except Exception as ex:
        log.warning("could not queue shutdown notification: %s", ex)



def _stop_tunnel(notify: bool = False) -> None:
    global _proc
    if _proc and _proc.poll() is None:
        log.info("terminating cloudflared (PID %d)", _proc.pid)
        _proc.terminate()
        try:
            _proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            log.warning("cloudflared did not stop cleanly — killing")
            _proc.kill()
    try:
        rc = subprocess.run(
            ["/usr/bin/pkill", "-15", "-f", "cloudflared tunnel run"],
            capture_output=True, timeout=5,
        )
        if rc.returncode == 0:
            log.info("pkill SIGTERM sent to remaining cloudflared processes")
        time.sleep(1)
        subprocess.run(
            ["/usr/bin/pkill", "-15", "-f", "cloudflared tunnel run"],
            capture_output=True, timeout=5,
        )
    except Exception as _ex:
        log.debug("pkill fallback: %s", _ex)
    PID_FILE.unlink(missing_ok=True)
    _write_state("ok", 0)
    if notify:
        _queue_shutdown_msg()


def _handle_signal(signum, frame) -> None:
    """Called when kCT sends SIGTERM — shut down cleanly without notification."""
    log.info("signal %d received — kCT shutdown", signum)
    _stop_tunnel(notify=False)
    sys.exit(0)


signal.signal(signal.SIGTERM, _handle_signal)
signal.signal(signal.SIGINT,  _handle_signal)



if PID_FILE.exists():
    try:
        old_pid = int(PID_FILE.read_text().strip())
        os.kill(old_pid, signal.SIGTERM)
        log.info("killed stale cloudflared PID %d", old_pid)
        time.sleep(2)
    except (ProcessLookupError, ValueError, OSError):
        pass
    PID_FILE.unlink(missing_ok=True)



log.info("=== ct_runner v1.2.0 — starting %s ===", TUNNEL_NAME)
_proc = subprocess.Popen([CLOUDFLARED, "tunnel", "run", TUNNEL_NAME])
PID_FILE.write_text(str(_proc.pid))
_write_state("running", 0)
log.info("cloudflared started (PID %d) — auto-shutdown in %ds", _proc.pid, DURATION)



deadline = time.time() + DURATION
while time.time() < deadline:
    if _proc.poll() is not None:
        log.warning("cloudflared exited early (code %d)", _proc.returncode)
        _write_state("warn", _proc.returncode)
        PID_FILE.unlink(missing_ok=True)
        sys.exit(1)
    time.sleep(5)

log.info("1-hour limit reached — auto-shutting down tunnel")
_stop_tunnel(notify=True)
log.info("ct_runner done")
