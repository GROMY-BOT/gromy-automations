#!/usr/bin/env python3
"""
plex_collector.py  —  MYAPP-SVR v2 Plex Collector
──────────────────────────────────────────────────
Layer 1 — Collector only.
Triggered by iMessage commands via the orchestrator:
  --mode scan  : start Plex if needed → mount drives → trigger library scan
  --mode start : start Plex if not already running

Does NOT send iMessages directly.
Mount failure alerts written to announcements_sent.json via shared/announcements.py.
Scan aborts if any required mount fails — no partial scans.
Operation results written to plex_state.json.

Location: ~/Automations-v2/collectors/plex_collector.py

DOCS:      ~/Automations-v2/docs/MYAPP-SYSTEM.md  →  [plex_collector]
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
from datetime import datetime, date
from pathlib import Path


BASE_DIR   = Path.home() / "Automations-v2"
STATE_DIR  = BASE_DIR / "state"
STATE_FILE = STATE_DIR / "plex_state.json"


sys.path.insert(0, str(BASE_DIR))
from shared.myapp_logger import get_logger
from shared.state_reader import write_system_status
from shared.announcements import check_announced, register_pending
from shared.credentials import get as _cred_get

log = get_logger("plex", "collector")


PLEX_TOKEN = _cred_get("plex", "token")
if not PLEX_TOKEN:
    raise RuntimeError("plex.token not found in shared/credentials.json")
PLEX_URL        = "http://127.0.0.1:32400"
PLEX_APP        = "Plex Media Server"
PLEX_START_WAIT = 20

PLEX_SECTIONS = {
    "1": "TV Series",
    "2": "Kids TV",
    "4": "Kids Movies",
    "7": "Movies",
}


NAS_HOST = "192.0.2.77"
NAS_USER = "myapp"

REQUIRED_MOUNTS = [
    {
        "name":        "Media",
        "mount_point": "/Volumes/Media",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/Media",
    },
    {
        "name":        "Video",
        "mount_point": "/Volumes/Video",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/Video",
    },
]


def is_plex_running() -> bool:
    """Check if Plex Media Server process is running."""
    result = subprocess.run(
        ["pgrep", "-x", "Plex Media Server"],
        capture_output=True, text=True
    )
    return result.returncode == 0


def start_plex() -> bool:
    """Start Plex Media Server app and wait for it to initialise."""
    log.info(f"Plex: starting {PLEX_APP}…")
    subprocess.run(["/usr/bin/open", "-a", PLEX_APP])
    log.info(f"Plex: waiting {PLEX_START_WAIT}s for initialisation…")
    time.sleep(PLEX_START_WAIT)
    if is_plex_running():
        log.info("Plex: started successfully")
        return True
    log.error("Plex: process not found after waiting — start may have failed")
    return False


def is_api_ready() -> bool:
    """Check if Plex API is responding."""
    try:
        url = f"{PLEX_URL}/identity?X-Plex-Token={PLEX_TOKEN}"
        urllib.request.urlopen(url, timeout=5)
        return True
    except Exception:
        return False


def check_mounted(mount_point: str) -> bool:
    """Check if a mount point is currently active."""
    result = subprocess.run(["/sbin/mount"], capture_output=True, text=True)
    return mount_point in result.stdout


def attempt_mount(name: str, smb_share: str, mount_point: str) -> bool:
    """
    Attempt to mount an SMB share via osascript.
    Uses macOS keychain for credentials — no password stored here.
    """
    script = f'mount volume "{smb_share}"'
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode == 0:
            log.info(f"{name}: mounted successfully")
            return True
        log.error(f"{name}: mount failed — {result.stderr.strip()}")
        return False
    except subprocess.TimeoutExpired:
        log.error(f"{name}: mount timed out after 30s")
        return False


def trigger_scan() -> bool:
    """Trigger a library refresh scan for all configured Plex sections."""
    all_ok = True
    for section_id, section_name in PLEX_SECTIONS.items():
        url = f"{PLEX_URL}/library/sections/{section_id}/refresh?X-Plex-Token={PLEX_TOKEN}"
        try:
            urllib.request.urlopen(url, timeout=10)
            log.info(f"  Scan triggered: {section_name}")
        except Exception as e:
            log.error(f"  Scan failed — {section_name}: {e}")
            all_ok = False
    return all_ok


def write_plex_state(result: dict):
    """Write operation result to plex_state.json."""
    state = {
        "meta": {
            "service":      "plex_collector",
            "version":      "2.0",
            "last_updated": datetime.now().isoformat(timespec="seconds"),
            "status":       "ok",
            "operation":    result.get("operation", "scan"),
        },
        "plex_was_running": result.get("plex_was_running", True),
        "plex_started":     result.get("plex_started", False),
        "plex_running":     result.get("plex_running", True),
        "mounts":           result.get("mounts", {}),
        "scan_triggered":   result.get("scan_triggered", False),
        "aborted":          result.get("aborted", False),
        "abort_reason":     result.get("abort_reason", None),
    }
    payload = json.dumps(state, indent=2).encode()
    fd, tmp = tempfile.mkstemp(dir=STATE_FILE.parent)
    try:
        os.fchmod(fd, 0o644)
        os.write(fd, payload)
        os.fsync(fd)
        os.close(fd)
        os.replace(tmp, STATE_FILE)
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
    log.info(
        f"plex_state.json written — "
        f"plex_running={state['plex_running']}, "
        f"scan_triggered={state['scan_triggered']}"
        + (f", aborted={state['abort_reason']}" if state["aborted"] else "")
    )


def mode_start() -> dict:
    """Start Plex if not already running. Reports current state."""
    log.info("=== Plex Collector — mode: start ===")

    was_running = is_plex_running()
    started = False

    if was_running:
        log.info("Plex: already running — nothing to do")
    else:
        started = start_plex()

    return {
        "operation":        "start",
        "plex_was_running": was_running,
        "plex_started":     started,
        "plex_running":     was_running or started,
        "mounts":           {},
        "scan_triggered":   False,
    }


def mode_scan() -> dict:
    """
    Full scan chain:
    1. Ensure Plex is running (start if needed)
    2. Check and mount Media and Video
       → abort if any mount fails (alert queued via announcements.py)
    3. Trigger Plex library scan for all sections
    """
    log.info("=== Plex Collector — mode: scan ===")

    was_running = is_plex_running()
    started = False
    if not was_running:
        started = start_plex()
    else:
        log.info("Plex: already running")

    mount_results = {}
    for m in REQUIRED_MOUNTS:
        was_mounted = check_mounted(m["mount_point"])
        mounted = was_mounted
        if not was_mounted:
            log.info(f"{m['name']}: not mounted — attempting mount…")
            mounted = attempt_mount(m["name"], m["smb_share"], m["mount_point"])
            if not mounted:
                key = f"plex|mount_failure|{m['name'].lower().replace(' ', '-')}|{date.today()}"
                if not check_announced(key):
                    register_pending(
                        key=key,
                        type_="mount_failure",
                        source="plex_collector",
                        tags=["admin", "alert"],
                        payload={
                            "mount":     m["name"],
                            "smb_share": m["smb_share"],
                        },
                    )
        mount_results[m["name"]] = {
            "was_mounted": was_mounted,
            "mounted":     mounted,
        }

    failed_mounts = [name for name, r in mount_results.items() if not r["mounted"]]
    if failed_mounts:
        reason = f"Mount failed: {', '.join(failed_mounts)}"
        log.error(f"Aborting scan — {reason}")
        return {
            "operation":        "scan",
            "plex_was_running": was_running,
            "plex_started":     started,
            "plex_running":     was_running or started,
            "mounts":           mount_results,
            "scan_triggered":   False,
            "aborted":          True,
            "abort_reason":     reason,
        }

    log.info("Plex: triggering library scan…")
    scan_ok = trigger_scan()

    return {
        "operation":        "scan",
        "plex_was_running": was_running,
        "plex_started":     started,
        "plex_running":     was_running or started,
        "mounts":           mount_results,
        "scan_triggered":   scan_ok,
        "aborted":          False,
        "abort_reason":     None,
    }


def main():
    parser = argparse.ArgumentParser(description="MYAPP-SVR v2 Plex Collector")
    parser.add_argument(
        "--mode",
        choices=["scan", "start"],
        default="scan",
        help="scan: full chain (start → mount → scan); start: start Plex only",
    )
    args = parser.parse_args()

    try:
        if args.mode == "start":
            result = mode_start()
        else:
            result = mode_scan()

        write_plex_state(result)
        write_system_status("plex_collector", "ok")
        log.info("Done.")
        log.info("=" * 60)

    except Exception as e:
        log.error(f"Plex collector failed: {e}")
        import traceback; traceback.print_exc()
        write_system_status("plex_collector", "error", str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
