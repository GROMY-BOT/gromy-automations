#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Token and print allowance tracker
shared/token_tracker.py

"""

import fcntl
import json
import os
import tempfile
import threading
from datetime import datetime, date
from pathlib import Path
from typing import Optional

BASE       = Path(__file__).parent.parent
STATE_PATH = BASE / "state" / "token_usage.json"
CONTACTS_PATH = BASE / "shared" / "contacts.json"

_lock = threading.Lock()



def _month_period(d: Optional[date] = None) -> str:
    """'YYYY-MM' — resets on the 1st of each month."""
    d = d or date.today()
    return d.strftime("%Y-%m")


def _week_period(d: Optional[date] = None) -> str:
    """'YYYY-WWW' ISO week — resets on Monday."""
    d = d or date.today()
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"



def _load() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("tokens", {})
        d.setdefault("prints", {})
        return d
    except Exception:
        return {"tokens": {}, "prints": {}}


def _save(data: dict):
    payload = json.dumps(data, indent=2).encode()
    fd, tmp = tempfile.mkstemp(dir=STATE_PATH.parent)
    try:
        os.fchmod(fd, 0o644)
        with open(STATE_PATH, "a+b") as lock_fh:
            fcntl.flock(lock_fh, fcntl.LOCK_EX)
            os.write(fd, payload)
            os.fsync(fd)
            os.close(fd)
            os.replace(tmp, STATE_PATH)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise



def _get_caps(contact_id: str) -> tuple[Optional[int], Optional[int]]:
    """Return (token_cap_month, print_cap_week) for a contact. None = unlimited."""
    try:
        with open(CONTACTS_PATH, encoding="utf-8") as f:
            contacts = json.load(f).get("contacts", [])
        for c in contacts:
            if c.get("contact_id") == contact_id:
                return c.get("token_cap_month"), c.get("print_cap_week")
    except Exception:
        pass
    return 0, 0



def check_token_allowance(contact_id: str) -> tuple[bool, int, Optional[int]]:
    """
    Check whether the contact has AI token budget remaining this month.

    Returns:
        (allowed, used_this_period, cap)
        allowed: True if the contact can make an AI call
        used:    tokens used so far this period
        cap:     monthly cap (None = unlimited, 0 = no access)
    """
    cap, _ = _get_caps(contact_id)
    if cap is None:
        return True, 0, None
    if cap == 0:
        return False, 0, 0

    period = _month_period()
    with _lock:
        data  = _load()
        entry = data["tokens"].get(contact_id, {})
        if entry.get("period") != period:
            entry = {"period": period, "used": 0}
        used = entry.get("used", 0)

    allowed = used < cap
    return allowed, used, cap


def consume_tokens(contact_id: str, amount: int) -> int:
    """
    Erode the contact's token bucket by `amount`.
    Returns the new total used this period.
    """
    if amount <= 0:
        return 0
    period = _month_period()
    with _lock:
        data  = _load()
        entry = data["tokens"].get(contact_id, {})
        if entry.get("period") != period:
            entry = {"period": period, "used": 0}
        entry["used"] = entry.get("used", 0) + amount
        data["tokens"][contact_id] = entry
        _save(data)
        return entry["used"]



def check_print_allowance(contact_id: str) -> tuple[bool, int, Optional[int]]:
    """
    Check whether the contact has print budget remaining this week.

    Returns:
        (allowed, used_this_period, cap)
        allowed: True if the contact can send a print job
        used:    prints used so far this week
        cap:     weekly cap (None = unlimited, 0 = no access)
    """
    _, cap = _get_caps(contact_id)
    if cap is None:
        return True, 0, None
    if cap == 0:
        return False, 0, 0

    period = _week_period()
    with _lock:
        data  = _load()
        entry = data["prints"].get(contact_id, {})
        if entry.get("period") != period:
            entry = {"period": period, "used": 0}
        used = entry.get("used", 0)

    allowed = used < cap
    return allowed, used, cap


def consume_prints(contact_id: str, amount: int = 1) -> int:
    """
    Erode the contact's print bucket by `amount` (default 1 per job).
    Returns the new total used this week.
    """
    if amount <= 0:
        return 0
    period = _week_period()
    with _lock:
        data  = _load()
        entry = data["prints"].get(contact_id, {})
        if entry.get("period") != period:
            entry = {"period": period, "used": 0}
        entry["used"] = entry.get("used", 0) + amount
        data["prints"][contact_id] = entry
        _save(data)
        return entry["used"]



def usage_summary(contact_id: str) -> dict:
    """
    Return a dict summarising token and print usage for a contact.
    Suitable for a bot 'usage' command or dashboard widget.
    """
    token_cap, print_cap = _get_caps(contact_id)
    t_period = _month_period()
    p_period = _week_period()

    with _lock:
        data = _load()
        t_entry = data["tokens"].get(contact_id, {})
        p_entry = data["prints"].get(contact_id, {})

    t_used = t_entry.get("used", 0) if t_entry.get("period") == t_period else 0
    p_used = p_entry.get("used", 0) if p_entry.get("period") == p_period else 0

    def fmt_cap(used, cap):
        if cap is None:
            return f"{used:,} / unlimited"
        if cap == 0:
            return "no access"
        pct = int(used / cap * 100)
        return f"{used:,} / {cap:,} ({pct}%)"

    return {
        "tokens": {
            "period":  t_period,
            "used":    t_used,
            "cap":     token_cap,
            "summary": fmt_cap(t_used, token_cap),
        },
        "prints": {
            "period":  p_period,
            "used":    p_used,
            "cap":     print_cap,
            "summary": fmt_cap(p_used, print_cap),
        },
    }



if __name__ == "__main__":
    import sys
    cid = sys.argv[1] if len(sys.argv) > 1 else "20261005-0001"
    print("Usage summary for", cid)
    import pprint
    pprint.pprint(usage_summary(cid))
    print("\nToken allowance:", check_token_allowance(cid))
    print("Print allowance:", check_print_allowance(cid))
