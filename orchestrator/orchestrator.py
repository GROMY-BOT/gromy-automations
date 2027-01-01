#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Orchestrator
orchestrator/orchestrator.py

"""

import fcntl
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import shared.queue_sqlite as queue_sqlite

from shared.myapp_logger import get_logger

try:
    from orchestrator.nlp_resolver import resolve as _nlp_resolve, log_event as _nlp_log
except Exception as _e:
    import logging as _lg
    _lg.getLogger("orchestrator").warning("NLP unavailable: %s", _e)
    _nlp_resolve = None
    _nlp_log = lambda *a, **kw: None
from shared.announcements import mark_sent

from commands.today_handler     import TodayHandler, TomorrowHandler
from commands.week_handler      import WeekHandler, NextWeekHandler
from commands.events_handler    import EventsHandler
from commands.pickup_handler    import PickupHandler
from commands.timetable_handler import TimetableHandler
from commands.piano_handler     import PianoHandler
from commands.lamda_handler     import LamdaHandler
from commands.sports_handler    import SportsHandler
try:
    from commands.service_control_handler import (
        ServiceKillHandler, ServiceRestartHandler, ServiceForceRunHandler, ServiceCodeHandler,
        BY_CODE as _SVC_CODES,
    )
    _SVC_OK = True
except Exception as _svc_err:
    import logging as _svc_logging
    _svc_logging.getLogger("orchestrator").error(f"Service control not loaded: {_svc_err}")
    _SVC_CODES, _SVC_OK = {}, False
from commands.team_handler      import TeamHandler
from commands.fixtures_handler  import FixturesHandler
from commands.tesco_handler     import TescoHandler, ClubHandler
from commands.train_handler     import TrainHandler
from commands.cal_handler       import CalHandler, MeetingHandler
from commands.event_intake_handler import (
    EventIntakeHandler, ConfirmEventHandler, RejectEventHandler,
)
from commands.remind_handler    import RemindHandler, RemindersHandler
from commands.thanks_handler    import ThanksHandler
from commands.joke_handler       import JokeHandler
from shared                     import conversation_state as _conv_state
from commands.plex_handler      import PlexHandler
from commands.meraki_handler    import (
    BlockHandler, UnblockHandler,
    StatusHandler as KidsStatusHandler,
    KidsOnHandler, KidsOffHandler,
    YoutubeHandler,
    MerakiMenuHandler,
)
from commands.holiday_handler   import BankHolidayHandler, SchoolHolidayHandler
from commands.nas_handler       import NasHandler
from commands.caffeinate_handler import CaffeinateHandler
from commands.f1_handler        import (
    F1MenuHandler, F1NextHandler, F1ResultsHandler,
    F1StandingsHandler, F1ScheduleHandler, F1LiveStandingsHandler, F1TVHandler,
)
from commands.system_handler    import (
    HelpHandler, StatusHandler, ErrorsHandler, AdminHandler,
    UpdateTescoHandler, SubscriptionHandler, log_unknown_sender,
)

from messages.team_selection_alert import TeamSelectionAlertBuilder
from messages.fixture_alert         import FixtureAlertBuilder
from messages.nas_failure           import NasFailureBuilder
from messages.watchdog_alert        import WatchdogAlertBuilder
from messages.failure_alert         import FailureAlertBuilder
from messages.spond_cancellation_alert import SpondCancellationBuilder

log = get_logger("orchestrator", "orchestrator")

CONTACTS_PATH       = BASE / "shared"   / "contacts.json"
CMD_REGISTRY_PATH   = BASE / "shared"   / "command_registry.json"
ANNOUNCEMENTS_PATH  = BASE / "state"    / "announcements_sent.json"
UNKNOWN_SENDERS_PATH   = BASE / "state"  / "unknown_senders.json"
WITTY_FALLBACKS_PATH  = BASE / "state"  / "witty_fallbacks.json"
ANALYTICS_PATH      = BASE / "logs"    / "analytics" / "imessage_analytics.log"

RATE_LIMIT_ADMIN     = 1

_QUESTION_STARTERS = frozenset({
    "does", "do", "did", "is", "are", "was", "were",
    "when", "what", "which", "who", "where", "how", "why",
    "will", "would", "can", "could", "should", "has", "have", "had",
})
RATE_LIMIT_WHITELIST = 1
RATE_LIMIT_GREYLIST  = 3

RATE_CAP_ADMIN     = 60
RATE_CAP_WHITELIST = 20
RATE_CAP_GREYLIST  = 10
PENDING_TIMEOUT_SEC  = 120
PIN_TIMEOUT_SEC      = 60
BROADCAST_START_HOUR = 7
BROADCAST_END_HOUR   = 22
CONTACTS_TTL_SEC     = 60
SCAN_INTERVAL_SEC    = 30
NUDGE_THRESHOLD      = 6

_BROADCAST_BUILDERS: dict[str, type] = {
    "new_team_selection": TeamSelectionAlertBuilder,
    "fixture_alert":      FixtureAlertBuilder,
    "mount_failure":      NasFailureBuilder,
    "watchdog_alert":     WatchdogAlertBuilder,
    "failure_alert":      FailureAlertBuilder,
    "spond_cancellation": SpondCancellationBuilder,
}


class _F1Dispatcher:
    """Routes to the correct F1 sub-handler based on params['sub']."""
    _MAP = {
        "results":   F1ResultsHandler,
        "next":      F1NextHandler,
        "standings": F1StandingsHandler,
        "schedule":  F1ScheduleHandler,
        "live":      F1LiveStandingsHandler,
        "tv":        F1TVHandler,
    }
    def handle(self, sender_identity: str, params=None, **kw):
        cls = self._MAP.get((params or {}).get("sub", ""), F1MenuHandler)
        return cls().handle(sender_identity=sender_identity, params=params, **kw)


_HANDLER_MAP: dict[str, type] = {
    "today":        TodayHandler,
    "tomorrow":     TomorrowHandler,
    "week":         WeekHandler,
    "nextweek":     NextWeekHandler,
    "events":       EventsHandler,
    "pickup":       PickupHandler,
    "timetable":    TimetableHandler,
    "piano":        PianoHandler,
    "lamda":        LamdaHandler,
    "sports":       SportsHandler,
    "team":         TeamHandler,
    "fixtures":     FixturesHandler,
    "tesco":        TescoHandler,
    "tesco_club":   ClubHandler,
    "train":        TrainHandler,
    "cal":          CalHandler,
    "meeting":      MeetingHandler,
    "block":        BlockHandler,
    "unblock":      UnblockHandler,
    "kids_status":  KidsStatusHandler,
    "kidson":       KidsOnHandler,
    "kidsoff":      KidsOffHandler,
    "youtube":      YoutubeHandler,
    "meraki_menu":  MerakiMenuHandler,
    "holiday":      BankHolidayHandler,
    "school_holiday": SchoolHolidayHandler,
    "f1":           _F1Dispatcher,
    "help":         HelpHandler,
    "status":       StatusHandler,
    "errors":       ErrorsHandler,
    "admin":        AdminHandler,
    "updatetesco":  UpdateTescoHandler,
    "subscribe":    SubscriptionHandler,
    "unsubscribe":  SubscriptionHandler,
    "restart":      AdminHandler,
    "nas":          NasHandler,
    "caffeinate":    CaffeinateHandler,
    "event_intake":  EventIntakeHandler,
    "confirm_event": ConfirmEventHandler,
    "reject_event":  RejectEventHandler,
    "remind":        RemindHandler,
    "reminders":     RemindersHandler,
    "thanks":         ThanksHandler,
    "joke":           JokeHandler,
}
if _SVC_OK:
    _HANDLER_MAP.update({
        "service_kill":    ServiceKillHandler,
        "service_restart": ServiceRestartHandler,
        "service_force":   ServiceForceRunHandler,
        "service_codes":   ServiceCodeHandler,
    })

_PENDING_ELIGIBLE: dict[str, str] = {
    "timetable": "timeframe",
    "sports":    "view",
    "f1":        "sub",
}

_PIN_COMMANDS: set[str] = {"cal", "today", "tomorrow", "week", "nextweek"}


class Orchestrator:
    """
    Central routing and state layer for MYAPP-SVR v2.

    Thread-safe. Instantiate once at bot startup via get_orchestrator().
    imessage_bot.py calls process_message(sender_identity, text) for every
    inbound iMessage. Returns a reply string, or None for no reply.
    """

    _KEYWORD_MAP: list[tuple[str, str, dict, bool]] = [
        ("train london",        "train", {"route": "london"}, True),
        ("train home",         "train", {"mode": "home"}, True ),
        ("train delay",        "train", {"mode": "delay"}, True ),
        ("when does child1 finish", "pickup", {}, False),
        ("what time is pickup",   "pickup", {}, False),
        ("pickup time",           "pickup", {}, False),
        ("pickup",                "pickup", {}, True ),
        ("today's timetable",     "today",    {"subject": "child1"}, False),
        ("this week's timetable", "week",     {"subject": "child1"}, False),
        ("timetable today",       "timetable", {"timeframe": "today"}, False),
        ("timetable tomorrow",    "timetable", {"timeframe": "tomorrow"}, False),
        ("timetable full week",   "timetable", {"timeframe": "week"}, False),
        ("full timetable",        "timetable", {"timeframe": "full"}, False),
        ("timetable full",        "timetable", {"timeframe": "full"}, False),
        ("timetable remaining",   "timetable", {"timeframe": "full"}, False),
        ("timetable left",        "timetable", {"timeframe": "full"}, False),
        ("timetable rest",        "timetable", {"timeframe": "full"}, False),
        ("timetable week",        "timetable", {"timeframe": "week"}, False),
        ("timetable",             "timetable", {}, True ),
        ("child1's day tomorrow",  "tomorrow", {"subject": "child1"}, False),
        ("child1 tomorrow",        "tomorrow", {"subject": "child1"}, False),
        ("child1 tomorrow",     "tomorrow", {"subject": "child1"}, False),
        ("my day tomorrow",      "tomorrow", {}, False),
        ("what's on tomorrow",   "tomorrow", {}, False),
        ("tomorrow",             "tomorrow", {}, True ),
        ("child1's day",           "today",    {"subject": "child1"}, False),
        ("child1 today",           "today",    {"subject": "child1"}, False),
        ("child1 today",        "today",    {"subject": "child1"}, False),
        ("my day",               "today",    {}, False),
        ("today",                "today",    {}, True ),
        ("child1 next week",       "nextweek", {"subject": "child1"}, False),
        ("child1 next week",    "nextweek", {"subject": "child1"}, False),
        ("what's on next week",  "nextweek", {}, False),
        ("my week next week",    "nextweek", {}, False),
        ("next week",            "nextweek", {}, True ),
        ("week",                  "week",     {}, True ),
        ("child1's week",          "week",     {"subject": "child1"}, False),
        ("child1 week",            "week",     {"subject": "child1"}, False),
        ("child1 week",         "week",     {"subject": "child1"}, False),
        ("what's on this week",  "week",     {}, False),
        ("my week",              "week",     {}, False),
        ("this week",            "week",     {}, False),
        ("events",               "events",   {}, True ),
        ("sports events",        "sports",   {"view": "events"}, True ),
        ("my sports",            "sports",   {"view": "events"}, False),
        ("school sports",        "sports",   {"view": "school"}, False),
        ("sports",               "sports",   {}, True ),
        ("team sheet",           "team",     {}, False),
        ("squad",                "team",     {}, False),
        ("team",                 "team",     {}, True ),
        ("upcoming fixtures",    "fixtures", {}, False),
        ("next fixture",         "fixtures", {}, False),
        ("fixtures",             "fixtures", {}, True ),
        ("piano",                "piano",    {}, True ),
        ("lamda",                "lamda",    {}, True ),
        ("tesco",                "tesco",     {}, True ),
        ("clubcard",             "tesco_club", {}, False),
        ("meeting details",      "meeting",  {}, True ),
        ("next meeting",         "meeting",  {}, False),
        ("meeting link",         "meeting",  {}, False),
        ("join meeting",         "meeting",  {}, False),
        ("cal",                  "cal",      {}, True ),
        ("kids status",          "kids_status", {}, True ),
        ("wifi status",          "kids_status", {}, False),
        ("kidsoff",              "kidsoff",  {}, True ),
        ("noyoutube",            "youtube",  {"action": "off"}, True ),
        ("meraki",               "meraki_menu", {}, True ),
        ("next bank holiday",    "holiday",  {}, False),
        ("bank holiday",         "holiday",  {}, False),
        ("bank holidays",        "holiday",  {}, False),
        ("holidays",             "school_holiday", {}, False),
        ("bank",                 "holiday",  {}, True ),
        ("f1 results",           "f1",       {"sub": "results"}, True ),
        ("f1 result",            "f1",       {"sub": "results"}, False),
        ("f1 standings",         "f1",       {"sub": "standings"}, True ),
        ("f1 championship",      "f1",       {"sub": "standings"}, False),
        ("f1 schedule",          "f1",       {"sub": "schedule"}, True ),
        ("next f1 race",         "f1",       {"sub": "next"}, False),
        ("next race",            "f1",       {"sub": "next"}, True ),
        ("f1 next",              "f1",       {"sub": "next"}, True ),
        ("f1 tv",                "f1",       {"sub": "tv"},   True ),
        ("tv guide f1",          "f1",       {"sub": "tv"},   False),
        ("f1 live",              "f1",       {"sub": "live"}, True ),
        ("live f1",              "f1",       {"sub": "live"}, False),
        ("race order",           "f1",       {"sub": "live"}, False),
        ("race positions",       "f1",       {"sub": "live"}, False),
        ("f1 order",             "f1",       {"sub": "live"}, False),
        ("f1 positions",         "f1",       {"sub": "live"}, False),
        ("sprint order",         "f1",       {"sub": "live"}, False),
        ("f1",                   "f1",       {}, True ),
        ("nas fan cool",         "nas",  {"sub": "fan_cool"},  False),
        ("nas fan quiet",        "nas",  {"sub": "fan_quiet"}, False),
        ("nas fan full",         "nas",  {"sub": "fan_full"},  False),
        ("nas fan",              "nas",  {"sub": "fan_status"},False),
        ("nas shutdown",         "nas",  {"sub": "shutdown"},  False),
        ("nas off",              "nas",  {"sub": "shutdown"},  False),
        ("nas reboot",           "nas",  {"sub": "reboot"},    False),
        ("nas restart",          "nas",  {"sub": "reboot"},    False),
        ("nas schedule",         "nas",  {"sub": "schedule"},  False),
        ("nas power",            "nas",  {"sub": "schedule"},  False),
        ("nas status",           "nas",  {"sub": "status"},    False),
        ("nasst",                "nas",  {"sub": "status"},    True ),
        ("shnas",                "nas",  {"sub": "shutdown"},  True ),
        ("tpo",                  "nas",  {"sub": "tpo"},       True ),
        ("fsf",                  "nas",  {"sub": "fan_full"},  True ),
        ("fsc",                  "nas",  {"sub": "fan_cool"},  True ),
        ("fsq",                  "nas",  {"sub": "fan_quiet"}, True ),
        ("nwol",                 "nas",  {"sub": "wol"},       True ),
        ("nas",                  "nas",  {"sub": "menu"},      True ),
        ("update tesco",         "updatetesco", {}, False),
        ("updatetesco",          "updatetesco", {}, True ),
        ("errors",               "errors",   {}, True ),
        ("admin",                "admin",    {}, True ),
        ("status",               "status",   {}, True ),
        ("all ok",               "status",   {}, False),
        ("ping",                 "status",   {}, False),
        ("tools",                "service_codes", {"sub": "tools_menu"}, True ),
        ("reminders",            "reminders", {}, True ),
        ("thank you",            "thanks",   {}, False),
        ("thank u",              "thanks",   {}, False),
        ("thanks",               "thanks",   {}, True ),
        ("cheers",               "thanks",   {}, False),
        ("thx",                  "thanks",   {}, False),
        ("ty",                   "thanks",   {}, False),
        ("tell me a joke",    "joke",     {}, False),
        ("joke",              "joke",     {}, True ),
        ("jokes",             "joke",     {}, False),
        ("help",                 "help",     {}, True ),
        ("menu",                 "help",     {}, False),
        ("?",                    "help",     {}, False),
    ]

    _RE_SUBSCRIBE   = re.compile(r"^[sS](\d{4})$")
    _RE_UNSUBSCRIBE = re.compile(r"^[uU](\d{4})$")
    _RE_SVC_KILL    = re.compile(r"^k([A-Za-z]{2})$", re.IGNORECASE)
    _RE_SVC_RESTART = re.compile(r"^r([A-Za-z]{2})$", re.IGNORECASE)
    _RE_SVC_FORCE   = re.compile(r"^x([A-Za-z]{2})$", re.IGNORECASE)
    _RE_BLOCK       = re.compile(r"^block\s+(\w+)$")
    _RE_UNBLOCK     = re.compile(r"^unblock\s+(\w+)$")
    _RE_KIDSON      = re.compile(r"^kidson(?:\s+(\d+))?$")
    _RE_YOUTUBE     = re.compile(r"^youtube(?:\s+(\d+))?$", re.IGNORECASE)
    _RE_AW          = re.compile(r"^(k|r|x)?aw(?:\s+(\d+))?$", re.IGNORECASE)
    _RE_RESTART     = re.compile(r"^restart\s+(\S+)$")
    _RE_TRAIN_HOME_N = re.compile(r"^train home (\d+)$", re.IGNORECASE)
    _RE_PIN         = re.compile(r"^\d{4,8}$")

    def __init__(self, scan_interval: int = SCAN_INTERVAL_SEC):
        self._lock = threading.RLock()

        self._contacts: list[dict] = []
        self._contacts_by_id: dict[str, dict] = {}
        self._contacts_loaded_at: float = 0.0

        self._pending: dict[str, dict] = {}
        self._rate:         dict[str, float]      = {}
        self._rate_history: dict[str, list[float]] = {}

        self._ssid_timer: Optional[threading.Timer] = None
        self._ssid_timer_lock = threading.Lock()
        self._youtube_timer: Optional[threading.Timer] = None
        self._youtube_timer_lock = threading.Lock()

        self._delay_stop:   threading.Event             = threading.Event()
        self._delay_lock:   threading.Lock              = threading.Lock()
        self._delay_thread: Optional[threading.Thread]  = None

        self._refresh_contacts()
        self._restore_meraki_timers()

        self._scanner_stop = threading.Event()
        self._scanner_thread = threading.Thread(
            target=self._scanner_loop,
            daemon=True,
            name="myapp-announcement-scanner",
            args=(scan_interval,),
        )
        self._scanner_thread.start()

        log.info("Orchestrator initialised")


    def _refresh_contacts(self) -> None:
        """Load (or reload) shared/contacts.json. Thread-safe."""
        try:
            with open(CONTACTS_PATH) as f:
                raw = json.load(f)
            contacts: list[dict] = raw if isinstance(raw, list) else raw.get("contacts", [])
            by_id: dict[str, dict] = {}
            for c in contacts:
                for identity in c.get("identities", []):
                    by_id[identity.lower()] = c
            with self._lock:
                self._contacts = contacts
                self._contacts_by_id = by_id
                self._contacts_loaded_at = time.time()
            log.debug(f"Contacts loaded ({len(contacts)} contacts)")
        except Exception as e:
            log.error(f"Failed to load contacts: {e}")

    def _maybe_refresh_contacts(self) -> None:
        if time.time() - self._contacts_loaded_at > CONTACTS_TTL_SEC:
            self._refresh_contacts()


    def _find_contact(self, sender_identity: str) -> Optional[dict]:
        self._maybe_refresh_contacts()
        return self._contacts_by_id.get(sender_identity.lower())

    def _is_first_contact(self, sender_identity: str) -> bool:
        """Return True if this identity has never been seen in unknown_senders.json."""
        try:
            if not UNKNOWN_SENDERS_PATH.exists():
                return True
            with open(UNKNOWN_SENDERS_PATH) as f:
                data = json.load(f)
            return sender_identity.lower() not in data.get("senders", {})
        except Exception:
            return True

    def _log_unknown_sender_file(self, sender_identity: str) -> None:
        """
        Write (or update) a record in state/unknown_senders.json.
        Used for: (a) truly unknown senders, (b) greylist first contacts.
        fcntl-safe for concurrent writes.
        """
        UNKNOWN_SENDERS_PATH.parent.mkdir(parents=True, exist_ok=True)
        key = sender_identity.lower()
        now = datetime.now().isoformat(timespec="seconds")
        try:
            with open(UNKNOWN_SENDERS_PATH, "a+") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                f.seek(0)
                raw = f.read()
                data = json.loads(raw) if raw.strip() else {"senders": {}}
                senders = data.setdefault("senders", {})
                if key not in senders:
                    senders[key] = {
                        "identity":     sender_identity,
                        "first_seen":   now,
                        "last_seen":    now,
                        "message_count": 1,
                    }
                else:
                    senders[key]["last_seen"]      = now
                    senders[key]["message_count"]  += 1
                f.seek(0)
                f.truncate()
                json.dump(data, f, indent=2)
                fcntl.flock(f, fcntl.LOCK_UN)
        except Exception as e:
            log.error(f"Failed to log unknown sender {sender_identity}: {e}")


    def _witty_fallback(self) -> str:
        """Return a random witty reply from state/witty_fallbacks.json.
        Appends the 'tail' field (if present) on a new line after the quip.
        Falls back to a hardcoded default if the file is missing or malformed.
        """
        import json, random
        _DEFAULT_TAIL = "Send 'help' to see what I can do — or 'joke' to pass the time."
        try:
            with open(WITTY_FALLBACKS_PATH) as f:
                data = json.load(f)
            pool = data.get("messages", [])
            tail = data.get("tail", _DEFAULT_TAIL)
            if pool:
                return f"{random.choice(pool)}\n\n{tail}"
        except Exception as e:
            log.warning(f"_witty_fallback: could not load {WITTY_FALLBACKS_PATH}: {e}")
        return f"I didn't quite catch that.\n\n{_DEFAULT_TAIL}"


    def _get_rate_config(self, contact: dict | None) -> tuple[float, int]:
        """Returns (min_secs_between, max_per_minute) for a contact.
        Per-contact overrides in contacts.json take precedence over class defaults.
        """
        c = contact or {}
        tags   = c.get("tags", [])
        status = c.get("status", "greylist")
        if "admin" in tags:
            default_secs, default_cap = RATE_LIMIT_ADMIN, RATE_CAP_ADMIN
        elif status == "whitelist":
            default_secs, default_cap = RATE_LIMIT_WHITELIST, RATE_CAP_WHITELIST
        else:
            default_secs, default_cap = RATE_LIMIT_GREYLIST, RATE_CAP_GREYLIST
        secs = c.get("rate_limit_secs")
        cap  = c.get("rate_limit_per_min")
        return (float(secs) if secs is not None else default_secs,
                int(cap)    if cap  is not None else default_cap)

    def _is_rate_limited(self, sender_identity: str, contact: dict | None = None) -> bool:
        min_secs, max_per_min = self._get_rate_config(contact)
        key  = sender_identity.lower()
        now  = time.time()
        with self._lock:
            last = self._rate.get(key, 0.0)
            if (now - last) < min_secs:
                return True
            history = self._rate_history.setdefault(key, [])
            self._rate_history[key] = [t for t in history if now - t < 60]
            if len(self._rate_history[key]) >= max_per_min:
                return True
            return False

    def _record_reply(self, sender_identity: str) -> None:
        key = sender_identity.lower()
        now = time.time()
        with self._lock:
            self._rate[key] = now
            self._rate_history.setdefault(key, []).append(now)



    def _get_pending(self, sender_identity: str) -> Optional[dict]:
        with self._lock:
            ctx = self._pending.get(sender_identity.lower())
            if ctx is None:
                return None
            elapsed = (datetime.now() - datetime.fromisoformat(ctx["ts"])).total_seconds()
            if elapsed > ctx.get("timeout_sec", PENDING_TIMEOUT_SEC):
                del self._pending[sender_identity.lower()]
                return None
            return ctx

    def _set_pending(
        self, sender_identity: str, cmd: str, step: str,
        data: dict, timeout_sec: int = PENDING_TIMEOUT_SEC
    ) -> None:
        with self._lock:
            self._pending[sender_identity.lower()] = {
                "cmd":         cmd,
                "step":        step,
                "data":        data,
                "ts":          datetime.now().isoformat(timespec="seconds"),
                "timeout_sec": timeout_sec,
            }

    def _clear_pending(self, sender_identity: str) -> None:
        with self._lock:
            self._pending.pop(sender_identity.lower(), None)


    def _resolve_command(self, text: str) -> Optional[tuple[str, dict]]:
        """
        Level 1 keyword matching. Returns (command_name, params) or None.
        At Step 6, imessage_bot.py will call process_message() with
        resolved_command already set, bypassing this method entirely.
        """
        stripped = text.strip()
        lower    = stripped.lower()

        m = self._RE_SUBSCRIBE.match(stripped)
        if m:
            return ("subscribe", {"format_id": int(m.group(1)), "action": "subscribe"})
        m = self._RE_UNSUBSCRIBE.match(stripped)
        if m:
            return ("unsubscribe", {"format_id": int(m.group(1)), "action": "unsubscribe"})

        m = self._RE_AW.match(stripped)
        if m:
            prefix  = (m.group(1) or "").lower()
            minutes = int(m.group(2)) if m.group(2) else None
            if prefix == "k":
                return ("caffeinate", {"sub": "stop"})
            if prefix == "r":
                return ("caffeinate", {"sub": "invalid_restart"})
            if prefix == "x":
                if minutes is not None:
                    return ("caffeinate", {"sub": "start", "minutes": minutes})
                return ("caffeinate", {"sub": "prompt"})
            return ("caffeinate", {"sub": "status"})

        if _SVC_OK:
            for _rx, _cmd in ((self._RE_SVC_KILL, "service_kill"), (self._RE_SVC_RESTART, "service_restart"),
                              (self._RE_SVC_FORCE, "service_force")):
                m = _rx.match(stripped)
                if m and m.group(1).upper() in _SVC_CODES:
                    return (_cmd, {"code": m.group(1).upper()})
            m = re.match(r"^(?:(?:service|admin)\s+)?codes(?:\s+([a-z]{2}))?$", lower)
            if m:
                return ("service_codes", {"code": (m.group(1) or "").upper()})

        m = self._RE_BLOCK.match(lower)
        if m:
            return ("block",   {"group": m.group(1)})
        m = self._RE_UNBLOCK.match(lower)
        if m:
            return ("unblock", {"group": m.group(1)})
        m = self._RE_KIDSON.match(lower)
        if m:
            minutes = int(m.group(1)) if m.group(1) else None
            return ("kidson", {"minutes": minutes})
        m = self._RE_YOUTUBE.match(lower)
        if m:
            minutes = int(m.group(1)) if m.group(1) else None
            action  = "on" if minutes else "status"
            return ("youtube", {"action": action, "minutes": minutes})
        m = self._RE_RESTART.match(lower)
        if m:
            return ("restart", {"service": m.group(1)})

        m = self._RE_TRAIN_HOME_N.match(lower)
        if m:
            hours = max(1, min(6, int(m.group(1))))
            return ("train", {"mode": "home", "hours": hours})

        for phrase, cmd, params, *_ in self._KEYWORD_MAP:
            if (
                lower == phrase
                or lower.startswith(phrase + " ")
                or lower.endswith(" "   + phrase)
                or (" " + phrase + " ") in lower
            ):
                return (cmd, dict(params))

        return None


    def _resolve_pending_reply(self, ctx: dict, text: str) -> Optional[tuple[str, dict]]:
        """
        If sender is in a multi-step pending context and the reply resolves it,
        return the completed (command, params). Returns None if not resolvable.
        """
        step = ctx.get("step")
        cmd  = ctx.get("cmd")
        data = dict(ctx.get("data", {}))
        lower = text.strip().lower()

        if cmd == "timetable" and step == "timeframe":
            if lower in ("today",):
                return ("timetable", {**data, "timeframe": "today"})
            if lower in ("tomorrow",):
                return ("timetable", {**data, "timeframe": "tomorrow"})
            if lower in ("full", "remaining", "left", "rest"):
                return ("timetable", {**data, "timeframe": "full"})
            if lower in ("week", "full week", "this week"):
                return ("timetable", {**data, "timeframe": "week"})

        if cmd == "sports" and step == "view":
            if lower in ("school", "school sports"):
                return ("sports", {**data, "view": "school"})
            if lower in ("club", "townsville", "sport_a", "spond"):
                return ("sports", {**data, "view": "club"})
            if lower in ("events", "my sports", "sports events", "external"):
                return ("sports", {**data, "view": "events"})

        if cmd == "f1" and step == "sub":
            for phrase, _, params, *_ in self._KEYWORD_MAP:
                if phrase.startswith(cmd + " ") and lower in phrase:
                    sub = params.get("sub")
                    if sub:
                        return (cmd, {**data, "sub": sub})

        if cmd == "nlp_confirm" and step == "confirm":
            candidate  = data.get("candidate", "")
            params_out = data.get("params", {})
            display    = data.get("display", "")
            confidence = data.get("confidence", 0)
            original   = data.get("original", "")
            sender     = data.get("sender", "")
            if lower in ("y", "yes"):
                _nlp_log(sender, original, candidate, display, confidence, True, "routed")
                return (candidate, params_out)
            elif lower in ("n", "no"):
                _nlp_log(sender, original, candidate, display, confidence, False, "rejected")
                return ("__nlp_rejected__", {})
            return None

        if cmd == "nas" and step == "confirm_shutdown":
            if lower in ("yes", "y"):
                return ("nas", {"sub": "do_shutdown"})
            else:
                return ("nas", {"sub": "cancel"})

        if cmd == "nas" and step == "confirm_reboot":
            if lower in ("yes", "y"):
                return ("nas", {"sub": "do_reboot"})
            else:
                return ("nas", {"sub": "cancel"})

        if cmd == "caffeinate" and step == "minutes":
            try:
                mins = int(text.strip())
                return ("caffeinate", {"sub": "start", "minutes": mins})
            except ValueError:
                return ("caffeinate", {"sub": "start", "minutes": -1})

        return None


    def _allowed(self, contact: dict, command: str) -> bool:
        """Check denied_commands then allowed_commands."""
        denied  = contact.get("denied_commands", [])
        if command in denied:
            return False
        allowed = contact.get("allowed_commands", [])
        if not allowed or "*" in allowed:
            return True
        return command in allowed


    @staticmethod
    def _build_handler(command: str):
        cls = _HANDLER_MAP.get(command)
        if cls is None:
            return None
        try:
            return cls()
        except Exception as e:
            log.error(f"Failed to instantiate {cls.__name__}: {e}")
            return None

    @staticmethod
    def _call_handler(
        handler,
        contact: dict,
        command: str,
        params: dict,
        pin_revealed: bool = False,
        sender_identity: str = "",
    ) -> Optional[str]:
        """
        Call handler.handle() trying multiple signatures for compatibility.
        Handlers built in Step 4 use sender_identity: str.
        Future handlers may use contact: dict.
        """
        try:
            try:
                return handler.handle(sender_identity=sender_identity, params=params)
            except TypeError:
                pass
            try:
                return handler.handle(
                    contact=contact, command=command, params=params,
                    pin_revealed=pin_revealed,
                )
            except TypeError:
                return handler.handle(contact=contact, params=params)
        except Exception as e:
            log.error(f"Handler {type(handler).__name__} raised: {e}", exc_info=True)
            return "⚠️ Something went wrong. I've logged it for Admin."


    def _contact_is_adult2(self, contact: dict) -> bool:
        return "adult2" in {t.lower() for t in contact.get("tags", [])}

    def _response_needs_pin_pending(self, contact: dict, command: str, response) -> bool:
        """True if the response contains obscured entries and sender is Adult2."""
        if not self._contact_is_adult2(contact):
            return False
        if command not in _PIN_COMMANDS:
            return False
        msg = response[0] if isinstance(response, tuple) else response
        return isinstance(msg, str) and "****" in msg

    def _handle_pin_attempt(
        self, contact: dict, sender_id: str, text: str
    ) -> Optional[str]:
        """
        Called when there's an active PIN pending context and text looks like a PIN.
        Returns the revealed response on correct PIN, or None (silent ignore) on wrong.
        """
        ctx = self._get_pending(sender_id)
        if not ctx or ctx.get("step") != "pin":
            return None
        correct_pin = str(contact.get("pin", ""))
        if not correct_pin or correct_pin == "None":
            return None
        import hashlib as _hl
        entered = text.strip()
        if correct_pin.startswith("scrypt:"):
            try:
                _, salt_hex, hash_hex = correct_pin.split(":", 2)
                h = _hl.scrypt(entered.encode(), salt=bytes.fromhex(salt_hex),
                               n=16384, r=8, p=1, dklen=32)
                if h.hex() != hash_hex:
                    return None
            except Exception:
                return None
        elif entered != correct_pin:
            return None
        self._clear_pending(sender_id)
        cmd    = ctx["data"].get("cmd")
        params = ctx["data"].get("params", {})
        handler = self._build_handler(cmd)
        if handler:
            return self._call_handler(handler, contact, cmd, params, pin_revealed=True)
        return None


    DELAY_UPDATES    = 5
    DELAY_INTERVAL   = 240

    def _stop_delay_loop(self) -> None:
        """Cancel any running delay loop. Safe to call if none is running."""
        with self._delay_lock:
            self._delay_stop.set()
            t = self._delay_thread
        if t is not None and t.is_alive():
            t.join(timeout=2)
        self._keep_awake_stop("train_delay")
        log.info("Train delay loop stopped")

    def _start_delay_loop(self, sender_identity: str, contact: dict) -> None:
        """Cancel any existing delay loop and start a fresh 15-update session."""
        self._stop_delay_loop()

        stop = threading.Event()
        with self._delay_lock:
            self._delay_stop  = stop
            self._delay_thread = None

        def _body(reply: str) -> str:
            """Extract comparable body — everything after the first two header lines."""
            lines = reply.split("\n")
            return "\n".join(lines[2:]) if len(lines) > 2 else reply

        def _loop():
            self._keep_awake_start("train_delay", self.DELAY_UPDATES + 1)
            prev_body: str = ""
            try:
                for update_n in range(2, self.DELAY_UPDATES + 1):
                    for _ in range(self.DELAY_INTERVAL):
                        if stop.is_set():
                            log.info(f"Train delay loop cancelled at update {update_n}")
                            return
                        import time as _t; _t.sleep(1)
                    if stop.is_set():
                        return
                    try:
                        handler = self._build_handler("train")
                        if handler is None:
                            continue
                        reply = self._call_handler(
                            handler, contact, "train",
                            {"mode": "delay", "delay_update": update_n},
                            sender_identity=sender_identity,
                        )
                        if reply:
                            body = _body(reply)
                            if body == prev_body:
                                msg = f"📣 Delay ({update_n}/5)\n🚄 No change"
                            else:
                                msg = reply
                                prev_body = body
                            self._enqueue_message(
                                recipient=sender_identity,
                                message=msg,
                                priority=1,
                                source="train_delay",
                            )
                            log.info(f"Train delay update {update_n}/{self.DELAY_UPDATES} queued for {sender_identity}")
                    except Exception as e:
                        log.error(f"Train delay update {update_n} error: {e}", exc_info=True)
            finally:
                self._keep_awake_stop("train_delay")
                log.info("Train delay loop complete")

        t = threading.Thread(target=_loop, daemon=True, name="myapp-train-delay")
        with self._delay_lock:
            self._delay_thread = t
        t.start()
        log.info(f"Train delay loop started for {sender_identity} ({self.DELAY_UPDATES} updates)")

    _TIMERS_FILE = Path.home() / "Automations-v2" / "state" / "meraki_timers.json"

    def _read_timers(self) -> dict:
        import json as _j
        try:
            return _j.loads(self._TIMERS_FILE.read_text())
        except Exception:
            return {}

    def _write_timers(self, data: dict) -> None:
        import json as _j
        self._TIMERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._TIMERS_FILE.with_suffix(".tmp")
        tmp.write_text(_j.dumps(data, indent=2))
        tmp.replace(self._TIMERS_FILE)

    def _persist_timer(self, kind: str, minutes) -> None:
        import time as _t
        try:
            data = self._read_timers()
            data[kind] = {"expires_at": _t.time() + float(minutes) * 60,
                          "minutes": minutes}
            self._write_timers(data)
        except Exception as e:
            log.warning(f"Could not persist {kind} timer: {e}")

    def _clear_persisted_timer(self, kind: str) -> None:
        try:
            data = self._read_timers()
            if kind in data:
                del data[kind]
                self._write_timers(data)
        except Exception as e:
            log.warning(f"Could not clear persisted {kind} timer: {e}")

    def _restore_meraki_timers(self) -> None:
        import time as _t
        try:
            for kind, info in self._read_timers().items():
                remaining = float(info.get("expires_at", 0)) - _t.time()
                if kind == "ssid":
                    start, fired = self._start_ssid_timer, self._ssid_timer_fired
                elif kind == "youtube":
                    start, fired = self._start_youtube_timer, self._youtube_timer_fired
                else:
                    continue
                if remaining <= 0:
                    log.info(f"Restoring {kind} timer: already expired, reverting now")
                    threading.Thread(target=fired, daemon=True).start()
                else:
                    log.info(f"Restoring {kind} timer: {remaining:.0f}s remaining")
                    start(remaining / 60.0)
        except Exception as e:
            log.warning(f"Meraki timer restore failed: {e}")

    _KEEP_AWAKE_EXTRA_SECS = 60
    _keep_awake_lock = threading.Lock()

    def _keep_awake_start(self, kind: str, minutes) -> None:
        """Hold off idle sleep for `minutes` + 1 minute. Never raises."""
        try:
            self._keep_awake_stop(kind)
            secs = int(float(minutes) * 60) + self._KEEP_AWAKE_EXTRA_SECS
            proc = subprocess.Popen(
                ["/usr/bin/caffeinate", "-s", "-t", str(secs)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            with self._keep_awake_lock:
                self.__dict__.setdefault("_keep_awake_procs", {})[kind] = proc
            threading.Thread(target=proc.wait, daemon=True).start()
            log.info(f"Keep-awake on for {kind} timer: {secs} s (pid {proc.pid})")
        except Exception as e:
            log.warning(f"Keep-awake could not start for {kind}: {e}")

    def _keep_awake_stop(self, kind: str) -> None:
        """Release the hold for this timer, if any. Never raises."""
        try:
            with self._keep_awake_lock:
                proc = self.__dict__.setdefault("_keep_awake_procs", {}).pop(kind, None)
            if proc is not None and proc.poll() is None:
                proc.terminate()
                log.info(f"Keep-awake released for {kind} timer (pid {proc.pid})")
        except Exception as e:
            log.warning(f"Keep-awake could not stop for {kind}: {e}")

    def _start_ssid_timer(self, minutes: int) -> None:
        """Start (or restart) the SSID auto-off timer."""
        with self._ssid_timer_lock:
            if self._ssid_timer is not None:
                self._ssid_timer.cancel()
                log.debug("SSID timer restarted")
            self._ssid_timer = threading.Timer(
                minutes * 60, self._ssid_timer_fired
            )
            self._ssid_timer.daemon = True
            self._ssid_timer.start()
            self._persist_timer("ssid", minutes)
        log.info(f"SSID override timer set: {minutes} min")
        self._keep_awake_start("ssid", minutes)

    def _cancel_ssid_timer(self) -> None:
        with self._ssid_timer_lock:
            if self._ssid_timer is not None:
                self._ssid_timer.cancel()
                self._ssid_timer = None
            self._clear_persisted_timer("ssid")
        self._keep_awake_stop("ssid")
        log.info("SSID override timer cancelled")

    def _ssid_timer_fired(self) -> None:
        """
        Callback when the kidson N timer expires.
        Restores the Meraki schedule but keeps the SSID on — dashboard takes over.
        """
        log.info("SSID timer fired — restoring Meraki schedule (SSID stays on)")
        with self._ssid_timer_lock:
            self._ssid_timer = None
        self._clear_persisted_timer("ssid")
        try:
            import subprocess as _sp
            controller = Path.home() / "Automations-v2" / "collectors" / "meraki_controller.py"
            env = {**__import__("os").environ, "MERAKI_API_KEY": __import__("os").environ.get("MERAKI_API_KEY", "")}
            result = _sp.run(
                ["/opt/homebrew/bin/python3", str(controller), "--command", "ssid_restore"],
                capture_output=True, text=True, timeout=60, env=env,
            )
            admin = self._get_contact_by_tag("admin")
            if admin:
                if result.returncode == 0:
                    msg = "\u23f1\ufe0f SSID timer expired\n@Kids schedule restored and confirmed. Meraki dashboard now controls availability."
                else:
                    _err = result.stderr.strip()
                    if not _err:
                        try:
                            import json as _j2
                            _err = _j2.loads(result.stdout).get("error") or ""
                        except Exception:
                            _err = result.stdout.strip()[:200]
                    msg = f"\u23f1\ufe0f SSID timer expired\n\u26a0\ufe0f Schedule restore could not be confirmed: {_err or 'unknown error'}\nCheck the Meraki dashboard."
                self._enqueue_message(
                    recipient = self._primary_identity(admin),
                    message   = msg,
                    priority  = 1,
                    source    = "ssid_timer",
                )
        except Exception as e:
            log.error(f"SSID timer callback failed: {e}", exc_info=True)

    def _start_youtube_timer(self, minutes: int) -> None:
        with self._youtube_timer_lock:
            if self._youtube_timer is not None:
                self._youtube_timer.cancel()
            self._youtube_timer = threading.Timer(minutes * 60, self._youtube_timer_fired)
            self._youtube_timer.daemon = True
            self._youtube_timer.start()
            self._persist_timer("youtube", minutes)
        log.info(f"YouTube timer set: {minutes} min")
        self._keep_awake_start("youtube", minutes)

    def _cancel_youtube_timer(self) -> None:
        with self._youtube_timer_lock:
            if self._youtube_timer is not None:
                self._youtube_timer.cancel()
                self._youtube_timer = None
            self._clear_persisted_timer("youtube")
        self._keep_awake_stop("youtube")
        log.info("YouTube timer cancelled")

    def _youtube_timer_fired(self) -> None:
        log.info("YouTube timer fired - restoring No-YouTube policy")
        with self._youtube_timer_lock:
            self._youtube_timer = None
        self._clear_persisted_timer("youtube")
        try:
            import subprocess as _sp, os as _os
            controller = Path.home() / "Automations-v2" / "collectors" / "meraki_controller.py"
            result = _sp.run(
                ["/opt/homebrew/bin/python3", str(controller),
                 "--command", "youtube_off", "--group", "kids"],
                capture_output=True, text=True, timeout=60, env=_os.environ,
            )
            admin = self._get_contact_by_tag("admin")
            if admin:
                if result.returncode == 0:
                    import json as _j
                    try:
                        results = _j.loads(result.stdout).get("results", [])
                        lines = ["\u23f1\ufe0f YouTube timer expired", "No-YouTube restored and confirmed."]
                        for dev in sorted(results, key=lambda d: d.get("device", "")):
                            dot = "🟢" if dev.get("policy_set") else "⚠️"
                            lines.append(f"{dot} {dev.get('device', '?')}")
                        sep = chr(10)
                        msg = sep.join(lines)
                    except Exception:
                        msg = "\u23f1\ufe0f YouTube timer expired\nNo-YouTube restored and confirmed."
                else:
                    err = result.stderr.strip()
                    if not err:
                        try:
                            import json as _j3
                            err = _j3.loads(result.stdout).get("error") or ""
                        except Exception:
                            err = result.stdout.strip()[:200]
                    err = err or "unknown error"
                    msg = f"\u23f1\ufe0f YouTube timer expired\n\u26a0\ufe0f No-YouTube restore could not be confirmed: {err}\nCheck the Meraki dashboard."
                self._enqueue_message(
                    recipient=self._primary_identity(admin),
                    message=msg, priority=1, source="youtube_timer",
                )
        except Exception as e:
            log.error(f"YouTube timer callback failed: {e}", exc_info=True)

    def _get_contact_by_tag(self, tag: str) -> Optional[dict]:
        for c in self._contacts:
            if tag in {t.lower() for t in c.get("tags", [])}:
                return c
        return None

    @staticmethod
    def _primary_identity(contact: dict) -> str:
        ids = contact.get("identities", [])
        return next((i for i in ids if "@" in i), next((i for i in ids if i.startswith("+")), ids[0] if ids else ""))


    @staticmethod
    def _within_broadcast_window() -> bool:
        h = datetime.now().hour
        return BROADCAST_START_HOUR <= h < BROADCAST_END_HOUR

    @staticmethod
    def _next_broadcast_time() -> datetime:
        """Next 07:00 (today if in the future, else tomorrow)."""
        now    = datetime.now()
        target = now.replace(hour=BROADCAST_START_HOUR, minute=0, second=0, microsecond=0)
        if now >= target:
            target += timedelta(days=1)
        return target


    def _looks_like_question(self, text: str) -> bool:
        """
        Lightweight heuristic: True if the message looks like a natural language
        question worth sending to Gemini before L1 keyword matching.

        Criteria:
          - 4 or more words (short commands like "train home" or "f1" return False)
          - First word is a recognised question-starting word (does, when, what …)

        This keeps L1 fast for the common case (short commands) while letting
        complex cross-domain queries bypass keyword matching entirely.
        """
        words = text.strip().lower().split()
        first_word = words[0].replace("\u2019", "'").replace("\u2018", "'").split("'")[0] if words else ""
        return len(words) >= 4 and first_word in _QUESTION_STARTERS

    def _admin_identity(self) -> Optional[str]:
        """Return Admin's first identity (Apple ID) from contacts — used for AI alerts."""
        for c in self._contacts:
            if "admin" in c.get("tags", []):
                ids = c.get("identities", [])
                return ids[0] if ids else None
        return None

    def _handle_gemini_error(
        self,
        error: Optional[str],
        contact: dict,
        sender_identity: str,
        layer: str,
    ) -> Optional[str]:
        """
        Convert a Gemini error code into a user reply or None.
          token_exhausted -> message the user
          api_error       -> alert Admin if sender is not Admin, then fall through
          other           -> fall through silently
        """
        if error == "token_exhausted":
            return "💬 I've used up your AI allowance for this month — basic commands still work 🤖"

        if error == "api_error":
            admin_id = self._admin_identity()
            if admin_id:
                if sender_identity.lower() != admin_id.lower():
                    msg = (
                        f"⚠️ Gemini {layer} error for "
                        f"{contact.get('friendly_name', sender_identity)} — "
                        f"check AI Studio for rate limits or quota issues."
                    )
                else:
                    msg = (
                        f"⚠️ Gemini {layer} error on your own query — "
                        f"check AI Studio for rate limits or quota issues."
                    )
                self._enqueue_message(
                    recipient=admin_id,
                    message=msg,
                    priority=2,
                    source="gemini_alert",
                )
            log.warning("Gemini %s api_error for %s", layer, sender_identity)

        return None

    def _gemini_resolve(
        self,
        contact: dict,
        sender_identity: str,
        text: str,
    ) -> Optional[str]:
        """
        Try Gemini L3 (intent extraction) then L4 (full AI response) for a
        message that L1 and L2 could not handle.

        Returns a reply string to send, or None to fall through to help.

        L3 (max_bot_level >= 3): maps natural language to an existing command.
        L4 (max_bot_level >= 4): full AI response with the contact's data package.
        """
        contact_id = contact.get("contact_id")
        max_level  = contact.get("max_bot_level", 1)

        if max_level < 3 or not contact_id:
            return None

        try:
            from shared.gemini_l3 import l3_resolve
            from shared.gemini_l4 import l4_respond
        except ImportError as exc:
            log.warning("Gemini modules not importable: %s", exc)
            return None

        l3 = l3_resolve(contact_id=contact_id, message=text)

        if not l3.ok:
            return self._handle_gemini_error(l3.error, contact, sender_identity, "L3")

        if l3.command:
            resolution = self._resolve_command(l3.command)
            if resolution:
                cmd, params = resolution
                if not self._allowed(contact, cmd):
                    return None
                h = self._build_handler(cmd)
                if h:
                    if cmd in ("meeting", "school_holiday"):
                        params = dict(params or {})
                        params["search_text"] = text
                    log.info("L3 routed %r → %r for %s", text, l3.command, sender_identity)
                    return self._call_handler(h, contact, cmd, params, sender_identity=sender_identity)

        _l3_unrouted = bool(l3.command) and not l3.l4_needed
        if (not l3.l4_needed and not _l3_unrouted) or max_level < 4:
            return None

        l4 = l4_respond(contact_id=contact_id, message=text)

        if not l4.ok:
            return self._handle_gemini_error(l4.error, contact, sender_identity, "L4")

        log.info(
            "L4 replied for %s: %d chars, %d tokens",
            sender_identity, len(l4.reply or ""), l4.tokens_used,
        )
        return l4.reply


    def _enqueue_message(
        self,
        recipient:        str,
        message:          str,
        priority:         int             = 1,
        send_after:       Optional[datetime] = None,
        source:           str             = "reply",
        announcement_key: Optional[str]  = None,
    ) -> None:
        entry = {
            "id":               str(uuid.uuid4()),
            "recipient":        recipient,
            "message":          message,
            "priority":         priority,
            "queued_at":        datetime.now().isoformat(timespec="seconds"),
            "send_after":       (send_after or datetime.now()).isoformat(timespec="seconds"),
            "source":           source,
            "status":           "pending",
            "announcement_key": announcement_key,
            "sent_at":          None,
        }
        try:
            queue_sqlite.enqueue([entry])
            log.debug(f"Queued {source} message for {recipient}")
        except Exception as e:
            log.error(f"Failed to enqueue message for {recipient}: {e}", exc_info=True)


    def _scanner_loop(self, interval: int) -> None:
        """Background thread: scan announcements_sent.json every N seconds."""
        while not self._scanner_stop.wait(interval):
            try:
                self._scan_announcements()
            except Exception as e:
                log.error(f"Announcement scanner: {e}", exc_info=True)

    def _scan_announcements(self) -> None:
        """Process all pending entries in announcements_sent.json."""
        if not ANNOUNCEMENTS_PATH.exists():
            return
        try:
            with open(ANNOUNCEMENTS_PATH) as f:
                fcntl.flock(f, fcntl.LOCK_SH)
                data = json.load(f)
                fcntl.flock(f, fcntl.LOCK_UN)
        except Exception as e:
            log.error(f"Failed to read announcements: {e}")
            return

        pending = [a for a in data.get("announcements", []) if a.get("status") == "pending"]
        for entry in pending:
            try:
                self._process_announcement(entry)
            except Exception as e:
                log.error(f"Failed to process announcement {entry.get('key')}: {e}", exc_info=True)

    def _process_announcement(self, entry: dict) -> None:
        """Build and queue a single announcement to its resolved recipients."""
        key     = entry.get("key", "unknown")
        atype   = entry.get("type", "")
        tags    = entry.get("tags", [])
        payload = entry.get("payload", {})

        builder_cls = _BROADCAST_BUILDERS.get(atype)
        if builder_cls is None:
            log.warning(f"No builder for announcement type '{atype}' (key={key}) — marking sent")
            mark_sent(key)
            return

        recipients = self._resolve_recipients(tags)
        if not recipients:
            log.warning(f"No recipients for announcement {key} tags={tags}")
            mark_sent(key)
            return

        send_after = None if self._within_broadcast_window() else self._next_broadcast_time()
        if send_after:
            log.info(f"Announcement {key}: outside window — queued for {send_after.strftime('%H:%M')}")

        try:
            builder = builder_cls()
            messages = builder.build_from_fixture(payload, recipients)
        except Exception as e:
            log.error(f"Builder {builder_cls.__name__} failed for {key}: {e}")
            mark_sent(key)
            return

        for msg in messages:
            self._enqueue_message(
                recipient        = msg.recipient,
                message          = msg.message,
                priority         = msg.priority or 2,
                send_after       = send_after,
                source           = "announcement",
                announcement_key = key,
            )

        mark_sent(key)
        log.info(f"Announcement {key}: {len(messages)} message(s) queued for {len(recipients)} recipient(s)")

    def _resolve_recipients(self, tags: list[str]) -> list[dict]:
        """
        Return contacts that match any of the routing tags (admin, adult2, child1).
        Non-routing tags (alert, school, …) are informational only.
        Blacklisted contacts are excluded.
        """
        routing_tags = {t for t in tags if t in {"admin", "adult2", "child1"}}
        result = []
        for contact in self._contacts:
            if contact.get("status") == "blacklist":
                continue
            contact_tags = {t.lower() for t in contact.get("tags", [])}
            if routing_tags and not routing_tags & contact_tags:
                continue
            result.append(contact)
        return result


    _NUDGE_MAP: dict[str, dict] = {
        "f1":    {"bundle": 6750, "tv_guide": 6751, "reminder": 6761,
                  "race_reminder": 6771, "practice": 6781, "qualifying": 6791,
                  "race": 6801, "morning": 6811, "standings": 6731},
    }

    def _get_analytics_nudge(self, contact: dict, command: str) -> Optional[str]:
        """Return a subscription nudge string to append, or None."""
        if command not in self._NUDGE_MAP:
            return None
        try:
            count = self._count_command_uses(contact, command)
        except Exception:
            return None
        if count < NUDGE_THRESHOLD:
            return None
        subscriptions = set(contact.get("subscriptions", []))
        targets       = set(self._NUDGE_MAP[command].values())
        if subscriptions & targets:
            return None
        first_id = next(iter(self._NUDGE_MAP[command].values()))
        cmd_upper = command.upper()
        return (
            f"\n\n💡 You've checked {cmd_upper} {count}× — "
            f"reply s{first_id} to subscribe for automatic push updates."
        )

    def _count_command_uses(self, contact: dict, command: str) -> int:
        """Approximate how many times this contact has used a command this month."""
        if not ANALYTICS_PATH.exists():
            return 0
        role  = next((t for t in contact.get("tags", []) if t in {"admin", "adult2", "child1"}), None)
        count = 0
        try:
            month_prefix = datetime.now().strftime("%Y-%m")
            with open(ANALYTICS_PATH) as f:
                for line in f:
                    if month_prefix in line and command in line and (role is None or role in line.lower()):
                        count += 1
        except Exception:
            pass
        return count


    def _files_waiting(self, sender_identity: str) -> bool:
        try:
            from shared import family_bot
            return family_bot.waiting(sender_identity)
        except Exception as exc:
            log.warning("family_bot unavailable: %s", type(exc).__name__)
            return False

    def _files_reply(self, contact: dict, sender_identity: str, text: str, ctx: Optional[dict]) -> Optional[str]:
        try:
            from shared import family_bot
            reply = family_bot.choose(contact, sender_identity, text)
            if reply is None:
                reply = family_bot.request(contact, sender_identity, text)
            if reply is not None and ctx:
                self._clear_pending(sender_identity)
            return reply
        except Exception as exc:
            log.error("Family Files request failed: %s", type(exc).__name__, exc_info=True)
            return None

    def file_request(self, sender_identity: str, text: str, find_files) -> Optional[str]:
        """"File it" with a file. None if the message is not that, or the sender may not file: route it as usual.
        find_files() returns the file paths and is only called once both checks pass."""
        try:
            from shared import family_bot
            title = family_bot.file_command(text)
            if title is None:
                return None
            contact = self._find_contact(sender_identity)
            if not family_bot.person_of(contact):
                return None
            reply = family_bot.file_it(contact, sender_identity, title, find_files())
        except Exception as exc:
            log.error("Filing by message failed: %s", type(exc).__name__, exc_info=True)
            return "\U0001F4C2 Sorry, I couldn't file that. Please try again."
        if reply is not None:
            self._clear_pending(sender_identity)
            self._record_reply(sender_identity)
        return reply


    def process_message(
        self,
        sender_identity:  str,
        text:             str,
        resolved_command: Optional[str]  = None,
        params:           Optional[dict] = None,
    ) -> Optional[str]:
        """
        Process an inbound iMessage.

        Args:
            sender_identity:  Apple ID email or E.164 phone number.
            text:             Raw message text (stripped by caller is fine).
            resolved_command: Pre-resolved command from Step 6 NL router (optional).
            params:           Pre-resolved params  (if resolved_command is set).

        Returns:
            Reply string for imessage_bot.py to send, or None for no reply.
        """
        text = text.strip()
        if not text:
            return None

        log.debug(f"recv: sender={sender_identity!r} text={text!r} resolved={resolved_command!r}")

        contact = self._find_contact(sender_identity)

        if contact is None:
            is_first = self._is_first_contact(sender_identity)
            self._log_unknown_sender_file(sender_identity)
            log.info(f"Unknown sender {'(first)' if is_first else '(repeat)'}: {sender_identity}")
            try:
                log_unknown_sender(sender_identity, text)
            except Exception:
                pass
            return None

        if contact.get("status") == "blacklist":
            log.debug(f"Blacklisted: {sender_identity}")
            return None

        has_pending = bool(self._get_pending(sender_identity)) or self._files_waiting(sender_identity)
        if not has_pending and self._is_rate_limited(sender_identity, contact):
            log.debug(f"Rate limited: {sender_identity}")
            return None

        ctx = self._get_pending(sender_identity)
        if ctx and ctx.get("step") == "pin" and self._RE_PIN.match(text):
            result = self._handle_pin_attempt(contact, sender_identity, text)
            if result is not None:
                self._record_reply(sender_identity)
                log.info(f"PIN accepted for {sender_identity} cmd={ctx['data'].get('cmd')}")
                return result
            return None

        _cv = _conv_state.get_state(sender_identity)
        if _cv and _cv.get("cmd") == "remind" and _cv.get("step") == "need_time":
            _rh = self._build_handler("remind")
            if _rh:
                _cv_result = self._call_handler(
                    _rh, contact, "remind",
                    {"text": text, "_conv": _cv, "_followup": True},
                    sender_identity=sender_identity,
                )
                if _cv_result is not None:
                    self._record_reply(sender_identity)
                    return _cv_result

        _lower = text.strip().lower()

        if _lower.startswith("+event") or _lower.startswith("new event"):
            _prefix = "+event" if _lower.startswith("+event") else "new event"
            _suffix = text.strip()[len(_prefix):].strip()
            _h = self._build_handler("event_intake")
            if _h:
                _reply = self._call_handler(
                    _h, contact, "event_intake", {"text": _suffix},
                    sender_identity=sender_identity,
                )
                self._record_reply(sender_identity)
                return _reply

        if _lower.startswith("+remind"):
            _suffix = text.strip()[len("+remind"):].strip()
            _h = self._build_handler("remind")
            if _h:
                _reply = self._call_handler(
                    _h, contact, "remind", {"text": _suffix},
                    sender_identity=sender_identity,
                )
                self._record_reply(sender_identity)
                return _reply

        if _lower == "confirm" or _lower.startswith("confirm "):
            if "admin" in {t.lower() for t in contact.get("tags", [])}:
                _entry_id = text.strip()[len("confirm"):].strip()
                _h = self._build_handler("confirm_event")
                if _h:
                    self._record_reply(sender_identity)
                    return self._call_handler(
                        _h, contact, "confirm_event", {"entry_id": _entry_id},
                        sender_identity=sender_identity,
                    )

        if _lower == "reject" or _lower.startswith("reject "):
            if "admin" in {t.lower() for t in contact.get("tags", [])}:
                _entry_id = text.strip()[len("reject"):].strip()
                _h = self._build_handler("reject_event")
                if _h:
                    self._record_reply(sender_identity)
                    return self._call_handler(
                        _h, contact, "reject_event", {"entry_id": _entry_id},
                        sender_identity=sender_identity,
                    )

        if not resolved_command:
            _files = self._files_reply(contact, sender_identity, text, ctx)
            if _files is not None:
                self._record_reply(sender_identity)
                return _files

        if resolved_command:
            cmd = resolved_command
            p   = dict(params or {})
        else:
            if (
                not ctx
                and contact
                and contact.get("max_bot_level", 1) >= 4
                and self._looks_like_question(text)
            ):
                gemini_reply = self._gemini_resolve(contact, sender_identity, text)
                if gemini_reply is not None:
                    return gemini_reply
            if ctx and ctx.get("step") != "pin":
                resolution = self._resolve_pending_reply(ctx, text)
                if resolution:
                    cmd, p = resolution
                    self._clear_pending(sender_identity)
                else:
                    self._clear_pending(sender_identity)
                    resolution = self._resolve_command(text)
                    if resolution is None:
                        if contact and contact.get("max_bot_level", 1) >= 3:
                            nl = _nlp_resolve(text.strip().lower())
                            if nl:
                                nl_cmd, nl_params, nl_disp, nl_conf = nl
                                if nl_conf >= 0.52:
                                    self._pending[sender_identity.lower()] = {
                                        "cmd": "nlp_confirm", "step": "confirm",
                                        "ts": datetime.now().isoformat(timespec="seconds"),
                                        "data": {"candidate": nl_cmd, "params": nl_params,
                                                 "display": nl_disp, "confidence": nl_conf,
                                                 "original": text, "sender": sender_identity},
                                    }
                                    _nlp_log(sender_identity, text, nl_cmd, nl_disp, nl_conf, None, "suggested")
                                    return f"Did you mean: {nl_disp}? (y/n)"
                                elif nl_conf >= 0.50:
                                    _nlp_log(sender_identity, text, nl_cmd, nl_disp, nl_conf, None, "silent_miss")
                        gemini_reply = self._gemini_resolve(contact, sender_identity, text)
                        if gemini_reply is not None:
                            return gemini_reply
                        log.debug(f"No L1 match (with prior pending cleared): {text!r}")
                        return self._witty_fallback()
                    cmd, p = resolution
            else:
                resolution = self._resolve_command(text)
                if resolution is None:
                    if contact and contact.get("max_bot_level", 1) >= 3:
                        nl = _nlp_resolve(text.strip().lower()) if _nlp_resolve else None
                        if nl:
                            nl_cmd, nl_params, nl_disp, nl_conf = nl
                            if nl_conf >= 0.52:
                                self._pending[sender_identity.lower()] = {
                                    "cmd": "nlp_confirm", "step": "confirm",
                                    "ts": datetime.now().isoformat(),
                                    "data": {"candidate": nl_cmd, "params": nl_params,
                                             "display": nl_disp, "confidence": nl_conf,
                                             "original": text, "sender": sender_identity},
                                }
                                _nlp_log(sender_identity, text, nl_cmd, nl_disp, nl_conf, None, "suggested")
                                return f"Did you mean: {nl_disp}? (y/n)"
                            elif nl_conf >= 0.50:
                                _nlp_log(sender_identity, text, nl_cmd, nl_disp, nl_conf, None, "silent_miss")
                    gemini_reply = self._gemini_resolve(contact, sender_identity, text)
                    if gemini_reply is not None:
                        return gemini_reply
                    log.debug(f"No L1 match: {text!r}")
                    return self._witty_fallback()
                cmd, p = resolution

        if cmd == "__nlp_rejected__":
            return self._witty_fallback()

        if not self._allowed(contact, cmd):
            log.info(f"Denied command '{cmd}' for {sender_identity}")
            handler = self._build_handler("help")
            if handler:
                return self._call_handler(handler, contact, "help", {})
            return None

        if cmd == "train":
            try:
                import subprocess as _sp, os as _os
                _controller = Path.home() / "Automations-v2" / "collectors" / "train_collector.py"
                _duration   = "60" if (p or {}).get("mode") == "delay" else "30"
                _sp.Popen(
                    ["/opt/homebrew/bin/python3", str(_controller),
                     "--mode", "reset", "--duration", _duration],
                    env=_os.environ,
                )
                log.info(f"Train listener reset triggered ({_duration} min)")
            except Exception as _e:
                log.warning(f"Train listener trigger failed: {_e}")
            if (p or {}).get("mode") == "delay":
                threading.Thread(
                    target=self._start_delay_loop,
                    args=(sender_identity, contact),
                    daemon=True,
                ).start()
            else:
                self._stop_delay_loop()
        elif cmd == "kidsoff":
            self._cancel_ssid_timer()

        if cmd == "school_holiday":
            p = dict(p or {}, search_text=text)
        handler = self._build_handler(cmd)
        if handler is None:
            log.warning(f"No handler for command '{cmd}'")
            return None

        response = self._call_handler(handler, contact, cmd, p, sender_identity=sender_identity)
        if response is None:
            return None

        new_pending_ctx: Optional[dict] = None
        if isinstance(response, tuple):
            response, new_pending_ctx = response

        _resp_ok = isinstance(response, str) and not response.lstrip().startswith("\u26a0")
        if _resp_ok:
            if cmd == "kidson" and p.get("minutes"):
                self._start_ssid_timer(p["minutes"])
            elif cmd == "youtube" and p.get("action") == "on" and p.get("minutes"):
                self._start_youtube_timer(p["minutes"])
            elif cmd == "youtube" and p.get("action") == "off":
                self._cancel_youtube_timer()

        if not new_pending_ctx and cmd in _PENDING_ELIGIBLE and not p:
            if isinstance(response, str) and "?" in response:
                new_pending_ctx = {
                    "cmd":  cmd,
                    "step": _PENDING_ELIGIBLE[cmd],
                    "data": p,
                    "timeout_sec": PENDING_TIMEOUT_SEC,
                }

        if new_pending_ctx:
            self._set_pending(
                sender_identity,
                cmd         = new_pending_ctx.get("cmd", cmd),
                step        = new_pending_ctx.get("step", "param"),
                data        = new_pending_ctx.get("data", p),
                timeout_sec = new_pending_ctx.get("timeout_sec", PENDING_TIMEOUT_SEC),
            )

        if self._response_needs_pin_pending(contact, cmd, response):
            self._set_pending(
                sender_identity,
                cmd         = cmd,
                step        = "pin",
                data        = {"cmd": cmd, "params": p},
                timeout_sec = PIN_TIMEOUT_SEC,
            )
            log.debug(f"PIN pending set for {sender_identity} cmd={cmd}")

        nudge = self._get_analytics_nudge(contact, cmd)
        if nudge and isinstance(response, str):
            response = response + nudge

        self._record_reply(sender_identity)
        log.info(f"Replied: sender={sender_identity} cmd={cmd} params={p}")
        return response


    def dispatch(
        self,
        sender_identity: str,
        command:         str,
        params:          dict,
        original_text:   str = "",
    ) -> Optional[str]:
        """
        Shortcut for Step 6: call when the NL router has already resolved the command.
        Equivalent to process_message() with resolved_command set.
        """
        return self.process_message(
            sender_identity  = sender_identity,
            text             = original_text or command,
            resolved_command = command,
            params           = params,
        )


    def stop(self) -> None:
        """Cleanly stop background threads. Call on bot shutdown."""
        self._scanner_stop.set()
        self._cancel_ssid_timer()
        log.info("Orchestrator stopped")


_instance: Optional[Orchestrator] = None
_instance_lock = threading.Lock()


def get_orchestrator() -> Orchestrator:
    """Return the shared Orchestrator instance, creating it on first call."""
    global _instance
    if _instance is None:
        with _instance_lock:
            if _instance is None:
                _instance = Orchestrator()
    return _instance


if __name__ == "__main__":
    import sys as _sys

    orch = get_orchestrator()
    admin_id = "07700900000"

    test_messages = _sys.argv[1:] or [
        "help",
        "today",
        "status",
        "timetable",
        "today",
        "train home",
        "s6721",
        "kidson 30",
        "kidsoff",
    ]

    print("\n──── MYAPP Orchestrator smoke test ────\n")
    for msg in test_messages:
        print(f">>> {msg}")
        reply = orch.process_message(admin_id, msg)
        print(reply if reply else "(no reply)")
        print()

    orch.stop()
    print("── Done ──")
