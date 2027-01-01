#!/usr/bin/env python3
"""
MYAPP-SVR v2 — put.io transfer helpers
shared/putio_transfer.py

Used by collectors/putio_collector.py. Everything that touches the local staging
area or the NAS share lives here so it can be tested on its own.

Why this exists (3 Oct 2026)
────────────────────────────
Large files failed with "[Errno 9] Bad file descriptor". The collector wrote the
download straight onto the SMB share (/Volumes/Media); a stall in the share
(2 minutes with no progress in the 3 Oct log) killed the file handle part-way
through a 12-minute write. Seen on 26 Sep as well: the stream ended early and only
the size check caught it. There was no resume, so every hourly retry started
again from zero.

Flow per file
─────────────
  1. Download to the LOCAL staging area (HTTP Range resume, retries, fresh URL)
  2. Check size + CRC32 against put.io, still in staging
  3. Make sure the NAS is mounted (mount it if not)
  4. Copy to a temporary name on the NAS (no leading dot), flush, read it back with caching off,
     check size + CRC32 again
  5. Rename into place on the NAS
  6. Delete the staging copy, then the put.io copy (the collector does the last two)
If the NAS cannot be mounted or the copy fails, the checked file stays in staging
and only the copy is retried on the next run.

Staging layout:  <STAGING_DIR>/<job>/<put.io file id>/data.part | data.ready | meta.json
  data.part   partial download (resumed on the next attempt)
  data.ready  complete, size + CRC32 checked, waiting for the NAS (never auto-deleted)

Log wording: the console /downloads page lists lines containing "verified", so
only the collector's final success line may use that word. Do not use it here.

Python 3.9 compatible (system python on the Mac mini).
"""
from __future__ import annotations

import binascii
import errno
import fcntl
import http.client
import json
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

log = logging.getLogger("putio_transfer")

STAGING_DIR = Path.home() / "putio_staging"
NAS_MOUNT   = Path("/Volumes/Media")
NAS_SMB_URL = "smb://gadult2@example.com/Media"

NET_CHUNK        = 256 * 1024
COPY_CHUNK       = 4 * 1024 * 1024
READ_TIMEOUT     = 60
DL_ATTEMPTS      = 6
DL_BACKOFF       = (5, 15, 30, 60, 120)
LOG_PROGRESS_MB  = 100
COPY_LOG_MB      = 1024
COPY_STALL_SECS  = 300
FSYNC_STALL_SECS = 900
MOUNT_TIMEOUT    = 60
MOUNT_WAIT_SECS  = 20
NAS_CHECK_SECS   = 20
MIN_FREE_AFTER   = 15 * 1024 ** 3
STALE_PART_DAYS  = 7

_F_NOCACHE = getattr(fcntl, "F_NOCACHE", 48)

_lock_fd = None
_mount_failed = False


class StagingError(Exception):
    pass


class StallTimeout(Exception):
    pass


class _Retry(Exception):
    pass


def configure(logger=None, nas_mount=None, staging_dir=None, smb_url=None) -> None:
    global log, NAS_MOUNT, STAGING_DIR, NAS_SMB_URL
    if logger is not None:
        log = logger
    if nas_mount is not None:
        NAS_MOUNT = Path(nas_mount)
    if staging_dir is not None:
        STAGING_DIR = Path(staging_dir)
    if smb_url is not None:
        NAS_SMB_URL = smb_url


def _gb(n: int) -> float:
    return n / (1024 ** 3)



def _blocked_roots():
    home = Path.home()
    return [
        (home / "Library" / "CloudStorage",     "a cloud-sync folder (OneDrive, Google Drive, iCloud Drive)"),
        (home / "Library" / "Mobile Documents", "iCloud Drive"),
        (home / "Documents",                    "Documents (iCloud or OneDrive may sync it)"),
        (home / "Desktop",                      "Desktop (iCloud or OneDrive may sync it)"),
        (Path("/Volumes"),                      "a network or external volume"),
        (NAS_MOUNT,                             "the NAS share"),
    ]


