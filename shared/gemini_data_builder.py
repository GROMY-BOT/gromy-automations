
"""
shared/gemini_data_builder.py

Builds a clean, privacy-scoped data package for a given contact to pass to Gemini L4.

Scope resolution (in order, deduplicated):
  1. Explicit data_scope entries from contacts.json [{source, detail}]
  2. Tag-based additions:
       admin tag  → family_events (train and meraki excluded from L4 — handled by L1/L2)
       family tag → family_events (if not already added)
  3. subscription_eligible → f1 / rugby if listed
  4. infer_sources() keyword filter applied in L4 — further limits sources per query

Data horizons:
  train               live (current state only)
  school              4 weeks forward
  spond               3 months (90 days) forward
  adult2_cal            3 months forward
  admin_personal_cal  6 months forward
  admin_work_cal      6 months forward
  family_events       12 months forward (timed); full list (yearly/recurring)
  f1                  full season schedule + all stored results
  meraki              current state only

Privacy rules enforced here (in Python, before any API call):
  - Greylist contacts: only subscription-eligible sources (f1/rugby), no family data
  - Cross-family: family_events entries filtered by `who` field per contact
  - Personal Family Events tabs: owner only
  - Adult2 private cal entries: masked when viewed by others
  - School team_sheet: always stripped
"""

import json
import re
from shared.myapp_logger import get_logger
import pathlib
from datetime import datetime, timedelta, date
from typing import Optional

log = get_logger("gemini_data_builder", "shared")

_ROOT = pathlib.Path(__file__).parent.parent
_SHARED = _ROOT / "shared"
_STATE = _ROOT / "state"
_CONTACTS_PATH = _SHARED / "contacts.json"

HORIZON = {
    "train":              None,
    "school":             28,
    "spond":              90,
    "adult2_cal":           90,
    "admin_personal_cal": 180,
    "admin_work_cal":     180,
    "family_events":      365,
    "f1":                 None,
    "meraki":             None,
}

_ASKED_ONLY_SOURCES = {"f1"}

_STRIP_KEYS = {
    "meta", "sync_status", "cal_event_id", "import_key",
    "orig", "upstream", "source", "created_by", "updated_by",
    "validation_errors", "pending_cancellations", "team_sheet",
    "announcement_key", "ledger_key", "msg_reminders",
    "msg_text", "quiet",
}



def _load_contacts() -> list:
    try:
        return json.loads(_CONTACTS_PATH.read_text()).get("contacts", [])
    except Exception as exc:
        log.error("Failed to load contacts.json: %s", exc)
        return []


def _find_contact(contact_id: str) -> Optional[dict]:
    for c in _load_contacts():
        if c.get("contact_id") == contact_id:
            return c
    return None


def _is_greylist(contact: dict) -> bool:
    return contact.get("status") == "greylist"


def _who_key(contact: dict) -> Optional[str]:
    """Returns 'admin', 'adult2', 'child1', or None — used for family_events filtering."""
    for key in ("admin", "adult2", "child1"):
        if key in contact.get("tags", []):
            return key
    return None


def _get_scope(contact: dict) -> list:
    """
    Build the ordered, deduplicated list of data sources for this contact.

    Order: explicit data_scope → tag-based → subscription_eligible
    """
    scope = []
    seen = set()

    def add(source: str):
        if source not in seen:
            seen.add(source)
            scope.append(source)

    for entry in contact.get("data_scope", []):
        if isinstance(entry, dict):
            src = entry.get("source")
            if src:
                add(src)
        elif isinstance(entry, str):
            add(entry)

    tags = contact.get("tags", [])
    if "admin" in tags:
        add("family_events")
        add("school")
    elif "family" in tags:
        add("family_events")
        add("school")

    for source in contact.get("subscription_eligible", []):
        add(source)

    return scope



def _load_state(filename: str) -> Optional[dict]:
    path = _STATE / filename
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except Exception as exc:
        log.warning("Could not load %s: %s", filename, exc)
        return None


def _clean(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k not in _STRIP_KEYS}


