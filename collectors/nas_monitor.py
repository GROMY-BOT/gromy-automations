#!/usr/bin/env python3
"""
nas_monitor.py  —  MYAPP-SVR v2 NAS Monitor
─────────────────────────────────────────────
"""

import json
import os
import tempfile
import subprocess
import sys
from datetime import datetime, date
from pathlib import Path


BASE_DIR   = Path.home() / "Automations-v2"
STATE_DIR  = BASE_DIR / "state"
STATE_FILE = STATE_DIR / "nas_state.json"
SYSTEM_FILE = STATE_DIR / "system_state.json"


sys.path.insert(0, str(BASE_DIR))
from shared.myapp_logger import get_logger
from shared.state_reader import write_system_status
from shared.announcements import check_announced, register_pending

log = get_logger("nas", "collector")


NAS_HOST = "192.0.2.77"
NAS_USER = "myapp"

MOUNTS = [
    {
        "name":        "Media",
        "mount_point": "/Volumes/Media",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/Media",
    },
    {
        "name":        "Backup",
        "mount_point": "/Volumes/Backup",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/Backup",
    },
    {
        "name":        "music",
        "mount_point": "/Volumes/music",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/music",
    },
    {
        "name":        "Video",
        "mount_point": "/Volumes/Video",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/Video",
    },
    {
        "name":        "PN",
        "mount_point": "/Volumes/Share2",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/PN",
    },
    {
        "name":        "Backup-share",
        "mount_point": "/Volumes/Backup-share",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/Backup-share",
    },
    {
        "name":        "CloudDrive",
        "mount_point": "/Volumes/CloudDrive",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/CloudDrive",
    },
    {
        "name":        "Share1",
        "mount_point": "/Volumes/Share1",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/Share1",
    },
    {
        "name":        "Child1",
        "mount_point": "/Volumes/Child1",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/Child1",
    },
    {
        "name":        "SIM",
        "mount_point": "/Volumes/Share3",
        "smb_share":   f"smb://{NAS_USER}@{NAS_HOST}/SIM",
    },
]

FAIL_THRESHOLD = 2




def _atomic_write_json(path: Path, data: dict) -> None:
    """Write JSON atomically: mkstemp → fchmod 600 → write → fsync → os.replace → dir-fsync."""
    import os, tempfile, json as _json
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            _json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, str(path))
        dfd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_state() -> dict:
    """Load previous nas_state.json, or return clean default."""
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception as e:
            log.warning(f"Could not read nas_state.json: {e}")
    return {
        "meta": {},
        "mounts": [
            {
                "name":                 m["name"],
                "mount_point":          m["mount_point"],
                "smb_share":            m["smb_share"],
                "is_mounted":           False,
                "last_mounted":         None,
                "last_unmounted":       None,
                "fail_count":           0,
                "alerted_date":         None,
                "last_remount_attempt": None,
                "last_remount_success": None,
                "tags":                 ["nas"],
            }
            for m in MOUNTS
        ]
    }


