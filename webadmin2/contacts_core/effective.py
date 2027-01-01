"""What a contact can actually do under the LIVE rules, warnings for a proposed change, and the matrix."""
from __future__ import annotations

from typing import Dict, List, Optional

from . import catalogue as C
from . import live_rules as LR
from . import subs as SUB
from .features import FEATURES

SOURCE_INFO = {
    "admin_work_cal": "Admin's work calendar: shown by today, tomorrow, week, next week and cal",
    "admin_personal_cal": "Admin's personal calendar: shown by today, tomorrow, week, next week and cal",
    "adult2_cal": "Adult2's calendar: selects Adult2's version of today, week and cal",
    "school": "Child1's school information: shown by today, week, events and timetable, and it selects Child1's version of those",
    "spond": "Child1's Spond sport: no command or broadcast reads this source today",
}
LEVEL_TEXT = {1: "keyword commands only", 2: "keyword commands only", 3: "keywords plus fuzzy matching ('did you mean')",
              4: "keywords plus fuzzy matching (same as 3 until the AI tiers are built)"}


def warnings_for(old: Optional[dict], new: dict, cat: dict, perms_changed: bool = True) -> List[dict]:
    w: List[dict] = []
    o = old or {}

    def add(level, text):
        w.append({"level": level, "text": text})

    ns, os_ = new.get("status"), o.get("status")
    if old is not None and ns != os_:
        if ns == "blacklist":
            add("warn", "Blacklist: every message they send is silently dropped (not even logged). Whether sports and Family Events pushes still reach them is not confirmed, so check their joined subscriptions.")
        elif ns == "greylist":
            add("warn", "Moving to greylist: they stop receiving whitelist broadcasts (team selection, fixture alerts), their F1 and rugby messages use the greylist format IDs, their rate class becomes greylist (3 s gap) unless overridden, and they get the first-command welcome.")
        elif ns == "whitelist":
            add("warn", "Moving to whitelist: they join every whitelist broadcast whose data-source test they pass, F1 and rugby use the whitelist format IDs, and their rate class becomes whitelist.")
    if old is None and ns == "blacklist":
        add("warn", "A blacklisted contact is ignored completely.")

    osc = {e["source"]: e for e in o.get("data_scope", [])}
    nsc = {e["source"]: e for e in new.get("data_scope", [])}
    for s in nsc:
        if s not in osc:
            add("warn", "Adding data source '%s': %s. Data sources also decide which broadcasts match them." % (s, SOURCE_INFO.get(s, "no description")))
    for s in osc:
        if s not in nsc:
            add("info", "Removing data source '%s': they no longer get that information and may stop matching some broadcasts." % s)
    if any(e.get("detail") not in (None, "full") for e in nsc.values()):
        add("info", "Detail levels (summary, highlight) are recorded but not applied: the live code never reads 'detail', so every source behaves as 'full'.")

    if old is not None and (o.get("identities") or [])[:1] != (new.get("identities") or [])[:1]:
        add("warn", "The first phone/email is where broadcasts are delivered. This change moves delivery to a different address.")
    if o.get("pin") != new.get("pin") and new.get("pin") and "adult2" not in [t.lower() for t in new.get("tags", [])]:
        add("info", "The PIN flow is chosen by the 'adult2' tag, so this PIN does nothing for this contact until the bot is patched (cutover C6).")
    if old is not None and o.get("max_bot_level") != new.get("max_bot_level"):
        add("info", "Level %s: %s." % (new.get("max_bot_level"), LEVEL_TEXT.get(new.get("max_bot_level"), "")))
    if new.get("rate_limit_per_min") is not None:
        add("info", "The per-minute limit is stored but not enforced: the live code never records the per-minute history (duplicate method), so only the gap between messages applies.")
    if (new.get("token_cap_month") is not None) or (new.get("print_cap_week") is not None):
        add("info", "Caps are stored only. They are enforced when the L3/L4 and print features are built. A cap of 0 will mean none allowed; an empty cap means no cap.")
    if not new.get("protected"):
        fl = sorted(set(C.allowed_gate_keys(new, cat)) & C.floor_keys(cat))
        if fl:
            add("warn", "Exposed: %d Admin-only command(s) are still allowed for this contact: %s." % (len(fl), ", ".join(fl)))
    if C.preserved_entries(new, cat):
        add("info", "Kept untouched, not recognised as commands: %s." % ", ".join(C.preserved_entries(new, cat)))
    return w


