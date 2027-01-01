"""Equivalence check: run the reproduced LIVE rules over two contacts files and report every behavioural
difference. On a fresh seed the result must be IDENTICAL. After edits in the shadow it is the exact
preview of what would change at cutover. Read-only on both files."""
from __future__ import annotations

import json
from typing import Dict, List

from . import live_rules as LR
from .jsonio import read_bytes

LEGACY_FIELDS = ["identities", "full_name", "friendly_name", "status", "role", "max_bot_level", "pin",
                 "rate_limit_per_min", "rate_limit_secs", "tags", "denied_commands", "allowed_commands",
                 "data_scope", "subscriptions", "broadcast_subscriptions"]
SENSITIVE = ("pin", "identities")


def load(path) -> dict:
    return json.loads(read_bytes(path).decode("utf-8-sig"))


def run(live_data: dict, shadow_data: dict, cat: dict) -> dict:
    a = LR.behaviour_all(live_data, cat)
    b = LR.behaviour_all(shadow_data, cat)
    diffs = LR.compare(a, b)
    ma = {k: v.get("full_name") for k, v in LR.find_contact_map(live_data.get("contacts", [])).items()}
    mb = {k: v.get("full_name") for k, v in LR.find_contact_map(shadow_data.get("contacts", [])).items()}
    ident = []
    for k in sorted(set(ma) | set(mb)):
        if ma.get(k) != mb.get(k):
            ident.append({"what": "an identity now resolves to %s instead of %s" % (mb.get(k) or "nobody", ma.get(k) or "nobody")})
    fields: List[dict] = []
    la = {c.get("full_name"): c for c in live_data.get("contacts", [])}
    lb = {c.get("full_name"): c for c in shadow_data.get("contacts", [])}
    for name in sorted(set(la) & set(lb)):
        for f in LEGACY_FIELDS:
            if la[name].get(f) != lb[name].get(f):
                fields.append({"contact": name, "field": f,
                               "detail": "changed" if f in SENSITIVE else "%r -> %r" % (la[name].get(f), lb[name].get(f))})
    cells = sum(len(v["gate"]) for v in a.values())
    return {"contacts_compared": len(a), "gate_cells_compared": cells, "behaviour_differences": diffs,
            "identity_differences": ident, "legacy_field_changes": fields,
            "identical": not diffs and not ident,
            "fields_identical": not fields}


def render(report: dict, cat: dict) -> str:
    out: List[str] = []
    out.append("Catalogue source: %s (%d command keys)" % (cat["source"], len(cat["gate_keys"])))
    for w in cat["warnings"]:
        out.append("  WARNING: " + w)
    bad = [f for f in cat["fingerprints"] if f["status"] != "match"]
    out.append("Live functions reproduced: %d, matching: %d" % (len(cat["fingerprints"]), len(cat["fingerprints"]) - len(bad)))
    for f in bad:
        out.append("  %s: %s" % (f["function"], f["status"]))
    if cat["flags"].get("per_minute_caps_ineffective"):
        out.append("  Known: per-minute rate caps never trigger (duplicate _record_reply in the live orchestrator).")
    out.append("")
    out.append("Compared %d contacts across %d contact-by-command cells." % (report["contacts_compared"], report["gate_cells_compared"]))
    if report["identical"]:
        out.append("RESULT: IDENTICAL behaviour under the live rules.")
    else:
        out.append("RESULT: %d behaviour difference(s):" % (len(report["behaviour_differences"]) + len(report["identity_differences"])))
        for d in report["behaviour_differences"]:
            out.append("  [%s] %s" % (d["contact"], d["what"]))
        for d in report["identity_differences"]:
            out.append("  [identity] %s" % d["what"])
    if report["legacy_field_changes"]:
        out.append("")
        out.append("Existing fields that differ from the live file:")
        for f in report["legacy_field_changes"]:
            out.append("  [%s] %s: %s" % (f["contact"], f["field"], f["detail"]))
    else:
        out.append("No existing field differs from the live file.")
    return "\n".join(out)
