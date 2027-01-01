"""What deleting a contact must clean up. In the shadow build only the steps inside the contacts file run;
every step that touches a LIVE file is planned and reported but never executed."""
from __future__ import annotations

import datetime as dt
from typing import List

from . import welcome as W
from .jsonio import append_jsonl
from .live_reader import mask_identity


def plan(contact: dict) -> List[dict]:
    name = contact.get("friendly_name", "this contact")
    steps = [
        {"step": "Archive the last state (PIN removed) in the read-only deleted-contacts file", "scope": "shadow", "applied": True},
        {"step": "Remove the contact, and with it every joined subscription, from contacts.json", "scope": "shadow", "applied": True},
        {"step": "Remove their record from state/unknown_senders.json (so a re-added number is welcomed again)", "scope": "live", "applied": False},
        {"step": "Purge unsent messages addressed to them from state/message_queue.db", "scope": "live", "applied": False},
        {"step": "Remove them from Family Events 'named' and 'to' lists (references use names)", "scope": "live", "applied": False},
        {"step": "Remove their entry in state/f1_live_requests.json (keyed by identity)", "scope": "live", "applied": False},
        {"step": "Check console accounts and access rules that refer to them", "scope": "live", "applied": False},
        {"step": "Queue the goodbye message to %s as the last action" % name, "scope": "live", "applied": False},
    ]
    return steps


def log_outbox(cfg, contact: dict, kind: str, actor: str, mode: str, **extra) -> dict:
    """Record what happened to a welcome/goodbye (queued, or why not). The number is masked; no PIN, no other identities."""
    texts = W.load(cfg)
    ident = (contact.get("identities") or [""])[0]
    entry = {"ts": dt.datetime.now().isoformat(timespec="seconds"), "kind": kind, "mode": mode,
             "contact_id": contact.get("contact_id"), "to": mask_identity(ident), "by": actor,
             "text": W.render(texts[kind], contact.get("friendly_name", ""))}
    entry.update(extra)
    append_jsonl(cfg.outbox_path, entry)
    return entry


def shadow_outbox(cfg, contact: dict, kind: str, actor: str) -> dict:
    """Kept for the shadow app: the welcome/goodbye is LOGGED here, never sent."""
    mode = "logged, not sent (the console does not send yet)" if getattr(cfg, "live", False) else "dry-run (shadow: nothing sent)"
    return log_outbox(cfg, contact, kind, actor, mode)
