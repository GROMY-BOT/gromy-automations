#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Calendar Writer
delivery/calendar_writer.py

"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
os.environ.setdefault("MYAPP_BASE", str(BASE))
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from shared import family_events_store as fe
from shared import fe_attachments as fa
import calendar_backends as cb

try:
    from shared.myapp_logger import get_logger
    log = get_logger("calendar_writer", "delivery")
except Exception:
    import logging
    log = logging.getLogger("calendar_writer")
try:
    from shared.state_reader import write_system_status
except Exception:
    def write_system_status(*a, **k):
        pass

try:
    from shared.imessage_send import send_imessage
except Exception:
    send_imessage = None

SERVICE = "calendar_writer"
ADMIN_IDENTITY = "admin@example.com"
SIGN_IN_FIX = "/opt/homebrew/bin/python3 ~/Automations-v2/shared/ms_graph_auth.py --login"
ALERT_PATH = fe.BASE_DIR / "state" / "calendar_writer_auth_alert.json"
ALERT_FROM_HOUR, ALERT_TO_HOUR = 7, 22

FAMILY_EMAILS = {"admin": "admin@example.com", "adult2": "adult2@example.com", "child1": "child1@example.com"}


def calendar_for(e: dict, settings: dict) -> str:
    cals = settings.get("calendars", {})
    return cals.get(e.get("owner") or "") or cals.get(e.get("section")) or cals.get("default", "Calendar")


def to_event(e: dict, settings: dict, contacts_note: bool = True) -> cb.CalEvent:
    sd = fe.pdate(e["start_date"])
    ed = fe.pdate(e.get("end_date")) or sd
    if e.get("all_day"):
        start, end = datetime.combine(sd, datetime.min.time()), datetime.combine(ed, datetime.min.time())
    else:
        start = fe.start_dt(e)
        end = fe.end_dt(e) or start + timedelta(hours=settings.get("default_end_hours", 2))
    notes = e.get("notes") or ""
    who = [fe.NAME_OF.get(k, k) for k in e.get("who", [])]
    if contacts_note and who and len(who) < 3 and e.get("section") != fe.PERSONAL:
        notes = (notes + "\n" if notes else "") + "For: " + ", ".join(who)
    emails = []
    if settings.get("invite_attendees", True) and e.get("section") != fe.PERSONAL:
        emails = [FAMILY_EMAILS[k] for k in e.get("who", []) if k in FAMILY_EMAILS]
    zp = fe.zone_pair(e)
    s_loc = e_loc = None
    if zp and not e.get("all_day"):
        s_loc = datetime.combine(sd, fe.ptime(e.get("start_time")) or datetime.min.time())
        et_ = fe.ptime(e.get("end_time"))
        if et_:
            e_loc = datetime.combine(ed, et_)
        else:
            e_loc = s_loc + timedelta(hours=settings.get("default_end_hours", 2))
            zp = (zp[0], zp[0])
    return cb.CalEvent(calendar=calendar_for(e, settings), summary=e["title"], start=start, end=end,
                       all_day=bool(e.get("all_day")), location=e.get("location") or "", notes=notes,
                       alert_minutes=e.get("cal_alert"), show_as=e.get("show_as", "Busy"),
                       yearly=bool(e.get("repeats_yearly")), attendees=emails,
                       start_tz=zp[0] if zp else None, end_tz=zp[1] if zp else None, start_local=s_loc, end_local=e_loc)


def _what(e: dict) -> str:
    """An entry as a person reads it in the log: 'Title' on 29/12/2026 11:00, Admin (OT-064)."""
    d = fe.pdate(e.get("start_date"))
    when = f" on {d:%d/%m/%Y}" if d else ""
    if e.get("start_time") and not e.get("all_day"):
        when += f" {e['start_time']}"
    who = " and ".join(str(k).title() for k in e.get("who", []))
    return f"'{e.get('title')}'{when}{', ' + who if who else ''} ({e['id']})"


def _invited(ev) -> str:
    return f" - invite to {', '.join(ev.attendees)}" if ev.attendees else " - no invite"


def summary(res: dict) -> str:
    changes = [f"{res[k]} {word}" for k, word in (("created", "added"), ("updated", "changed"), ("deleted", "removed"),
                                                  ("errors", "FAILED")) if res[k]]
    return (f"Calendar checked: {', '.join(changes) if changes else 'nothing to change'}. "
            f"{res['unchanged']} already up to date, {res['skipped']} not needed (past, or not for the calendar).")


