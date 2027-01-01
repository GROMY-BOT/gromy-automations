#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Event Reminder Dispatcher
delivery/event_reminder_dispatcher.py

"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
os.environ.setdefault("MYAPP_BASE", str(BASE))
sys.path.insert(0, str(BASE))
import shared.queue_sqlite as queue_sqlite

from shared import family_events_store as fe
from shared import fe_attachments as fa

try:
    from shared.myapp_logger import get_logger
    log = get_logger("event_reminders", "delivery")
except Exception:
    import logging
    log = logging.getLogger("event_reminders")
try:
    from shared.state_reader import write_system_status
except Exception:
    def write_system_status(*a, **k):
        pass

SERVICE = "event_reminders"
MAX_LATE = timedelta(hours=3)
MAX_PER_RUN = 25
LOOKAHEAD_DAYS = 35
KEEP_DAYS = 60


def rkey(r: dict) -> str:
    if r["k"] == "b":
        return f"b{r['n']}{r['u']}"
    if r["k"] == "d":
        return f"d{r['n']}{r['u']}{r['t']}"
    return f"c{r['day']}{r['t']}"


def format_id(e: dict, contact: dict, settings: dict) -> int:
    ids = settings["format_ids"]
    if e.get("section") == fe.PERSONAL:
        return ids["reminder"].get(e.get("owner"), ids["reminder"]["admin"])
    return ids["reminder"].get(fe.contact_key(contact) or "admin", ids["reminder"]["admin"])


def due_reminders(cfg: dict, contacts: list, now: datetime, live_since: datetime | None) -> list:
    """All reminders that should go out now.  Pure: no writes.  Returns dicts incl. a unique ledger key."""
    settings = cfg["settings"]
    lo, hi = settings.get("quiet_start", 7), settings.get("quiet_end", 22)
    out = []
    for e in cfg["entries"]:
        if e.get("cancelled") or e["send_to"] not in ("Msg", "Both"):
            continue
        ar = fe.file_reminder(e)
        reminders = list(e.get("msg_reminders") or []) + ([ar] if ar and fa.paths_for(e) else [])
        if not reminders:
            continue
        recips = fe.recipients(e, cfg, contacts)
        if not recips and not any(r.get("to") for r in reminders):
            continue
        saved = datetime.fromisoformat(e["updated_at"]) if e.get("updated_at") else datetime.min
        for occ in fe.occurrence_dates(e, now.date() - timedelta(days=1), now.date() + timedelta(days=LOOKAHEAD_DAYS)):
            start = fe.start_dt(e, occ)
            deadline = start if not e.get("all_day") else datetime.combine(occ, time(23, 59))
            for r in reminders:
                fire = fe.fire_time(r, start)
                send_at = fe.apply_quiet(fire, deadline, e.get("quiet", "hold"), lo, hi)
                if send_at > now:
                    continue
                item = {"entry": e, "occ": occ, "reminder": r, "send_at": send_at, "start": start}
                if now - send_at > MAX_LATE:
                    item["skip"] = "expired"
                elif send_at < saved - timedelta(seconds=60):
                    item["skip"] = "passed-at-save"
                elif live_since and send_at < live_since:
                    item["skip"] = "before-live"
                rem_to = r.get("to") or []
                if rem_to:
                    rem_recips = []
                    for _k in rem_to:
                        if _k in fe.WHO_KEYS:
                            _c = next((cx for cx in contacts if fe.contact_key(cx) == _k and fe.is_family(cx)), None)
                        else:
                            _c = next((cx for cx in contacts if cx.get("fe_key") == _k and cx.get("fe_enabled")), None)
                        if _c:
                            rem_recips.append(_c)
                else:
                    rem_recips = recips
                for c in rem_recips:
                    ident = fe.primary_identity(c)
                    if not ident:
                        continue
                    out.append({**item, "contact": c, "ident": ident,
                                "key": f"{e['id']}|{occ.isoformat()}|{rkey(r)}|{ident}" + ("|file" if r.get("_file") else "")})
    return out


def queue_ids():
    """Ids currently in the queue, or None if the DB cannot be read (then we assume nothing)."""
    try:
        return queue_sqlite.all_ids()
    except Exception:
        return None


def queue_entries():
    """Queue entries by id (status and sent_at as queue_drain recorded them), or {} if unreadable."""
    try:
        return queue_sqlite.entries_by_id()
    except Exception:
        return {}


