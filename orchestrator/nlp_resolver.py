
from __future__ import annotations
import json
import logging
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("nlp_resolver")
TZ  = ZoneInfo("Europe/London")

_BASE        = Path(__file__).parent.parent
_ANALYTICS   = _BASE / "logs" / "analytics"
NLP_LOG      = _ANALYTICS / "nlp_training.jsonl"

SUGGEST_THRESHOLD = 0.65
LOG_THRESHOLD     = 0.50

_CORPUS = [
    ("what is on today my agenda today schedule what have I got on what is happening today my day",
     "today", {}, "today's agenda"),
    ("what is on tomorrow tomorrow schedule tomorrow agenda what have I got tomorrow",
     "tomorrow", {}, "tomorrow's agenda"),
    ("this week what is on this week week schedule my week weekly agenda",
     "week", {}, "this week's agenda"),
    ("next week what is on next week next week schedule",
     "nextweek", {}, "next week's agenda"),
    ("child1 timetable school timetable school schedule lessons classes what lessons what classes school day",
     "timetable", {}, "Child1's timetable"),
    ("when does child1 finish pickup time what time school ends what time is pickup finish time when to pick up",
     "pickup", {}, "pickup time"),
    ("fixtures matches games upcoming matches next match child1 playing sport_a sport_b sport fixture",
     "fixtures", {}, "upcoming fixtures"),
    ("team sheet squad child1 in team who is in the squad team selection child1 selected",
     "team", {}, "team sheet"),
    ("sports school sports what sport is child1 doing sport events sporting events",
     "sports", {}, "sports"),
    ("piano lesson piano when is piano next piano session",
     "piano", {}, "piano"),
    ("lamda drama lesson drama class performing arts when is lamda",
     "lamda", {}, "LAMDA"),
    ("train home",
     "train", {"mode": "home"}, "train home"),
    ("train work train to work trains to london trains to citytown hometown to london train from hometown to london citytown",
     "train", {"route": "london"}, "train London"),
    ("tesco shopping list what is on the shopping list grocery list what do we need",
     "tesco", {}, "Tesco shopping list"),
    ("clubcard deals clubcard specials tesco club offers deals",
     "tesco_club", {}, "Clubcard deals"),
    ("calendar my calendar what meetings have I got meetings work calendar",
     "cal", {}, "calendar"),
    ("meeting details next meeting what is my next meeting meeting link join meeting teams",
     "meeting", {}, "meeting details"),
    ("events family events what is coming up upcoming events",
     "events", {}, "family events"),
    ("bank holiday next bank holiday public holiday days off",
     "holiday", {}, "bank holidays"),
    ("f1 formula one racing grand prix race results standings championship",
     "f1", {}, "F1"),
    ("sync cloudflare online agent push data cloud sync run sync",
     "xOA", {}, "online agent sync"),
    ("start tunnel open console console tunnel start console cloud tunnel",
     "xCT", {}, "console tunnel"),
]
_DESCRIPTIONS = [entry[0] for entry in _CORPUS]

_DATE_CMDS = {"today", "tomorrow", "week", "nextweek", "timetable"}


def _extract_date(text: str) -> date | None:
    try:
        import dateparser
        dt = dateparser.parse(
            text,
            settings={"PREFER_DATES_FROM": "future", "TIMEZONE": "Europe/London"}
        )
        if dt:
            return dt.date()
    except Exception:
        pass
    return None


def resolve(text: str) -> tuple[str, dict, str, float] | None:
    """
    Returns (cmd, params, display_name, confidence) or None.
    confidence < LOG_THRESHOLD  → None (caller stays silent)
    confidence >= LOG_THRESHOLD → caller logs miss
    confidence >= SUGGEST_THRESHOLD → caller offers suggestion
    """
    try:
        from rapidfuzz import process as fz_proc, fuzz
    except ImportError:
        log.error("rapidfuzz not installed — L2 NLP disabled")
        return None

    lower = text.strip().lower()
    result = fz_proc.extractOne(lower, _DESCRIPTIONS, scorer=fuzz.token_set_ratio)
    if result is None:
        return None

    _, score, idx = result
    confidence = round(score / 100.0, 3)

    if confidence < LOG_THRESHOLD:
        return None

    _, cmd, params, display = _CORPUS[idx]
    params = dict(params)

    if cmd in _DATE_CMDS:
        d = _extract_date(lower)
        if d:
            params["date"] = d.isoformat()

    return (cmd, params, display, confidence)


def log_event(
    sender: str,
    original: str,
    candidate: str,
    display: str,
    confidence: float,
    confirmed: bool | None,
    outcome: str,
) -> None:
    try:
        _ANALYTICS.mkdir(parents=True, exist_ok=True)
        record = {
            "ts":           datetime.now(TZ).isoformat(),
            "sender":       sender,
            "original":     original,
            "l2_candidate": candidate,
            "l2_display":   display,
            "confidence":   confidence,
            "user_confirmed": confirmed,
            "outcome":      outcome,
        }
        with open(NLP_LOG, "a") as f:
            f.write(json.dumps(record) + "\n")
    except Exception as e:
        log.error("Failed to log NLP event: %s", e)
