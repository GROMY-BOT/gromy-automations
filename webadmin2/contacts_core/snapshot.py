"""Snapshot of the live routing tables as pasted by Admin on 3 Oct 2026 (orchestrator.py, system_handler.py,
broadcast_base.py). Used (a) as a fallback if the live files cannot be parsed and (b) as the reference
the live code is compared with, so the console can warn when the live code has drifted."""
from __future__ import annotations

SNAPSHOT_DATE = "2026-10-03"

HANDLER_KEYS = [
    "today", "tomorrow", "week", "nextweek", "events", "pickup", "timetable", "piano", "lamda", "sports", "team",
    "fixtures", "tesco", "tesco_club", "train", "cal", "meeting", "block", "unblock", "kids_status", "kidson",
    "kidsoff", "youtube", "meraki_menu", "holiday", "school_holiday", "f1", "rugby", "help", "status", "errors",
    "admin", "updatetesco", "subscribe", "unsubscribe", "restart", "nas",
    "remind", "confirm_event", "event_intake", "reject_event",
    "thanks",
    "joke",
]
SERVICE_KEYS = ["service_kill", "service_restart", "service_force", "service_codes"]

KEYWORD_MAP = [
    ("next train home", "train", {"mode": "home"}, False), ("trains home", "train", {"mode": "home"}, False),
    ("train home", "train", {"mode": "home"}, True), ("trains to london", "train", {"mode": "london"}, False),
    ("train to london", "train", {"mode": "london"}, False), ("train london", "train", {"mode": "london"}, True),
    ("trains to work", "train", {"mode": "work"}, False), ("train to work", "train", {"mode": "work"}, False),
    ("morning train", "train", {"mode": "work"}, False), ("train work", "train", {"mode": "work"}, True),
    ("train delay", "train", {"mode": "delay"}, True), ("next train", "train", {"mode": "home"}, False),
    ("when does child1 finish", "pickup", {}, False), ("what time is pickup", "pickup", {}, False),
    ("pickup time", "pickup", {}, False), ("pickup", "pickup", {}, True),
    ("today's timetable", "today", {"subject": "child1"}, False),
    ("this week's timetable", "week", {"subject": "child1"}, False),
    ("timetable today", "timetable", {"timeframe": "today"}, False),
    ("timetable tomorrow", "timetable", {"timeframe": "tomorrow"}, False),
    ("timetable full week", "timetable", {"timeframe": "full"}, False),
    ("full timetable", "timetable", {"timeframe": "full"}, False),
    ("timetable full", "timetable", {"timeframe": "full"}, False), ("timetable", "timetable", {}, True),
    ("child1's day tomorrow", "tomorrow", {"subject": "child1"}, False),
    ("child1 tomorrow", "tomorrow", {"subject": "child1"}, False),
    ("child1 tomorrow", "tomorrow", {"subject": "child1"}, False),
    ("my day tomorrow", "tomorrow", {}, False), ("what's on tomorrow", "tomorrow", {}, False),
    ("tomorrow", "tomorrow", {}, True),
    ("child1's day", "today", {"subject": "child1"}, False), ("child1 today", "today", {"subject": "child1"}, False),
    ("child1 today", "today", {"subject": "child1"}, False), ("my day", "today", {}, False),
    ("today", "today", {}, True),
    ("child1 next week", "nextweek", {"subject": "child1"}, False),
    ("child1 next week", "nextweek", {"subject": "child1"}, False),
    ("what's on next week", "nextweek", {}, False), ("my week next week", "nextweek", {}, False),
    ("next week", "nextweek", {}, True), ("week", "week", {}, True),
    ("child1's week", "week", {"subject": "child1"}, False), ("child1 week", "week", {"subject": "child1"}, False),
    ("child1 week", "week", {"subject": "child1"}, False), ("what's on this week", "week", {}, False),
    ("my week", "week", {}, False), ("this week", "week", {}, False),
    ("events", "events", {}, True),
    ("sports events", "sports", {"view": "events"}, True), ("my sports", "sports", {"view": "events"}, False),
    ("school sports", "sports", {"view": "school"}, False), ("sports", "sports", {}, True),
    ("team sheet", "team", {}, False), ("squad", "team", {}, False), ("team", "team", {}, True),
    ("upcoming fixtures", "fixtures", {}, False), ("next fixture", "fixtures", {}, False),
    ("fixtures", "fixtures", {}, True),
    ("piano", "piano", {}, True), ("lamda", "lamda", {}, True),
    ("tesco", "tesco", {}, True), ("club", "tesco_club", {}, True),
    ("meeting details", "meeting", {}, True), ("next meeting", "meeting", {}, False),
    ("meeting link", "meeting", {}, False), ("join meeting", "meeting", {}, False), ("cal", "cal", {}, True),
    ("kids status", "kids_status", {}, True), ("wifi status", "kids_status", {}, False),
    ("kidsoff", "kidsoff", {}, True), ("noyoutube", "youtube", {"action": "off"}, True),
    ("meraki", "meraki_menu", {}, True),
    ("next bank holiday", "holiday", {}, False), ("bank holiday", "holiday", {}, False),
    ("holidays", "school_holiday", {}, False), ("bank", "holiday", {}, True),
    ("f1 results", "f1", {"sub": "results"}, True), ("f1 result", "f1", {"sub": "results"}, False),
    ("f1 standings", "f1", {"sub": "standings"}, True), ("f1 championship", "f1", {"sub": "standings"}, False),
    ("f1 schedule", "f1", {"sub": "schedule"}, True), ("next f1 race", "f1", {"sub": "next"}, False),
    ("next race", "f1", {"sub": "next"}, True), ("f1 next", "f1", {"sub": "next"}, True),
    ("f1 tv", "f1", {"sub": "tv"}, True), ("tv guide f1", "f1", {"sub": "tv"}, False),
    ("f1 live", "f1", {"sub": "live"}, True), ("live f1", "f1", {"sub": "live"}, False),
    ("race order", "f1", {"sub": "live"}, False), ("race positions", "f1", {"sub": "live"}, False),
    ("f1 order", "f1", {"sub": "live"}, False), ("f1 positions", "f1", {"sub": "live"}, False),
    ("sprint order", "f1", {"sub": "live"}, False), ("f1", "f1", {}, True),
    ("rugby results", "rugby", {"sub": "results"}, True), ("rugby schedule", "rugby", {"sub": "schedule"}, True),
    ("next rugby game", "rugby", {"sub": "next"}, False), ("next rugby", "rugby", {"sub": "next"}, True),
    ("rugby", "rugby", {}, True),
    ("update tesco", "updatetesco", {}, False), ("updatetesco", "updatetesco", {}, True),
    ("errors", "errors", {}, True), ("admin", "admin", {}, True), ("status", "status", {}, True),
    ("all ok", "status", {}, False), ("ping", "status", {}, False),
    ("help", "help", {}, True), ("menu", "help", {}, False), ("?", "help", {}, False),
]

