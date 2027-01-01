"""Editable welcome and goodbye wording, and the master switch for sending them.

The live bot's own first-message welcome ignores this wording until cutover patch C4. The console itself uses it for the welcome it queues
when a contact is created and the goodbye it queues when one is deleted (only when `send_enabled` is true; it starts false)."""
from __future__ import annotations

import re
from typing import Dict

from .errors import ValidationError
from .jsonio import atomic_write_json, file_lock, read_json

DEFAULTS = {
    "welcome": "Hi {name}! I'm the Family family bot.\nSend help to see what I can do.",
    "goodbye": "Hi {name}, you have been removed from the Family family bot. Goodbye!",
}
_URL = re.compile(r"(https?://|www\.)", re.I)


def load(cfg) -> Dict[str, object]:
    d = read_json(cfg.welcome_path, {}) or {}
    out = {k: (d.get(k) if isinstance(d.get(k), str) and d.get(k).strip() else v) for k, v in DEFAULTS.items()}
    out["send_enabled"] = d.get("send_enabled") is True
    return out


def save(cfg, welcome: str, goodbye: str, send_enabled=None) -> Dict[str, object]:
    errors = {}
    for field, text in (("welcome", welcome), ("goodbye", goodbye)):
        if not isinstance(text, str) or not text.strip():
            errors[field] = ["cannot be empty"]
        elif len(text) > 300:
            errors[field] = ["must be 300 characters or fewer"]
        elif _URL.search(text):
            errors[field] = ["messages never contain URLs (Bible 1.3)"]
        else:
            stray = set(re.findall(r"\{(\w*)\}", text)) - {"name"}
            if stray:
                errors[field] = ["only the {name} placeholder is allowed, found: %s" % ", ".join("{%s}" % s for s in sorted(stray))]
    if errors:
        raise ValidationError(errors)
    with file_lock(cfg.welcome_path):
        current = (read_json(cfg.welcome_path, {}) or {}).get("send_enabled") is True
        enabled = current if send_enabled is None else (send_enabled is True)
        atomic_write_json(cfg.welcome_path, {"welcome": welcome, "goodbye": goodbye, "send_enabled": enabled})
    return {"welcome": welcome, "goodbye": goodbye, "send_enabled": enabled}


def render(text: str, name: str) -> str:
    return text.replace("{name}", name)
