#!/usr/bin/env python3

import fnmatch
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import zlib
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

try:
    from shared.state_reader import write_system_status
except ImportError:
    def write_system_status(svc, status, error):
        pass

try:
    from shared.utils import get_logger
    log = get_logger("file_mover", "collector")
except Exception:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("file_mover")

CONFIG_PATH  = BASE / "shared" / "file_mover.json"
STATE_PATH   = BASE / "state"  / "file_mover_state.json"
SERVICE      = "file_mover"
HISTORY_CAP  = 300
SYNC_MAX_AGE = 30


DEFAULT_CONFIG = {
    "pairs":           [],
    "min_age_seconds": 60,
    "skip_patterns":   [".DS_Store", "*.tmp", "*.part", ".localized"],
    "on_name_clash":   "rename",
}



def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def atomic_write_json(path: Path, data: dict) -> None:
    tmp: "Path | None" = None
    try:
        fd, tmp_str = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        tmp = Path(tmp_str)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        pfd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(pfd)
        finally:
            os.close(pfd)
    except Exception:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def nas_mounted(path: str) -> bool:
    try:
        return os.path.ismount(path) and os.path.isdir(path)
    except Exception:
        return False


def is_nas_path(path: str) -> bool:
    return str(path).startswith("/Volumes/")


def nas_root(path: str) -> str:
    parts = Path(path).parts
    if len(parts) >= 3 and parts[1] == "Volumes":
        return "/" + "/".join(parts[1:3])
    return "/Volumes"


def old_enough(path: str, min_age_seconds: int) -> bool:
    try:
        stat = os.stat(path)
        age  = time.time() - max(stat.st_mtime, stat.st_ctime)
        return age >= min_age_seconds
    except Exception:
        return False


def matches_skip(name: str, patterns: list) -> bool:
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def crc32_file(path: str) -> int:
    crc = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            crc = zlib.crc32(chunk, crc)
    return crc & 0xFFFFFFFF


def safe_dest(dst_path: str, on_clash: str):
    """Return a safe destination path (rename on clash), or None if on_clash='skip'."""
    if not os.path.exists(dst_path):
        return dst_path
    if on_clash == "skip":
        return None
    base, ext = os.path.splitext(dst_path)
    n = 1
    while os.path.exists(f"{base}_{n}{ext}"):
        n += 1
    return f"{base}_{n}{ext}"



def move_file(src: str, dst_dir: str, on_clash: str) -> dict:
    """
    Copy src -> dst_dir, CRC32-verify, then delete src.
    Never overwrites destination. Returns status dict.
    """
    filename = os.path.basename(src)
    dst_path = safe_dest(os.path.join(dst_dir, filename), on_clash)

    if dst_path is None:
        return {"status": "skipped", "reason": "name_clash", "dst": None, "size_bytes": 0}

    dst_tmp = None
    try:
        dst_tmp = dst_path + ".myapp_tmp"
        shutil.copy(src, dst_tmp)

        src_crc = crc32_file(src)
        dst_crc = crc32_file(dst_tmp)
        if src_crc != dst_crc:
            os.unlink(dst_tmp)
            raise IOError(f"CRC32 mismatch: src={src_crc:#010x} dst={dst_crc:#010x}")

        os.replace(dst_tmp, dst_path)
        size = os.path.getsize(dst_path)
        os.unlink(src)

        return {"status": "moved", "dst": dst_path, "size_bytes": size}

    except Exception as ex:
        if dst_tmp:
            try:
                if os.path.exists(dst_tmp):
                    os.unlink(dst_tmp)
            except Exception:
                pass
        return {"status": "failed", "error": str(ex), "dst": None, "size_bytes": 0}


def copy_file(src: str, dst_dir: str) -> dict:
    """
    Copy src -> dst_dir. CRC32-verify. Source is kept.
    Skips if destination exists and source is not newer (src_mtime <= dst_mtime).
    Overwrites only when source is newer than destination.
    """
    filename = os.path.basename(src)
    dst_path = os.path.join(dst_dir, filename)

    if os.path.exists(dst_path):
        try:
            src_mtime = os.path.getmtime(src)
            dst_mtime = os.path.getmtime(dst_path)
            if src_mtime <= dst_mtime:
                return {"status": "skipped", "reason": "not_newer", "dst": dst_path, "size_bytes": 0}
        except Exception:
            pass

    dst_tmp = dst_path + ".myapp_tmp"
    try:
        shutil.copy(src, dst_tmp)

        src_crc = crc32_file(src)
        dst_crc = crc32_file(dst_tmp)
        if src_crc != dst_crc:
            os.unlink(dst_tmp)
            raise IOError(f"CRC32 mismatch: src={src_crc:#010x} dst={dst_crc:#010x}")

        os.replace(dst_tmp, dst_path)
        size = os.path.getsize(dst_path)

        return {"status": "copied", "dst": dst_path, "size_bytes": size}

    except Exception as ex:
        try:
            if os.path.exists(dst_tmp):
                os.unlink(dst_tmp)
        except Exception:
            pass
        return {"status": "failed", "error": str(ex), "dst": None, "size_bytes": 0}