def reconcile(led: dict, now: datetime) -> int:
    """Find messages we queued that queue_drain's write-back overwrote, and put them right."""
    ids = queue_ids()
    if ids is None:
        return 0
    ents = queue_entries()
    n = 0
    for k, v in list(led["sent"].items()):
        if v.get("status") != "queued" or not v.get("qid"):
            continue
        ent = ents.get(v["qid"])
        if ent and ent.get("status") in ("sent", "failed"):
            v["status"] = ent["status"]
            if ent.get("sent_at"):
                v["sent_at"] = ent["sent_at"]
            continue
        try:
            queued_at, send_at = datetime.fromisoformat(v["at"]), datetime.fromisoformat(v["send_at"])
        except (KeyError, ValueError):
            continue
        if now - queued_at > timedelta(days=2) or v["qid"] in ids:
            continue
        log.warning(f"Queued reminder {k} vanished from the queue")
        if now - send_at > MAX_LATE:
            v["status"] = "lost"
        else:
            del led["sent"][k]
        n += 1
    return n


def enqueue(entries: list) -> None:
    queue_sqlite.enqueue(entries)


def run(mode_override: str | None = None, now: datetime | None = None, echo=print) -> dict:
    now = now or datetime.now()
    cfg = fe.load_config()
    mode = mode_override or cfg["settings"].get("dispatcher_mode", "dry-run")
    res = {"mode": mode, "queued": 0, "dry": 0, "skipped": 0, "held_back": 0}
    if mode == "off":
        return res
    contacts = fe.load_contacts()
    stamp = now.isoformat(timespec="seconds")
    with fe.locked(fe.REMINDERS_PATH, {"sent": {}, "meta": {}}) as led:
        led.setdefault("sent", {})
        meta = led.setdefault("meta", {})
        if mode == "live" and not meta.get("live_since"):
            meta["live_since"] = now.isoformat(timespec="seconds")
            log.info(f"Live since {meta['live_since']} - earlier reminder times are ignored")
        live_since = datetime.fromisoformat(meta["live_since"]) if meta.get("live_since") else None
        if mode == "live":
            res["requeued"] = reconcile(led, now)
        items = due_reminders(cfg, contacts, now, live_since if mode == "live" else None)
        items.sort(key=lambda it: it["send_at"])
        queue = []
        for it in items:
            prev = led["sent"].get(it["key"])
            if prev and prev.get("status") in ("queued", "sent", "expired", "passed-at-save", "before-live"):
                continue
            if prev and prev.get("status") == "dry-run" and mode != "live":
                continue
            if it.get("skip"):
                led["sent"][it["key"]] = {"status": it["skip"], "send_at": it["send_at"].isoformat(timespec="minutes"),
                                          "at": stamp}
                res["skipped"] += 1
                continue
            if res["queued"] + res["dry"] >= MAX_PER_RUN:
                res["held_back"] += 1
                continue
            e = it["entry"]
            text = fe.render_message(e, it["send_at"], it["start"], it["reminder"])
            fid = format_id(e, it["contact"], cfg["settings"])
            rec = {"send_at": it["send_at"].isoformat(timespec="minutes"), "at": stamp, "format_id": fid,
                   "to": fe.contact_name(it["contact"]), "title": e["title"]}
            if mode == "live":
                qid = str(uuid.uuid4())
                queue.append({"id": qid, "recipient": it["ident"], "message": text, "priority": 3,
                              "queued_at": stamp, "send_after": it["send_at"].isoformat(timespec="seconds"),
                              "source": "broadcast", "status": "pending", "announcement_key": None,
                              "sent_at": None, "format_id": fid,
                              **({"attachments": [str(p) for p in fa.paths_for(e)]}
                                 if it["reminder"].get("_file") else {})})
                led["sent"][it["key"]] = {**rec, "status": "queued", "qid": qid}
                res["queued"] += 1
            else:
                led["sent"][it["key"]] = {**rec, "status": "dry-run", "message": text}
                res["dry"] += 1
                echo(f"[dry-run] {rec['send_at']} -> {rec['to']} ({fid})\n" + "\n".join("    " + x for x in text.split("\n")))
        if queue:
            enqueue(queue)
        cut = (now - timedelta(days=KEEP_DAYS)).isoformat()
        led["sent"] = {k: v for k, v in led["sent"].items() if v.get("at", "9") >= cut}
        meta["last_run"] = stamp
    log.info(f"Event reminders ({mode}): {res}")
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    try:
        res = run("dry-run" if args.dry_run else None)
    except Exception as ex:
        log.exception("Event reminders failed")
        write_system_status(SERVICE, "error", error=str(ex)[:200])
        return 1
    write_system_status(SERVICE, "ok")
    if args.dry_run or res["mode"] == "dry-run":
        print(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
