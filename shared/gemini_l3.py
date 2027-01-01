
"""
shared/gemini_l3.py

L3 — Gemini Intent Extractor.

Takes a raw inbound message and returns either:
  - A normalized command string to inject into the orchestrator pipeline
    (e.g. "train home", "f1 results", "timetable today") — the orchestrator
    runs the existing handler as if the user had typed that exact command.
  - l4_needed=True — the message is a genuine conversational query that no
    single handler can answer; escalate to L4.

L3 receives NO data package — it's just: message → intent.
This keeps L3 calls tiny (~200-400 tokens) and fast.

Integration point in the orchestrator (after L2 fails):
    if contact.max_bot_level >= 3 and tokens_remaining:
        l3 = l3_resolve(contact_id, message)
        if l3.ok and l3.command:
            # re-route through normal pipeline with l3.command
        elif l3.ok and l3.l4_needed:
            # escalate to L4
        else:
            # L3 failed — fall through to "I didn't understand"

Usage:
    from shared.gemini_l3 import l3_resolve, L3Result
    result = l3_resolve(contact_id="20261005-0001", message="what time does my train leave tonight")
    if result.ok and result.command:
        # inject result.command into routing pipeline
    elif result.ok and result.l4_needed:
        # call L4
"""

import json
import logging
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger(__name__)


_COMMAND_REFERENCE = """
AVAILABLE BOT COMMANDS (return the exact command string from this list):

SCHEDULE & CALENDAR
  "today"           — Admin's full day: meetings, Child1's school, family events
  "tomorrow"        — Same but for tomorrow
  "week"            — This week SUMMARY only (who has what on, how many meetings, what events)
  "next week"       — Next week SUMMARY only

  IMPORTANT CALENDAR RULES:
  - "week" and "next week" are SUMMARY commands only — use them for overview queries
  - If the query asks for SPECIFIC DETAIL within a time period (reservations, confirmation
    numbers, codes, addresses, exact meeting content, specific items) → l4_needed=true
  - Examples: "what hotel reservations this week" → l4_needed=true
              "what are my reservation numbers" → l4_needed=true
              "what meetings do I have in the afternoon this week" → l4_needed=true
              "what has admin got on this week" → "week" (generic summary, no specific detail)
  "cal"             — Admin's calendar feed (work + personal)
  "events"          — Upcoming family events
  "next bank holiday" — The NEXT SINGLE bank holiday only
  "holidays"        — The NEXT SINGLE school holiday only (half term, Easter, summer, Christmas)

  IMPORTANT HOLIDAY RULES:
  - The two holiday commands each return exactly ONE upcoming holiday. If the query asks for
    several ("next 4 bank holidays"), a count, a list, "all", a month, a year, a date range, or
    anything else the single next holiday cannot answer → l4_needed=true, command null.
  - Bank holidays and school holidays are different: never map a bank holiday query to "holidays".

SCHOOL & ACTIVITIES (all about Child1 unless specified)
  "timetable today"    — Child1's timetable today
  "timetable tomorrow" — Child1's timetable tomorrow
  "timetable full"     — Child1's full week timetable
  "fixtures"           — ALL upcoming school fixtures / matches (use ONLY when no specific sport is named)
  "team"               — Team sheet for next fixture

  IMPORTANT FIXTURES RULES:
  - Generic: "any matches soon?", "what fixtures this week?" → "fixtures"
  - Specific sport named (sport_a, sport_b, football, rugby, cricket, etc.)
    → l4_needed=true (L4 will filter Spond data by sport type)
  - Examples: "when is the next sport_a match" → l4_needed=true
              "any sport_b games this week" → l4_needed=true
              "what fixtures does Child1 have" → "fixtures"
  "pickup"             — Estimated pickup time today
  "piano"              — Next piano lesson
  "lamda"              — Next LAMDA / drama session
  "sports"             — Upcoming sports events

TRAIN (Citytown → Hometown, home direction only)
  "train home"         — Next trains home now
  "train delay"        — 15-minute live updates on home train service

SHOPPING
  "tesco"              — Tesco shopping basket prices
  "tesco club"         — Tesco Clubcard special offers

F1
  "f1"                 — F1 menu (use ONLY when user asks for options or the general menu)
  "f1 next"            — Next race details (when is the next race)
  "f1 results"         — Latest session results (who won, latest result, how did it go)
  "f1 standings"       — Driver and constructor standings (championship table)
  "f1 schedule"        — Season race schedule (list of races)
  "f1 tv"              — F1 TV guide / broadcast times
  "f1 live"            — Live race order (during sessions only)

  IMPORTANT F1 RULES:
  - "who won the f1" with NO location/year → "f1 results" (latest session only)
  - "who won the f1" WITH any location, country, circuit, or year → l4_needed=true
  - "how did the race go" with NO location/year → "f1 results"
  - "how did the race go" WITH any location or year → l4_needed=true
  - Any query mentioning a SPECIFIC race location (Bahrain, Singapore, Austin, Texas,
    Silverstone, USA, UK, Brazil, Italy, Monaco, Abu Dhabi, Japan, Hungary, Belgium,
    Spain, Canada, Mexico, Las Vegas, Qatar, Saudi Arabia, Australia, China, Miami,
    Imola, Azerbaijan, Netherlands, etc.) → l4_needed=true (needs data lookup)
  - Any query mentioning "last year", "2025", "2024", a specific season, or
    asking about historical/past race data → l4_needed=true (needs data lookup)
  - Typos and abbreviations: "use"/"USE" near f1 = USA; "silv" = Silverstone;
    "bahrain"/"bah" = Bahrain GP — resolve intent and still flag l4_needed=true
  - Queries asking who won, who led, who topped practice/qualifying in a SPECIFIC race
    or round → always l4_needed=true regardless of how the location is spelled
  - Which races remain / f1 schedule questions → "f1 schedule" command
  - Never map to "f1" (menu) unless the user literally asks for a menu or options

NETWORK / MERAKI (Admin only)
  "kids status"        — Current kids internet / YouTube status
  "kidson 60"          — Restrict kids internet for N minutes (replace 60 with minutes)
  "kidsoff"            — Restore kids internet schedule
  "youtube 30"         — Restrict YouTube for N minutes (replace 30 with minutes)
  "noyoutube"          — Restore YouTube access
  "status"             — System health check

SYSTEM
  "help"               — Command list
"""