def behaviour_delta(old: Optional[dict], new: dict, cat: dict) -> List[str]:
    b = LR.behaviour(new, cat)
    if old is None:
        total = len(b["gate"])
        ok = sum(1 for v in b["gate"].values() if v)
        lines = ["Can run %d of %d commands." % (ok, total),
                 "Help menu shows %d lines." % len(b["help"]),
                 "Receives broadcasts: %s." % (", ".join(k for k, v in b["builders"].items() if v) or "none"),
                 "Gets the first-command welcome: %s." % ("yes" if b["welcome"] else "no"),
                 "Rate limit: %.0f s between messages (cap %d per minute, not enforced)." % (b["rate"][0], b["rate"][1])]
        return lines
    a = LR.behaviour(old, cat)
    return [d["what"] for d in LR.compare({"x": a}, {"x": b})]


def matrix(data: dict, cat: dict) -> dict:
    fl = C.floor_keys(cat)
    rows = []
    for c in data.get("contacts", []):
        b = {k: LR.allowed(c, k) for k in cat["gate_keys"]}
        rows.append({"contact_id": c.get("contact_id"), "name": c.get("friendly_name"), "status": c.get("status"),
                     "protected": bool(c.get("protected")), "allowed": b,
                     "exposures": [] if c.get("protected") else sorted(k for k, v in b.items() if v and k in fl)})
    return {"keys": cat["gate_keys"], "floor": sorted(fl), "rows": rows}


def effective(contact: dict, cat: dict, elig: SUB.Eligibility, formats: Optional[dict], usage: dict) -> dict:
    b = LR.behaviour(contact, cat)
    perms = C.permissions_view(contact, cat)
    allowed = set(perms["allowed_keys"])
    feats = []
    listed = set()
    for f in FEATURES:
        keys = [k for k in f["gate"] if k in cat["gate_keys"]]
        listed |= set(keys)
        feats.append({"id": f["id"], "label": f["label"], "kind": f["kind"],
                      "allowed": [k for k in keys if k in allowed], "denied": [k for k in keys if k not in allowed]})
    unk = [k for k in cat["gate_keys"] if k not in listed]
    if unk:
        feats.append({"id": "unclassified", "label": "Unclassified", "kind": "normal",
                      "allowed": [k for k in unk if k in allowed], "denied": [k for k in unk if k not in allowed]})
    secs, cap = b["rate"]
    scope = [{"source": e["source"], "detail": e.get("detail", "full"), "label": e.get("label"),
              "what": SOURCE_INFO.get(e["source"], "not one of the known sources"), "detail_applied": False}
             for e in contact.get("data_scope", [])]
    builders = []
    for name, (wired, _t) in LR.BUILDERS.items():
        ok, why = LR.builder_match(name, contact)
        builders.append({"builder": name, "wired": wired, "matches": ok, "why": why,
                         "ops_alert": name in ("watchdog_alert", "failure_alert", "mount_failure")})
    codes = [m["code"] for m in elig.masters()]
    rules = SUB.format_rules(formats, codes) if formats is not None else {}
    rows = []
    for m in elig.masters():
        rule = rules.get(m["code"]) if formats is not None else None
        tier = SUB.tier_rule_allows(rule, contact.get("status", ""))
        per = m["group"] in contact.get("subscription_eligible", [])
        rows.append({"code": m["code"], "name": m["name"], "group": m["group"], "active": m["active"],
                     "joined": m["code"] in contact.get("subscriptions", []), "eligible": per,
                     "tier_rule_allows": tier,
                     "disagree": (tier is True and not per) or (tier is False and per)})
    u = usage.get(contact.get("contact_id"), {}) if isinstance(usage, dict) else {}
    return {
        "help_menu": b["help"], "features": feats,
        "rate": {"secs": secs, "cap": cap, "class": LR.rate_class(contact), "cap_enforced": not cat.get("flags", {}).get("per_minute_caps_ineffective", False)},
        "scope": scope, "builders": builders,
        "welcome": {"applies": b["welcome"], "note": "Live: greylist contacts only, on their first permitted command."},
        "pin": {"set": bool(contact.get("pin")), "flow_applies": b["pin_flow"]},
        "subscriptions": {"joined": contact.get("subscriptions", []), "eligible": contact.get("subscription_eligible", []),
                          "rows": rows, "tier_rules_known": formats is not None, "masters_source": elig.source,
                          "live_handler_honours_eligibility": False},
        "exposures": perms["exposures"], "needs_review": perms["needs_review"], "preserved": perms["preserved"],
        "usage": {"token_cap_month": contact.get("token_cap_month"), "print_cap_week": contact.get("print_cap_week"),
                  "tokens_used": u.get("tokens_month"), "pages_used": u.get("pages_week"),
                  "tracked": bool(u), "note": "" if u else "not tracked yet"},
    }
