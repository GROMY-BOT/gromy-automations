
from __future__ import annotations
import re as _re
from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/London")


def _to_london_dt(dt) -> datetime:
    if isinstance(dt, str):
        if len(dt) == 5 and dt[2] == ":":
            now = datetime.now(tz=TZ)
            h, m = int(dt[:2]), int(dt[3:])
            return now.replace(hour=h, minute=m, second=0, microsecond=0)
        dt = datetime.fromisoformat(dt)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def _to_date(d) -> date:
    if isinstance(d, datetime):
        return d.astimezone(TZ).date()
    if isinstance(d, str):
        try:
            return date.fromisoformat(d)
        except ValueError:
            return datetime.fromisoformat(d).astimezone(TZ).date()
    return d


def today_in_london() -> date:
    return datetime.now(tz=TZ).date()



def fmt_time(dt) -> str:
    """'9:30am', '1:15pm', '12:00pm' — never 24h."""
    dt = _to_london_dt(dt)
    h, m = dt.hour, dt.minute
    period = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d}{period}" if m else f"{h12}{period}"


def fmt_weekday(d) -> str:
    """'Thu 24 Sep' — day label used in message headers and section headers."""
    d = _to_date(d)
    return d.strftime("%a %-d %b")


def fmt_date_range(start, end) -> str:
    """'Mon 24 Sep to Sun 30 Sep'"""
    return f"{fmt_weekday(start)} to {fmt_weekday(end)}"


def fmt_time_range(start, end) -> str:
    """'9:30–10:30am'; elides am/pm from start when both share the same period."""
    s = fmt_time(start)
    e = fmt_time(end)
    s_period = "am" if s.endswith("am") else "pm"
    e_period = "am" if e.endswith("am") else "pm"
    if s_period == e_period:
        s = s[: -len(s_period)]
    return f"{s}–{e}"


def truncate(s: str, max_len: int = 30, suffix: str = "..") -> str:
    """Truncate to max_len characters, appending suffix if cut."""
    return s if len(s) <= max_len else s[: max_len - len(suffix)] + suffix


def truncate_train_dest(dest: str) -> str:
    """Train destination: 18-char max, '..' suffix — covers Coast Harbour exactly."""
    return truncate(dest, 18, "..")



TIMED_SEP = "─" * 13
TRAIN_SEP = "—" * 11



PERFORMING_ARTS_OVERRIDE: set[str] = {
    "lamda", "performing-arts", "drama", "music-lesson", "performance",
}

SPORT_EMOJI: dict[str, str] = {
    "sport_b":        "🏑",
    "sport_a":       "🏀",
    "townsville":       "🏀",
    "football":      "⚽",
    "rugby":         "🏉",
    "swimming":      "🏊",
    "cricket":       "🏏",
    "tennis":        "🎾",
    "athletics":     "🏃",
    "basketball":    "🏀",
    "cycling":       "🚴",
    "golf":          "⛳",
    "boxing":        "🥊",
    "f1":            "🏎",
    "rowing":        "🚣",
    "skiing":        "⛷",
    "gymnastics":    "🤸",
    "locker-27":     "🏋️",
    "s&c":           "🏋️",
    "games":         "🎽",
    "pe":            "🎽",
    "rounders":      "🏑",
    "cross-country": "🏃",
}

EVENT_EMOJI: dict[str, str] = {
    "meal":             "🍽",
    "party":            "🎉",
    "holiday-travel":   "✈️",
    "school":           "🏫",
    "school-holiday":   "🏖",
    "concert":          "🎭",
    "medical":          "🏥",
    "meeting":          "📋",
    "shopping":         "🛍",
    "family":           "👨‍👩‍👧",
    "bank-holiday":     "🍹",
    "birthday":         "🎂",
    "anniversary":      "💍",
    "subscription":     "🔄",
    "renewal":          "🔄",
    "other":            "📌",
    "lamda":            "🎭",
    "performing-arts":  "🎭",
    "drama":            "🎭",
    "music":            "🎹",
    "music-lesson":     "🎹",
    "piano":            "🎹",
    "club":             "🎯",
    "fixture":          "🎽",
    "sport-coaching":   "🎽",
    "school-sport":     "🎽",
    "child1-sport":       "🎽",
    "townsville":          "🏀",
    "school-lesson":    "🏫",
    "school-activity":  "🏫",
    "term-time":        "🏫",
}


_PA_TITLE_KEYWORDS: dict[str, str] = {
    "lamda":       "🎭",
    "drama":       "🎭",
    "theatre":     "🎭",
    "theater":     "🎭",
    "performing":  "🎭",
    "dance":       "🎭",
    "orchestra":   "🎵",
    "choir":       "🎵",
    "concert":     "🎵",
    "piano":       "🎹",
    "music":       "🎹",
}

