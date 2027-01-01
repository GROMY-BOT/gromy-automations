#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Events web page (Roadmap R16 / R22)
webadmin2/family_events.py

"""
from __future__ import annotations

import copy
import io
import json
import logging
import sys
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from shared import family_events_store as fe
from shared import fe_attachments as fa
import family_events_ui as ui
from shared import fe_doc_extract as _doc_ex

log = logging.getLogger(__name__)

PAGE = "family_events"
_REFRESH_META = '<meta http-equiv="refresh" content="900">'
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _r_compact(r: dict) -> str:
    """Serialise a TYPE_DEFAULTS reminder dict to the compact prompt notation.
    cc → {k:c,day:...,t:...}  cd → {k:d,n:...,u:...,t:...}  cm → {k:b,n:...,u:...}
    """
    k = r.get("k")
    if k == "c":
        return "{k:c,day:" + r["day"] + ",t:" + r["t"] + "}"
    if k == "d":
        return "{k:d,n:" + str(r["n"]) + ",u:" + r["u"] + ",t:" + r["t"] + "}"
    if k == "b":
        return "{k:b,n:" + str(r["n"]) + ",u:" + r["u"] + "}"
    return str(r)


_GEM_KEYS = ("title", "start_date", "end_date", "start_time", "end_time", "all_day", "location", "notes", "who",
             "type", "send_to", "show_as", "cal_alert", "msg_reminders", "repeats_yearly", "section", "timezone",
             "end_timezone", "msg_text")
_GEM_REM_KEYS = ("k", "n", "u", "day", "t", "text")

def _gemini_error_text(result):
    """Message shown on the page for a failed Gemini call. A 503 means Google's model is overloaded."""
    if str(getattr(result, "error_detail", "") or "").startswith("503"):
        return "Gemini is busy, try again in a few minutes."
    return f"Gemini error: {result.error}"


_P_TITLE = (
            "- title: short descriptive event name — describe the activity, not just the venue or organiser.\n"
"  Good: 'Dinner at The Example Room', 'Lunch at Example Cafe', 'Child1 Sport B Tournament'\n"
"  Bad:  'The Example Room – Our Grill', 'ABC Otherton Sport B', 'Pizza Express'\n"
)

_P_TIMES = (
            "- start_time/end_time: 24-hour HH:MM; extract if given in text, or estimate:\n"
"  Meal / Dining or Sport / Activity with no explicit end time → start_time + 2 hours.\n"
"  All other types: null if no end time appears.\n"
)

_P_TZ = (
            "- timezone / end_timezone: IANA zone names. timezone is the zone of start_time and end_timezone is the\n"
            "  zone of end_time. Store each time as the local clock time AT THAT PLACE - the system converts.\n"
            "  For Air Travel always give BOTH. Read the DEPARTURE airport / city (airport code, airport name or city,\n"
            "  e.g. LHR, Heathrow, 'London') and the ARRIVAL airport / city, and give the IANA zone of each place:\n"
            "  timezone = departure place, end_timezone = arrival place (use \"Europe/London\" for UK airports). Airline\n"
            "  tickets print every time as the LOCAL time at that airport, so never convert the times yourself.\n"
            "  Do not worry about summer / winter clock changes: the zone name already covers them for that date.\n"
            "  Put the route in location as 'Departure airport to Arrival airport (CODE)' when the text gives it.\n"
            "  Examples: 'departs LHR 10:15, arrives Athens 16:05' -> start_time:\"10:15\", timezone:\"Europe/London\",\n"
            "                                                       end_time:\"16:05\", end_timezone:\"Europe/Athens\"\n"
            "            'departs JFK 14:00 ET, arrives LHR 02:00' -> timezone:\"America/New_York\", end_timezone:\"Europe/London\"\n"
            "  Every other kind of event (not Air Travel): UK local times (GMT in winter, BST in summer) are the\n"
            "  default, so leave BOTH null and do not convert.\n"
)

_P_TYPE_SECTION = (
            "- type: must be exactly one of these values (pick the best match):\n"
"    Birthday, Anniversary, Renewal, Subscription, Reminder, Meal / Dining,\n"
"    Concert / Show, Holiday / Travel, Air Travel, Party, School, School Holiday, Bank Holiday,\n"
"    Sport / Activity, Medical, Meeting, Shopping, Family, Other\n"
"  Examples: restaurant booking or dinner = Meal / Dining; gig or theatre = Concert / Show;\n"
"  flight or airport = Air Travel; trip, hotel or holiday = Holiday / Travel;\n"
"  kids sport = Sport / Activity; doctor = Medical\n"
            "- section: derive from type using this map:\n"
"    Birthday->birthdays, Anniversary->anniversaries, Renewal->reminders,\n"
"    Subscription->reminders, Reminder->reminders, Party->parties,\n"
"    Meal / Dining->bookings, Concert / Show->bookings, Holiday / Travel->bookings, Air Travel->bookings,\n"
"    School->school, School Holiday->schoolholidays, Bank Holiday->bank,\n"
"    Sport / Activity->other, Medical->other, Meeting->other,\n"
"    Shopping->other, Family->other, Other->other\n"
)

_P_ALLOWED = (
            "Allowed values - use ONLY these exact values; never invent a value or copy a placeholder:\n"
            "- Return only these keys, no others: " + ", ".join(_GEM_KEYS) + "\n"
            "- type: " + " | ".join(fe.ALL_TYPES) + "\n"
            "- section: " + " | ".join(sorted(set(fe.TYPE_SECTION.values()))) + " (the one the type maps to, per the map above)\n"
            "- send_to: " + " | ".join(fe.SEND_TO) + "\n"
            "- show_as: " + " | ".join(fe.SHOW_AS) + "\n"
            "- cal_alert: 15, 60 or 1440 (integer minutes), or null\n"
            "- who: any of \"Admin\", \"Adult2\", \"Child1\" - no other names\n"
            "- all_day, repeats_yearly: true or false (JSON booleans)\n"
            "- start_date, end_date: YYYY-MM-DD; start_time, end_time: HH:MM (24-hour) or null\n"
            "- timezone, end_timezone: an IANA name such as Europe/Paris, or null (see the time zone rule)\n"
            "- msg_reminders items use only these key sets: "
            "{\"k\":\"b\",\"n\":<number>,\"u\":\"minute|hour|day|week\",\"text\":\"...\"}, "
            "{\"k\":\"c\",\"day\":\"same|prior\",\"t\":\"HH:MM\",\"text\":\"...\"}, "
            "{\"k\":\"d\",\"n\":<number>,\"u\":\"day|week\",\"t\":\"HH:MM\",\"text\":\"...\"}. "
            "The amount is always under the key \"n\" - never \"d\", \"amount\" or \"value\".\n"
)

_P_CAL = (
            "- cal_alert: 15, 60 or 1440 minutes; use 1440 for Air Travel (24h check-in); use 60 if unclear\n"
)

_P_NOTES = (
            "- notes: for Air Travel include the original itinerary verbatim (e.g. 'BA117 LHR 10:30 \u2192 JFK\n"
            "  13:45 ET') so times can be verified against booking documents.\n"
            "  For other types use notes for booking references and key details.\n"
)

