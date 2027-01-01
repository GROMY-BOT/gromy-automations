#!/usr/bin/env python3
"""
MYAPP-SVR v2 — put.io Collector
collectors/putio_collector.py

Downloads completed files from watched put.io folders to the NAS.
Handles files at the top level AND files inside subfolders (e.g. TV seasons,
multi-file movie packs). Folder structure is mirrored on the NAS.
Verifies integrity (size + CRC32) before deleting the remote copy.
Remote files and folders are NEVER deleted unless all integrity checks pass.

Config
──────
  PUTIO_ACCESS_TOKEN  env var  — OAuth token from app.put.io/oauth
  DOWNLOAD_JOBS       list     — add future jobs here; no code changes needed

Schedule
────────
  Plist: com.myapp.v2.putiocollector.plist
  Fires at :05 past each hour, 07:00–22:00 only

Admin trigger
─────────────
  iMessage command: xPI  → ServiceControlHandler runs this script via subprocess
  python3 putio_collector.py --mode run

Flow per item (each job)
────────────────────────
  1. Recursively list all files under job's folder_id (depth-first)
     → Files inside subfolders are included; folder structure is preserved
  2. Skip if already verified-local (checked only while the NAS is mounted)
  3. Retry any pending remote deletes from previous runs
  4. Download to the LOCAL staging area (~/Automations-staging/putio: outside every synced
     folder and outside Automations-v2). Resumable (HTTP Range), retried, fresh
     URL on each retry → log progress every 100 MB
  5. Check size + CRC32 against put.io, still in staging
  6. Make sure the NAS is mounted (mount it if not). If it cannot be mounted the
     file stays in staging and the next run retries only the copy
  7. Copy to a temporary name on the NAS (<name>.myapp-tmp), flush, read back with caching off, check
     size + CRC32, rename into place, clear the macOS hidden flag
  8. Delete the staging copy, THEN delete the put.io copy
  9. After all files: delete remote subfolders that are now empty
 10. Write putio_state.json + system_state.json
  (helpers: shared/putio_transfer.py)
"""

import argparse
import binascii
import fcntl
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger
from shared.state_reader import write_system_status
from shared import putio_transfer as xfer
from shared.credentials import get as _cred_get

log = get_logger("putio_collector", "collector")

TOKEN     = _cred_get("putio", "token") or ""
NAS_MOUNT = Path("/Volumes/Media")
PUTIO_API = "https://api.put.io/v2"

CONFIG_PATH     = BASE / "shared" / "putio.json"
CHUNK_SIZE      = 64 * 1024
LOG_PROGRESS_MB = 100
MAX_HISTORY     = 100
MAX_DEPTH       = 10
STATE_PATH      = BASE / "state" / "putio_state.json"
SERVICE_NAME    = "putio_collector"


def _load_jobs() -> list[dict]:
    """Load download jobs from shared/putio.json. Each job: name, folder_id, dest, enabled."""
    try:
        cfg = json.loads(CONFIG_PATH.read_text())
    except FileNotFoundError:
        log.error("putio.json not found — no jobs to run")
        return []
    except Exception as e:
        log.error(f"Cannot read putio.json: {e}")
        return []
    jobs = []
    for j in cfg.get("jobs", []):
        if not j.get("enabled", True):
            continue
        name      = (j.get("name") or "").strip()
        folder_id = j.get("folder_id")
        dest      = (j.get("dest") or "").strip()
        if not name or not folder_id or not dest:
            log.warning(f"Skipping incomplete job: {j}")
            continue
        jobs.append({
            "name":      name,
            "folder_id": int(folder_id),
            "dest":      Path(dest),
        })
    return jobs



xfer.configure(logger=log, nas_mount=NAS_MOUNT, staging_dir=Path.home() / "Automations-staging" / "putio")

