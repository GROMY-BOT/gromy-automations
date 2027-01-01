"""A reproduction of the LIVE rules, transcribed from the code Admin pasted on 3 Oct 2026. Pure functions on
plain dicts; never imports or runs live code. `catalogue.load()` fingerprints the live functions so the
console says so if the live code stops matching what is reproduced here."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from . import snapshot as S

KNOWN_SOURCES = ("admin_work_cal", "admin_personal_cal", "adult2_cal", "school", "spond", "work_cal")

BUILDERS = {
    "new_team_selection": (True, "branch"),
    "fixture_alert": (True, "branch"),
    "mount_failure": (True, "work_cal"),
    "watchdog_alert": (True, "work_cal"),
    "failure_alert": (True, "work_cal"),
    "spond_cancellation": (True, "branch"),
    "morning_reminder": (False, "branch"),
    "weekly_summary": (False, "branch"),
}


def find_contact_map(contacts: List[dict]) -> Dict[str, dict]:
    """Orchestrator._refresh_contacts: exact lower-cased match; a later duplicate silently wins."""
    by_id: Dict[str, dict] = {}
    for c in contacts:
        for identity in c.get("identities", []):
            by_id[identity.lower()] = c
    return by_id


def allowed(contact: dict, command: str) -> bool:
    """Orchestrator._allowed, exactly. Note: an EMPTY allowed_commands list means everything not denied."""
    denied = contact.get("denied_commands", [])
    if command in denied:
        return False
    al = contact.get("allowed_commands", [])
    if not al or "*" in al:
        return True
    return command in al


def rate_config(contact: Optional[dict], consts: Optional[dict] = None) -> Tuple[float, int]:
    k = dict(S.CONSTANTS)
    k.update(consts or {})
    c = contact or {}
    tags = c.get("tags", [])
    status = c.get("status", "greylist")
    if "admin" in tags:
        ds, dc = k["RATE_LIMIT_ADMIN"], k["RATE_CAP_ADMIN"]
    elif status == "whitelist":
        ds, dc = k["RATE_LIMIT_WHITELIST"], k["RATE_CAP_WHITELIST"]
    else:
        ds, dc = k["RATE_LIMIT_GREYLIST"], k["RATE_CAP_GREYLIST"]
    secs = c.get("rate_limit_secs")
    cap = c.get("rate_limit_per_min")
    return (float(secs) if secs is not None else ds, int(cap) if cap is not None else dc)


def rate_class(contact: dict) -> str:
    if "admin" in contact.get("tags", []):
        return "admin class (tag 'admin')"
    return "whitelist class" if contact.get("status") == "whitelist" else "greylist class"


def help_lines(contact: dict, sections: List) -> List[str]:
    """HelpHandler.handle after cutover patch C10: a line is shown only if its menu key is not in denied_commands
    AND the contact may run at least one of the line's gate keys (the gate's own rule, `allowed`). Items from the
    OLD live code have only (line, menu key): no gate keys, so they behave as before C10."""
    denied = set(contact.get("denied_commands", []))
    lines = ["🤖 MYAPP — Commands", "────────────", ""]
    for title, items in sections:
        visible = []
        for item in items:
            line, key = item[0], item[1]
            gates = item[2] if len(item) > 2 else ()
            if (key is None or key not in denied) and (not gates or any(allowed(contact, g) for g in gates)):
                visible.append(line)
        if visible:
            lines.append(title)
            lines.extend(visible)
            lines.append("")
    lines.append("────────────")
    return "\n".join(lines).rstrip().split("\n")


def get_scope(contact: dict, source: str) -> Optional[str]:
    """Both live get_scope functions read the key `level` (default 'full'). The file stores `detail`,
    which is therefore NEVER read: every matching source returns 'full'."""
    for entry in contact.get("data_scope", []):
        if entry.get("source") == source:
            return entry.get("level", "full")
    return None


def first_identity(contact: dict) -> Optional[str]:
    ids = contact.get("identities", [])
    return ids[0] if ids else None


def builder_match(builder: str, contact: dict) -> Tuple[bool, str]:
    if contact.get("status") != "whitelist":
        return False, "not whitelist"
    wired, test = BUILDERS[builder]
    if test == "work_cal":
        return (True, "admin_work_cal") if get_scope(contact, "admin_work_cal") else (False, "needs source 'admin_work_cal'")
    if get_scope(contact, "admin_work_cal"):
        return True, "admin_work_cal"
    if get_scope(contact, "adult2_cal"):
        return True, "adult2_cal"
    if get_scope(contact, "school") == "full":
        return True, "school (detail is ignored, so any school scope counts as full)"
    return False, "no matching source"


def pin_flow_applies(contact: dict) -> bool:
    return "adult2" in {str(t).lower() for t in contact.get("tags", [])}


def welcome_applies(contact: dict) -> bool:
    """Live: greylist contacts only, and only on their first PERMITTED command."""
    return contact.get("status") == "greylist"


def behaviour(contact: dict, cat: dict) -> dict:
    gate = {k: allowed(contact, k) for k in cat["gate_keys"]}
    return {
        "gate": gate,
        "help": help_lines(contact, cat["sections"]),
        "rate": list(rate_config(contact, cat.get("constants"))),
        "pin_flow": pin_flow_applies(contact),
        "welcome": welcome_applies(contact),
        "builders": {b: builder_match(b, contact)[0] for b in BUILDERS},
        "scopes": {s: get_scope(contact, s) for s in KNOWN_SOURCES if get_scope(contact, s)},
        "blacklisted": contact.get("status") == "blacklist",
        "primary_identity": first_identity(contact),
    }


def behaviour_all(data: dict, cat: dict) -> Dict[str, dict]:
    """Keyed by full_name (unique in practice)."""
    return {c.get("full_name", "?"): behaviour(c, cat) for c in data.get("contacts", [])}


def compare(a: Dict[str, dict], b: Dict[str, dict]) -> List[dict]:
    """Differences between two behaviour tables, in plain terms."""
    out: List[dict] = []
    for name in sorted(set(a) | set(b)):
        if name not in a:
            out.append({"contact": name, "what": "only in the second file"})
            continue
        if name not in b:
            out.append({"contact": name, "what": "only in the first file"})
            continue
        x, y = a[name], b[name]
        gx, gy = x["gate"], y["gate"]
        for k in sorted(set(gx) | set(gy)):
            if gx.get(k) != gy.get(k):
                out.append({"contact": name, "what": "command '%s': %s -> %s" % (
                    k, "allowed" if gx.get(k) else "denied", "allowed" if gy.get(k) else "denied")})
        if x["help"] != y["help"]:
            ax, ay = set(x["help"]), set(y["help"])
            out.append({"contact": name, "what": "help menu: removed %s; added %s" % (sorted(ax - ay), sorted(ay - ax))})
        for field in ("rate", "pin_flow", "welcome", "blacklisted", "primary_identity"):
            if x[field] != y[field]:
                out.append({"contact": name, "what": "%s: %s -> %s" % (field, "(hidden)" if field == "primary_identity" else x[field],
                                                                        "(changed)" if field == "primary_identity" else y[field])})
        for bkey in sorted(set(x["builders"]) | set(y["builders"])):
            if x["builders"].get(bkey) != y["builders"].get(bkey):
                out.append({"contact": name, "what": "broadcast '%s': %s -> %s" % (bkey, x["builders"].get(bkey), y["builders"].get(bkey))})
        if x["scopes"] != y["scopes"]:
            out.append({"contact": name, "what": "data sources: %s -> %s" % (sorted(x["scopes"]), sorted(y["scopes"]))})
    return out