def _put(eid: str, rec: dict) -> None:
    with fe.locked(fe.SYNC_PATH, {"calendar": {}}) as sy:
        sy.setdefault("calendar", {})[eid] = rec


def sync_files(backend: cb.CalendarBackend, e: dict, led: dict, uid: str) -> dict:
    """Make the Outlook entry's attachments match the entry's. Returns {stored file: Outlook attachment id}.
    Only files this writer added are ever removed; a file added by hand in Outlook is left alone."""
    have = dict(led.get("files") or {})
    want = {r["file"]: r for r in e.get("attachments") or [] if fa.path_of(e["id"], r).is_file()}
    for f in [f for f in have if f not in want]:
        backend.remove_attachment(uid, have.pop(f))
        log.info(f"DETACH {e['id']} {f}")
    new = [f for f in want if f not in have]
    if new:
        there = {a["name"]: a["id"] for a in backend.list_attachments(uid)}
        for f in new:
            have[f] = there.get(f) or backend.add_attachment(uid, f, fa.path_of(e["id"], want[f]).read_bytes())
            log.info(f"ATTACH {e['id']} {f}")
    return have


def create_with_files(backend: cb.CalendarBackend, e: dict, ev: cb.CalEvent, record) -> str:
    """Graph emails the invitation as soon as there are attendees, so: create without them, attach, then invite."""
    if not e.get("attachments"):
        return backend.create(ev)
    emails, ev.attendees = ev.attendees, []
    try:
        uid = backend.create(ev)
    finally:
        ev.attendees = emails
    led = {"uid": uid, "calendar": ev.calendar, "status": "Error", "error": "attaching files",
           "invite_pending": bool(emails), "files": {}}
    record(e["id"], led)
    led["files"] = sync_files(backend, e, led, uid)
    if emails:
        backend.set_attendees(uid, emails)
    return uid