def _p_reminder_rules() -> str:
    """msg_reminders + msg_text prompt rules, shared by +AI and ++AI Multi (timings come from
    fe.TYPE_DEFAULTS)."""
    return (
            "- msg_reminders: up to 3 reminder objects. Each MUST include a \"text\" field with a message\n"
            "  appropriate to that reminder's timing — do not leave text blank. Examples:\n"
            "    {\"k\":\"b\",\"n\":1,\"u\":\"day\",\"text\":\"\U0001f37d\ufe0f Dinner at The Shard tomorrow at 7:30pm \u2014 arrive early for security!\"}\n"
            "    {\"k\":\"b\",\"n\":2,\"u\":\"hour\",\"text\":\"\U0001f37d\ufe0f Dinner at The Shard in 2 hours \u2014 heading out soon?\"}\n"
            "    {\"k\":\"c\",\"day\":\"prior\",\"t\":\"09:00\",\"text\":\"\U0001f382 Child1's birthday tomorrow \u2014 don't forget!\"}\n"
            "  Available timing types:\n"
            "    {\"k\":\"b\",\"n\":15,\"u\":\"minute\"} = 15 min before start\n"
            "    {\"k\":\"b\",\"n\":1,\"u\":\"hour\"} = 1 hour before start\n"
            "    {\"k\":\"b\",\"n\":2,\"u\":\"hour\"} = 2 hours before start\n"
            "    {\"k\":\"b\",\"n\":3,\"u\":\"hour\"} = 3 hours before start\n"
            "    {\"k\":\"b\",\"n\":1,\"u\":\"day\"} = 1 day before start\n"
            "    {\"k\":\"c\",\"day\":\"same\",\"t\":\"07:00\"} = same day at 07:00\n"
            "    {\"k\":\"c\",\"day\":\"same\",\"t\":\"09:00\"} = same day at 09:00\n"
            "    {\"k\":\"c\",\"day\":\"prior\",\"t\":\"09:00\"} = day before at 09:00\n"
            "    {\"k\":\"c\",\"day\":\"prior\",\"t\":\"17:00\"} = day before at 17:00\n"
            "    {\"k\":\"d\",\"n\":7,\"u\":\"day\",\"t\":\"09:00\"} = 7 days before at 09:00\n"
            "    {\"k\":\"d\",\"n\":14,\"u\":\"day\",\"t\":\"09:00\"} = 14 days before at 09:00\n"
            "    {\"k\":\"d\",\"n\":21,\"u\":\"day\",\"t\":\"09:00\"} = 21 days before at 09:00\n"
            "    {\"k\":\"d\",\"n\":1,\"u\":\"week\",\"t\":\"09:00\"} = 1 week before at 09:00\n"
            "  Use EXACTLY these defaults per event type:\n"
            + "".join(
                "  {}: [{}]\n".format(t, ",".join(_r_compact(r) for r in rs))
                for t, rs in fe.TYPE_DEFAULTS.items()
            ) +
            "  For all types: write a friendly, natural iMessage fitting the event title and timing.\n"
"  Use emoji to match the activity (e.g. \u26f8\ufe0f for skating, \U0001f363 for sushi, \U0001f382 for birthdays).\n"
            "- msg_text: a short, friendly iMessage about this event. Reference the actual event date\n"
            "  (use start_date \u2014 not 'today' or 'tomorrow').\n"
            "  E.g. '\U0001f363 Lunch at Example Cafe on 13 Dec at 2pm \u2014 reservation REF000000!' or\n"
            "  '\U0001f3be Tennis on Sat 15 Nov at 1pm \u2014 Pitch 2, Example Park'\n"
            "  Use emoji to match the activity. Under 300 chars.\n"
    )





async def _bulk_delete(fe, ids, actor_name, kick, sleep):
    """Cancel the entries (that stops their reminders and queues the Calendar removal), wait for the calendar
    writer to confirm the Calendar items are gone, then delete the records.  Entries created automatically
    (school fixtures, bank holidays, Spond) are only cancelled: deleted, they would simply be imported again."""
    cfg = fe.load_config()
    by_id = {e["id"]: e for e in cfg["entries"]}
    ids = [i for i in dict.fromkeys(ids) if i in by_id]
    for i in ids:
        if not by_id[i].get("cancelled"):
            try:
                fe.cancel_entry(i, actor_name)
            except fe.StoreError:
                pass

    def pending():
        led = fe.read_json(fe.SYNC_PATH, {}).get("calendar", {})
        return [i for i in ids if (led.get(i) or {}).get("uid") and (led.get(i) or {}).get("status") not in ("Cancelled", "Removed")]

    for _ in range(4):
        if not pending():
            break
        kick()
        for _ in range(12):
            await sleep(1)
            if not pending():
                break
    waiting = set(pending())
    deleted, cancelled_only = [], []
    for i in ids:
        if i in waiting:
            continue
        if by_id[i].get("import_key") or by_id[i].get("imported"):
            cancelled_only.append(i)
            continue
        try:
            fe.delete_entry(i, actor_name)
            deleted.append(i)
        except fe.StoreError:
            waiting.add(i)
    if deleted:
        gone = set(deleted)
        with fe.locked(fe.SYNC_PATH, {"calendar": {}}) as sy:
            for i in gone:
                (sy.get("calendar") or {}).pop(i, None)
        with fe.locked(fe.REMINDERS_PATH, {"sent": {}, "meta": {}}) as rl:
            rl["sent"] = {k: v for k, v in (rl.get("sent") or {}).items() if k.split("|", 1)[0] not in gone}
    return {"deleted": len(deleted), "cancelled_only": len(cancelled_only), "waiting": len(waiting), "requested": len(ids)}


def _rem_key(r: dict):
    return (r.get("k"), r.get("n"), r.get("u"), r.get("day"), r.get("t"))


def _repair_reminder_keys(r: dict) -> None:
    """Gemini sometimes writes the amount of a timed reminder under the wrong key (e.g. "d": 14 instead of
    "n": 14 — seen in +AI item ai-20261220-115405, which then failed Approve with 'no amount').
    Move a stray amount key to "n" when "n" is absent."""
    if r.get("k") in ("b", "d") and r.get("n") in (None, ""):
        for alt in ("d", "amount", "value", "num"):
            if r.get(alt) not in (None, ""):
                r["n"] = r.pop(alt)
                break


def _ci_pick(value, allowed):
    """The allowed value that equals `value` ignoring case and spacing, else None."""
    v = " ".join(str(value or "").split()).lower()
    return next((a for a in allowed if a.lower() == v), None)