_L3_SYSTEM_PROMPT = f"""You are the intent classifier for a family iMessage bot running on a Mac mini.
Your ONLY job is to map an incoming message to the best matching bot command, or decide it needs a full AI response.

{_COMMAND_REFERENCE}

RULES:
1. If the message clearly maps to one of the commands above, return that command. Prefer the most specific match.
2. For commands with variable parameters (kidson N, youtube N), substitute the number the user mentioned.
3. If the message is a genuine conversational or cross-domain query that no single command can answer, set l4_needed to true.
4. If the message is completely unrelated to the bot's purpose (random chat, gibberish), set l4_needed to false and command to null.
5. Confidence: 0.0–1.0. Below 0.6 → prefer l4_needed over a weak command match.
6. Never invent commands not in the list above.

EXAMPLES:
  "what time is my train tonight" → {{"command": "train home", "l4_needed": false, "confidence": 0.95}}
  "is child1 at school today" → {{"command": "timetable today", "l4_needed": false, "confidence": 0.88}}
  "does f1 clash with sport_a this week" → {{"command": null, "l4_needed": true, "confidence": 0.92}}
  "when is the next sport_a match" → {{"command": null, "l4_needed": true, "confidence": 0.97}}
  "any sport_b games this week" → {{"command": null, "l4_needed": true, "confidence": 0.97}}
  "when does child1 next play sport_a" → {{"command": null, "l4_needed": true, "confidence": 0.97}}
  "what fixtures this week" → {{"command": "fixtures", "l4_needed": false, "confidence": 0.92}}
  "when is the next bank holiday" → {{"command": "next bank holiday", "l4_needed": false, "confidence": 0.95}}
  "what are the next 4 bank holidays" → {{"command": null, "l4_needed": true, "confidence": 0.95}}
  "when is half term" → {{"command": "holidays", "l4_needed": false, "confidence": 0.9}}
  "what school holidays are there in 2027" → {{"command": null, "l4_needed": true, "confidence": 0.95}}
  "when is the next f1 race" → {{"command": "f1 next", "l4_needed": false, "confidence": 0.97}}
  "turn youtube off for an hour" → {{"command": "youtube 60", "l4_needed": false, "confidence": 0.93}}
  "what has admin got on this week" → {{"command": "week", "l4_needed": false, "confidence": 0.85}}
  "hi how are you" → {{"command": null, "l4_needed": false, "confidence": 0.99}}

Respond with ONLY valid JSON. No explanation, no markdown.
Format: {{"command": "string or null", "l4_needed": true/false, "confidence": 0.0-1.0}}"""