REGEX_ROUTES = [
    ("s<4 digits>", "subscribe"), ("u<4 digits>", "unsubscribe"),
    ("block <group>", "block"), ("unblock <group>", "unblock"), ("kidson [minutes]", "kidson"),
    ("youtube [minutes]", "youtube"), ("restart <service>", "restart"),
    ("k<2 letters>", "service_kill"), ("r<2 letters>", "service_restart"), ("x<2 letters>", "service_force"),
]

SECTIONS = [
    ("📅 Agenda", [("today / tomorrow / week", None, ("today", "tomorrow", "week", "nextweek")), ("bank / holidays", None, ("holiday", "school_holiday"))]),
    ("🏫 School", [("timetable / fixtures", None, ("timetable", "fixtures")), ("piano / lamda", None, ("piano", "lamda")), ("team / pickup", None, ("team", "pickup")), ("holidays", None, ("school_holiday",))]),
    ("📅 Events", [("events / sports", None, ("events", "sports"))]),
    ("🏁 F1", [("f1 next / results / standings / live / tv / schedule", None, ("f1",))]),
    ("🛒 Shopping", [("tesco / club", "tesco", ("tesco", "tesco_club"))]),
    ("🚂 Train", [("train home / train london", "train", ("train",))]),
    ("📅 Calendar", [("cal / meeting details", "cal feeds", ("cal", "meeting"))]),
    ("🔧 Service Control", [("k{code} kill · r{code} restart", "service_codes", ("service_kill", "service_restart")), ("x{code} force run · admin codes", "service_codes", ("service_force", "service_codes"))]),
]
ADMIN_SECTION = [
    ("status / errors / admin", "admin"),
    ("block / unblock / kids status", "meraki"),
    ("kidson / kidsoff", "meraki"),
]

PIN_COMMANDS = ["cal", "today", "tomorrow", "week", "nextweek"]
PENDING_ELIGIBLE = {"timetable": "timeframe", "sports": "view", "f1": "sub", "rugby": "sub"}
BROADCAST_BUILDERS = ["new_team_selection", "fixture_alert", "mount_failure", "watchdog_alert", "failure_alert", "spond_cancellation"]