_AIRPORT_ZONES = {
    **dict.fromkeys(("LHR", "LGW", "STN", "LTN", "LCY", "SEN", "MAN", "BHX", "EDI", "GLA", "BRS", "NCL", "LPL", "EMA", "LBA", "SOU", "BFS", "ABZ"), "Europe/London"),
    **dict.fromkeys(("DUB", "ORK", "SNN"), "Europe/Dublin"), "LIS": "Europe/Lisbon", "OPO": "Europe/Lisbon", "FAO": "Europe/Lisbon",
    **dict.fromkeys(("CDG", "ORY", "AMS", "BRU", "FRA", "MUC", "BER", "HAM", "DUS", "ZRH", "GVA", "VIE", "MAD", "BCN", "AGP", "PMI", "ALC", "FCO", "MXP", "VCE", "NAP", "CPH", "OSL", "ARN", "PRG", "BUD", "WAW", "NCE", "LYS", "MRS", "TLS"), "Europe/Paris"),
    **dict.fromkeys(("ATH", "HER", "SKG", "RHO", "CFU", "JMK", "JTR", "HEL", "OTP", "SOF", "LCA", "PFO", "TLV"), "Europe/Athens"),
    "IST": "Europe/Istanbul", "SAW": "Europe/Istanbul", "CAI": "Africa/Cairo", "SSH": "Africa/Cairo", "HRG": "Africa/Cairo",
    "NBO": "Africa/Nairobi", "MBA": "Africa/Nairobi", "ADD": "Africa/Nairobi", "DAR": "Africa/Nairobi", "ZNZ": "Africa/Nairobi", "EBB": "Africa/Nairobi",
    "JNB": "Africa/Johannesburg", "CPT": "Africa/Johannesburg", "MRU": "Indian/Mauritius",
    **dict.fromkeys(("DXB", "AUH", "SHJ", "DWC", "MCT"), "Asia/Dubai"), "DOH": "Asia/Qatar",
    **dict.fromkeys(("DEL", "BOM", "BLR", "MAA", "CCU", "HYD"), "Asia/Kolkata"), "BKK": "Asia/Bangkok", "HKT": "Asia/Bangkok", "SIN": "Asia/Singapore",
    "HKG": "Asia/Hong_Kong", "NRT": "Asia/Tokyo", "HND": "Asia/Tokyo", "KIX": "Asia/Tokyo", "PER": "Australia/Perth",
    **dict.fromkeys(("SYD", "MEL", "BNE"), "Australia/Sydney"), "AKL": "Pacific/Auckland",
    **dict.fromkeys(("JFK", "EWR", "LGA", "BOS", "IAD", "DCA", "PHL", "ATL", "MIA", "MCO", "FLL", "TPA", "CLT"), "America/New_York"),
    **dict.fromkeys(("ORD", "MDW", "DFW", "IAH", "AUS", "MSY", "MSP"), "America/Chicago"), "DEN": "America/Denver",
    **dict.fromkeys(("LAX", "SFO", "SAN", "SEA", "LAS", "PDX"), "America/Los_Angeles"), "YYZ": "America/Toronto", "YUL": "America/Toronto",
    "GRU": "America/Sao_Paulo", "GIG": "America/Sao_Paulo", "KEF": "Atlantic/Reykjavik",
}
_PLACE_ZONES = {
    "london": "Europe/London", "heathrow": "Europe/London", "gatwick": "Europe/London", "manchester": "Europe/London", "edinburgh": "Europe/London",
    "dublin": "Europe/Dublin", "lisbon": "Europe/Lisbon", "paris": "Europe/Paris", "amsterdam": "Europe/Paris", "frankfurt": "Europe/Paris",
    "madrid": "Europe/Paris", "barcelona": "Europe/Paris", "rome": "Europe/Paris", "athens": "Europe/Athens", "istanbul": "Europe/Istanbul",
    "cairo": "Africa/Cairo", "nairobi": "Africa/Nairobi", "johannesburg": "Africa/Johannesburg",
    "mauritius": "Indian/Mauritius",
    "dubai": "Asia/Dubai", "abu dhabi": "Asia/Dubai", "doha": "Asia/Qatar", "hamad": "Asia/Qatar", "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata",
    "bangkok": "Asia/Bangkok", "singapore": "Asia/Singapore", "hong kong": "Asia/Hong_Kong", "tokyo": "Asia/Tokyo", "perth": "Australia/Perth",
    "sydney": "Australia/Sydney", "melbourne": "Australia/Sydney", "auckland": "Pacific/Auckland", "new york": "America/New_York",
    "boston": "America/New_York", "miami": "America/New_York", "chicago": "America/Chicago", "los angeles": "America/Los_Angeles",
    "san francisco": "America/Los_Angeles", "toronto": "America/Toronto", "sao paulo": "America/Sao_Paulo",
}


def _route_places(text: str) -> list:
    """Zones of the places named in 'A to B' / 'A - B' / 'from A to B' route text, in order of appearance (codes first)."""
    import re
    t = str(text or "")
    found = []
    for m in re.finditer(r"\b([A-Z]{3})\b", t):
        z = _AIRPORT_ZONES.get(m.group(1))
        if z:
            found.append((m.start(), z))
    low = t.lower()
    for name, z in _PLACE_ZONES.items():
        for m in re.finditer(r"\b" + re.escape(name) + r"\b", low):
            found.append((m.start(), z))
    found.sort()
    out = []
    for _, z in found:
        if not out or out[-1] != z or len(out) < 2:
            out.append(z)
    return out


def _infer_air_zones(entry: dict) -> list:
    """Air Travel only. Fill a missing timezone / end_timezone from the route in location, then title ("Heathrow to Athens (ATH)",
    "Flight QR 010 from London to Doha"): the first place named is the departure, the last the arrival.  Only blanks are filled -
    zones the AI supplied are respected.  Returns a list of notes for the log."""
    if entry.get("type") != "Air Travel" or entry.get("all_day"):
        return []
    if entry.get("timezone") and entry.get("end_timezone"):
        return []
    for text in (entry.get("location"), entry.get("title")):
        places = _route_places(text)
        if len(places) >= 2:
            dep, arr = places[0], places[-1]
            notes = []
            if not entry.get("timezone"):
                entry["timezone"] = dep; notes.append(f"timezone None -> {dep} (from the route)")
            if not entry.get("end_timezone"):
                entry["end_timezone"] = arr; notes.append(f"end_timezone None -> {arr} (from the route)")
            return notes
    return []