def sync_file(src: str, dst_dir: str) -> dict:
    """
    Create a timestamped versioned copy of src in dst_dir.
    Format: {stem}_{YYYYMMDD_HHMMSS}{ext}
    Skips if an existing version has the same CRC (file unchanged).
    Prunes versions older than SYNC_MAX_AGE days.
    Source is kept. Returns status dict.
    """
    filename = os.path.basename(src)
    stem, ext = os.path.splitext(filename)
    src_crc  = crc32_file(src)

    cutoff   = datetime.now() - timedelta(days=SYNC_MAX_AGE)
    ver_pat  = re.compile(r"^" + re.escape(stem) + r"_(\d{8}_\d{6})" + re.escape(ext) + r"$")
    try:
        for entry in os.scandir(dst_dir):
            m = ver_pat.match(entry.name)
            if m:
                try:
                    ver_dt = datetime.strptime(m.group(1), "%Y%m%d_%H%M%S")
                    if ver_dt < cutoff:
                        os.unlink(entry.path)
                        log.debug("Pruned old version: %s", entry.name)
                except Exception:
                    pass
    except Exception:
        pass

    try:
        for entry in os.scandir(dst_dir):
            if ver_pat.match(entry.name):
                try:
                    if crc32_file(entry.path) == src_crc:
                        return {"status": "skipped", "reason": "unchanged", "dst": None, "size_bytes": 0}
                except Exception:
                    pass
    except Exception:
        pass

    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    ver_name = f"{stem}_{ts}{ext}"
    dst_path = os.path.join(dst_dir, ver_name)
    dst_tmp  = dst_path + ".myapp_tmp"

    try:
        shutil.copy(src, dst_tmp)

        dst_crc = crc32_file(dst_tmp)
        if src_crc != dst_crc:
            os.unlink(dst_tmp)
            raise IOError(f"CRC32 mismatch: src={src_crc:#010x} dst={dst_crc:#010x}")

        os.replace(dst_tmp, dst_path)
        size = os.path.getsize(dst_path)

        return {"status": "synced", "dst": dst_path, "size_bytes": size}

    except Exception as ex:
        try:
            if os.path.exists(dst_tmp):
                os.unlink(dst_tmp)
        except Exception:
            pass
        return {"status": "failed", "error": str(ex), "dst": None, "size_bytes": 0}