def _fmt_day(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def _fmt_clock(t) -> Optional[str]:
    """'13:15', '1:15pm', '2027-01-17T13:15:00+00:00' -> '1:15pm'. None if no time can be read."""
    if not t:
        return None
    t = str(t).strip()
    if "T" in t:
        t = t.split("T", 1)[1][:5]
    t = t.lower()
    if t.endswith(("am", "pm")):
        return t.replace(" ", "")
    try:
        hh, mm = int(t[:2]), int(t[3:5])
    except ValueError:
        return None
    suffix = "am" if hh < 12 else "pm"
    h12 = hh % 12 or 12
    return f"{h12}:{mm:02d}{suffix}"


def _when_label(start, end=None, start_time=None, all_day: bool = True,
                end_exclusive: bool = False) -> Optional[str]:
    """Date line: 'Fri 1 Jan', 'Sun 17 Jan at 1:15pm', 'Mon 25 Jan - Thu 28 Jan'.
    end_exclusive: all-day ends stored the iCal way (the day AFTER the last day)."""
    d = _parse_date(start)
    if not d:
        return None
    e = _parse_date(end)
    if e and all_day and end_exclusive:
        e = e - timedelta(days=1)
    if e and e > d:
        return f"{_fmt_day(d)} - {_fmt_day(e)}"
    clock = None if all_day else _fmt_clock(start_time)
    return f"{_fmt_day(d)} at {clock}" if clock else _fmt_day(d)


_EMOJI_BY_TYPE = {
    "Air Travel": "✈️", "Holiday / Travel": "🧳", "School": "🏫", "School Holiday": "🏝️",
    "Bank Holiday": "🏖️", "Concert / Show": "🎸", "Party": "🎉", "Medical": "🩺",
    "Meal / Dining": "🍽️", "Shopping": "🛍️", "Reminder": "🔔",
}
_SPORT_EMOJI = {"sport_a": "🏐", "sport_b": "🏑", "football": "⚽", "rugby": "🏉",
                "swimming": "🏊", "gala": "🏊"}


def _event_emoji(event_type: Optional[str], title: str = "", sport: Optional[str] = None) -> Optional[str]:
    """The L4 emoji key as code. None = no emoji."""
    t = (title or "").lower()
    if sport:
        return _SPORT_EMOJI.get(str(sport).lower())
    if "easter" in t or "good friday" in t:
        return "🐣"
    if "christmas" in t or "boxing day" in t:
        return "🎄"
    if event_type == "Medical" and ("dentist" in t or "dental" in t):
        return "🦷"
    if event_type == "School Holiday" and "summer" in t:
        return "☀️"
    return _EMOJI_BY_TYPE.get(event_type or "")



def _cutoff(days: Optional[int]) -> Optional[date]:
    return date.today() + timedelta(days=days) if days else None


def _parse_date(val) -> Optional[date]:
    if not val:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(str(val)[:19], fmt).date()
        except ValueError:
            continue
    return None


def _in_window(entry: dict, days: Optional[int],
               date_keys=("start_date", "date", "start", "time_start")) -> bool:
    if days is None:
        return True
    cut = _cutoff(days)
    today = date.today()
    for key in date_keys:
        d = _parse_date(entry.get(key))
        if d is not None:
            return today <= d <= cut
    return True



def _load_train() -> Optional[dict]:
    state = _load_state("train_state.json")
    if not state:
        return None
    out = {}
    for key in ("services", "routes", "home", "delay"):
        if key in state:
            out[key] = state[key]
    return out or None


def _load_school(days: int = 28) -> Optional[dict]:
    state = _load_state("school_state.json")
    if not state:
        return None
    today = date.today()
    cut = _cutoff(days)
    out = {}

    events = [_clean(e) for e in state.get("events", [])
              if _parse_date(e.get("date") or e.get("start_date"))
              and today <= _parse_date(e.get("date") or e.get("start_date")) <= cut]
    for _e in events:
        _w = _when_label(_e.get("date") or _e.get("start_date"), None, _e.get("time_start"), all_day=False)
        if _w:
            _e["when"] = _w
    if events:
        out["timetable"] = events

    fixtures = [_clean(f) for f in state.get("fixtures", [])
                if _parse_date(f.get("date") or f.get("start_date"))
                and today <= _parse_date(f.get("date") or f.get("start_date")) <= cut]
    for _f in fixtures:
        _w = _when_label(_f.get("date") or _f.get("start_date"), None,
                         _f.get("start_time") or _f.get("time_start"), all_day=False)
        if _w:
            _f["when"] = _w
    if fixtures:
        out["fixtures"] = fixtures

    return out or None


def _load_spond(days: int = 90) -> Optional[dict]:
    state = _load_state("spond_state.json")
    if not state:
        return None
    today = date.today()
    cut = _cutoff(days)
    events = [_clean(e) for e in state.get("events", [])
              if _parse_date(e.get("start_date") or e.get("date"))
              and today <= _parse_date(e.get("start_date") or e.get("date")) <= cut]
    for _e in events:
        _w = _when_label(_e.get("start_date") or _e.get("date"), None,
                         _e.get("start_time") or _e.get("start"), all_day=False)
        if _w:
            _e["when"] = _w
        _em = _event_emoji(None, _e.get("heading", ""), _e.get("sport"))
        if _em:
            _e["emoji"] = _em
    return {"fixtures": events} if events else None


def _load_calendar(state_file: str, days: int,
                   mask_private: bool = False,
                   detail_days: int = 60) -> Optional[dict]:
    """
    Load a calendar, applying tiered detail to keep token count manageable:
      - 0 to detail_days:   full fields (title, times, location, meeting link, in_office)
      - detail_days to days: summary only (title, start, end, all_day)
    description_snippet, uid, tags, class, transp, busy_status always dropped.
    """
    state = _load_state(state_file)
    if not state:
        return None
    today = date.today()
    cut = _cutoff(days)
    detail_cut = _cutoff(detail_days)
    events = []

    for ev in state.get("events", []):
        d = _parse_date(ev.get("start") or ev.get("date") or ev.get("start_date"))
        if d and not (today <= d <= cut):
            continue

        if mask_private and ev.get("private"):
            events.append({
                "summary": "🔒 Private appointment",
                "start": ev.get("start"),
                "end": ev.get("end"),
                "all_day": ev.get("all_day", False),
            })
        elif d and detail_cut and d <= detail_cut:
            entry = {
                "summary": ev.get("summary"),
                "start": ev.get("start"),
                "end": ev.get("end"),
                "all_day": ev.get("all_day", False),
                "is_recurring": ev.get("is_recurring", False),
            }
            if ev.get("meeting_url"):
                entry["meeting_url"] = ev["meeting_url"]
            if ev.get("meeting_type"):
                entry["meeting_type"] = ev["meeting_type"]
            if ev.get("in_office") is not None:
                entry["in_office"] = ev["in_office"]
            if ev.get("location_physical"):
                entry["location_physical"] = ev["location_physical"]
            events.append(entry)
        else:
            events.append({
                "summary": ev.get("summary"),
                "start": ev.get("start"),
                "end": ev.get("end"),
                "all_day": ev.get("all_day", False),
            })

    for _e in events:
        _w = _when_label(_e.get("start"), _e.get("end"), _e.get("start"),
                         bool(_e.get("all_day")), end_exclusive=True)
        if _w:
            _e["when"] = _w
    return {"events": events} if events else None


_ATTENDEE_KEY = {"admin": "admin", "adult2": "adult2", "child1": "child1", "family": "family"}


def _load_family_events(days: int = 180,
                        who_key: Optional[str] = None) -> Optional[dict]:
    """
    Privacy rule: a contact sees an event only if they are a CALENDAR attendee
    (state field "attendees"). Message-reminder recipients do not count, and
    entries with action "Msg" (no calendar entry) are never shown. Fails
    closed: no who_key, or no recognised attendees, means the event is hidden.
    """
    state = _load_state("family_events_state.json")
    if not state or not who_key:
        return None
    today = date.today()
    cut = _cutoff(days)
    timed = []
    yearly = []

    all_entries = list(state.get("events", [])) + list(state.get("recurring", []))

    for ev in all_entries:
        if ev.get("cancelled"):
            continue

        if ev.get("action") not in ("Cal", "Both"):
            continue

        attendee_keys = {_ATTENDEE_KEY.get(str(a).strip().lower())
                         for a in (ev.get("attendees") or [])}
        if who_key not in attendee_keys and "family" not in attendee_keys:
            continue

        clean = _clean(ev)
        _w = _when_label(ev.get("start_date") or ev.get("date"), ev.get("end_date"),
                         ev.get("start_time"), bool(ev.get("all_day")))
        if _w:
            clean["when"] = _w
        _em = _event_emoji(ev.get("event_type"), ev.get("title", ""))
        if _em:
            clean["emoji"] = _em

        if ev.get("repeats_yearly") or ev.get("all_day") and not ev.get("start_date"):
            yearly.append(clean)
        else:
            d = _parse_date(ev.get("start_date") or ev.get("date"))
            if d and today <= d <= cut:
                timed.append(clean)

    out = {}
    if timed:
        out["upcoming"] = timed
    if yearly:
        out["recurring_yearly"] = yearly
    return out or None


_F1_ENTRY_STRIP = {"speeds", "team_colour", "number", "best_lap_no", "pit_stops", "interval"}

def _slim_entry(e: dict) -> dict:
    """Keep only fields needed to answer F1 questions; drop heavy/useless ones."""
    return {k: v for k, v in e.items() if k not in _F1_ENTRY_STRIP}

def _slim_session(s: dict) -> dict:
    """Slim a session dict: top-3 entries full, rest stripped to pos/code/name/gap."""
    entries = s.get("entries", [])
    slimmed = []
    for i, e in enumerate(entries):
        if i < 3:
            slimmed.append(_slim_entry(e))
        else:
            slimmed.append({k: e[k] for k in ("pos", "code", "name", "gap", "retired") if k in e})
    return {k: (slimmed if k == "entries" else v) for k, v in s.items()}

def _load_f1(year_hint: Optional[int] = None) -> Optional[dict]:
    """
    Load F1 state + results. Entries are slimmed (Option B).
    If year_hint is provided, only include rounds from that year (Option A).
    """
    out = {}
    f1_state = _load_state("f1_state.json")
    if f1_state:
        out["season"] = {k: v for k, v in f1_state.items() if k != "meta"}
    f1_results = _load_state("f1_results.json")
    if f1_results:
        rounds = f1_results.get("rounds", {})
        if year_hint:
            rounds = {rnum: r for rnum, r in rounds.items()
                      if r.get("year") == year_hint}
        slimmed_rounds = {}
        for rnum, r in rounds.items():
            slimmed_sessions = {
                sname: _slim_session(s)
                for sname, s in r.get("sessions", {}).items()
            }
            slimmed_rounds[rnum] = {k: (slimmed_sessions if k == "sessions" else v)
                                    for k, v in r.items()}
        out["results"] = {"rounds": slimmed_rounds}
    return out or None


def _load_f1_slim(today: Optional[date] = None) -> Optional[dict]:
    """
    Slim F1 slice for questions that use a strong F1 word without saying "F1":
    next race weekend (one calendar entry incl. session times), standings, last result.
    """
    f1_state = _load_state("f1_state.json")
    if not f1_state:
        return None
    today = today or date.today()
    schedule = f1_state.get("season_schedule") or []
    upcoming = [r for r in schedule if str(r.get("race_date", ""))[:10] >= today.isoformat()]
    upcoming.sort(key=lambda r: str(r.get("race_date", "")))
    out = {
        "note": ("PARTIAL F1 DATA: next race weekend, standings and last result only. "
                 "Full season results are included only when the question says 'F1'."),
        "next_race": upcoming[0] if upcoming else None,
    }
    if not upcoming:
        last = max((str(r.get("race_date", ""))[:10] for r in schedule), default="")
        out["next_race_note"] = ("No upcoming race in the stored schedule"
                                 + (f" (last scheduled race {last})." if last else "."))
    for k in ("standings", "last_result"):
        if f1_state.get(k):
            out[k] = f1_state[k]
    return out


def _load_meraki() -> Optional[dict]:
    state = _load_state("meraki_state.json")
    if not state:
        return None
    return {k: v for k, v in state.items() if k not in _STRIP_KEYS}





_TRIGGERS = {
    "calendar": {
        "today", "tomorrow", "yesterday", "this week", "next week", "weekend",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "morning", "afternoon", "evening", "tonight", "date", "time", "when",
        "schedule", "diary", "day", "month", "appointment", "booking", "reservation",
        "hotel", "flight", "travel", "trip", "holiday", "restaurant", "dinner",
        "lunch", "breakfast", "meeting", "call", "conference", "standup", "client",
        "office", "free", "busy", "available", "confirmation", "reference", "number",
        "code", "cancel", "reschedule", "doctor", "dr", "consultant", "bloods",
        "treatment", "prescription", "pharmacy", "hospital", "clinic",
    },
    "school": {
        "child1", "child1", "school", "lesson", "timetable", "class", "subject",
        "teacher", "homework", "exam", "test", "revision", "term", "pickup",
        "collect", "assembly", "art", "biology", "chemistry", "computer science",
        "creative technology", "drama", "english", "food", "nutrition", "french",
        "games", "geography", "history", "sport_b", "lamda", "latin", "library",
        "locker", "locker 27", "maths", "mathematics", "music", "sport_a", "pe",
        "physics", "pshee", "spanish", "swimming", "theology", "young engineers",
        "academic", "performing arts", "sport coaching", "fixture", "match",
        "tournament", "gala",
    },
    "spond": {
        "spond", "team", "squad", "training", "match", "fixture", "player", "kit",
        "coach", "game", "townsville",
    },
    "f1": {
        "f1", "formula 1", "formula one",
    },
    "f1_light": {
        "race", "grand prix", "gp", "qualifying", "ferrari", "mercedes", "mclaren",
        "red bull",
    },
}

_CAL_SOURCES = {
    "admin": ["admin_personal_cal", "admin_work_cal"],
    "adult2":  ["adult2_cal"],
}


def infer_sources(message: str, contact: dict) -> Optional[list]:
    """
    Keyword-scan the message and return the minimal source list needed.

    Returns None if nothing matched (caller falls back to full scope).
    family_events is always appended for non-greylist contacts.
    train and meraki are never included (handled by L1/L2).
    """
    msg = message.lower()
    tags = contact.get("tags", [])
    is_greylist = _is_greylist(contact)

    matched: set = set()

    for cat, kwset in _TRIGGERS.items():
        for kw in kwset:
            if " " in kw and kw in msg:
                matched.add(cat)

    words = set(re.findall(r"[a-z0-9]+", msg))
    for cat, kwset in _TRIGGERS.items():
        single = {kw for kw in kwset if " " not in kw}
        if words & single:
            matched.add(cat)

    if not matched:
        return None

    sources: list = []
    seen: set = set()

    def add(s: str):
        if s not in seen:
            seen.add(s)
            sources.append(s)

    if "calendar" in matched:
        for tag in ("admin", "adult2"):
            if tag in tags:
                for src in _CAL_SOURCES.get(tag, []):
                    add(src)
        if not any(t in tags for t in ("admin", "adult2")):
            for entry in contact.get("data_scope", []):
                src = entry.get("source") if isinstance(entry, dict) else entry
                if src and "cal" in src:
                    add(src)

    if "school" in matched:
        add("school")

    if "spond" in matched:
        add("spond")

    if "f1" in matched:
        add("f1")
    elif "f1_light" in matched:
        add("f1" if is_greylist else "f1_light")

    if not is_greylist:
        add("family_events")

    log.info("infer_sources for %s: categories=%s sources=%s",
             contact.get("friendly_name", "?"), sorted(matched), sources)

    return sources if sources else None

_WORK_WORDS = ("work", "meeting", "meetings", "call", "calls", "sync", "syncs", "diary", "office",
               "customer", "customers", "kick off", "kickoff", "qbr", "qrb", "orb",
               "standup", "stand-up", "1:1", "one to one", "workday", "work day")
_WORK_STOP = {"weekly", "call", "sync", "meeting", "monthly", "regular", "with", "team", "the", "and",
              "for", "placeholder", "admin", "invoice", "forecasting", "touchpoint"}


def _asks_about_work(message: str, events: list) -> bool:
    """True when the question is expressly about work: a work word, or a word from a work meeting title."""
    m = " " + (message or "").lower() + " "
    if any(f" {w} " in m or f" {w}?" in m or f" {w}s " in m for w in _WORK_WORDS):
        return True
    import re
    words = set(re.findall(r"[a-z0-9]{4,}", m))
    for e in events:
        for w in re.findall(r"[a-z0-9]{4,}", (e.get("summary") or "").lower()):
            if w not in _WORK_STOP and w in words:
                return True
    return False



def build_data_package(contact_id: str, year_hint: Optional[int] = None, source_filter: Optional[list] = None,
                       message: Optional[str] = None) -> dict:
    """
    Build a clean, privacy-scoped data package for this contact.

    source_filter: if provided, only load these sources (from infer_sources);
                   None = load all sources in scope (safe fallback).

    Returns dict with:
      - "context": user info and current datetime
      - one key per data source with filtered, cleaned data
      - "data_sources": list of sources actually included
    """
    contact = _find_contact(contact_id)
    if not contact:
        log.warning("Contact %s not found — returning empty package", contact_id)
        return {"context": _build_context(None), "data_sources": []}

    scope = _get_scope(contact)
    who_key_val = _who_key(contact)
    is_greylist_contact = _is_greylist(contact)

    package = {"context": _build_context(contact)}
    included = []

    effective_scope = []
    for s in scope:
        if source_filter is None or s in source_filter:
            effective_scope.append(s)
        elif s == "f1" and "f1_light" in source_filter:
            effective_scope.append("f1_light")
    if source_filter is None and not is_greylist_contact:
        effective_scope = [s for s in effective_scope if s not in _ASKED_ONLY_SOURCES]
    if source_filter is not None:
        log.info("Source filter for %s: %s → %s",
                 contact.get("friendly_name", contact_id), scope, effective_scope)

    for source in effective_scope:
        data = None

        if source == "train":
            data = _load_train()

        elif source == "school":
            data = _load_school(days=HORIZON["school"])

        elif source == "spond":
            data = _load_spond(days=HORIZON["spond"])

        elif source == "adult2_cal":
            is_own = (who_key_val == "adult2")
            data = _load_calendar(
                "adult2_cal_state.json",
                days=HORIZON["adult2_cal"],
                mask_private=not is_own,
            )

        elif source == "admin_personal_cal":
            data = _load_calendar(
                "admin_personal_cal_state.json",
                days=HORIZON["admin_personal_cal"],
            )

        elif source == "admin_work_cal":
            data = _load_calendar(
                "admin_work_cal_state.json",
                days=HORIZON["admin_work_cal"],
            )
            if data and message is not None and not _asks_about_work(message, data.get("events", [])):
                data = {"work_meetings_note": (
                    "Admin has regular work meetings and syncs in the period asked about. Do NOT list "
                    "them or mention any by name; end the reply with the one plain closing work line.")}

        elif source == "family_events":
            if is_greylist_contact:
                pass
            else:
                data = _load_family_events(
                    days=HORIZON["family_events"],
                    who_key=who_key_val,
                )

        elif source == "f1":
            data = _load_f1(year_hint=year_hint)

        elif source == "f1_light":
            data = _load_f1_slim()

        elif source == "meraki":
            data = _load_meraki()

        if data:
            package["f1" if source == "f1_light" else source] = data
            included.append(source)
        else:
            log.debug("Source %s: no data or file missing — skipped", source)

    package["data_sources"] = included
    log.info(
        "Data package for %s (%s): %d sources — %s",
        contact.get("friendly_name", contact_id),
        contact_id,
        len(included),
        ", ".join(included),
    )
    return package


def _build_context(contact: Optional[dict]) -> dict:
    now = datetime.now()
    tomorrow   = now + timedelta(days=1)
    day_after  = now + timedelta(days=2)
    ctx = {
        "current_datetime":        now.strftime("%Y-%m-%dT%H:%M:%S"),
        "current_date":            now.strftime("%A %d %B %Y"),
        "current_date_iso":        now.strftime("%Y-%m-%d"),
        "current_time":            now.strftime("%H:%M"),
        "tomorrow_date":           tomorrow.strftime("%A %d %B %Y"),
        "tomorrow_date_iso":       tomorrow.strftime("%Y-%m-%d"),
        "day_after_tomorrow_date": day_after.strftime("%A %d %B %Y"),
        "day_after_tomorrow_iso":  day_after.strftime("%Y-%m-%d"),
    }
    if contact:
        ctx["user_name"] = contact.get("friendly_name", "Unknown")
        ctx["user_status"] = contact.get("status", "unknown")
        ctx["user_tags"] = contact.get("tags", [])
    return ctx



if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    contact_id = sys.argv[1] if len(sys.argv) > 1 else None

    if not contact_id:
        print("Usage: python3 gemini_data_builder.py <contact_id>\n")
        print("Available contacts:")
        for c in _load_contacts():
            scope = _get_scope(c)
            print(f"  {c['contact_id']}  {c.get('friendly_name','?'):10s}  "
                  f"status={c.get('status','?'):10s}  scope={scope}")
        sys.exit(0)

    pkg = build_data_package(contact_id)
    print(f"\n--- Data package for {contact_id} ---")
    print(f"Sources included: {pkg.get('data_sources', [])}")
    print(f"Context: {json.dumps(pkg.get('context', {}), indent=2)}")

    for src in pkg.get("data_sources", []):
        src_data = pkg.get(src, {})
        counts = {k: len(v) if isinstance(v, list) else "dict"
                  for k, v in src_data.items()}
        print(f"  {src}: {counts}")

    raw = json.dumps(pkg)
    tokens_est = len(raw) // 4
    print(f"\nPackage size: {len(raw):,} chars (~{tokens_est:,} tokens estimated)")