def sync(backend: cb.CalendarBackend, today: date | None = None, dry: bool = False) -> dict:
    today = today or date.today()
    cfg = fe.load_config()
    settings = cfg["settings"]
    ledger = fe.read_json(fe.SYNC_PATH, {}).get("calendar", {})
    res = {"created": 0, "updated": 0, "deleted": 0, "unchanged": 0, "skipped": 0, "errors": 0}

    def record(eid, rec):
        ledger[eid] = rec
        if not dry:
            _put(eid, rec)

    for e in cfg["entries"]:
        eid = e["id"]
        led = ledger.get(eid) or {}
        uid = led.get("uid")
        gone = led.get("status") in ("Cancelled", "Removed")
        try:
            wants_cal = (e["send_to"] in ("Cal", "Both") and not e.get("cancelled")
                         and e.get("section") != fe.PERSONAL)
            if not wants_cal:
                if uid and not gone:
                    ev = to_event(e, settings)
                    ev.calendar = led.get("calendar") or ev.calendar
                    ev.uid = uid
                    backend.delete(ev)
                    status = "Cancelled" if e.get("cancelled") else "Removed"
                    record(eid, {**led, "status": status, "last_synced": fe.now_iso(), "error": None})
                    log.info(f"Removed from calendar: {_what(e)} - " + ("entry cancelled" if e.get("cancelled") else "no longer goes to the calendar"))
                    res["deleted"] += 1
                else:
                    res["skipped"] += 1
                continue
            ev = to_event(e, settings)
            h = fe.sync_hash(e)
            ended = (fe.pdate(e.get("end_date")) or fe.pdate(e["start_date"])) < today - timedelta(days=1)
            if not uid or gone:
                if ended and not e.get("repeats_yearly"):
                    res["skipped"] += 1
                    continue
                taken = {r["uid"] for k, r in ledger.items() if k != eid and r.get("uid")}
                found = backend.find(ev, exclude=taken)
                new_uid = found or create_with_files(backend, e, ev, record)
                files = sync_files(backend, e, ledger.get(eid) if not found else {}, new_uid) if e.get("attachments") else {}
                record(eid, {"uid": new_uid, "hash": h, "status": "Synced", "last_synced": fe.now_iso(),
                             "calendar": ev.calendar, "error": None, **({"files": files} if files else {})})
                if found:
                    log.info(f"Already in the calendar, linked without adding again: {_what(e)}")
                    res["unchanged"] += 1
                else:
                    log.info(f"Added to calendar: {_what(e)}{_invited(ev)}")
                    res["created"] += 1
                continue
            if led.get("calendar") and led["calendar"] != ev.calendar:
                old = cb.CalEvent(**{**ev.__dict__, "calendar": led["calendar"], "uid": uid})
                backend.delete(old)
                new_uid = create_with_files(backend, e, ev, record)
                files = (ledger.get(eid) or {}).get("files") if e.get("attachments") else {}
                record(eid, {"uid": new_uid, "hash": h, "status": "Synced", "last_synced": fe.now_iso(),
                             "calendar": ev.calendar, "error": None, **({"files": files} if files else {})})
                log.info(f"Moved to calendar {ev.calendar} (from {led['calendar']}): {_what(e)}")
                res["updated"] += 1
                continue
            if led.get("hash") != h or led.get("status") == "Error":
                if ended and not e.get("repeats_yearly"):
                    if led.get("files") and not e.get("attachments"):
                        record(eid, {**led, "files": sync_files(backend, e, led, uid)})
                    res["skipped"] += 1
                    continue
                ev.uid = uid
                try:
                    if e.get("attachments") or led.get("files"):
                        led = {**led, "files": sync_files(backend, e, led, uid)}
                        record(eid, led)
                    backend.update(ev)
                    if led.get("invite_pending"):
                        if ev.attendees:
                            backend.set_attendees(uid, ev.attendees)
                        led = {**led, "invite_pending": False}
                    if settings.get("invite_attendees", True):
                        ev.uid = uid
                        added, removed = backend.sync_attendees(uid, ev.attendees, list(FAMILY_EMAILS.values()))
                        if added or removed:
                            log.info(f"Guest list changed: {_what(e)}" + (f" - invited {', '.join(added)}" if added else "")
                                     + (f" - removed {', '.join(removed)}" if removed else ""))
                    record(eid, {**led, "hash": h, "status": "Synced", "last_synced": fe.now_iso(),
                                 "calendar": ev.calendar, "error": None})
                    log.info(f"Changed in calendar: {_what(e)}")
                    res["updated"] += 1
                except cb.BackendError as ex:
                    if not isinstance(ex, cb.NotFoundError):
                        raise
                    log.warning(f"Deleted by hand in the calendar, adding it again: {_what(e)}")
                    ev.uid = ""
                    new_uid = create_with_files(backend, e, ev, record)
                    files = (ledger.get(eid) or {}).get("files") if e.get("attachments") else {}
                    record(eid, {"uid": new_uid, "hash": h, "status": "Synced", "last_synced": fe.now_iso(),
                                 "calendar": ev.calendar, "error": None, **({"files": files} if files else {})})
                    log.info(f"Added to calendar again: {_what(e)}{_invited(ev)}")
                    res["created"] += 1
            else:
                if led.get("files") and not e.get("attachments"):
                    record(eid, {**led, "files": sync_files(backend, e, led, uid)})
                res["unchanged"] += 1
        except cb.AuthError:
            raise
        except cb.BackendError as ex:
            res["errors"] += 1
            log.error(f"FAILED for {_what(e)}: {ex}")
            led = ledger.get(eid) or led
            record(eid, {**led, "status": "Error", "error": str(ex)[:200], "last_attempt": fe.now_iso(),
                         "attempts": int(led.get("attempts", 0)) + 1})
    return res


TEST_PREFIX = "[MYAPP TEST]"


def cleanup(settings: dict) -> int:
    backend = cb.get_backend(settings.get("calendar_backend", "outlook"))
    if not hasattr(backend, "delete_by_prefix"):
        print("Cleanup is not available for this calendar backend.")
        return 1
    n = backend.delete_by_prefix(settings["calendars"].get("default", "Calendar"), TEST_PREFIX)
    print(f"Removed {n} test entries.")
    return 0