def run_pair(pair: dict, cfg: dict) -> tuple:
    """
    Run one from->to pair. Reads pair['mode'] ("move"|"copy"|"sync", default "move").
    - move: flat scan of src_dir only (no recursion — safety rule)
    - copy: recursive os.walk(), mirrors subdirectory structure in dst_dir
    - sync: recursive os.walk(), mirrors subdirectory structure in dst_dir
    Returns (summary_dict, history_list).
    """
    src_dir   = (pair.get("from") or "").strip()
    dst_dir   = (pair.get("to")   or "").strip()
    mode      = (pair.get("mode") or "move").strip()
    min_age   = cfg.get("min_age_seconds", 60)
    skip_pats = cfg.get("skip_patterns",   [])
    on_clash  = cfg.get("on_name_clash",   "rename")

    summary = {
        "status":   "ok",
        "mode":     mode,
        "moved":    0,
        "skipped":  0,
        "failed":   0,
        "last_run": now_iso(),
        "error":    None,
    }

    def warn(msg):
        summary["status"] = "warn"
        summary["error"]  = msg
        log.warning("Pair skipped: %s", msg)

    def err(msg):
        summary["status"] = "error"
        summary["error"]  = msg
        log.error("Pair error: %s", msg)

    if not src_dir or not dst_dir:
        warn("from or to path not configured")
        return summary, []

    for path in (src_dir, dst_dir):
        if is_nas_path(path):
            root = nas_root(path)
            if not nas_mounted(root):
                warn(f"NAS not mounted: {root}")
                return summary, []

    if not os.path.isdir(src_dir):
        warn(f"Source folder not found: {src_dir}")
        return summary, []

    try:
        os.makedirs(dst_dir, exist_ok=True)
    except Exception as ex:
        err(f"Cannot create destination: {ex}")
        return summary, []

    history = []

    def process_file(file_path: str, file_dst_dir: str) -> None:
        """Apply filters and run the appropriate operation for one file."""
        name = os.path.basename(file_path)

        if name.startswith("."):
            summary["skipped"] += 1
            return

        if matches_skip(name, skip_pats):
            summary["skipped"] += 1
            log.debug("Skipped (pattern): %s", name)
            return

        if not old_enough(file_path, min_age):
            summary["skipped"] += 1
            log.debug("Skipped (too young): %s", name)
            return

        log.info("%s: %s  ->  %s", mode.capitalize(), file_path, file_dst_dir)

        if mode == "copy":
            result = copy_file(file_path, file_dst_dir)
        elif mode == "sync":
            result = sync_file(file_path, file_dst_dir)
        else:
            result = move_file(file_path, file_dst_dir, on_clash)

        st = result["status"]
        if st in ("moved", "copied", "synced"):
            summary["moved"] += 1
            log.info("%s: %s  (%d bytes)", st.capitalize(), name, result["size_bytes"])
        elif st == "skipped":
            summary["skipped"] += 1
            log.info("Skipped (%s): %s", result.get("reason", ""), name)
        else:
            summary["failed"] += 1
            summary["status"]  = "error"
            summary["error"]   = result.get("error", "unknown")
            log.error("Failed: %s -- %s", name, result.get("error"))

        history.append({
            "filename":   name,
            "from":       os.path.dirname(file_path),
            "to":         result.get("dst") or file_dst_dir,
            "moved_at":   now_iso(),
            "status":     st,
            "size_bytes": result.get("size_bytes", 0),
        })

    if mode in ("copy", "sync"):
        for dirpath, dirnames, filenames in os.walk(src_dir):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]

            rel       = os.path.relpath(dirpath, src_dir)
            cur_dst   = os.path.join(dst_dir, rel) if rel != "." else dst_dir

            try:
                os.makedirs(cur_dst, exist_ok=True)
            except Exception as ex:
                log.error("Cannot create subdirectory %s: %s", cur_dst, ex)
                continue

            for filename in filenames:
                process_file(os.path.join(dirpath, filename), cur_dst)
    else:
        try:
            scan = list(os.scandir(src_dir))
        except Exception as ex:
            err(f"Cannot read source: {ex}")
            return summary, []

        for entry in scan:
            if entry.is_file(follow_symlinks=False):
                process_file(entry.path, dst_dir)

    return summary, history



def main():
    log.info("File Mover starting")

    if not CONFIG_PATH.exists():
        log.info("No config found -- writing defaults")
        atomic_write_json(CONFIG_PATH, DEFAULT_CONFIG)
        write_system_status(SERVICE, "ok", None)
        return

    try:
        cfg = json.loads(CONFIG_PATH.read_text())
    except Exception as ex:
        log.error("Cannot read config: %s", ex)
        write_system_status(SERVICE, "error", str(ex))
        return

    pairs = cfg.get("pairs", [])
    if not pairs:
        log.info("No pairs configured")
        write_system_status(SERVICE, "ok", None)
        return

    try:
        state = json.loads(STATE_PATH.read_text())
    except Exception:
        state = {}
    state.setdefault("meta",    {})
    state.setdefault("pairs",   {})
    state.setdefault("history", [])

    overall_status = "ok"
    overall_error  = None
    all_history    = []

    for i, pair in enumerate(pairs):
        if not pair.get("enabled", True):
            log.debug("Pair %d disabled", i)
            continue
        pair_key = f"pair_{i}"
        summary, hist = run_pair(pair, cfg)
        state["pairs"][pair_key] = summary
        all_history.extend(hist)

        if summary["status"] == "error":
            overall_status = "error"
            overall_error  = summary.get("error")
        elif summary["status"] == "warn" and overall_status == "ok":
            overall_status = "warn"
            overall_error  = summary.get("error")

    state["history"] = (all_history + state["history"])[:HISTORY_CAP]
    state["meta"]    = {"last_run": now_iso(), "status": overall_status, "error": overall_error}

    atomic_write_json(STATE_PATH, state)
    write_system_status(SERVICE, overall_status, overall_error)
    log.info("File Mover done -- status=%s processed=%d failed=%d",
             overall_status,
             sum(h["status"] in ("moved","copied","synced") for h in all_history),
             sum(h["status"] == "failed" for h in all_history))


if __name__ == "__main__":
    main()
