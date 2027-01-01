"""Change descriptions for the Review step and the change log. NEVER includes PIN values or identity values."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

LABELS = {
    "full_name": "Full name", "friendly_name": "Friendly name", "status": "Status", "role": "Role",
    "max_bot_level": "Max bot level", "rate_limit_per_min": "Rate limit per minute",
    "rate_limit_secs": "Minimum seconds between messages", "token_cap_month": "Token cap per month",
    "print_cap_week": "Print cap per week", "tags": "Tags", "denied_commands": "Denied commands",
    "data_scope": "Data scope", "subscription_eligible": "Eligible subscriptions",
    "subscriptions": "Joined subscriptions", "broadcast_subscriptions": "Broadcast subscriptions (stored list)",
    "identities": "Phones and emails", "pin": "PIN", "catalogue_seen": "Commands reviewed",
    "protected": "Protected", "contact_id": "Contact ID", "created": "Created",
    "fe_enabled": "Family Events", "fe_key": "Family Events key", "emoji": "Display emoji",
}
LIST_FIELDS = ("tags", "denied_commands", "subscription_eligible", "subscriptions", "broadcast_subscriptions")
ORDER = ["full_name", "friendly_name", "status", "role", "max_bot_level", "identities", "pin",
         "rate_limit_per_min", "rate_limit_secs", "token_cap_month", "print_cap_week", "tags",
         "denied_commands", "data_scope", "subscription_eligible", "subscriptions",
         "broadcast_subscriptions", "catalogue_seen", "protected", "contact_id", "created",
         "fe_enabled", "fe_key", "emoji"]


def _scope_map(v: Optional[List[dict]]) -> Dict[str, dict]:
    return {e.get("source"): e for e in (v or []) if isinstance(e, dict)}


def diff_contacts(old: Optional[dict], new: Optional[dict]) -> List[dict]:
    if old is None and new is not None:
        return [{"field": "created", "kind": "created",
                 "summary": "New contact: %s (%s, %s, level %s)" % (
                     new.get("friendly_name"), new.get("status"), new.get("role"), new.get("max_bot_level"))}]
    if new is None:
        return [{"field": "deleted", "kind": "deleted", "summary": "Contact deleted"}]
    out: List[dict] = []
    keys = [k for k in ORDER if k in old or k in new] + [k for k in new if k not in ORDER and k not in old] \
        + [k for k in old if k not in ORDER and k not in new]
    for k in keys:
        a, b = old.get(k), new.get(k)
        if a == b:
            continue
        label = LABELS.get(k, k)
        if k == "pin":
            kind = "set" if not a and b else ("cleared" if a and not b else "changed")
            out.append({"field": k, "label": label, "kind": kind, "summary": "PIN %s" % kind})
        elif k == "identities":
            a, b = a or [], b or []
            prim = "primary changed" if a[:1] != b[:1] else "primary unchanged"
            out.append({"field": k, "label": label, "kind": "changed",
                        "summary": "%d -> %d phones/emails (%s)" % (len(a), len(b), prim)})
        elif k == "catalogue_seen":
            a, b = a or [], b or []
            out.append({"field": k, "label": label, "kind": "changed",
                        "summary": "%d -> %d commands marked as reviewed" % (len(a), len(b))})
        elif k in LIST_FIELDS:
            a, b = a or [], b or []
            added = [x for x in b if x not in a]
            removed = [x for x in a if x not in b]
            parts = []
            if added:
                parts.append("added " + ", ".join(str(x) for x in added))
            if removed:
                parts.append("removed " + ", ".join(str(x) for x in removed))
            out.append({"field": k, "label": label, "kind": "list", "added": added, "removed": removed,
                        "summary": "; ".join(parts) or "reordered"})
        elif k == "data_scope":
            am, bm = _scope_map(a), _scope_map(b)
            parts = []
            for s in bm:
                if s not in am:
                    parts.append("added %s (%s%s)" % (s, bm[s].get("detail"), ", label " + bm[s]["label"] if bm[s].get("label") else ""))
                elif bm[s] != am[s]:
                    parts.append("changed %s" % s)
            for s in am:
                if s not in bm:
                    parts.append("removed %s" % s)
            out.append({"field": k, "label": label, "kind": "scope", "summary": "; ".join(parts) or "changed"})
        else:
            out.append({"field": k, "label": label, "kind": "value", "before": a, "after": b,
                        "summary": "%s: %s -> %s" % (label, "(none)" if a is None else a, "(none)" if b is None else b)})
    return out