def _sanitise_gemini_entry(entry) -> list:
    """Force a Gemini-produced entry into the shape the store accepts, in place.  Drops unknown keys, makes every
    enumerated value valid (section is always derived from the type), normalises who / booleans / timezone /
    dates / times and trims reminders to k, n, u, day, t, text.  Returns (and logs) a list of the corrections.
    Used by BOTH +AI and ++AI Multi (Gemini path); never run on ICS imports."""
    if not isinstance(entry, dict):
        return []
    fixes = []
    for k in [k for k in entry if k not in _GEM_KEYS]:
        entry.pop(k)
        fixes.append(f"dropped unknown field {k!r}")
    for k in ("title", "location", "notes", "msg_text"):
        if entry.get(k) is not None and not isinstance(entry[k], str):
            entry[k] = str(entry[k])
    ty = entry.get("type")
    if ty not in fe.ALL_TYPES:
        entry["type"] = _ci_pick(ty, fe.ALL_TYPES) or "Other"
        fixes.append(f"type {ty!r} -> {entry['type']!r}")
    sec = fe.section_for(entry["type"])
    if entry.get("section") != sec:
        if entry.get("section") not in fe.SECTIONS:
            fixes.append(f"section {entry.get('section')!r} -> {sec!r}")
        entry["section"] = sec
    for k, allowed, dflt in (("send_to", fe.SEND_TO, "Both"), ("show_as", fe.SHOW_AS, "Busy")):
        if entry.get(k) not in allowed:
            old = entry.get(k)
            entry[k] = _ci_pick(old, allowed) or dflt
            fixes.append(f"{k} {old!r} -> {entry[k]!r}")
    who = [w.strip().lower() for w in (entry.get("who") or []) if isinstance(w, str)]
    who = list(dict.fromkeys(w for w in who if w in ("admin", "adult2", "child1")))
    if who != entry.get("who"):
        fixes.append(f"who {entry.get('who')!r} -> {who!r}")
    entry["who"] = who
    for k in ("all_day", "repeats_yearly"):
        v = entry.get(k)
        if isinstance(v, str):
            entry[k] = v.strip().lower() in ("true", "yes", "1")
            fixes.append(f"{k} {v!r} -> {entry[k]!r}")
        else:
            entry[k] = bool(v)
    ca = entry.get("cal_alert")
    if ca in ("", "none"):
        entry["cal_alert"] = None
    elif ca is not None and not isinstance(ca, bool):
        try:
            entry["cal_alert"] = int(ca)
        except (TypeError, ValueError):
            entry["cal_alert"] = None
            fixes.append(f"cal_alert {ca!r} -> None")
    elif isinstance(ca, bool):
        entry["cal_alert"] = None
        fixes.append(f"cal_alert {ca!r} -> None")
    for tzk in ("timezone", "end_timezone"):
        tz = entry.get(tzk)
        if tz:
            try:
                from zoneinfo import ZoneInfo
                ZoneInfo(str(tz))
            except Exception:
                entry[tzk] = None
                fixes.append(f"{tzk} {tz!r} -> None")
        else:
            entry[tzk] = None
    fixes.extend(_infer_air_zones(entry))
    for k in ("start_date", "end_date"):
        v = entry.get(k)
        d = fe.pdate(v) if v else None
        if not d and isinstance(v, str):
            try:
                d = datetime.strptime(v.strip(), "%Y-%m-%d").date()
            except ValueError:
                d = None
        if d:
            entry[k] = d.isoformat()
    for k in ("start_time", "end_time"):
        if entry.get(k):
            t = fe.ptime(entry[k])
            if t:
                entry[k] = fe.tstr(t)
            else:
                fixes.append(f"{k} {entry[k]!r} -> None")
                entry[k] = None
    rems = entry.get("msg_reminders")
    if not isinstance(rems, list):
        rems = []
    clean = []
    for r in rems:
        if not isinstance(r, dict):
            fixes.append("dropped a non-object reminder")
            continue
        _repair_reminder_keys(r)
        extra = [k for k in r if k not in _GEM_REM_KEYS]
        if extra:
            fixes.append(f"reminder keys dropped: {extra}")
        clean.append({k: r[k] for k in _GEM_REM_KEYS if k in r})
    entry["msg_reminders"] = clean
    if fixes:
        log.info("Gemini output corrected (%s): %s", str(entry.get("title"))[:60], "; ".join(fixes))
    return fixes


def _apply_type_defaults(entry: dict) -> None:
    """Make entry['msg_reminders'] the TYPE_DEFAULTS timings for its type (authoritative),
    keeping any reminder wording Gemini supplied for the SAME timing (no positional guess;
    a reminder with no text falls back to the entry's msg_text / default message).  Stray amount
    keys in Gemini's reminders are repaired first.  Types with no defaults keep whatever Gemini
    returned (repaired).  Used by BOTH +AI (/api/fe/ai_entry) and ++AI Multi (Gemini path)."""
    gem = [g for g in (entry.get("msg_reminders") or []) if isinstance(g, dict)]
    for g in gem:
        _repair_reminder_keys(g)
    defs = fe.TYPE_DEFAULTS.get(entry.get("type"))
    if not defs:
        if gem:
            entry["msg_reminders"] = gem
        return
    by_key = {_rem_key(g): g for g in gem}
    out = []
    for d in defs:
        r = copy.deepcopy(d)
        g = by_key.get(_rem_key(d))
        txt = (g or {}).get("text")
        if isinstance(txt, str) and txt.strip():
            r["text"] = txt.strip()
        out.append(r)
    entry["msg_reminders"] = out


