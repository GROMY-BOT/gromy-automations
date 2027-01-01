#!/usr/bin/env python3
"""
tags.py
MYAPP-SVR v2 — Tag Builder

"""


SPORT_TYPE_KEYWORDS = {
    "grand prix": "f1",
    "f1":         "f1",
    "rugby":      "rugby",
    "sport_a":    "sport_a",
    "sport_b":     "sport_b",
    "gym":        "sport",
    "locker 27":  "locker-27",
    "swimming":   "swimming",
}

SPORT_TRIGGER_KEYWORDS = [
    "grand prix", "f1", "rugby", "sport_a", "sport_b", "gym", "locker 27",
]

TYPE_KEYWORDS = {
    "half-term break": "school-holiday",
    "school":          "school",
}

EVENT_TYPE_MAP = {
    "Meal / Dining":    "meal",
    "Party":            "party",
    "Holiday / Travel": "holiday-travel",
    "Air Travel":       "air-travel",
    "School":           "school",
    "School Holiday":   "school-holiday",
    "Sport / Activity": "sport",
    "Concert / Show":   "concert",
    "Medical":          "medical",
    "Meeting":          "meeting",
    "Shopping":         "shopping",
    "Family":           "family",
    "Bank Holiday":     "bank-holiday",
    "Other":            "other",
}

RECURRING_TYPE_MAP = {
    "Birthday":     "birthday",
    "Anniversary":  "anniversary",
    "Subscription": "subscription",
    "Renewal":      "renewal",
    "Bank Holiday": "bank-holiday",
    "Other":        "other",
}

REMINDER_CAL_MAP = {
    "15min":  "cal-15min",
    "1 hour": "cal-1hour",
    "1 day":  "cal-1day",
}

REMINDER_MSG_MAP = {
    "15min":     "msg-15min",
    "30min":     "msg-30min",
    "1 hour":    "msg-1hour",
    "2 hour":    "msg-2hour",
    "1 day":     "msg-1day",
    "7am":       "msg-7am",
    "9am":       "msg-9am",
    "12pm":      "msg-12pm",
    "Prior Day": "msg-prior-day",
}



def build_tags(event: dict, source: str) -> list:
    """
    Build and return a deduplicated tag list for the given entry.

    Tags are applied in this order:
      1.  Source            — hardcoded from source arg
      2.  Attendees         — from attendees field
      3.  Timing            — from date/time fields
      4.  Sync              — from sync_status field
      5.  Cal-state         — from action + cal_event_id
      6.  Type from column  — EVENT_TYPE_MAP or RECURRING_TYPE_MAP
      7.  Type from keywords — scan title + description + location
      8.  Reminder Calendar — independent of Msg
      9.  Reminder Msg      — gated on reminder_msg1

    Tags are recalculated fresh on every call. No duplicates.
    """
    tags = []

    def add(*items):
        for tag in items:
            if tag and tag not in tags:
                tags.append(tag)

    add(source)

    for person in event.get("attendees", []):
        add(person.strip().lower())

    start_time = event.get("start_time")
    end_time   = event.get("end_time")
    start_date = event.get("start_date")
    end_date   = event.get("end_date")

    if source == "recurring":
        add("all-day")
    elif start_time or end_time:
        add("timed")
    else:
        add("all-day")

    if start_date and end_date and str(end_date) > str(start_date):
        add("multi-day")

    sync_map = {
        "synced":    "synced",
        "pending":   "pending",
        "error":     "error",
        "cancelled": "error",
    }
    sync_val = str(event.get("sync_status", "")).strip().lower()
    sync_tag = sync_map.get(sync_val)
    if sync_tag:
        add(sync_tag)

    action  = str(event.get("action", "")).strip()
    cal_uid = event.get("cal_event_id")

    if action in ("Cal", "Both"):
        add("cal-synced" if cal_uid else "cal-pending")
    if action in ("Both", "Msg"):
        add("msg-reminder")
    if action == "Msg":
        add("msg-only")

    if source == "recurring":
        type_val = str(event.get("type", "")).strip()
        tag = RECURRING_TYPE_MAP.get(type_val)
        if tag:
            add(tag)
    else:
        event_type = str(event.get("event_type", "")).strip()
        tag = EVENT_TYPE_MAP.get(event_type)
        if tag:
            add(tag)

    scan_text = " ".join(filter(None, [
        str(event.get("title", "") or ""),
        str(event.get("description", "") or ""),
        str(event.get("location", "") or ""),
    ])).lower()

    for keyword, type_tag in TYPE_KEYWORDS.items():
        if keyword in scan_text:
            add(type_tag)

    sport_triggered = False
    for keyword, sport_tag in SPORT_TYPE_KEYWORDS.items():
        if keyword in scan_text:
            add(sport_tag)
            if keyword in SPORT_TRIGGER_KEYWORDS:
                sport_triggered = True
    if sport_triggered:
        add("sport")

    reminder_cal = event.get("reminder_cal")
    if reminder_cal:
        add("cal-reminder")
        freq = REMINDER_CAL_MAP.get(reminder_cal)
        if freq:
            add(freq)

    reminder_msg1 = event.get("reminder_msg1")
    if reminder_msg1:
        add("msg-reminder")
        for msg_val in [
            reminder_msg1,
            event.get("reminder_msg2"),
            event.get("reminder_msg3"),
        ]:
            if msg_val:
                freq = REMINDER_MSG_MAP.get(msg_val)
                if freq:
                    add(freq)

    return tags