@dataclass
class L3Result:
    ok: bool
    command: Optional[str] = None
    l4_needed: bool = False
    confidence: float = 0.0
    tokens_used: int = 0
    error: Optional[str] = None


def l3_resolve(contact_id: str, message: str) -> L3Result:
    """
    Resolve a natural language message to a bot command or L4 flag.

    Args:
        contact_id: The contact's ID (for token gate and recording)
        message:    The raw inbound iMessage text

    Returns:
        L3Result — always returns, never raises.
    """
    from shared.gemini_client import gemini_call

    result = gemini_call(
        contact_id=contact_id,
        system_prompt=_L3_SYSTEM_PROMPT,
        user_message=message,
        response_format="json",
        timeout=10.0,
    )

    if not result.ok:
        log.warning("L3 API call failed for %s: %s", contact_id, result.error)
        return L3Result(
            ok=False,
            error=result.error,
            tokens_used=result.tokens_used,
        )

    try:
        text = result.text.strip()
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        parsed = json.loads(text)
    except (json.JSONDecodeError, IndexError) as exc:
        log.warning("L3 parse error for %s: %s — raw: %r", contact_id, exc, result.text[:200])
        return L3Result(
            ok=False,
            error="parse_error",
            tokens_used=result.tokens_used,
        )

    command = parsed.get("command") or None
    l4_needed = bool(parsed.get("l4_needed", False))
    confidence = float(parsed.get("confidence", 0.0))

    if command and confidence < 0.6:
        log.info("L3 low confidence (%.2f) for %s — escalating to L4", confidence, contact_id)
        command = None
        l4_needed = True

    log.info(
        "L3 result for %s: command=%r l4=%s confidence=%.2f tokens=%d",
        contact_id, command, l4_needed, confidence, result.tokens_used,
    )

    return L3Result(
        ok=True,
        command=command,
        l4_needed=l4_needed,
        confidence=confidence,
        tokens_used=result.tokens_used,
    )


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    contact_id = sys.argv[1] if len(sys.argv) > 1 else "20261005-0001"
    message = " ".join(sys.argv[2:]) if len(sys.argv) > 2 else "what time is my train tonight"

    print(f"\n--- L3 self-test ---")
    print(f"Contact: {contact_id}")
    print(f"Message: {message!r}\n")

    result = l3_resolve(contact_id=contact_id, message=message)

    print(f"ok:          {result.ok}")
    print(f"command:     {result.command!r}")
    print(f"l4_needed:   {result.l4_needed}")
    print(f"confidence:  {result.confidence:.2f}")
    print(f"tokens_used: {result.tokens_used}")
    print(f"error:       {result.error}")
