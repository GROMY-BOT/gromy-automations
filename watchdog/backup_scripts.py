#!/usr/bin/env python3
from __future__ import annotations
"""
MYAPP-SVR v2 — Backup Scripts
watchdog/backup_scripts.py

Two backup jobs in one script, selected by --mode flag:

  --mode daily   (12:10 every day)
    • Mount Backup-share NAS share (3 attempts, quiet exit on failure)
    • rsync -a ~/Automations-v2/ ->
        /Volumes/Backup-share/MYAPP-SVR/YYYYMMDD/Automations-v2/
      Excludes: __pycache__/ *.pyc venv/ logs/ .DS_Store
    • rsync -a ~/.cloudflared/ ->
        /Volumes/Backup-share/MYAPP-SVR/YYYYMMDD/cloudflared/
    • Copy plists -> .../YYYYMMDD/plists/
    • Copy /Library/LaunchDaemons/com.myapp.v2.telemetry.plist ->
        .../YYYYMMDD/daemons/
    • Delete daily backups older than 60 days

  --mode weekly  (Sunday 15:00)
    • Create MYAPP_backup_YYYYMMDD.zip in ~/Library/Mobile Documents/com~apple~CloudDocs/Documents/Backups/
      Zip structure (root = ~/):
        Automations-v2/...   (same excludes as daily)
        plists/...           (all com.myapp.v2.*.plist files)
        cloudflared/...      (~/.cloudflared/ tunnel credentials + config)
        daemons/...          (/Library/LaunchDaemons/com.myapp.v2.telemetry.plist)
      Restore: unzip MYAPP_backup_YYYYMMDD.zip -d ~/
               then launchctl load each plist from ~/plists/ into ~/Library/LaunchAgents/
    • Delete weekly zips older than 28 days (4 weeks)

  --mode scrub   (1st of month — called by weekly mode automatically)
    • Delete logs/requests/ JSONL files older than 30 days
    • Clear state/subscription_requests.json
    • Clear state/unknown_senders.json

Recovery
--------
  Single file (NAS daily):
    browse NAS to YYYYMMDD/Automations-v2/{path} and copy back
  Full restore (NAS daily):
    rsync -a NAS:MYAPP-SVR/YYYYMMDD/Automations-v2/ ~/Automations-v2/
    rsync -a NAS:MYAPP-SVR/YYYYMMDD/cloudflared/ ~/.cloudflared/
    copy YYYYMMDD/plists/*.plist -> ~/Library/LaunchAgents/ and launchctl load each
    sudo cp YYYYMMDD/daemons/com.myapp.v2.telemetry.plist /Library/LaunchDaemons/
    sudo launchctl bootstrap system /Library/LaunchDaemons/com.myapp.v2.telemetry.plist
  Full restore (iCloud weekly):
    unzip MYAPP_backup_YYYYMMDD.zip -d ~/
    copy ~/plists/*.plist -> ~/Library/LaunchAgents/ and launchctl load each
    sudo cp ~/daemons/com.myapp.v2.telemetry.plist /Library/LaunchDaemons/
    sudo launchctl bootstrap system /Library/LaunchDaemons/com.myapp.v2.telemetry.plist

Plists
------
  com.myapp.v2.backup.daily.plist   -- daily at 12:10
  com.myapp.v2.backup.weekly.plist  -- Sunday at 15:00
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger
from shared.state_reader  import write_system_status

log = get_logger("backup_scripts", "watchdog")

NAS_HOST           = "192.0.2.77"
NAS_USER           = "myapp"
NAS_SHARE          = "Backup-share"
NAS_MOUNT          = Path("/Volumes/Backup-share")
NAS_DEST           = NAS_MOUNT / "MYAPP-SVR"
NAS_RETENTION_DAYS = 60
NAS_MOUNT_ATTEMPTS = 3
NAS_MOUNT_WAIT     = 10

ICLOUD_DEST           = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/Documents/Backups"
ICLOUD_RETENTION_DAYS = 28

SCRUB_REQUESTS_DAYS = 30
SERVICE_NAME        = "backup_scripts"
SENTINEL_FILE       = BASE / "state" / ".backup_ok"

PLIST_SOURCE = Path.home() / "Library" / "LaunchAgents"
PLIST_GLOB   = "com.myapp.v2.*.plist"

CLOUDFLARED_SOURCE = Path.home() / ".cloudflared"
DAEMON_PLIST       = Path("/Library/LaunchDaemons/com.myapp.v2.telemetry.plist")

RSYNC_EXCLUDES = [
    "--exclude=__pycache__/",
    "--exclude=*.pyc",
    "--exclude=venv/",
    "--exclude=logs/",
    "--exclude=.DS_Store",
    "--exclude=.git/",
    "--exclude=backups/",
    "--exclude=node_modules/",
    "--exclude=/attachments/",
    "--exclude=/family_files/",
    "--exclude=/transcriber/data/clips/",
]

ZIP_EXCLUDE_DIRS  = {"__pycache__", "venv", "logs", ".git", "backups", "node_modules", "attachments", "family_files"}
ZIP_EXCLUDE_NAMES = {".DS_Store"}
ZIP_EXCLUDE_PATHS: set = set()
ZIP_EXCLUDE_EXTS  = {".pyc"}



def _rsync_backup(src: Path, dst: Path) -> tuple[bool, int]:
    """Mirror src directory tree into dst using rsync -a.
    Returns (success, files_transferred)."""
    rsync_check = subprocess.run(["which", "rsync"], capture_output=True)
    if rsync_check.returncode != 0:
        log.error("rsync not found — cannot perform directory-mirrored backup")
        return False, 0

    dst.mkdir(parents=True, exist_ok=True)

    cmd = ["rsync", "-a", "--stats"] + RSYNC_EXCLUDES + [
        str(src) + "/",
        str(dst) + "/",
    ]

    log.info(f"rsync: {src}/ -> {dst}/")
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        log.error(f"rsync failed (rc={result.returncode}): {result.stderr.strip()}")
        return False, 0

    transferred = 0
    for line in result.stdout.splitlines():
        if "Number of files transferred:" in line:
            try:
                transferred = int(line.split(":")[1].strip().replace(",", ""))
            except (ValueError, IndexError):
                pass

    log.info(f"rsync complete — {transferred} file(s) transferred")
    return True, transferred


def _copy_plists(dest_dir: Path) -> int:
    """Copy launchd plists into dest_dir/plists/ (LaunchAgents) and
    dest_dir/daemons/ (LaunchDaemons — TL only)."""
    plist_dest = dest_dir / "plists"
    plist_dest.mkdir(parents=True, exist_ok=True)
    copied = 0
    for f in sorted(PLIST_SOURCE.glob(PLIST_GLOB)):
        try:
            shutil.copy2(f, plist_dest / f.name)
            copied += 1
        except Exception as e:
            log.error(f"Failed to copy plist {f.name}: {e}")
    if copied:
        log.info(f"Copied {copied} plist(s) to {plist_dest}")

    if DAEMON_PLIST.exists():
        daemon_dest = dest_dir / "daemons"
        daemon_dest.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(DAEMON_PLIST, daemon_dest / DAEMON_PLIST.name)
            log.info(f"Copied daemon plist {DAEMON_PLIST.name} to {daemon_dest}")
            copied += 1
        except Exception as e:
            log.error(f"Failed to copy daemon plist {DAEMON_PLIST.name}: {e}")
    else:
        log.warning(f"Daemon plist not found, skipping: {DAEMON_PLIST}")

    return copied



def _zip_backup(
    src: Path,
    zip_path: Path,
    extra_dirs: list[tuple[Path, str]] | None = None,
    extra_files: list[tuple[Path, str]] | None = None,
) -> tuple[bool, int]:
    """Create a zip of src (as Automations-v2/...) plus plists (as plists/...).
    extra_dirs : list of (dir_path, arcname_prefix) — additional directory trees.
    extra_files: list of (file_path, arcname) — additional individual files.
    Unzip with `unzip {zip} -d ~/` to restore to the correct locations.
    Writes to a .tmp file first; renames atomically on success.
    Returns (success, files_added)."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = zip_path.with_suffix(".tmp")
    try:
        added = 0
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for path in sorted(src.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(src)
                if any(part in ZIP_EXCLUDE_DIRS for part in rel.parts):
                    continue
                if any(tuple(rel.parts[:len(pre)]) == pre for pre in ZIP_EXCLUDE_PATHS):
                    continue
                if path.name in ZIP_EXCLUDE_NAMES:
                    continue
                if path.suffix in ZIP_EXCLUDE_EXTS:
                    continue
                arcname = Path(src.name) / rel
                zf.write(path, arcname)
                added += 1
            for f in sorted(PLIST_SOURCE.glob(PLIST_GLOB)):
                try:
                    zf.write(f, f"plists/{f.name}")
                    added += 1
                except Exception as e:
                    log.error(f"Failed to add plist {f.name} to zip: {e}")
            for dir_path, arcname_prefix in (extra_dirs or []):
                for path in sorted(dir_path.rglob("*")):
                    if not path.is_file():
                        continue
                    rel = path.relative_to(dir_path)
                    arcname = str(Path(arcname_prefix) / rel)
                    try:
                        zf.write(path, arcname)
                        added += 1
                    except Exception as e:
                        log.error(f"Failed to add {path} to zip: {e}")
            for file_path, arcname in (extra_files or []):
                if file_path.exists():
                    try:
                        zf.write(file_path, arcname)
                        added += 1
                    except Exception as e:
                        log.error(f"Failed to add {file_path} to zip: {e}")
                else:
                    log.warning(f"Extra file not found, skipping: {file_path}")
        tmp.rename(zip_path)
        size_mb = zip_path.stat().st_size / (1024 * 1024)
        log.info(f"Zip backup: {added} file(s), {size_mb:.1f} MB -> {zip_path.name}")
        return True, added
    except Exception as e:
        log.error(f"Zip backup failed: {e}")
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        return False, 0


def _purge_old_zips(root: Path, retention_days: int) -> None:
    """Delete MYAPP_backup_YYYYMMDD.zip files older than retention_days."""
    if not root.exists():
        return
    cutoff  = datetime.now() - timedelta(days=retention_days)
    removed = 0
    for f in sorted(root.glob("MYAPP_backup_????????.zip")):
        try:
            file_date = datetime.strptime(f.stem.split("_")[-1], "%Y%m%d")
            if file_date < cutoff:
                f.unlink()
                removed += 1
                log.debug(f"Purged old zip: {f.name}")
        except (ValueError, OSError):
            continue
    if removed:
        log.info(f"Purged {removed} old zip backup(s) from {root}")



def _is_mounted() -> bool:
    result = subprocess.run(["/sbin/mount"], capture_output=True, text=True)
    return str(NAS_MOUNT) in result.stdout


def _attempt_mount() -> bool:
    """Try to mount Backup-share up to NAS_MOUNT_ATTEMPTS times."""
    smb = f"smb://{NAS_USER}@{NAS_HOST}/{NAS_SHARE}"
    for attempt in range(1, NAS_MOUNT_ATTEMPTS + 1):
        log.info(f"Mount attempt {attempt}/{NAS_MOUNT_ATTEMPTS}: {smb}")
        result = subprocess.run(
            ["osascript", "-e", f'mount volume "{smb}"'],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode == 0 or _is_mounted():
            log.info("Backup-share mounted successfully")
            return True
        log.warning(f"Mount attempt {attempt} failed: {result.stderr.strip()}")
        if attempt < NAS_MOUNT_ATTEMPTS:
            time.sleep(NAS_MOUNT_WAIT)
    log.error(f"All {NAS_MOUNT_ATTEMPTS} mount attempts failed — aborting daily backup")
    return False



def _purge_old_backups(root: Path, retention_days: int) -> None:
    """Delete dated backup subdirectories older than retention_days."""
    if not root.exists():
        return
    cutoff  = datetime.now() - timedelta(days=retention_days)
    removed = 0
    for d in sorted(root.iterdir()):
        if not d.is_dir():
            continue
        try:
            dir_date = datetime.strptime(d.name, "%Y%m%d")
            if dir_date < cutoff:
                shutil.rmtree(d)
                removed += 1
                log.debug(f"Purged old backup: {d.name}")
        except ValueError:
            continue
    if removed:
        log.info(f"Purged {removed} old backup(s) from {root}")



def _monthly_scrub() -> None:
    """Run on 1st of month — clears stale log and state files."""
    if datetime.now().day != 1:
        return

    log.info("Monthly scrub running (1st of month)")

    requests_dir = BASE / "logs" / "requests"
    if requests_dir.exists():
        cutoff  = datetime.now() - timedelta(days=SCRUB_REQUESTS_DAYS)
        removed = 0
        for f in requests_dir.glob("*.jsonl"):
            try:
                file_date = datetime.strptime(f.stem, "%Y-%m-%d")
                if file_date < cutoff:
                    f.unlink()
                    removed += 1
            except ValueError:
                continue
        log.info(f"Scrubbed {removed} request log file(s)")

    sub_req = BASE / "state" / "subscription_requests.json"
    if sub_req.exists():
        sub_req.write_text(json.dumps({"requests": []}, indent=2))
        log.info("Cleared subscription_requests.json")

    unknown = BASE / "state" / "unknown_senders.json"
    if unknown.exists():
        unknown.write_text(json.dumps({"senders": {}}, indent=2))
        log.info("Cleared unknown_senders.json")




def _write_sentinel() -> None:
    """Write .backup_ok sentinel after successful backup run.
    REC-06: myapp_watchdog checks mtime; alerts if mtime > 25h."""
    try:
        SENTINEL_FILE.parent.mkdir(parents=True, exist_ok=True)
        SENTINEL_FILE.write_text(
            datetime.now().isoformat(timespec="seconds")
        )
        log.debug("Sentinel updated: %s", SENTINEL_FILE)
    except Exception as exc:
        log.warning("Failed to write backup sentinel: %s", exc)


def mode_daily() -> None:
    """Daily 12:10 — rsync mirror to NAS Backup-share share."""
    log.info("=== Backup — daily (NAS) ===")

    if not _is_mounted():
        if not _attempt_mount():
            write_system_status(
                service_name=SERVICE_NAME,
                status="error",
                error="Daily backup failed — Backup-share could not be mounted",
            )
            return

    today    = datetime.now().strftime("%Y%m%d")
    dest_dir = NAS_DEST / today

    ok, transferred = _rsync_backup(BASE, dest_dir / "Automations-v2")
    if not ok:
        write_system_status(
            service_name=SERVICE_NAME,
            status="error",
            error="Daily backup failed — rsync error (see log)",
        )
        return

    cf_ok, cf_transferred = _rsync_backup(CLOUDFLARED_SOURCE, dest_dir / "cloudflared")
    if not cf_ok:
        log.warning("cloudflared rsync failed — main backup succeeded, continuing")

    plist_count = _copy_plists(dest_dir)
    _purge_old_backups(NAS_DEST, NAS_RETENTION_DAYS)

    write_system_status(service_name=SERVICE_NAME, status="ok", error=None)
    log.info(
        f"Daily backup complete — {transferred} file(s) synced, "
        f"{cf_transferred} cloudflared file(s), "
        f"{plist_count} plist(s) -> {dest_dir}"
    )
    _write_sentinel()


def mode_weekly() -> None:
    """Sunday 15:00 — zip backup to iCloud Documents."""
    log.info("=== Backup — weekly (iCloud, zip) ===")

    if not ICLOUD_DEST.parent.exists():
        log.error(f"iCloud Documents path not accessible: {ICLOUD_DEST.parent}")
        write_system_status(
            service_name=SERVICE_NAME,
            status="error",
            error="Weekly backup failed — iCloud Documents path not accessible",
        )
        return

    ICLOUD_DEST.mkdir(parents=True, exist_ok=True)
    today    = datetime.now().strftime("%Y%m%d")
    zip_path = ICLOUD_DEST / f"MYAPP_backup_{today}.zip"

    ok, added = _zip_backup(
        BASE,
        zip_path,
        extra_dirs=[(CLOUDFLARED_SOURCE, "cloudflared")],
        extra_files=[(DAEMON_PLIST, f"daemons/{DAEMON_PLIST.name}")],
    )
    if not ok:
        write_system_status(
            service_name=SERVICE_NAME,
            status="error",
            error="Weekly backup failed — zip error (see log)",
        )
        return

    _purge_old_zips(ICLOUD_DEST, ICLOUD_RETENTION_DAYS)
    _monthly_scrub()

    write_system_status(service_name=SERVICE_NAME, status="ok", error=None)
    log.info(
        f"Weekly backup complete — {added} file(s) -> {zip_path.name}"
    )
    _write_sentinel()


def mode_scrub() -> None:
    """Manual scrub trigger."""
    log.info("=== Backup — manual scrub ===")

    requests_dir = BASE / "logs" / "requests"
    if requests_dir.exists():
        cutoff  = datetime.now() - timedelta(days=SCRUB_REQUESTS_DAYS)
        removed = 0
        for f in requests_dir.glob("*.jsonl"):
            try:
                file_date = datetime.strptime(f.stem, "%Y-%m-%d")
                if file_date < cutoff:
                    f.unlink()
                    removed += 1
            except ValueError:
                continue
        log.info(f"Scrubbed {removed} request log file(s)")

    sub_req = BASE / "state" / "subscription_requests.json"
    if sub_req.exists():
        sub_req.write_text(json.dumps({"requests": []}, indent=2))
        log.info("Cleared subscription_requests.json")

    unknown = BASE / "state" / "unknown_senders.json"
    if unknown.exists():
        unknown.write_text(json.dumps({"senders": {}}, indent=2))
        log.info("Cleared unknown_senders.json")

    log.info("Manual scrub complete")



def main() -> None:
    parser = argparse.ArgumentParser(description="MYAPP backup scripts")
    parser.add_argument(
        "--mode",
        choices=["daily", "weekly", "scrub"],
        required=True,
        help="daily = NAS rsync mirror; weekly = iCloud zip; scrub = manual scrub",
    )
    args = parser.parse_args()

    try:
        if args.mode == "daily":
            mode_daily()
        elif args.mode == "weekly":
            mode_weekly()
        elif args.mode == "scrub":
            mode_scrub()
    except Exception as e:
        log.error(f"Backup failed: {e}", exc_info=True)
        write_system_status(service_name=SERVICE_NAME, status="error", error=str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
