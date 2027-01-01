
"""
Central credential store for MYAPP-SVR v2.

All secrets live in shared/credentials.json (mode 600).
Usernames and non-secret config stay in each script.

Usage:
    from shared.credentials import get, set as cred_set, get_updated

    api_key = get("meraki", "api_key")          # returns None if absent
    cred_set("darwin", "api_key", new_key)       # atomic write + backup
    ts      = get_updated("darwin", "api_key")   # ISO timestamp or None
"""

import json
import fcntl
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

_CREDS_PATH = Path(__file__).parent / "credentials.json"
_LOCK_PATH  = Path(__file__).parent / "credentials.json.lock"

_BACKUP_DIR = Path(__file__).parent.parent.parent / "Automations-sandbox" / "backups"



def _load() -> dict:
    """Read credentials.json; returns {} on any error (file missing or corrupt)."""
    try:
        with open(_CREDS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write(data: dict) -> None:
    """Atomic write of data to credentials.json under the exclusive lock.
    Caller must already hold the lock."""
    tmp = _CREDS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, _CREDS_PATH)
    _CREDS_PATH.chmod(0o600)


def _backup() -> None:
    """Best-effort backup before a write. Silent on failure."""
    if not _BACKUP_DIR.exists() or not _CREDS_PATH.exists():
        return
    try:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        bk = _BACKUP_DIR / f"credentials_{ts}.json"
        shutil.copy2(_CREDS_PATH, bk)
        bk.chmod(0o600)
    except Exception:
        pass



def get(service: str, key: str):
    """Return credentials[service][key], or None if absent or store unreadable."""
    svc = _load().get(service, {})
    if not isinstance(svc, dict):
        return None
    val = svc.get(key)
    return None if key.startswith("_") else val


def get_service(service: str) -> dict:
    """Return all public fields for a service (strips _updated and other _ keys)."""
    svc = dict(_load().get(service, {}))
    return {k: v for k, v in svc.items() if not k.startswith("_")}


def get_updated(service: str, key: str) -> str | None:
    """Return the ISO timestamp when credentials[service][key] was last set."""
    return _load().get(service, {}).get("_updated", {}).get(key)


def set(service: str, key: str, value: str, updated_by: str = "system") -> bool:
    """
    Update credentials[service][key] atomically.
    Backs up credentials.json first, then rewrites under an exclusive lock.
    Returns True on success, False on any failure.
    """
    now = datetime.now(timezone.utc).isoformat()

    try:
        with open(_LOCK_PATH, "w") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                _backup()
                data = _load()

                if service not in data or not isinstance(data[service], dict):
                    data[service] = {}

                data[service][key] = value

                upd = data[service].setdefault("_updated", {})
                upd[key] = now

                data.setdefault("_meta", {}).update({
                    "version":          data["_meta"].get("version", "1.0"),
                    "last_updated":     now,
                    "last_updated_by":  updated_by,
                    "last_updated_key": f"{service}.{key}",
                })

                _write(data)
                return True
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)

    except Exception:
        return False


def all_services() -> dict:
    """Return the full store minus _meta, for the console listing."""
    data = _load()
    data.pop("_meta", None)
    return data