_SPORT_TITLE_KEYWORDS: dict[str, str] = {
    "cross-country": "🏃",
    "s&c":           "🏋️",
    "sport_b":        "🏑",
    "sport_a":       "🏀",
    "football":      "⚽",
    "rugby":         "🏉",
    "swimming":      "🏊",
    "cricket":       "🏏",
    "tennis":        "🎾",
    "athletics":     "🏃",
    "basketball":    "🏀",
    "cycling":       "🚴",
    "golf":          "⛳",
    "boxing":        "🥊",
    "rowing":        "🚣",
    "gymnastics":    "🤸",
    "rounders":      "🏑",
    "crossfit":      "🏋️",
    "locker":        "🏋️",
    "fitness":       "🏋️",
    "games":         "🎽",
    "pe":            "🎽",
}


def _keyword_match(item: str, keyword_map: dict[str, str]) -> str | None:
    """
    Match event title text against a keyword → emoji map.

    Compound keywords (containing non-alpha chars like & or -) use simple
    substring matching. Single-word keywords use \b word-boundary so short
    tokens like 'pe' don't spuriously match 'performance' or 'people'.

    Returns the first matching emoji, or None.
    """
    if not item:
        return None
    lower = item.lower()
    for keyword, emoji in keyword_map.items():
        if _re.search(r"[^a-z]", keyword):
            if keyword in lower or keyword.replace("-", " ") in lower:
                return emoji
        else:
            if _re.search(r"\b" + keyword + r"\b", lower):
                return emoji
    return None


def _fuzzy_sport_match(item: str) -> str | None:
    """
    Layer 2b: rapidfuzz token-level fuzzy match (≥85%) for sport title variants
    e.g. 'Swimmers' → 'swimming', 'Sport Bing' → 'sport_b'.
    Only called when exact/substring matching fails. Returns emoji or None.
    """
    if not item:
        return None
    try:
        from rapidfuzz import fuzz
        tokens = [t for t in _re.split(r"\W+", item.lower()) if len(t) > 3]
        for token in tokens:
            for keyword, emoji in _SPORT_TITLE_KEYWORDS.items():
                if not _re.search(r"[^a-z]", keyword) and len(keyword) > 3:
                    if fuzz.ratio(token, keyword) >= 85:
                        return emoji
    except ImportError:
        pass
    return None



def sport_emoji(tags: dict, item: str = "") -> str:
    """
    Resolve sport-specific emoji.

    Layer 1  — sport-specific tag in SPORT_EMOJI (e.g. 'sport_a' → 🏀)
    Layer 2a — exact/word-boundary match on event title (_SPORT_TITLE_KEYWORDS)
    Layer 2b — rapidfuzz fuzzy token match for title variants
    Layer 3  — fallback 🎽

    Pass item (event title) for SOCS timetable entries where the tag is only
    the generic 'school-sport' but the title says 'Year N Sport B'.
    """
    sport_tags = tags if isinstance(tags, list) else tags.get("sport-type", [])
    for st in sport_tags:
        if st in SPORT_EMOJI:
            return SPORT_EMOJI[st]

    emoji = _keyword_match(item, _SPORT_TITLE_KEYWORDS)
    if emoji:
        return emoji

    emoji = _fuzzy_sport_match(item)
    if emoji:
        return emoji

    return "🎽"


def event_emoji(tags: dict, item: str = "") -> str:
    """
    Resolve the best emoji for an event from its tags and title.

    Resolution order:
      1. Performing-arts tag override — lamda/drama/music tags win before
         any sport check, so Drama events tagged school-sport get 🎭 not 🎽.
      2. Performing-arts title keywords — catches Music/Drama lessons that
         carry only a generic school-lesson tag (fires before sport routing).
      3. Sport routing — fixture/school-sport/sport-coaching → sport_emoji()
         which itself uses tag → title → fuzzy layers.
      4. Generic EVENT_EMOJI tag lookup.
      5. Title keyword fallback (non-PA, non-sport).
      6. 📌 final fallback.

    Pass item (event title / summary) for full title-based resolution.
    """
    types: list[str] = tags if isinstance(tags, list) else tags.get("type", [])

    _PA_EMOJI_KEYS = {"lamda", "performing-arts", "drama", "music", "music-lesson", "piano", "concert"}
    if any(t in PERFORMING_ARTS_OVERRIDE for t in types):
        for t in types:
            if t in _PA_EMOJI_KEYS and t in EVENT_EMOJI:
                return EVENT_EMOJI[t]
        return "🎭"

    emoji = _keyword_match(item, _PA_TITLE_KEYWORDS)
    if emoji:
        return emoji

    sport_types = {"fixture", "school-sport", "sport-coaching", "child1-sport", "townsville"}
    if any(t in sport_types for t in types):
        return sport_emoji(tags, item)

    for t in types:
        if t in EVENT_EMOJI:
            return EVENT_EMOJI[t]

    emoji = _keyword_match(item, _SPORT_TITLE_KEYWORDS)
    if emoji:
        return emoji

    return "📌"