def _is_under(path: Path, root: Path) -> bool:
    try:
        r = Path(root).resolve()
    except OSError:
        r = Path(root)
    return path == r or r in path.parents


def check_staging_dir(forbid_under=()) -> Path:
    """Create the staging dir and refuse to run if it is inside any synced folder,
    on a network volume, or inside the project tree (the nightly rsync backup
    would copy half-finished multi-GB files to the NAS)."""
    path = Path(STAGING_DIR)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise StagingError(f"cannot create {path}: {e}")
    real = path.resolve()
    for root, why in _blocked_roots():
        if _is_under(real, root):
            raise StagingError(f"{real} is inside {root} — {why}")
    for root in forbid_under:
        if _is_under(real, Path(root)):
            raise StagingError(f"{real} is inside {root} — the rsync backup would copy partial files")
    if not os.access(str(real), os.W_OK):
        raise StagingError(f"{real} is not writable")
    try:
        (real / ".metadata_never_index").touch(exist_ok=True)
    except OSError:
        pass
    return real


def _safe(s) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s))


def staged_dir(job: str, file_id) -> Path:
    return Path(STAGING_DIR) / _safe(job) / _safe(file_id)


def staged_paths(job: str, file_id):
    d = staged_dir(job, file_id)
    return d / "data.part", d / "data.ready", d / "meta.json"


def read_meta(meta_path: Path) -> dict:
    try:
        with open(meta_path) as f:
            return json.load(f)
    except Exception:
        return {}


def write_meta(meta_path: Path, data: dict) -> None:
    tmp = Path(str(meta_path) + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, meta_path)


def mark_ready(part: Path, ready: Path, meta: Path, info: dict) -> None:
    """The .part file is complete and checked: record it, then rename."""
    write_meta(meta, info)
    os.replace(part, ready)


def discard_staged(job: str, file_id) -> None:
    d = staged_dir(job, file_id)
    root = Path(STAGING_DIR).resolve()
    if d.exists() and root in d.resolve().parents:
        shutil.rmtree(d, ignore_errors=True)


def has_space(more_bytes: int) -> bool:
    try:
        free = shutil.disk_usage(str(STAGING_DIR)).free
    except OSError:
        return False
    return free - max(more_bytes, 0) >= MIN_FREE_AFTER