def register(app, *, check, user_access, base):

    _collector = {}

    def refresh_state():
        """Re-render family_events_state.json now (best effort) so the handlers see a console edit at once."""
        try:
            mod = _collector.get("m")
            if mod is None:
                import importlib.util
                path = fe.BASE_DIR / "collectors" / "family_events_collector.py"
                spec = importlib.util.spec_from_file_location("family_events_collector_web", path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _collector["m"] = mod
            mod.render_state()
        except Exception as ex:
            print(f"[family_events] state refresh skipped: {ex}", file=sys.stderr)

    def who_am_i(request: Request, need: str = "view"):
        user = check(request, PAGE, need)
        if user is None:
            return None, JSONResponse({"ok": False, "error": "Please log in again."}, 401)
        if user == "forbidden":
            return None, JSONResponse({"ok": False, "error": "You do not have access to that."}, 403)
        return user, None

    def actor_of(user):
        role = user.get("role", "")
        return {"role": role, "level": user_access(user, PAGE), "owner": fe.ROLE_OWNER.get(role),
                "is_admin": role == "admin", "name": user.get("display", role.title())}

    def can_view(a, e) -> bool:
        if e["section"] != fe.PERSONAL:
            return True
        if e.get("owner") == "admin":
            return a["is_admin"]
        return a["level"] == "full" or a["is_admin"] or e.get("owner") == a["owner"]

    def can_edit(a, e) -> bool:
        if e["section"] == fe.PERSONAL and e.get("owner") == "admin":
            return a["is_admin"]
        if a["is_admin"] or a["level"] == "full":
            return True
        return a["level"] == "limited" and e["section"] == fe.PERSONAL and e.get("owner") == a["owner"]

    def can_create(a, section, owner) -> bool:
        if section == fe.PERSONAL and owner == "admin":
            return a["is_admin"]
        if a["is_admin"] or a["level"] == "full":
            return section != fe.PERSONAL or owner in ("adult2", "child1")
        return a["level"] == "limited" and section == fe.PERSONAL and owner == a["owner"] and owner in ("adult2", "child1")

    def bad(msg, code=400, **kw):
        errs = msg if isinstance(msg, list) else [msg]
        return JSONResponse({"ok": False, "error": errs[0], "errors": errs, **kw}, code)

    def find(eid):
        return next((x for x in fe.load_config()["entries"] if x["id"] == eid), None)

    def next_occurrence(e, today):
        sd = fe.pdate(e.get("start_date"))
        if not sd:
            return None
        if e.get("repeats_yearly"):
            occ = fe.occurrence_dates(e, today, today + timedelta(days=400))
            return occ[0].isoformat() if occ else None
        return sd.isoformat()

    def is_past(e, today):
        if e.get("repeats_yearly"):
            return False
        end = fe.pdate(e.get("end_date")) or fe.pdate(e.get("start_date"))
        return bool(end and end < today)

    def view_of(e, a, cfg, contacts, ledger, today):
        led = ledger.get(e["id"], {})
        wants_cal = e["send_to"] in ("Cal", "Both")
        status = None
        if e.get("cancelled"):
            status = "Cancelled"
        elif wants_cal:
            status = led.get("status") or "Pending"
            if status == "Synced" and led.get("hash") and fe.sync_hash(e) != led["hash"]:
                status = "Pending"
        out = {k: e.get(k) for k in ["id", "section", "owner", "title", "type", "start_date", "start_time", "end_date",
                                    "end_time", "all_day", "repeats_yearly", "location", "notes", "who", "to", "timezone", "end_timezone",
                                    "send_to", "show_as", "cal_alert", "msg_reminders", "attach_reminder", "quiet", "msg_text",
                                    "source", "imported", "cancelled", "created_by", "updated_at"]}
        out.update({
            "attachments": [{"file": a.get("file"), "name": a.get("file"), "size": a.get("size")}
                            for a in e.get("attachments") or []],
            "recipients": fe.recipient_names(e, cfg, contacts),
            "changed": fe.changed_fields(e), "upstream": (e.get("upstream") or {}).get("changes"),
            "next_date": next_occurrence(e, today), "past": is_past(e, today), "editable": can_edit(a, e),
            "sync": {"status": status, "last": led.get("last_synced"), "error": led.get("error")},
            "cal_text": fe.alert_label(e.get("cal_alert")) if e.get("cal_alert") is not None else "",
            "msg_text_list": [fe.reminder_text(r) for r in e.get("msg_reminders", [])]
                             + (["📎 " + fe.reminder_text(e["attach_reminder"])] if fe.file_reminder(e) else []),
        })
        return out

    def tabs_for(a, entries, pending):
        t = [{"id": "all", "label": "All upcoming"}]
        for s in fe.SECTIONS:
            t.append({"id": s, "label": fe.SECTION_NAMES[s]})
        if a["is_admin"]:
            t.append({"id": "review", "label": "To review", "badge": pending})
            t.append({"id": "status", "label": "Status"})
        return t

    @app.get("/family-events", response_class=HTMLResponse)
    async def fe_page(request: Request):
        user = check(request, PAGE)
        if not user:
            return RedirectResponse("/login")
        if user == "forbidden":
            return HTMLResponse("<h3>Access denied</h3>", 403)
        return HTMLResponse(base("Family Events", PAGE, ui.SKELETON, user, ui.SCRIPT).replace(_REFRESH_META, "")
                            .replace("auto-refresh every 15 min", "updates itself every 5 min"))

    @app.get("/api/fe/bootstrap")
    async def fe_bootstrap(request: Request):
        user, err = who_am_i(request)
        if err: return err
        a = actor_of(user)
        cfg = fe.load_config()
        contacts = fe.load_contacts()
        ledger = fe.read_json(fe.SYNC_PATH, {}).get("calendar", {})
        today = date.today()
        entries = [view_of(e, a, cfg, contacts, ledger, today) for e in cfg["entries"] if can_view(a, e)]
        pending = fe.review_counts()["pending"] if a["is_admin"] else 0
        data = {
            "ok": True, "me": a, "today": today.isoformat(), "entries": entries,
            "tabs": tabs_for(a, entries, pending),
            "vocab": {"sections": fe.SECTIONS, "section_names": fe.SECTION_NAMES, "types": fe.ALL_TYPES,
                      "alerts": [{"m": m, "label": fe.alert_label(m)} for m in fe.OUTLOOK_ALERTS],
                      "show_as": fe.SHOW_AS, "who": [{"k": k, "n": fe.NAME_OF[k]} for k in fe.WHO_KEYS],
                      "who_ext": fe.extended_who(contacts),
                      "emoji": fe.EMOJI, "defaults": {k: {"send_to": v["send_to"], "cal": v["cal"], "msg": v["msg"]}
                                                       for k, v in fe.SECTION_DEFAULTS.items()},
                      "rec_types": fe.REC_TYPES, "type_section": fe.TYPE_SECTION,
                      "yearly_types": sorted(fe.YEARLY_TYPES),
                      "type_defaults": {t: list(rs) for t, rs in fe.TYPE_DEFAULTS.items()}},
            "caps": {"msg": cfg["settings"]["max_msg_reminders"], "msg_sub": cfg["settings"]["max_msg_reminders_subscription"],
                     "total": cfg["settings"]["max_total_reminders"], "end_hours": cfg["settings"]["default_end_hours"]},
            "contacts": fe.contact_choices(contacts) if a["is_admin"] else [],
            "subscriptions": [],
        }
        for s in cfg["subscriptions"]:
            parts = fe.sub_recipients(s, contacts)
            names = lambda lst: [fe.contact_name(c) for c in lst]
            item = {"id": s["id"], "name": s["name"]}
            if a["is_admin"]:
                item.update({**s, "getting": names(parts["get"]), "not_subscribed": names(parts["not_subscribed"]),
                             "no_longer_eligible": names(parts["no_longer_eligible"]),})
            else:
                item["getting_count"] = len(parts["get"])
            data["subscriptions"].append(item)
        if a["is_admin"]:
            data["review"] = [i for i in fe.load_review()["items"] if i["status"] == "pending"]
            rem = fe.read_json(fe.REMINDERS_PATH, {"sent": {}, "meta": {}})
            recent = sorted(rem.get("sent", {}).values(), key=lambda v: v.get("at", ""), reverse=True)[:25]
            errs = sum(1 for v in ledger.values() if v.get("status") == "Error")
            data["status"] = {
                "settings": {k: cfg["settings"][k] for k in ("dispatcher_mode", "review_notify", "state_exclude_sources",
                                                             "default_end_hours", "calendar_backend", "bot_review_notify")},
                "dispatcher_last_run": (rem.get("meta") or {}).get("last_run"),
                "live_since": (rem.get("meta") or {}).get("live_since"),
                "calendar_errors": errs, "recent": recent,
                "state_updated": fe.read_json(fe.STATE_DIR / "family_events_state.json", {}).get("meta", {}).get("last_updated"),
            }
        return JSONResponse(data)

    def draft_from(body, a):
        d = {k: v for k, v in body.items() if k in fe.blank_entry() and k not in ("id", "orig", "upstream", "legacy",
                                                                                  "source", "import_key", "imported",
                                                                                  "created_at", "created_by", "cancelled", "updated_at",
                                                                                  "attachments")}
        return d

    @app.post("/api/fe/entries/delete")
    async def fe_bulk_delete(request: Request):
        import asyncio, os, subprocess
        user, err = who_am_i(request, "limited")
        if err: return err
        a = actor_of(user)
        if not a["is_admin"]:
            return bad("Only Admin can delete several entries at once.", 403)
        body = await request.json()
        ids = [str(x) for x in (body.get("ids") or [])][:100]
        if not ids:
            return bad("Nothing selected.")

        def kick():
            subprocess.run(["launchctl", "kickstart", f"gui/{os.getuid()}/com.myapp.v2.calendarwriter"],
                           capture_output=True, timeout=10)
        res = await _bulk_delete(fe, ids, a["name"], kick, asyncio.sleep)
        refresh_state()
        return JSONResponse({"ok": True, **res})

    @app.post("/api/fe/entry")
    async def fe_create(request: Request):
        user, err = who_am_i(request, "limited")
        if err: return err
        a = actor_of(user)
        body = await request.json()
        d = draft_from(body, a)
        if d.get("section") not in (fe.PERSONAL, "tv"):
            d["section"] = fe.section_for(d.get("type"))
        section = d.get("section")
        owner = d.get("owner") if section == fe.PERSONAL else None
        if section == fe.PERSONAL and not a["is_admin"] and a["level"] != "full":
            owner = a["owner"]
            d["owner"] = owner
        if not can_create(a, section, owner):
            return bad("You can only add entries to your own tab.", 403)
        try:
            e = fe.add_entry(d, a["name"], attachments=body.get("attachments"))
        except fe.StoreError as ex:
            return bad(ex.errors)
        refresh_state()
        return JSONResponse({"ok": True, "id": e["id"], "section": e["section"], "warnings": e["_warnings"]})

    @app.put("/api/fe/entry/{eid}")
    async def fe_update(eid: str, request: Request):
        user, err = who_am_i(request, "limited")
        if err: return err
        a = actor_of(user)
        cur = find(eid)
        if not cur:
            return bad("That entry no longer exists.", 404)
        if not can_edit(a, cur):
            return bad("You can only change entries on your own tab.", 403)
        body = await request.json()
        try:
            e = fe.update_entry(eid, draft_from(body, a), a["name"], attachments=body.get("attachments"))
        except fe.StoreError as ex:
            return bad(ex.errors)
        refresh_state()
        return JSONResponse({"ok": True, "id": e["id"], "section": e["section"], "warnings": e["_warnings"]})

    def action(name, fn, need_edit=True):
        async def handler(eid: str, request: Request):
            user, err = who_am_i(request, "limited")
            if err: return err
            a = actor_of(user)
            cur = find(eid)
            if not cur:
                return bad("That entry no longer exists.", 404)
            if not can_edit(a, cur):
                return bad("You can only change entries on your own tab.", 403)
            try:
                fn(eid, a["name"]) if name in ("cancel", "restore", "delete") else fn(eid)
            except fe.StoreError as ex:
                return bad(ex.errors)
            refresh_state()
            return JSONResponse({"ok": True})
        app.add_api_route(f"/api/fe/entry/{{eid}}/{name}", handler, methods=["POST"])

    action("cancel", fe.cancel_entry)
    action("restore", fe.restore_entry)
    action("delete", fe.delete_entry)
    action("revert", fe.revert_entry)
    action("dismiss-upstream", fe.dismiss_upstream)

    @app.post("/api/fe/attachment")
    async def fe_upload_attachment(request: Request, file: UploadFile = File(...)):
        """Hold one uploaded file until the entry is saved. It never goes near the AI layers."""
        user, err = who_am_i(request, "limited")
        if err: return err
        try:
            held = fa.stage(file.filename or "", iter(lambda: file.file.read(1024 * 1024), b""))
        except fa.AttachmentError as ex:
            return bad(str(ex))
        return JSONResponse({"ok": True, "file": held})

    @app.post("/api/fe/preview")
    async def fe_preview(request: Request):
        """Validate a draft and show the messages it would send (nothing is saved)."""
        user, err = who_am_i(request, "limited")
        if err: return err
        a = actor_of(user)
        body = await request.json()
        cfg = fe.load_config()
        d = draft_from(body, a)
        if d.get("section") == fe.PERSONAL and a["level"] != "full" and not a["is_admin"]:
            d["owner"] = a["owner"]
        if d.get("section") == fe.PERSONAL and (d.get("owner") not in fe.OWNERS or not can_create(a, fe.PERSONAL, d.get("owner"))):
            return bad("You can only work on your own tab.", 403)
        e, errs, warns = fe.clean_entry(d, cfg)
        out = {"ok": True, "errors": errs, "warnings": warns, "messages": [], "entry": {
            k: e[k] for k in ("end_date", "end_time", "show_as", "cal_alert", "send_to", "who")}}
        if not errs:
            today = date.today()
            occ = fe.occurrence_dates(e, today, today + timedelta(days=400)) if e["repeats_yearly"] else [fe.pdate(e["start_date"])]
            if occ:
                start = fe.start_dt(e, occ[0])
                deadline = start if not e["all_day"] else datetime.combine(occ[0], datetime.min.time().replace(hour=23, minute=59))
                ar = e.get("attach_reminder")
                ar = {**ar, "_file": True} if ar and ar["to"] and body.get("attachments") else None
                for r in e["msg_reminders"] + ([ar] if ar else []):
                    send_at = fe.apply_quiet(fe.fire_time(r, start), deadline, e["quiet"])
                    out["messages"].append({"when": send_at.strftime("%a %d %b %H:%M"), "reminder": ("📎 " if r.get("_file") else "") + fe.reminder_text(r),
                                            "text": fe.render_message(e, send_at, start, r),
                                            "past": send_at < datetime.now()})
            out["recipients"] = fe.recipient_names(e, cfg, fe.load_contacts())
        return JSONResponse(out)


    @app.post("/api/fe/ai_multi")
    async def fe_ai_multi(
        request: Request,
        file: UploadFile = File(None),
        text: str = Form(""),
    ):
        user, err = who_am_i(request, "full")
        if err: return err
        a = actor_of(user)
        if not a["is_admin"]:
            return bad("Only Admin can use ++AI Multi.", 403)

        extra_text = text.strip()
        file_data  = None
        filename   = ""

        if file and file.filename:
            raw = await file.read()
            if len(raw) > 10_000_000:
                return bad("File too large (10 MB limit).")
            file_data = raw
            filename  = file.filename

        if not file_data and not extra_text:
            return bad("Provide text or upload a document.")

        from shared.gemini_client import gemini_call as _gc
        from datetime import datetime as _dt, timedelta as _td

        now          = fe.now_iso()
        batch_id     = str(uuid.uuid4())
        notify_after = (_dt.fromisoformat(now) + _td(hours=2)).isoformat(timespec="seconds")

        if file_data and Path(filename).suffix.lower() == ".ics":
            try:
                ics_entries, ics_excs = _doc_ex.extract_ics(file_data)
            except ValueError as ex:
                return bad(str(ex))
            if extra_text:
                log.info("Extra text ignored for ICS file (structured data takes priority)")
            queued, all_excs = _queue_multi_items(
                ics_entries, ics_excs, batch_id, now, notify_after, "ics"
            )
            return JSONResponse({"ok": True, "queued": queued,
                                 "exceptions": all_excs, "batch_id": batch_id})

        if file_data:
            try:
                input_text, truncated = _doc_ex.extract_text(file_data, filename, extra_text)
            except ValueError as ex:
                return bad(str(ex))
        else:
            input_text = extra_text

        _today = _dt.now().strftime("%Y-%m-%d")
        _sys = (
            "You are a structured data extractor. Extract ALL calendar events from the "
            "input and return ONLY a JSON object — no markdown, no explanation, no backticks.\n\n"
            "Today's date: " + _today + "\n\n"
            "Return exactly this JSON shape:\n"
            '{"entries":[...],"exceptions":[...]}\n\n'
            "Each entry in \"entries\" uses this schema:\n"
            '{"title":"","start_date":"YYYY-MM-DD","end_date":"YYYY-MM-DD",'
            '"start_time":null,"end_time":null,"all_day":false,'
            '"location":null,"notes":null,"who":[],'
            '"type":"Other","send_to":"Both","show_as":"Busy","cal_alert":60,'
            '"msg_reminders":[],"repeats_yearly":false,"section":"other","timezone":null,"end_timezone":null,"msg_text":""}\n\n'
            "Each item in \"exceptions\" uses this shape:\n"
            '{"snippet":"up to 120 chars of the problematic text",'
            '"reason":"why it could not be extracted as a calendar entry",'
            '"partial":{"title":"...","type":"..."}}\n\n'
            "Entry rules:\n"
            + _P_TITLE +
            "- start_date/end_date: YYYY-MM-DD; equal for single-day events\n"
            + _P_TIMES +
            "- all_day: true only when no time is given\n"
            + _P_TZ +
            "- who: Admin/Adult2/Child1 — only name someone if the event text clearly refers to them; use [] if ambiguous or could be for the whole family\n"
            + _P_TYPE_SECTION + _P_CAL + _p_reminder_rules() +
            "- For Air Travel reminders include the flight number, departure time and terminal.\n"
            "- send_to: always Both\n"
            "- repeats_yearly: true only for birthdays or anniversaries\n"
            + _P_NOTES +
            "- Extract EVERY distinct event — do not merge or skip any\n"
            "- Return entries in chronological order (earliest date first)\n"
            "- If an event appears multiple times in the text, include it only once\n\n"
            + _P_ALLOWED + "\n"
            "Exception rules:\n"
            "- Create an exception when: no date can be identified for an event-like phrase\n"
            "- Do NOT create exceptions for: general body text, instructions, signatures\n"
            "- partial: include any fields you could extract (title, type, location, etc.)\n"
            "- If NOTHING could be parsed, return:\n"
            '  {"entries":[],"exceptions":[{"snippet":"...","reason":"No calendar events found","partial":{}}]}\n'
            "Return ONLY the JSON object. No other text."
        )
        try:
            result = _gc(
                contact_id="20261005-0001",
                system_prompt=_sys,
                user_message=input_text,
                response_format="text",
                timeout=60.0,
                max_output_tokens=8192,
            )
        except Exception as exc:
            log.error("AI multi Gemini call failed: %s", exc)
            return bad("Gemini call failed — check server logs.")
        if not result.ok:
            log.warning("AI multi Gemini error: %s", result.error)
            return bad(_gemini_error_text(result))

        try:
            raw_json = result.text.strip()
            if raw_json.startswith("```"):
                raw_json = raw_json.split("```", 2)[1]
                if raw_json.lower().startswith("json"):
                    raw_json = raw_json[4:]
            parsed = json.loads(raw_json.strip())
        except Exception as exc:
            log.error("AI multi JSON parse failed: %s | raw: %.200s", exc, result.text)
            return bad("AI could not return structured data. Try again or paste simpler text.")

        gem_entries = parsed.get("entries") or []
        gem_excs    = parsed.get("exceptions") or []

        queued, all_excs = _queue_multi_items(
            gem_entries, gem_excs, batch_id, now, notify_after, "ai_multi"
        )
        return JSONResponse({"ok": True, "queued": queued,
                             "exceptions": all_excs, "batch_id": batch_id})

    def _queue_multi_items(entries, exceptions, batch_id, now, notify_after, source):
        """Write parsed entries to the review queue. Returns (queued_count, exceptions)."""
        existing     = fe.read_json(fe.REVIEW_PATH, {}).get("items", [])
        existing_fps = {i["fingerprint"] for i in existing if i.get("status") == "pending"}
        items_to_add = []
        skipped      = 0

        for i, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            if source == "ai_multi":
                _sanitise_gemini_entry(entry)
            if not entry.get("start_date") or not entry.get("title"):
                exceptions.append({
                    "snippet": str(entry.get("title", "(no title)"))[:120],
                    "reason":  "Missing required field (title or start_date)",
                    "partial": entry,
                })
                continue
            fp = fe.fingerprint(entry)
            if fp in existing_fps:
                skipped += 1
                continue
            key = f"{source}-{batch_id[:8]}-{i:03d}"
            _VALID_WHO_M = {"admin", "adult2", "child1"}
            entry["who"] = [w.lower() for w in (entry.get("who") or []) if isinstance(w, str) and w.lower() in _VALID_WHO_M]
            if source == "ai_multi":
                _apply_type_defaults(entry)
            _who_m = entry["who"]
            if set(_who_m) != _VALID_WHO_M:
                for _r in entry.get("msg_reminders") or []:
                    if "to" not in _r:
                        _r["to"] = _who_m
            item = {
                "key":          key,
                "source":       source,
                "kind":         "new",
                "status":       "pending",
                "proposed":     entry,
                "fingerprint":  fp,
                "first_seen":   now,
                "last_seen":    now,
                "entry_id":     None,
                "changes":      [],
                "notify_after": notify_after,
                "notify_sent":  False,
                "batch_id":     batch_id,
            }
            items_to_add.append(item)
            existing_fps.add(fp)

        if items_to_add:
            with fe.locked(fe.REVIEW_PATH, {"items": []}) as rv:
                rv.setdefault("items", [])
                rv["items"].extend(items_to_add)

        if skipped:
            log.info("AI multi: %d duplicate(s) skipped", skipped)

        return len(items_to_add), exceptions


    def _notify_bot_requester(item: dict | None, *, approved: bool) -> None:
        """Queue an iMessage notification to the person who submitted a bot review entry.

        Only fires for source="bot" items that have a requested_by identity.
        Errors are logged and swallowed — a notification failure must never
        block the approval/rejection response.
        """
        if not item or item.get("source") != "bot":
            return
        req_by = item.get("requested_by")
        if not req_by:
            return
        title = (item.get("proposed") or {}).get("title") or "(untitled)"
        if approved:
            msg = (
                f"✅ Your event request '{title}' has been confirmed and "
                "will be added to the family calendar! 🎉"
            )
        else:
            msg = f"❌ Your event request '{title}' wasn't added to the calendar this time."
        try:
            import shared.queue_sqlite as queue_sqlite
            queue_sqlite.enqueue([{
                "id":               str(uuid.uuid4()),
                "recipient":        req_by,
                "message":          msg,
                "priority":         1,
                "queued_at":        datetime.now().isoformat(timespec="seconds"),
                "send_after":       datetime.now().isoformat(timespec="seconds"),
                "source":           "webadmin2",
                "status":           "pending",
                "announcement_key": None,
                "sent_at":          None,
            }])
            log.info(
                "fe_review: notified bot requester %s (%s)",
                req_by, "approved" if approved else "rejected",
            )
        except Exception as exc:
            log.error("fe_review: failed to notify bot requester %s: %s", req_by, exc)

    @app.post("/api/fe/review/{decision}")
    async def fe_review(decision: str, request: Request):
        user, err = who_am_i(request, "full")
        if err: return err
        a = actor_of(user)
        if not a["is_admin"]:
            return bad("Only Admin can approve fixtures.", 403)
        body = await request.json()
        key = body.get("key", "")

        _item = next(
            (i for i in fe.load_review().get("items", []) if i.get("key") == key),
            None,
        )

        try:
            if decision == "approve":
                e = fe.approve_review(key, body.get("edits"), a["name"])
                refresh_state()
                _notify_bot_requester(_item, approved=True)
                return JSONResponse({"ok": True, "id": e["id"]})
            if decision == "reject":
                fe.reject_review(key)
                _notify_bot_requester(_item, approved=False)
                return JSONResponse({"ok": True})
        except fe.StoreError as ex:
            return bad(ex.errors)
        return bad("Unknown action.", 404)

    @app.post("/api/fe/ai_entry")
    async def fe_ai_entry(request: Request):
        user, err = who_am_i(request, "full")
        if err: return err
        a = actor_of(user)
        if not a["is_admin"]:
            return bad("Only Admin can use +AI.", 403)
        b = await request.json()
        raw_text = str(b.get("text") or "").strip()
        if not raw_text:
            return bad("Paste some text to parse.")

        from shared.gemini_client import gemini_call as _gc
        from datetime import datetime as _dt, timedelta as _td

        _VALID_WHO = {"admin", "adult2", "child1"}
        _who_hint_raw = [w for w in (b.get("who_hint") or []) if isinstance(w, str) and w.lower() in _VALID_WHO]
        if _who_hint_raw:
            _hint_list = sorted([w.lower() for w in _who_hint_raw], key=lambda x: ["admin","adult2","child1"].index(x))
            _who_hint_rule = f"will be overridden to {json.dumps(_hint_list)} (pre-selected by user — your output is ignored for this field)"
        else:
            _who_hint_rule = "only name someone if the event text clearly refers to them; use [] if ambiguous or could be for the whole family"

        _today = _dt.now().strftime("%Y-%m-%d")
        _sys = (
            "You are a structured data extractor. Extract a calendar entry from the "
            "user's text and return ONLY a JSON object — no markdown, no explanation, no backticks.\n\n"
            "Today's date: " + _today + "\n\n"
            "Return exactly this JSON shape:\n"
            '{"title":"","start_date":"YYYY-MM-DD","end_date":"YYYY-MM-DD",'
            '"start_time":null,"end_time":null,"all_day":false,'
            '"location":null,"notes":null,"who":[],'
            '"type":"Other","send_to":"Both","show_as":"Busy","cal_alert":60,'
            '"msg_reminders":[],"repeats_yearly":false,"section":"other","timezone":null,"end_timezone":null,"msg_text":""}\n\n'
            "Rules:\n"
            + _P_TITLE +
            "- start_date/end_date: YYYY-MM-DD; equal for single-day events\n"
            + _P_TIMES +
            "- all_day: true only when no time is given\n"
            + _P_TZ +
            "- who: Admin/Adult2/Child1 — " + _who_hint_rule + "\n"
            + _P_TYPE_SECTION + _P_CAL +
            "- send_to: always Both\n"
            "- repeats_yearly: true only for birthdays or anniversaries\n"
            + _P_NOTES + _p_reminder_rules() + "\n" + _P_ALLOWED + "\n"
            "Return ONLY the JSON object. No other text."
        )
        try:
            result = _gc(
                contact_id="20261005-0001",
                system_prompt=_sys,
                user_message=raw_text,
                response_format="text",
                timeout=20.0,
            )
        except Exception as exc:
            log.error("AI entry Gemini call failed: %s", exc)
            return bad("Gemini call failed — check server logs.")
        if not result.ok:
            log.warning("AI entry Gemini error: %s", result.error)
            return bad(_gemini_error_text(result))

        try:
            raw = result.text.strip()
            if raw.startswith("```"):
                raw = raw.split("```", 2)[1]
                if raw.lower().startswith("json"):
                    raw = raw[4:]
            proposed = json.loads(raw.strip())
        except Exception as exc:
            log.error("AI entry JSON parse failed: %s | raw: %.200s", exc, result.text)
            return bad("AI could not extract a structured entry from that text.")

        _sanitise_gemini_entry(proposed)
        _apply_type_defaults(proposed)
        if _who_hint_raw:
            proposed["who"] = sorted(
                [w.lower() for w in _who_hint_raw],
                key=lambda x: ["admin", "adult2", "child1"].index(x)
            )
        _ALL_THREE = {"admin", "adult2", "child1"}
        _who_lower = [w.lower() for w in (proposed.get("who") or []) if isinstance(w, str)]
        proposed["who"] = _who_lower
        if set(_who_lower) != _ALL_THREE:
            for _r in proposed.get("msg_reminders") or []:
                if "to" not in _r:
                    _r["to"] = _who_lower

        now = fe.now_iso()
        key = "ai-" + _dt.now().strftime("%Y%m%d-%H%M%S")
        item = {
            "key": key,
            "source": "ai",
            "kind": "new",
            "status": "pending",
            "proposed": proposed,
            "fingerprint": fe.fingerprint(proposed),
            "first_seen": now,
            "last_seen": now,
            "entry_id": None,
            "changes": [],
            "notify_after": (_dt.fromisoformat(now) + _td(hours=2)).isoformat(timespec="seconds"),
            "notify_sent": False,
        }
        with fe.locked(fe.REVIEW_PATH, {"items": []}) as rv:
            rv.setdefault("items", [])
            rv["items"].append(item)


        return JSONResponse({"ok": True, "key": key, "title": proposed.get("title", "")})

    @app.post("/api/fe/subscription")
    async def fe_sub_save(request: Request):
        user, err = who_am_i(request, "full")
        if err: return err
        a = actor_of(user)
        if not a["is_admin"]:
            return bad("Only Admin can change subscriptions.", 403)
        b = await request.json()
        name = str(b.get("name") or "").strip()
        if not name:
            return bad("Give the subscription a name.")
        elig = b.get("elig") if b.get("elig") in ("family", "family+grey", "named") else "family"
        try:
            ids = [int(x) for x in b.get("opt_in_format_ids", [])]
        except (TypeError, ValueError):
            return bad("Format IDs must be numbers, for example 6711.")
        with fe.edit_config() as cfg:
            sid = b.get("id") or ""
            if not sid:
                sid = "".join(ch for ch in name.lower().replace(" ", "-") if ch.isalnum() or ch == "-")[:20] or "sub"
                base_id, n = sid, 2
                while fe.sub_by_id(cfg, sid):
                    sid, n = f"{base_id}{n}", n + 1
            if any(s["name"].lower() == name.lower() and s["id"] != sid for s in cfg["subscriptions"]):
                return bad("There is already a subscription with that name.")
            s = fe.sub_by_id(cfg, sid)
            new = {"id": sid, "name": name, "description": str(b.get("description") or "").strip(), "elig": elig,
                   "named": [str(x).strip() for x in b.get("named", []) if str(x).strip()],
                   "opt_in_format_ids": ids, "default_msg": (s or {}).get("default_msg") or [fe.cm(1, "hour")],
                   "quiet": b.get("quiet") if b.get("quiet") in ("hold", "evening") else "evening",
                   "message_text": (s or {}).get("message_text", "")}
            if s:
                cfg["subscriptions"][cfg["subscriptions"].index(s)] = new
            else:
                cfg["subscriptions"].append(new)
        refresh_state()
        return JSONResponse({"ok": True, "id": sid})

    @app.delete("/api/fe/subscription/{sid}")
    async def fe_sub_delete(sid: str, request: Request):
        user, err = who_am_i(request, "full")
        if err: return err
        if not actor_of(user)["is_admin"]:
            return bad("Only Admin can change subscriptions.", 403)
        with fe.edit_config() as cfg:
            cfg["subscriptions"] = [s for s in cfg["subscriptions"] if s["id"] != sid]
        refresh_state()
        return JSONResponse({"ok": True})

    @app.post("/api/fe/settings")
    async def fe_settings(request: Request):
        user, err = who_am_i(request, "full")
        if err: return err
        if not actor_of(user)["is_admin"]:
            return bad("Only Admin can change settings.", 403)
        b = await request.json()
        with fe.edit_config() as cfg:
            st = cfg["settings"]
            if b.get("dispatcher_mode") in ("dry-run", "live", "off"):
                if b["dispatcher_mode"] != st.get("dispatcher_mode"):
                    with fe.locked(fe.REMINDERS_PATH, {"sent": {}, "meta": {}}) as led:
                        led.setdefault("meta", {}).pop("live_since", None)
                st["dispatcher_mode"] = b["dispatcher_mode"]
            if isinstance(b.get("review_notify"), bool):
                st["review_notify"] = b["review_notify"]
            if isinstance(b.get("bot_review_notify"), bool):
                st["bot_review_notify"] = b["bot_review_notify"]
            if isinstance(b.get("include_fixtures_in_state"), bool):
                st["state_exclude_sources"] = [] if b["include_fixtures_in_state"] else ["school", "spond"]
        refresh_state()
        return JSONResponse({"ok": True})
