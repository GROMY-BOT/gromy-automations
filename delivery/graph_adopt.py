#!/usr/bin/env python3
"""
MYAPP-SVR v2 - one-off adoption of the existing Outlook events by the Graph calendar writer
delivery/graph_adopt.py

"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
os.environ.setdefault("MYAPP_BASE", str(BASE))
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

LEGACY = re.compile(r"\s*['\u2019]?\s*\((bank holiday|birthday)\)\s*$", re.I)


def norm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").replace("\u2019", "'")).strip().lower()


def norm_legacy(t: str) -> str:
    """'Christmas Day ' (Bank Holiday)' -> 'christmas day';  'Dave ' (Birthday)' -> 'dave'  (titles written by the old Excel-era sync)."""
    s = norm(t)
    return re.sub(r"\s*'?\s*\((bank holiday|birthday)\)\s*$", "", s).strip(" '")


def d_of(x) -> date:
    return date.fromisoformat(x["dateTime"][:10])


def plan(entries: list, ledger: dict, events: list, today: date | None = None) -> dict:
    """Pure: returns {'match','fix','unmatched','recreate','ambiguous','orphans'} lists."""
    today = today or date.today()
    by_exact, by_legacy = defaultdict(list), defaultdict(list)
    for ev in events:
        k = d_of(ev["start"])
        by_exact[(norm(ev["subject"]), k)].append(ev)
        by_legacy[(norm_legacy(ev["subject"]), k)].append(ev)
    ents = {e["id"]: e for e in entries}
    series = defaultdict(list)
    for ev in events:
        if ev.get("type") == "seriesMaster":
            k = d_of(ev["start"])
            series[(norm_legacy(ev["subject"]), k.month, k.day)].append(ev)
    out = {"match": [], "fix": [], "showas": [], "showas_skipped": [], "unmatched": [], "recreate": [], "ambiguous": [], "orphans": []}
    SHOW = {"Free": "free", "Busy": "busy", "Out of Office": "oof"}
    used = {}
    for eid, led in ledger.items():
        e = ents.get(eid)
        if not e or led.get("status") != "Synced" or e.get("send_to") not in ("Cal", "Both") or e.get("cancelled"):
            continue
        sd = date.fromisoformat(e["start_date"])
        c = by_exact.get((norm(e["title"]), sd), [])
        how = "exact"
        if not c:
            c, how = by_legacy.get((norm_legacy(e["title"]), sd), []), "legacy-title"
        if not c and e.get("repeats_yearly"):
            c, how = series.get((norm_legacy(e["title"]), sd.month, sd.day), []), "yearly-series"
        if not c:
            out["unmatched"].append((eid, e["title"], e["start_date"]))
            ed = date.fromisoformat(e.get("end_date") or e["start_date"])
            if e.get("repeats_yearly") or ed >= today - timedelta(days=1):
                out["recreate"].append((eid, e["title"], e["start_date"]))
            continue
        if len(c) > 1:
            out["ambiguous"].append((eid, e["title"], e["start_date"], len(c)))
            continue
        ev = c[0]
        if ev["id"] in used:
            out["ambiguous"].append((eid, e["title"], e["start_date"], f"same event as {used[ev['id']]}"))
            continue
        used[ev["id"]] = eid
        out["match"].append((eid, e["title"], ev["id"], how))
        want_show, have_show = SHOW.get(e.get("show_as", "Busy"), "busy"), ev.get("showAs")
        if have_show and want_show != have_show:
            row = (eid, e["title"], e["start_date"], f"config {want_show}", f"Outlook {have_show}")
            (out["showas_skipped"] if ev.get("type") == "seriesMaster" else out["showas"]).append(row)
        if e.get("all_day") and ev.get("type") != "seriesMaster":
            ed = date.fromisoformat(e.get("end_date") or e["start_date"])
            want_end = ed + timedelta(days=1)
            have = (d_of(ev["start"]), d_of(ev["end"]))
            if not ev.get("isAllDay") or have != (sd, want_end):
                out["fix"].append((eid, e["title"], e["start_date"], f"Outlook {have[0]}..{have[1]} (end exclusive)", f"should be {sd}..{want_end}"))
    out["orphans"] = [(ev["subject"], d_of(ev["start"]).isoformat(), ev.get("type"), len(ev.get("attendees") or []))
                      for ev in events if ev["id"] not in used]
    return out


def apply_plan(ledger: dict, p: dict, now: str) -> dict:
    fixes = {f[0] for f in p["fix"]} | {f[0] for f in p["showas"]}
    new = {k: dict(v) for k, v in ledger.items()}
    for eid, title, sd in p["recreate"]:
        r = new[eid]
        r["apple_uid"] = r.get("uid")
        r["uid"] = ""
        r["adopted"] = now
    for eid, title, gid, how in p["match"]:
        r = new[eid]
        r["apple_uid"] = r.get("uid")
        r["uid"] = gid
        r["adopted"] = now
        r["calendar"] = r.get("calendar") or "Calendar"
        if eid in fixes:
            r["hash"] = ""
    return new


def backup_dir() -> Path:
    for c in (BASE.parent / "Automations-sandbox" / "backups", BASE.parent.parent / "backups"):
        if c.is_dir():
            return c
    return BASE


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--inventory", help="read events from a saved graph_inventory.json instead of Outlook (testing)")
    a = ap.parse_args()
    from shared import family_events_store as fe
    import calendar_backends as cb
    cfg = fe.load_config()
    led = fe.read_json(fe.SYNC_PATH, {}).get("calendar", {})
    cal = cfg["settings"].get("calendars", {}).get("default", "Calendar")
    if a.inventory:
        import json
        events = json.load(open(a.inventory))
    else:
        events = cb.OutlookGraphBackend().list_events(cal)
    p = plan(cfg["entries"], led, events)
    print(f"Outlook events read: {len(events)}   ledger entries: {len(led)}")
    print(f"  to adopt (uid -> Graph id): {len(p['match'])}  ({sum(1 for m in p['match'] if m[3] != 'exact')} by legacy-title rule)")
    print(f"  all-day spans to correct on next writer run: {len(p['fix'])}")
    print(f"  free/busy (showAs) to correct on next writer run: {len(p['showas'])}  (+{len(p['showas_skipped'])} legacy yearly series left alone)")
    print(f"  entries that will be PATCHed in total: {len({f[0] for f in p['fix']} | {f[0] for f in p['showas']})}")
    print(f"  Synced but not found in Outlook: {len(p['unmatched'])}  -> {len(p['recreate'])} upcoming ones will be CREATED by the next writer run (family get invites)")
    print(f"  ambiguous (left alone): {len(p['ambiguous'])}")
    print(f"  Outlook events the ledger does not manage (never touched): {len(p['orphans'])}")
    for title, items in (("LEGACY-TITLE MATCHES", [m for m in p["match"] if m[3] != "exact"]), ("SPAN CORRECTIONS", p["fix"]), ("FREE/BUSY CORRECTIONS", p["showas"]), ("FREE/BUSY NOT CHANGED (legacy yearly series)", p["showas_skipped"]),
                         ("NOT FOUND IN OUTLOOK", p["unmatched"]), ("WILL BE CREATED", p["recreate"]), ("AMBIGUOUS", p["ambiguous"]), ("UNMANAGED IN OUTLOOK", p["orphans"])):
        if items:
            print(f"\n{title}")
            for it in items:
                print("   ", it if title != "LEGACY-TITLE MATCHES" else (it[0], it[1]))
    if not a.apply:
        print("\nDRY RUN - nothing written. Re-run with --apply to write the ledger.")
        return 0
    bd = backup_dir()
    bk = bd / f"family_events_sync_pre_graph_adopt_{datetime.now():%Y%m%d_%H%M%S}.json"
    shutil.copy2(fe.SYNC_PATH, bk)
    new = apply_plan(led, p, fe.now_iso())
    with fe.locked(fe.SYNC_PATH, {"calendar": {}}) as sy:
        sy["calendar"] = new
    print(f"\nLedger written. Backup: {bk}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