CONSTANTS = {
    "RATE_LIMIT_ADMIN": 1, "RATE_LIMIT_WHITELIST": 1, "RATE_LIMIT_GREYLIST": 3,
    "RATE_CAP_ADMIN": 60, "RATE_CAP_WHITELIST": 20, "RATE_CAP_GREYLIST": 10,
    "CONTACTS_TTL_SEC": 60, "PIN_TIMEOUT_SEC": 60, "PENDING_TIMEOUT_SEC": 120,
}

REFERENCE = {
    "orchestrator": {
        "_allowed": '''
    def _allowed(self, contact: dict, command: str) -> bool:
        """Check denied_commands then allowed_commands."""
        denied  = contact.get("denied_commands", [])
        if command in denied:
            return False
        allowed = contact.get("allowed_commands", [])
        # Wildcard or empty list = everything non-denied is permitted
        if not allowed or "*" in allowed:
            return True
        return command in allowed
''',
        "_get_rate_config": '''
    def _get_rate_config(self, contact: dict | None) -> tuple[float, int]:
        c = contact or {}
        tags   = c.get("tags", [])
        status = c.get("status", "greylist")
        # Class defaults
        if "admin" in tags:
            default_secs, default_cap = RATE_LIMIT_ADMIN, RATE_CAP_ADMIN
        elif status == "whitelist":
            default_secs, default_cap = RATE_LIMIT_WHITELIST, RATE_CAP_WHITELIST
        else:
            default_secs, default_cap = RATE_LIMIT_GREYLIST, RATE_CAP_GREYLIST
        # Per-contact overrides (set via web admin)
        secs = c.get("rate_limit_secs")
        cap  = c.get("rate_limit_per_min")
        return (float(secs) if secs is not None else default_secs,
                int(cap)    if cap  is not None else default_cap)
''',
        "_find_contact": '''
    def _find_contact(self, sender_identity: str) -> Optional[dict]:
        self._maybe_refresh_contacts()
        return self._contacts_by_id.get(sender_identity.lower())
''',
        "_refresh_contacts": '''
    def _refresh_contacts(self) -> None:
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
''',
        "_contact_is_adult2": '''
    def _contact_is_adult2(self, contact: dict) -> bool:
        return "adult2" in {t.lower() for t in contact.get("tags", [])}
''',
    },
    "system_handler": {
        "_denied": '''
def _denied(contact: dict) -> set[str]:
    return set(contact.get("denied_commands", []))
''',
        "_can_run": r'''

def _can_run(contact: dict, command: str) -> bool:
    """Same rule as Orchestrator._allowed: denied wins; an empty or missing allowed_commands (or '*') allows
    everything not denied. The help menu uses it so it only lists what the contact can actually run (C10)."""
    if command in contact.get("denied_commands", []):
        return False
    allowed = contact.get("allowed_commands", [])
    if not allowed or "*" in allowed:
        return True
    return command in allowed
''',
        "HelpHandler.handle": r'''
    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if contact is None:
                return "🤖 MYAPP Bot\n\nSend 'help' for the command list."

            denied = _denied(contact)
            lines  = ["🤖 MYAPP — Commands", "────────────", ""]

            for section_title, items in _SECTIONS:
                visible = [
                    line for line, key, gates in items
                    if (key is None or key not in denied)
                    and (not gates or any(_can_run(contact, g) for g in gates))
                ]
                if visible:
                    lines.append(section_title)
                    lines.extend(visible)
                    lines.append("")

            lines.append("────────────")
            return "\n".join(lines).rstrip()

        except Exception as exc:
            log.exception("HelpHandler: %s", exc)
            return self.error_response()
''',
    },
    "broadcast_base": {
        "get_scope": '''
    @staticmethod
    def get_scope(contact: dict, source: str) -> str | None:
        for entry in contact.get("data_scope", []):
            if entry.get("source") == source:
                return entry.get("level", "full")
        return None
''',
        "first_identity": '''
    @staticmethod
    def first_identity(contact: dict) -> str | None:
        identities = contact.get("identities", [])
        return identities[0] if identities else None
''',
        "whitelist_contacts": '''
    @staticmethod
    def whitelist_contacts(contacts: list[dict]) -> list[dict]:
        return [c for c in contacts if c.get("status") == "whitelist"]
''',
    },
}
