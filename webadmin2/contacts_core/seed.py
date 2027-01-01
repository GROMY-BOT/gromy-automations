"""Seeding the shadow copy from the live file (READ ONLY on the live side) and the one-off ID backfill."""
from __future__ import annotations

import copy
import datetime as dt
import re
from typing import Dict, List, Optional, Tuple

from .store import canonical, ID_RE
from .subs import Eligibility, derive_eligible_from_joined

SCHEMA = "1.2-shadow"
NOTE = "schema 1.2-shadow: additive fields contact_id, created, protected, token_cap_month, print_cap_week, subscription_eligible, catalogue_seen (ignored by the live code)"


def backfill(data: dict, id_date: dt.date, elig: Eligibility, catalogue_keys: List[str], add_broadcast_default: bool = True) -> Tuple[dict, dict]:
    """Returns (new_data, report). Existing fields are never changed; only missing new fields are added."""
    out = copy.deepcopy(data)
    report: Dict[str, object] = {"ids_assigned": [], "protected": None, "warnings": []}
    contacts = out.get("contacts", [])
    best = 0
    for c in contacts:
        m = ID_RE.match(str(c.get("contact_id", "")))
        if m:
            best = max(best, int(m.group(2)))
    n = best
    admin = [c for c in contacts if "admin" in [str(t).lower() for t in c.get("tags", [])]]
    for c in contacts:
        if not c.get("contact_id"):
            n += 1
            c["contact_id"] = "%s-%04d" % (id_date.strftime("%Y%m%d"), n)
            c["created"] = "backfill"
            report["ids_assigned"].append((c["contact_id"], c.get("friendly_name")))
        c.setdefault("protected", False)
        c.setdefault("token_cap_month", None)
        c.setdefault("print_cap_week", None)
        c.setdefault("subscription_eligible", derive_eligible_from_joined(c.get("subscriptions", []), elig))
        c.setdefault("catalogue_seen", list(catalogue_keys))
        if add_broadcast_default:
            c.setdefault("broadcast_subscriptions", [])
    if len(admin) == 1:
        admin[0]["protected"] = True
        report["protected"] = admin[0].get("friendly_name")
    else:
        report["warnings"].append("expected exactly one contact tagged 'admin' to mark as protected, found %d" % len(admin))
    out["contacts"] = [canonical(c) for c in contacts]
    meta = out.setdefault("_meta", {})
    meta["schema_version"] = SCHEMA
    meta["updated"] = dt.date.today().isoformat()
    notes = meta.setdefault("notes", [])
    if NOTE not in notes:
        notes.append(NOTE)
    return out, report