def save_state(mounts: list, overall_status: str, error: str = None):
    """Write nas_state.json in v2 schema."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state = {
        "meta": {
            "service":      "nas_monitor",
            "version":      "2.0",
            "last_updated": datetime.now().isoformat(timespec="seconds"),
            "status":       overall_status,
            "error":        error,
        },
        "mounts": mounts,
    }
    _atomic_write_json(STATE_FILE, state)



def check_mounted(mount_point: str) -> bool:
    """Return True if mount_point appears in mount output."""
    result = subprocess.run(["/sbin/mount"], capture_output=True, text=True)
    return mount_point in result.stdout


def attempt_remount(mount_name: str, smb_share: str, mount_point: str) -> bool:
    """Attempt to mount the SMB share via osascript. Returns True on success."""
    script = f'mount volume "{smb_share}"'
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode == 0:
            log.info(f"{mount_name}: remounted successfully")
            return True
        log.error(f"{mount_name}: remount failed — {result.stderr.strip()}")
        return False
    except subprocess.TimeoutExpired:
        log.error(f"{mount_name}: remount timed out")
        return False



def main():
    log.info("=== NAS Monitor ===")

    prev_state = load_state()
    today_str  = str(date.today())
    now_str    = datetime.now().isoformat(timespec="seconds")

    prev_mounts = {
        m["name"]: m for m in prev_state.get("mounts", [])
    }

    current_mounts = []
    any_error      = False

    for cfg in MOUNTS:
        name        = cfg["name"]
        mount_point = cfg["mount_point"]
        smb_share   = cfg["smb_share"]

        prev = prev_mounts.get(name, {
            "is_mounted": False, "last_mounted": None, "last_unmounted": None,
            "fail_count": 0, "alerted_date": None,
            "last_remount_attempt": None, "last_remount_success": None,
        })

        mounted = check_mounted(mount_point)

        if mounted:
            log.info(f"{name}: mounted ✓")
            current_mounts.append({
                "name":                 name,
                "mount_point":          mount_point,
                "smb_share":            smb_share,
                "is_mounted":           True,
                "last_mounted":         now_str if not prev.get("is_mounted") else prev.get("last_mounted"),
                "last_unmounted":       prev.get("last_unmounted"),
                "fail_count":           0,
                "alerted_date":         prev.get("alerted_date"),
                "last_remount_attempt": prev.get("last_remount_attempt"),
                "last_remount_success": prev.get("last_remount_success"),
                "tags":                 ["nas"],
            })
            continue

        log.warning(f"{name}: not mounted — attempting remount")
        success = attempt_remount(name, smb_share, mount_point)
        now_str_attempt = datetime.now().isoformat(timespec="seconds")

        if success:
            current_mounts.append({
                "name":                 name,
                "mount_point":          mount_point,
                "smb_share":            smb_share,
                "is_mounted":           True,
                "last_mounted":         now_str_attempt,
                "last_unmounted":       prev.get("last_unmounted", now_str),
                "fail_count":           0,
                "alerted_date":         prev.get("alerted_date"),
                "last_remount_attempt": now_str_attempt,
                "last_remount_success": now_str_attempt,
                "tags":                 ["nas"],
            })
            continue

        fail_count = prev.get("fail_count", 0) + 1
        any_error  = True
        log.warning(f"{name}: remount failed — fail count: {fail_count}")

        alerted_date = prev.get("alerted_date")
        if fail_count >= FAIL_THRESHOLD:
            key = f"nas|mount_failure|{name.lower().replace(' ', '-')}|{today_str}"
            if not check_announced(key):
                register_pending(
                    key=key,
                    type_="mount_failure",
                    source="nas_monitor",
                    tags=["admin", "alert"],
                    payload={
                        "mount":      name,
                        "fail_count": fail_count,
                        "smb_share":  smb_share,
                    }
                )
                alerted_date = today_str

        current_mounts.append({
            "name":                 name,
            "mount_point":          mount_point,
            "smb_share":            smb_share,
            "is_mounted":           False,
            "last_mounted":         prev.get("last_mounted"),
            "last_unmounted":       prev.get("last_unmounted") or now_str,
            "fail_count":           fail_count,
            "alerted_date":         alerted_date,
            "last_remount_attempt": now_str_attempt,
            "last_remount_success": prev.get("last_remount_success"),
            "tags":                 ["nas"],
        })

    mounted_count  = sum(1 for m in current_mounts if m["is_mounted"])
    unmounted      = [m["name"] for m in current_mounts if not m["is_mounted"]]
    overall_status = "error" if any_error else "ok"

    log.info(f"NAS check complete — {mounted_count}/{len(MOUNTS)} mounted"
             + (f" — offline: {', '.join(unmounted)}" if unmounted else ""))

    save_state(current_mounts, overall_status)
    write_system_status(
        "nas_monitor",
        overall_status,
        f"Unmounted: {', '.join(unmounted)}" if unmounted else None
    )

    log.info("NAS monitor complete")


if __name__ == "__main__":
    main()