def download_with_resume(get_url, part_path, expected_size: int, label: str = "") -> bool:
    """Download into part_path (a LOCAL file) until it holds exactly expected_size
    bytes. Resumes with an HTTP Range request after any drop, asks get_url() for a
    fresh URL on each retry. On failure the partial file is kept for the next run."""
    part_path = Path(part_path)
    part_path.parent.mkdir(parents=True, exist_ok=True)
    label = label or part_path.name

    if expected_size == 0:
        part_path.touch()
        return True

    step = LOG_PROGRESS_MB * 1024 * 1024
    for attempt in range(1, DL_ATTEMPTS + 1):
        have = part_path.stat().st_size if part_path.exists() else 0
        if have > expected_size:
            log.warning(f"{label}: staged partial is larger than the file ({have:,} > {expected_size:,}) — starting again")
            part_path.unlink()
            have = 0
        if have == expected_size:
            log.info(f"Download complete: {label} ({have:,} bytes)")
            return True

        try:
            url = get_url()
            req = urllib.request.Request(url)
            if have:
                req.add_header("Range", f"bytes={have}-")
                log.info(f"  {label}: resuming at {_gb(have):.2f} GB / {_gb(expected_size):.2f} GB "
                         f"(attempt {attempt}/{DL_ATTEMPTS})")
            elif attempt == 1:
                log.info(f"Downloading → {label} ({_gb(expected_size):.2f} GB) to staging")
            else:
                log.info(f"  {label}: starting again (attempt {attempt}/{DL_ATTEMPTS})")

            with urllib.request.urlopen(req, timeout=READ_TIMEOUT) as r:
                mode = "ab"
                if have:
                    if r.getcode() == 206:
                        m = re.match(r"bytes (\d+)-", r.headers.get("Content-Range", "") or "")
                        if not m or int(m.group(1)) != have:
                            raise _Retry(f"unexpected Content-Range {r.headers.get('Content-Range')!r}")
                    else:
                        log.warning(f"  {label}: server ignored the Range request — starting from the beginning")
                        have = 0
                        mode = "wb"
                written = have
                next_log = (written // step + 1) * step
                with open(part_path, mode) as f:
                    while True:
                        chunk = r.read(NET_CHUNK)
                        if not chunk:
                            break
                        f.write(chunk)
                        written += len(chunk)
                        if written > expected_size:
                            raise _Retry(f"received more than the expected {expected_size:,} bytes")
                        if written >= next_log:
                            pct = written / expected_size * 100
                            log.info(f"  {label}: {_gb(written):.2f} GB / {_gb(expected_size):.2f} GB ({pct:.0f}%)")
                            next_log += step

        except urllib.error.HTTPError as e:
            if e.code == 404:
                log.error(f"Download failed for {label}: put.io says the file is gone (HTTP 404)")
                return False
            if e.code == 416:
                size = part_path.stat().st_size if part_path.exists() else 0
                if size == expected_size:
                    log.info(f"Download complete: {label} ({size:,} bytes)")
                    return True
                log.warning(f"  {label}: HTTP 416 — discarding the partial file and starting again")
                part_path.unlink()
            else:
                log.warning(f"  {label}: HTTP {e.code} — will retry with a fresh URL")
        except _Retry as e:
            log.warning(f"  {label}: {e} — will retry")
        except OSError as e:
            if e.errno == errno.ENOSPC:
                log.error(f"Download failed for {label}: local disk is full")
                return False
            log.warning(f"  {label}: {type(e).__name__}: {e}")
        except http.client.HTTPException as e:
            log.warning(f"  {label}: {type(e).__name__}: {e}")

        size = part_path.stat().st_size if part_path.exists() else 0
        if size == expected_size:
            log.info(f"Download complete: {label} ({size:,} bytes)")
            return True
        log.warning(f"  {label}: stopped at {size:,} of {expected_size:,} bytes")
        if attempt < DL_ATTEMPTS:
            time.sleep(DL_BACKOFF[min(attempt - 1, len(DL_BACKOFF) - 1)])

    log.error(f"Download failed for {label} after {DL_ATTEMPTS} attempts — "
              f"partial data kept in staging for the next run")
    return False



def _noop(secs=None):
    return None


@contextmanager
def stall_guard(seconds, what: str):
    """Raise StallTimeout if the returned kick() is not called again within
    `seconds`. SIGALRM based, main thread only (no-op elsewhere)."""
    def _handler(signum, frame):
        raise StallTimeout(f"{what}: no progress for {int(seconds)}s")

    try:
        old = signal.signal(signal.SIGALRM, _handler)
    except ValueError:
        yield _noop
        return
    signal.alarm(int(seconds))
    try:
        yield (lambda secs=None: signal.alarm(int(secs or seconds)))
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def _nocache(fd: int) -> None:
    if sys.platform != "darwin":
        return
    try:
        fcntl.fcntl(fd, _F_NOCACHE, 1)
    except OSError:
        pass


def crc32_of_file(path, nocache: bool = False, kick=None):
    """Returns (crc32 as 8 hex chars, size). nocache=True reads from the device,
    not from the data cache (used to read the NAS copy back)."""
    crc = 0
    size = 0
    with open(path, "rb") as f:
        if nocache:
            _nocache(f.fileno())
        while True:
            chunk = f.read(COPY_CHUNK)
            if not chunk:
                break
            crc = binascii.crc32(chunk, crc)
            size += len(chunk)
            if kick:
                kick()
    return format(crc & 0xFFFFFFFF, "08x"), size



def begin_run() -> None:
    global _mount_failed
    _mount_failed = False


def acquire_run_lock() -> bool:
    """One put.io run at a time (an xPI during a long download, for example)."""
    global _lock_fd
    if _lock_fd is not None:
        return True
    Path(STAGING_DIR).mkdir(parents=True, exist_ok=True)
    fd = os.open(str(Path(STAGING_DIR) / ".run.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _lock_fd = fd
    return True


def release_run_lock() -> None:
    global _lock_fd
    if _lock_fd is not None:
        try:
            os.close(_lock_fd)
        finally:
            _lock_fd = None


def nas_is_mounted() -> bool:
    try:
        return Path(NAS_MOUNT).is_mount()
    except OSError:
        return False


def nas_responsive() -> bool:
    try:
        with stall_guard(NAS_CHECK_SECS, "NAS check"):
            os.statvfs(str(NAS_MOUNT))
            with os.scandir(str(NAS_MOUNT)) as it:
                next(it, None)
        return True
    except (StallTimeout, OSError):
        return False


def ensure_nas_mounted() -> bool:
    """True when the share is mounted at NAS_MOUNT and answering. Mounts it with
    macOS's own `mount volume` (credentials from the Keychain, same call that
    nas_monitor and the backup use) when it is not. After one failure in a run it
    does not try again until the next run."""
    global _mount_failed
    try:
        if nas_is_mounted():
            if nas_responsive():
                return True
            log.error(f"NAS is mounted at {NAS_MOUNT} but not answering")
            _mount_failed = True
            return False
        if _mount_failed:
            return False

        log.warning(f"NAS not mounted at {NAS_MOUNT} — mounting {NAS_SMB_URL}")
        try:
            r = subprocess.run(["/usr/bin/osascript", "-e", f'mount volume "{NAS_SMB_URL}"'],
                               capture_output=True, text=True, timeout=MOUNT_TIMEOUT)
            if r.returncode != 0:
                log.warning(f"mount command failed: {(r.stderr or r.stdout or '').strip()[:200]}")
        except subprocess.TimeoutExpired:
            log.warning(f"mount command timed out after {MOUNT_TIMEOUT}s")

        deadline = time.time() + MOUNT_WAIT_SECS
        while not nas_is_mounted() and time.time() < deadline:
            time.sleep(0.5)

        if not nas_is_mounted():
            alt = sorted(Path("/Volumes").glob(Path(NAS_MOUNT).name + "-*")) if Path("/Volumes").exists() else []
            if alt:
                log.error(f"share was mounted at {alt[0]} instead of {NAS_MOUNT} "
                          f"(a stale folder is in the way) — not copying")
            else:
                log.error("NAS still not mounted after the mount attempt")
            _mount_failed = True
            return False
        if not nas_responsive():
            log.error("NAS mounted but not answering")
            _mount_failed = True
            return False
        log.info(f"NAS mounted at {NAS_MOUNT}")
        return True
    except Exception as e:
        log.error(f"NAS mount check failed: {type(e).__name__}: {e}")
        _mount_failed = True
        return False



def copy_verify_to_nas(staged, final, expected_size: int, expected_crc: str, label: str = "") -> bool:
    """staged (complete, already checked) -> NAS. True only when `final` is on the NAS with the
    right size and CRC32, read back from the share with caching off. The caller
    deletes the staging copy after a True. Any problem -> False, staging untouched."""
    staged, final = Path(staged), Path(final)
    label = label or final.name
    tmp = final.with_name(f"{final.name}.myapp-tmp")
    try:
        if not staged.exists() or staged.stat().st_size != expected_size:
            log.error(f"{label}: staged file missing or the wrong size — not copying")
            return False

        with stall_guard(COPY_STALL_SECS, "NAS copy") as kick:
            final.parent.mkdir(parents=True, exist_ok=True)

            if final.exists() and final.stat().st_size == expected_size:
                crc, _ = crc32_of_file(final, nocache=True, kick=kick)
                if crc == expected_crc:
                    log.info(f"{label}: identical file already on the NAS — nothing to copy")
                    _clear_hidden(final, label)
                    return True
            if final.exists():
                log.warning(f"{label}: a different file is already at {final} — replacing it")

            log.info(f"{label}: copying to the NAS ({_gb(expected_size):.2f} GB)")
            copied = 0
            next_log = COPY_LOG_MB * 1024 * 1024
            with open(staged, "rb") as src, open(tmp, "wb") as dst:
                while True:
                    chunk = src.read(COPY_CHUNK)
                    if not chunk:
                        break
                    dst.write(chunk)
                    copied += len(chunk)
                    kick()
                    if copied >= next_log:
                        log.info(f"  {label}: {_gb(copied):.2f} GB / {_gb(expected_size):.2f} GB copied to the NAS")
                        next_log += COPY_LOG_MB * 1024 * 1024
                dst.flush()
                kick(max(COPY_STALL_SECS, FSYNC_STALL_SECS))
                os.fsync(dst.fileno())
                kick()

            size = tmp.stat().st_size
            if size != expected_size:
                log.error(f"{label}: NAS copy is the wrong size ({size:,} vs {expected_size:,})")
                _quiet_unlink(tmp)
                return False
            crc, n = crc32_of_file(tmp, nocache=True, kick=kick)
            if n != expected_size or crc != expected_crc:
                log.error(f"{label}: NAS copy read-back MISMATCH crc32={crc} expected={expected_crc}")
                _quiet_unlink(tmp)
                return False
            log.info(f"{label}: NAS copy read back OK (size and CRC32 match)")

            os.replace(tmp, final)
            if not final.exists() or final.stat().st_size != expected_size:
                log.error(f"{label}: {final} is missing or the wrong size after the rename")
                return False
            _clear_hidden(final, label)
        return True

    except Exception as e:
        log.error(f"{label}: copy to the NAS failed: {type(e).__name__}: {e}")
        _quiet_unlink(tmp)
        return False


def _clear_hidden(p: Path, label: str = "") -> None:
    """Remove the macOS 'hidden' flag (UF_HIDDEN) from a finished file so Finder lists it.
    Best effort: a failure is logged as a warning and never fails the copy."""
    try:
        if not hasattr(os, "chflags"):
            return
        flags = os.stat(p).st_flags
        if flags & stat.UF_HIDDEN:
            os.chflags(p, flags & ~stat.UF_HIDDEN)
            log.info(f"{label or p.name}: cleared the hidden flag")
    except Exception as e:
        log.warning(f"{label or p.name}: could not clear the hidden flag: {type(e).__name__}: {e}")


def _quiet_unlink(p: Path) -> None:
    try:
        with stall_guard(30, "NAS cleanup"):
            if p.exists():
                p.unlink()
    except Exception:
        pass



def housekeeping(job: str, active_ids) -> None:
    """Called after a successful put.io listing. Removes stale partial downloads of
    files that are no longer on put.io. Complete staged files (data.ready) are
    never deleted automatically; they are reported."""
    jd = Path(STAGING_DIR) / _safe(job)
    if not jd.is_dir():
        return
    active = {_safe(i) for i in active_ids}
    now = time.time()
    for d in jd.iterdir():
        if not d.is_dir() or d.name in active:
            continue
        files = [p for p in d.iterdir() if p.is_file()]
        if not files:
            shutil.rmtree(d, ignore_errors=True)
            continue
        if (d / "data.ready").exists():
            name = read_meta(d / "meta.json").get("filename", d.name)
            log.warning(f"staging: complete file {name} (id {d.name}) is no longer on put.io and was not "
                        f"copied to the NAS — left in {d}")
            continue
        newest = max(p.stat().st_mtime for p in files)
        if now - newest > STALE_PART_DAYS * 86400:
            log.info(f"staging: removing stale partial download in {d} (not on put.io, untouched for "
                     f"{STALE_PART_DAYS}+ days)")
            shutil.rmtree(d, ignore_errors=True)
