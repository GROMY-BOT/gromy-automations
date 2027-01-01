"""Subscription masters and per-contact eligibility.

Eligibility keys are LIST-LEVEL (Roadmap R26): "f1", "rugby_nat". The registry schema has not been read yet,
so masters come from a tolerant parse of shared/subscription_registry.json with a static fallback taken from
Bible 5.8. The UI always says which one it is using."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

GROUP_LABELS = {"f1": "F1", "rugby_nat": "National Rugby"}

STATIC_MASTERS = [
    {"code": 6711, "name": "F1 Race Weekend", "detail": "Weekend-ahead, qualifying and race result", "group": "f1", "active": True},
    {"code": 6731, "name": "F1 Standings Update", "detail": "Sent after each race", "group": "f1", "active": True},
    {"code": 6741, "name": "F1 News Digest", "detail": "Inactive subscription", "group": "f1", "active": False},
    {"code": 7111, "name": "National Rugby - Next Match", "detail": "7-day and 1-day previews", "group": "rugby_nat", "active": True},
    {"code": 7121, "name": "National Rugby - Result", "detail": "Match result", "group": "rugby_nat", "active": True},
    {"code": 7131, "name": "National Rugby - News", "detail": "Inactive subscription", "group": "rugby_nat", "active": False},
]

def group_for_code(code: int) -> Optional[str]:
    if 6700 <= code <= 6999:
        return "f1"
    if 7100 <= code <= 7399:
        return "rugby_nat"
    return None


def _group_from_text(text: str) -> Optional[str]:
    t = (text or "").lower()
    if "f1" in t or "formula" in t:
        return "f1"
    if "rugby" in t:
        return "rugby_nat"
    return None


def parse_registry(data: Any) -> Optional[List[dict]]:
    """Tolerant parse. Returns None if nothing usable was found (caller then uses the static fallback)."""
    if not isinstance(data, dict):
        return None
    cand = None
    for key in ("subscriptions", "subs", "items", "lists"):
        if key in data:
            cand = data[key]
            break
    if cand is None:
        return None
    rows: List[dict] = []
    items = []
    if isinstance(cand, list):
        items = [(None, x) for x in cand]
    elif isinstance(cand, dict):
        items = list(cand.items())
    for k, x in items:
        if not isinstance(x, dict):
            continue
        code = x.get("id", x.get("code", x.get("format_id", k)))
        try:
            code = int(code)
        except (TypeError, ValueError):
            continue
        name = str(x.get("name") or x.get("title") or x.get("label") or "Subscription %d" % code)
        group = _group_from_text(str(x.get("sport", "")) + " " + str(x.get("list", "")) + " " + str(x.get("group", ""))) \
            or _group_from_text(name) or group_for_code(code)
        active = x.get("active", x.get("enabled", True))
        rows.append({"code": code, "name": name, "detail": str(x.get("description", "") or ""),
                     "group": group, "active": bool(active)})
    return rows or None


class Eligibility:
    def __init__(self, masters: Optional[List[dict]] = None, source: str = "static fallback"):
        self._masters = masters or [dict(m) for m in STATIC_MASTERS]
        self.source = source if masters else "static fallback"

    def masters(self) -> List[dict]:
        return [dict(m) for m in self._masters]

    def keys(self) -> List[str]:
        return sorted(set(GROUP_LABELS.keys()) | {m["group"] for m in self._masters if m.get("group")})

    def key_for_code(self, code: int) -> Optional[str]:
        for m in self._masters:
            if m["code"] == code and m.get("group"):
                return m["group"]
        return group_for_code(code)

    def prune_joined(self, joined: List[int], eligible: List[str]):
        """Joined must be a subset of eligible. Codes with no known group are kept (cannot be judged)."""
        keep, pruned = [], []
        for c in joined:
            k = self.key_for_code(c)
            if k is None or k in eligible:
                keep.append(c)
            else:
                pruned.append(c)
        return keep, pruned


def derive_eligible_from_joined(joined: List[int], elig: Eligibility) -> List[str]:
    out: List[str] = []
    for c in joined:
        k = elig.key_for_code(c)
        if k and k not in out:
            out.append(k)
    return out


def format_rules(formats: Any, codes: List[int]) -> Dict[int, dict]:
    """What the LIVE subscribe handler checks: format exists, subscription_eligible, status in eligible_tiers."""
    out: Dict[int, dict] = {}
    if not isinstance(formats, dict):
        return out
    for c in codes:
        e = formats.get(str(c))
        if isinstance(e, dict):
            out[c] = {"present": True, "subscription_eligible": bool(e.get("subscription_eligible")),
                      "eligible_tiers": list(e.get("eligible_tiers", []) or [])}
        else:
            out[c] = {"present": False, "subscription_eligible": False, "eligible_tiers": []}
    return out


def tier_rule_allows(rule: Optional[dict], status: str) -> Optional[bool]:
    """None = not known (formats file unreadable)."""
    if rule is None:
        return None
    return bool(rule["present"] and rule["subscription_eligible"] and status in rule["eligible_tiers"])
