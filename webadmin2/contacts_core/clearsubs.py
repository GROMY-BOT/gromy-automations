"""One-off: remove every JOINED subscription from every contact in the SHADOW copy (Admin, 5 Oct 2026: the default
state is that nobody is subscribed to anything). Eligibility (what a contact MAY join) is not touched.

Goes through the store's update path, so it takes the lock, checks the contact, and writes one change-log entry per
contact. It never touches the live tree; the live contacts file is only hashed before and after, to show it did not change."""
from __future__ import annotations

from typing import Optional

from .config import Config
from .jsonio import read_bytes, sha256_bytes


def _live_digest(cfg: Config) -> Optional[str]:
    try:
        return sha256_bytes(read_bytes(cfg.live_contacts))
    except OSError:
        return None


def plan(svc) -> list:
    data, _ = svc.store.read()
    return [{"contact_id": c.get("contact_id"), "name": c.get("friendly_name") or c.get("full_name"),
             "joined": list(c.get("subscriptions") or [])}
            for c in data["contacts"] if c.get("subscriptions")]


def run(svc, apply: bool, actor: str = "admin") -> dict:
    cfg = svc.cfg
    before = _live_digest(cfg)
    todo = plan(svc)
    done = []
    if apply:
        for item in todo:
            res = svc.store.update(item["contact_id"], {"subscriptions": []}, actor)
            done.append({**item, "changes": len(res["changes"])})
    after = _live_digest(cfg)
    return {"apply": apply, "contacts_with_subscriptions": todo, "cleared": done,
            "live_file_unchanged": before == after, "live_file_found": before is not None}