def self_test(settings: dict, keep: bool = False) -> int:
    """Create three throw-away entries, read back what Calendar really stored, then delete them (unless keep)."""
    backend = cb.get_backend(settings.get("calendar_backend", "outlook"))
    if not hasattr(backend, "read_back"):
        print("Self-test is not available for this calendar backend.")
        return 1
    cal = settings["calendars"].get("default", "Calendar")
    d = date.today() + timedelta(days=400)
    base = datetime.combine(d, datetime.min.time())
    tests = [
        cb.CalEvent(cal, f"{TEST_PREFIX} all-day one day", base, base, True, show_as="Free", alert_minutes=1440),
        cb.CalEvent(cal, f"{TEST_PREFIX} all-day 3 days", base, base + timedelta(days=2), True, show_as="Busy"),
        cb.CalEvent(cal, f"{TEST_PREFIX} timed out-of-office", base + timedelta(hours=9),
                    base + timedelta(hours=11), False, show_as="Out of Office", alert_minutes=15),
    ]
    made = []
    try:
        for ev in tests:
            ev.uid = backend.create(ev)
            made.append(ev)
            print(f"\n{ev.summary}\n   wrote: start {ev.start:%a %d %b %H:%M}  end {ev.end:%a %d %b %H:%M}  all-day={ev.all_day}  "
                  f"show_as={ev.show_as}  alert={ev.alert_minutes}")
            print("   Calendar says:", backend.read_back(cal, ev.uid))
    finally:
        if not keep:
            for ev in made:
                try:
                    backend.delete(ev)
                except cb.BackendError as ex:
                    print("   (could not delete a test entry - remove it by hand):", ev.summary, ex)
    print("\nCheck in Outlook (the test entries are in your calendar for a year ahead, on the date printed above):\n"
          "  * 'all-day one day' must sit on ONE day only and 'all-day 3 days' on exactly THREE days\n"
          "    (run with --keep so the entries stay for you to look at)\n"
          "  * availability should read free / busy / oof; alarms 1440 (all-day) and 15 (timed)")
    print("\nTest entries were KEPT. Look at them, then run:  calendar_writer.py --cleanup" if keep
          else "\nAll three test entries were deleted.")
    return 0


def alert_sign_in_expired(now: datetime | None = None) -> bool:
    """Tell Admin by iMessage, once per day and only 07:00-22:00, that the Microsoft sign-in has expired. True if sent."""
    now = now or datetime.now()
    if send_imessage is None or not (ALERT_FROM_HOUR <= now.hour < ALERT_TO_HOUR):
        return False
    today = now.date().isoformat()
    try:
        if json.loads(ALERT_PATH.read_text()).get("date") == today:
            return False
    except (OSError, ValueError):
        pass
    msg = ("⚠️ MYAPP - calendar sync has stopped: the Microsoft sign-in for Outlook has expired.\n"
           f"On the server run:\n{SIGN_IN_FIX}")
    if not send_imessage(ADMIN_IDENTITY, msg, log=log):
        return False
    ALERT_PATH.write_text(json.dumps({"date": today, "sent": now.isoformat(timespec="seconds")}))
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--keep", action="store_true", help="with --self-test: leave the test entries in Calendar")
    ap.add_argument("--cleanup", action="store_true", help="remove the [MYAPP TEST] entries")
    args = ap.parse_args()
    cfg = fe.load_config()
    settings = cfg["settings"]
    if args.cleanup:
        return cleanup(settings)
    if args.self_test:
        return self_test(settings, keep=args.keep)
    if not args.dry_run:
        try:
            n = fe.purge_expired_attachments(outbox=Path.home() / "Pictures" / "myapp_outbox")
            if n:
                log.info(f"Attachments: {n} expired or unused file(s) deleted")
        except Exception:
            log.exception("Attachment purge failed")
        try:
            from shared import family_files as ff
            n = ff.purge()
            if n:
                log.info(f"Family Files: {n} expired file(s) deleted")
        except Exception:
            log.exception("Family Files purge failed")
    if args.dry_run:
        backend = cb.DryRunBackend()
    else:
        backend = cb.get_backend(settings.get("calendar_backend", "outlook"))
    try:
        res = sync(backend, dry=args.dry_run)
    except Exception as ex:
        log.exception("Calendar writer failed")
        write_system_status(SERVICE, "error", error=str(ex)[:200])
        if isinstance(ex, cb.AuthError):
            try:
                if alert_sign_in_expired():
                    log.warning("Sign-in alert sent to Admin")
            except Exception:
                log.exception("Could not send the sign-in alert")
        return 1
    log.info(summary(res))
    if sys.stdout.isatty():
        print(res)
    if not args.dry_run:
        write_system_status(SERVICE, "warn" if res["errors"] else "ok",
                            error=f"{res['errors']} entries failed to sync" if res["errors"] else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