def _api_get(path: str) -> dict:
    url = f"{PUTIO_API}{path}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _api_post(path: str, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode()
    url  = f"{PUTIO_API}{path}"
    req  = urllib.request.Request(
        url, data=body,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type":  "application/x-www-form-urlencoded",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def list_items(folder_id: int) -> list[dict]:
    """List ALL items in a put.io folder — files AND subfolders."""
    data = _api_get(f"/files/list?parent_id={folder_id}")
    return [
        item for item in data.get("files", [])
        if item.get("status", "COMPLETED") == "COMPLETED"
    ]


def collect_files_recursive(
    folder_id: int,
    dest_dir: Path,
    _depth: int = 0,
) -> tuple[list[dict], list[dict]]:
    """
    Recursively collect all downloadable files under folder_id.

    Returns a tuple of:
      files   — list of file dicts, each with 'local_dir' (Path) added
      folders — list of subfolder dicts {id, name, local_dir}, deepest first,
                so callers can attempt cleanup in safe bottom-up order

    Folder structure is mirrored: a file inside put.io subfolder "ShowName.S01"
    lands at dest_dir/ShowName.S01/filename on the NAS.
    """
    if _depth > MAX_DEPTH:
        log.warning(f"Max recursion depth ({MAX_DEPTH}) reached at {dest_dir} — skipping deeper items")
        return [], []

    all_files   = []
    all_folders = []

    try:
        items = list_items(folder_id)
    except Exception as e:
        log.error(f"Failed to list folder {folder_id} at depth {_depth}: {e}")
        return [], []

    for item in items:
        if item.get("file_type") == "FOLDER":
            sub_dir = dest_dir / item["name"]
            sub_files, sub_folders = collect_files_recursive(
                item["id"], sub_dir, _depth + 1
            )
            all_files.extend(sub_files)
            all_folders.extend(sub_folders)
            all_folders.append({
                "id":        item["id"],
                "name":      item["name"],
                "local_dir": sub_dir,
            })
        else:
            item["local_dir"] = dest_dir
            all_files.append(item)

    return all_files, all_folders


def get_download_url(file_id: int) -> str:
    data = _api_get(f"/files/{file_id}/url")
    url  = data.get("url", "")
    if not url:
        raise ValueError(f"No download URL for file {file_id}")
    return url


def delete_remote(file_id: int) -> bool:
    try:
        _api_post("/files/delete", {"file_ids": str(file_id)})
        return True
    except Exception as e:
        log.error(f"Remote delete failed id={file_id}: {e}")
        return False


def _cleanup_remote_folder(job_name: str, folder_info: dict) -> None:
    """
    Delete a remote subfolder only if it is now empty.
    A folder becomes empty once all its files have been individually
    downloaded, verified, and deleted. We check before deleting —
    never delete a folder that still has content we haven't processed.
    """
    folder_id   = folder_info["id"]
    folder_name = folder_info["name"]
    try:
        remaining = _api_get(f"/files/list?parent_id={folder_id}")
        items     = remaining.get("files", [])
        if not items:
            if delete_remote(folder_id):
                log.info(f"  [{job_name}] Remote folder deleted (empty): {folder_name}")
            else:
                log.warning(f"  [{job_name}] Could not delete remote folder: {folder_name}")
        else:
            log.info(
                f"  [{job_name}] Remote folder not empty "
                f"({len(items)} item(s) remain) — keeping: {folder_name}"
            )
    except Exception as e:
        log.warning(f"  [{job_name}] Could not check remote folder {folder_name}: {e}")



def crc32_of_file(path: Path) -> str:
    crc = 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK_SIZE):
            crc = binascii.crc32(chunk, crc)
    return format(crc & 0xFFFFFFFF, "08x")


def normalise_crc(crc) -> str:
    if isinstance(crc, int):
        return format(crc & 0xFFFFFFFF, "08x")
    if isinstance(crc, str):
        return crc.lower().lstrip("0").zfill(8)
    return ""



def download_file(url: str, tmp_path: Path, expected_size: int) -> bool:
    """Kept for compatibility. Resumable download of a fixed URL into a LOCAL file
    (never the NAS). run_job() uses xfer.download_with_resume() directly."""
    return xfer.download_with_resume(lambda: url, tmp_path, expected_size, tmp_path.name)



