"""Shadow console login. Standalone on purpose: the live console's auth code has not been read, so the
shadow keeps its own users file (PBKDF2). At cutover the page moves into webadmin2 and uses its RBAC."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from typing import Dict, List, Optional

from .errors import ValidationError
from .jsonio import atomic_write_json, read_json

ITERATIONS = 200000
ROLES = ("admin", "adult2", "child1")
MIN_PASSWORD = 10


def hash_password(password: str, salt_hex: Optional[str] = None):
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return salt.hex(), h.hex()


def load_users(path) -> dict:
    d = read_json(path, None)
    if not isinstance(d, dict) or "users" not in d:
        d = {"secret": secrets.token_hex(32), "users": {}}
    d.setdefault("secret", secrets.token_hex(32))
    return d


def save_users(path, data) -> None:
    atomic_write_json(path, data, mode=0o600)


def add_user(path, name: str, role: str, password: str) -> None:
    name = (name or "").strip().lower()
    errors = {}
    if role not in ROLES:
        errors["role"] = ["must be one of: %s" % ", ".join(ROLES)]
    if not name or len(name) > 32:
        errors["username"] = ["is required (max 32 characters)"]
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        errors["password"] = ["must be at least %d characters" % MIN_PASSWORD]
    if errors:
        raise ValidationError(errors)
    data = load_users(path)
    salt, h = hash_password(password)
    data["users"][name] = {"role": role, "salt": salt, "hash": h, "iterations": ITERATIONS}
    save_users(path, data)


def verify(data: dict, name: str, password: str) -> Optional[dict]:
    u = (data.get("users") or {}).get((name or "").strip().lower())
    salt = u["salt"] if u else "00" * 16
    _, h = hash_password(password or "", salt)
    if u and hmac.compare_digest(h, u["hash"]):
        return {"user": (name or "").strip().lower(), "role": u["role"]}
    return None


class Throttle:
    """5 failures in 5 minutes blocks that (ip, user) for the rest of the window. In memory only."""
    def __init__(self, limit: int = 5, window: float = 300.0):
        self.limit, self.window, self._fails = limit, window, {}

    def _prune(self, key):
        now = time.time()
        self._fails[key] = [t for t in self._fails.get(key, []) if now - t < self.window]

    def blocked(self, key) -> bool:
        self._prune(key)
        return len(self._fails[key]) >= self.limit

    def fail(self, key) -> None:
        self._prune(key)
        self._fails[key].append(time.time())

    def clear(self, key) -> None:
        self._fails.pop(key, None)
