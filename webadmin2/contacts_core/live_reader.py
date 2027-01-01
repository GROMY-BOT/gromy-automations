"""READ-ONLY access to live files. Everything opens with mode 'rb' and tolerates absence."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .jsonio import read_bytes, read_json, sha256_bytes


def mask_identity(s: str) -> str:
    if not s:
        return ""
    if "@" in s:
        user, _, dom = s.partition("@")
        return (user[:1] + "***@" + dom) if user else "***@" + dom
    return s[:3] + "*" * max(0, len(s) - 6) + s[-3:] if len(s) > 6 else "***"


def file_digest(path) -> Optional[str]:
    try:
        return sha256_bytes(read_bytes(path))
    except OSError:
        return None


def unknown_senders(cfg, known_identities: List[str]) -> List[dict]:
    """Strangers who have texted the bot. The live file also holds welcomed greylist contacts, so identities
    that match a known contact are filtered out."""
    data = read_json(cfg.live_unknown, {}) or {}
    known = {i.lower() for i in known_identities}
    out = []
    for key, rec in (data.get("senders", {}) or {}).items():
        if key.lower() in known:
            continue
        ident = rec.get("identity", key)
        out.append({"id": ident, "masked": mask_identity(ident), "first_seen": rec.get("first_seen"),
                    "last_seen": rec.get("last_seen"), "message_count": rec.get("message_count", 0)})
    out.sort(key=lambda r: r.get("last_seen") or "", reverse=True)
    return out


def refused_requests(cfg, name_by_identity: Dict[str, str], limit: int = 50) -> List[dict]:
    data = read_json(cfg.live_sub_requests, {}) or {}
    rows = []
    for r in (data.get("requests", []) or [])[-limit:]:
        ident = str(r.get("identity", ""))
        rows.append({"who": name_by_identity.get(ident.lower()) or mask_identity(ident), "action": r.get("action"),
                     "format_id": r.get("format_id"), "reason": r.get("reason"), "ts": r.get("ts")})
    return list(reversed(rows))


def formats(cfg) -> Optional[dict]:
    d = read_json(cfg.live_formats, None)
    return d if isinstance(d, dict) else None


def registry(cfg) -> Optional[dict]:
    d = read_json(cfg.live_registry, None)
    return d if isinstance(d, dict) else None


def usage(cfg) -> dict:
    d = read_json(cfg.usage_path, {}) or {}
    return d if isinstance(d, dict) else {}
