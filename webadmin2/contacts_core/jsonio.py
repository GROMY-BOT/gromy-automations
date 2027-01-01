"""File helpers: sidecar lock, atomic write (unique temp, mode 0600), append-only JSONL."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from .errors import LockTimeout


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read_bytes(path) -> bytes:
    with open(str(path), "rb") as f:
        return f.read()


def read_json(path, default=None):
    """Tolerant read (BOM safe). Returns `default` if missing or unreadable."""
    try:
        return json.loads(read_bytes(path).decode("utf-8-sig"))
    except (OSError, ValueError):
        return default


@contextlib.contextmanager
def file_lock(path, timeout: float = 2.0):
    """Exclusive lock on the sidecar `<path>.lock` (the house convention for config files)."""
    lock_path = str(path) + ".lock"
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise LockTimeout("Could not get the lock on %s within %.1fs" % (Path(path).name, timeout))
                time.sleep(0.02)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def atomic_write_json(path, obj, mode: int = 0o600) -> str:
    """Write to a uniquely named temp file in the same folder, set the mode BEFORE the swap,
    fsync, then os.replace. Returns the SHA-256 of what was written."""
    path = Path(path)
    payload = json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass
    return sha256_bytes(payload)


def append_jsonl(path, obj, mode: int = 0o600) -> None:
    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, mode)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, line)
        os.fsync(fd)
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def read_jsonl(path, limit: int = 500):
    out = []
    try:
        with open(str(path), "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
    except OSError:
        return []
    return out[-limit:]