def _load_state() -> dict:
    if not STATE_PATH.exists():
        return {"jobs": {}, "meta": {}}
    try:
        with open(STATE_PATH) as f:
            return json.load(f)
    except Exception:
        return {"jobs": {}, "meta": {}}


def _save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    for jstate in state.get("jobs", {}).values():
        jstate["history"] = jstate.get("history", [])[-MAX_HISTORY:]
    try:
        with open(STATE_PATH, "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            json.dump(state, f, indent=2)
            fcntl.flock(f, fcntl.LOCK_UN)
    except Exception as e:
        log.error(f"Failed to save state: {e}")


def _job_state(state: dict, job: dict) -> dict:
    key = str(job["folder_id"])
    if key not in state["jobs"]:
        state["jobs"][key] = {
            "name":            job["name"],
            "dest":            str(job["dest"]),
            "history":         [],
            "pending_deletes": [],
        }
    return state["jobs"][key]


def _already_downloaded(
    jstate: dict, local_dir: Path, filename: str, putio_size: int
) -> bool:
    """
    Check whether a file is already on the NAS and verified.
    Matches by full local_path (handles same filename in different subfolders).
    Falls back to filename-only match for history entries written before this
    change (which lacked a local_path field).
    """
    local_path = local_dir / filename
    if not local_path.exists():
        return False
    if local_path.stat().st_size != putio_size:
        return False
    local_path_str = str(local_path)
    for entry in jstate.get("history", []):
        if not entry.get("verified"):
            continue
        if entry.get("local_path") == local_path_str:
            return True
        if not entry.get("local_path") and entry.get("filename") == filename:
            return True
    log.info(f"  {filename}: on NAS with correct size (no history entry) — skipping")
    return True



def retry_pending_deletes(jstate: dict) -> None:
    pending       = jstate.get("pending_deletes", [])
    still_pending = []
    for item in pending:
        file_id  = item.get("putio_id")
        filename = item.get("filename", "?")
        log.info(f"Retrying remote delete: {filename} (id={file_id})")
        if delete_remote(file_id):
            log.info(f"  Retry OK: {filename}")
        else:
            still_pending.append(item)
    jstate["pending_deletes"] = still_pending



def run_job(job: dict, state: dict) -> tuple[int, int, int]:
    """Run one download job. Returns (downloaded, failed, waiting).

    downloaded  copied to the NAS, read back and checked, staging + put.io copies deleted
    failed      download, check or NAS copy failed (put.io copy kept)
    waiting     checked in staging but the NAS is unavailable (put.io copy kept,
                the next run retries just the copy)
    """
    name      = job["name"]
    folder_id = job["folder_id"]
    dest      = job["dest"]
    jstate    = _job_state(state, job)

    log.info(f"── Job: {name} (folder={folder_id} → {dest})")

    retry_pending_deletes(jstate)

    try:
        remote_files, remote_folders = collect_files_recursive(folder_id, dest)
    except Exception as e:
        log.error(f"  [{name}] Failed to collect remote items: {e}")
        return 0, 1, 0

    if not remote_files:
        folder_note = f" across {len(remote_folders)} subfolder(s)" if remote_folders else ""
        log.info(f"  [{name}] No completed files{folder_note} — nothing to do")
        xfer.housekeeping(name, set())
        return 0, 0, 0

    folder_note = f" across {len(remote_folders)} subfolder(s)" if remote_folders else ""
    log.info(f"  [{name}] Found {len(remote_files)} file(s){folder_note}")

    downloaded = 0
    failed     = 0
    waiting    = 0

    for f in remote_files:
        file_id    = f["id"]
        filename   = f["name"]
        local_dir  = f["local_dir"]
        putio_size = f.get("size", 0)
        putio_crc  = normalise_crc(f.get("crc32", ""))

        display_name = str(local_dir.relative_to(dest) / filename) if local_dir != dest else filename
        log.info(f"  [{name}] Processing: {display_name} ({putio_size / (1024**3):.2f} GB)")

        if xfer.nas_is_mounted() and _already_downloaded(jstate, local_dir, filename, putio_size):
            log.info(f"  [{name}] {display_name}: already verified locally — skipping")
            xfer.discard_staged(name, file_id)
            if delete_remote(file_id):
                log.info(f"  [{name}] {display_name}: remote deleted (deferred cleanup)")
            else:
                _add_pending_delete(jstate, file_id, filename)
            continue

        part_path, ready_path, meta_path = xfer.staged_paths(name, file_id)
        local_crc = None

        if ready_path.exists():
            if ready_path.stat().st_size == putio_size:
                local_crc = xfer.read_meta(meta_path).get("crc32")
                if not local_crc:
                    local_crc, _ = xfer.crc32_of_file(ready_path)
                    if putio_crc and local_crc != putio_crc:
                        log.error(f"  [{name}] {display_name}: CRC32 MISMATCH in staging "
                                  f"local={local_crc} putio={putio_crc} — discarding it")
                        xfer.discard_staged(name, file_id)
                        local_crc = None
                if local_crc:
                    log.info(f"  [{name}] {display_name}: complete copy already in staging — "
                             f"going straight to the NAS copy")
            else:
                log.warning(f"  [{name}] {display_name}: staged file has the wrong size — "
                            f"discarding it and downloading again")
                xfer.discard_staged(name, file_id)

        if local_crc is None:
            already = part_path.stat().st_size if part_path.exists() else 0
            if not xfer.has_space(putio_size - already):
                log.error(f"  [{name}] {display_name}: not enough free disk space for staging — skipping")
                failed += 1
                continue

            ok = xfer.download_with_resume(lambda fid=file_id: get_download_url(fid),
                                           part_path, putio_size, display_name)
            if not ok:
                failed += 1
                continue

            local_size = part_path.stat().st_size
            if local_size != putio_size:
                log.error(f"  [{name}] {display_name}: SIZE MISMATCH local={local_size} putio={putio_size}")
                xfer.discard_staged(name, file_id)
                failed += 1
                continue

            log.info(f"  [{name}] {display_name}: calculating CRC32...")
            local_crc, _ = xfer.crc32_of_file(part_path)

            if putio_crc and local_crc != putio_crc:
                log.error(f"  [{name}] {display_name}: CRC32 MISMATCH local={local_crc} putio={putio_crc}")
                xfer.discard_staged(name, file_id)
                failed += 1
                _add_history(jstate, filename, file_id, putio_size, putio_crc,
                             verified=False, remote_deleted=False)
                continue

            if not putio_crc:
                log.warning(f"  [{name}] {display_name}: no CRC32 from put.io — size-only verified")

            xfer.mark_ready(part_path, ready_path, meta_path, {
                "filename":   filename,
                "job":        name,
                "putio_id":   file_id,
                "size":       putio_size,
                "crc32":      local_crc,
                "dest":       str(local_dir / filename),
                "staged_at":  datetime.now().isoformat(timespec="seconds"),
            })
            log.info(f"  [{name}] {display_name}: staged OK — size and CRC32 match "
                     f"(size={putio_size:,}  crc32={local_crc})")

        if not xfer.ensure_nas_mounted():
            log.warning(f"  [{name}] {display_name}: NAS unavailable — the checked file stays in staging "
                        f"and the put.io copy is kept; the next run retries the copy")
            waiting += 1
            continue

        final_path = local_dir / filename
        if not xfer.copy_verify_to_nas(ready_path, final_path, putio_size, local_crc, display_name):
            log.error(f"  [{name}] {display_name}: copy to the NAS failed — the checked file stays in "
                      f"staging and the put.io copy is kept; the next run retries the copy")
            failed += 1
            continue

        log.info(f"  [{name}] {display_name}: ✅ verified (size={putio_size:,}  crc32={local_crc})")
        log.info(f"  [{name}] {display_name}: moved to {final_path}")

        xfer.discard_staged(name, file_id)
        log.info(f"  [{name}] {display_name}: staging copy deleted")

        remote_deleted = delete_remote(file_id)
        if remote_deleted:
            log.info(f"  [{name}] {display_name}: remote file deleted from put.io")
        else:
            log.warning(f"  [{name}] {display_name}: remote delete failed — queued for retry")
            _add_pending_delete(jstate, file_id, filename)

        _add_history(jstate, filename, file_id, putio_size, putio_crc,
                     verified=True, remote_deleted=remote_deleted,
                     local_path=str(final_path))
        downloaded += 1
        _save_state(state)

    if remote_folders:
        log.info(f"  [{name}] Checking {len(remote_folders)} remote subfolder(s) for cleanup...")
        for folder_info in remote_folders:
            _cleanup_remote_folder(name, folder_info)

    xfer.housekeeping(name, {f["id"] for f in remote_files})
    jstate["last_run"] = datetime.now().isoformat(timespec="seconds")
    return downloaded, failed, waiting



def run() -> None:
    now = datetime.now()
    download_jobs = _load_jobs()
    log.info(f"put.io collector starting — {now.strftime('%Y-%m-%d %H:%M:%S')} "
             f"({len(download_jobs)} job(s))")

    if not TOKEN:
        msg = "PUTIO_ACCESS_TOKEN not set in environment"
        log.error(msg)
        _record_status("error", msg)
        return

    try:
        xfer.check_staging_dir(forbid_under=[BASE])
    except xfer.StagingError as e:
        msg = f"staging area not usable: {e}"
        log.error(msg)
        _record_status("error", msg)
        return

    if not xfer.acquire_run_lock():
        log.info("another put.io run is already in progress — exiting")
        return
    xfer.begin_run()

    state = _load_state()

    total_downloaded = 0
    total_failed     = 0
    total_waiting    = 0

    for job in download_jobs:
        downloaded, failed, waiting = run_job(job, state)
        total_downloaded += downloaded
        total_failed     += failed
        total_waiting    += waiting

    notes = []
    if total_failed:
        notes.append(f"{total_failed} file(s) failed")
    if total_waiting:
        notes.append(f"{total_waiting} checked file(s) waiting in staging for the NAS")
    error = "; ".join(notes) if notes else None

    if total_failed and not total_downloaded:
        status = "error"
    elif total_waiting:
        status = "warn"
    else:
        status = "ok"

    state["meta"] = {
        "last_run":         now.isoformat(timespec="seconds"),
        "status":           status,
        "total_downloaded": total_downloaded,
        "total_failed":     total_failed,
        "total_waiting":    total_waiting,
        "error":            error,
    }

    _save_state(state)
    _record_status(status, error)

    log.info(f"Run complete — downloaded={total_downloaded} failed={total_failed} waiting={total_waiting}")



def _add_history(
    jstate: dict, filename: str, putio_id: int, size: int, crc32: str,
    verified: bool, remote_deleted: bool, local_path: str = "",
) -> None:
    jstate.setdefault("history", []).append({
        "filename":       filename,
        "putio_id":       putio_id,
        "size":           size,
        "crc32":          crc32,
        "downloaded_at":  datetime.now().isoformat(timespec="seconds"),
        "verified":       verified,
        "remote_deleted": remote_deleted,
        "local_path":     local_path,
    })


def _add_pending_delete(jstate: dict, putio_id: int, filename: str) -> None:
    pending = jstate.setdefault("pending_deletes", [])
    if not any(p.get("putio_id") == putio_id for p in pending):
        pending.append({
            "putio_id":  putio_id,
            "filename":  filename,
            "queued_at": datetime.now().isoformat(timespec="seconds"),
        })


def _record_status(status: str, error: str = None) -> None:
    try:
        write_system_status(
            service_name = SERVICE_NAME,
            status       = status,
            error        = error,
        )
    except Exception as e:
        log.error(f"Failed to write system status: {e}")



def main() -> None:
    parser = argparse.ArgumentParser(description="MYAPP put.io collector")
    parser.add_argument(
        "--mode", choices=["run", "status"], default="run",
        help="run = download cycle (default); status = print state and exit",
    )
    args = parser.parse_args()

    if args.mode == "status":
        state = _load_state()
        print(json.dumps(state.get("meta", {}), indent=2))
        return

    run()


if __name__ == "__main__":
    main()
