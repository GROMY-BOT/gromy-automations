#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Event Intake Handler
commands/event_intake_handler.py

Handles +event <text> submissions from family members via iMessage:
  1. Calls Gemini to parse the freeform text into a structured event (same
     schema used by family_events.py +AI entry path).
  2. Writes the parsed entry to family_events_review.json (source "bot") so
     it appears in the webadmin2 family events review queue.
  3. Queues an iMessage to Admin with a summary + CONFIRM/REJECT instructions.
  4. Queues a "received, pending review" acknowledgement back to the sender.

Also exposes ConfirmEventHandler and RejectEventHandler for 'confirm [id]'
and 'reject [id]' replies from Admin.  Bare confirm/reject picks the most-
recent pending bot entry; add the HHMMSS suffix when multiple are queued.

"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

import shared.family_events_store as fe

log = logging.getLogger("orchestrator")

BASE = Path(__file__).parent.parent



def _build_system_prompt() -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    return (
        "You are a structured data extractor. Extract a calendar entry from the "
        "user's text and return ONLY a JSON object — no markdown, no explanation, no backticks.\n\n"
        f"Today's date: {today}\n\n"
        "Return exactly this JSON shape:\n"
        '{"title":"","start_date":"YYYY-MM-DD","end_date":"YYYY-MM-DD",'
        '"start_time":null,"end_time":null,"all_day":false,'
        '"location":null,"notes":null,"who":[],'
        '"type":"Other","repeats_yearly":false,"msg_text":"","msg_reminder_texts":[]}\n\n'
        "Rules:\n"
        "- title: short descriptive event name — describe the activity, not just the venue or organiser.\n"
        "  Good: 'Dinner at The Example Room', 'Lunch at Example Cafe', 'Child1 Sport B Tournament'\n"
        "  Bad:  'The Example Room – Our Grill', 'ABC Otherton Sport B', 'Pizza Express'\n"
        "- start_date/end_date: YYYY-MM-DD; equal for single-day events\n"
        "- start_time/end_time: 24-hour HH:MM, or null if all-day\n"
        "- all_day: true only when no time is given\n"
        "- who: admin/adult2/child1 (lowercase) — only name someone if the event text "
        "clearly refers to them; use [] if ambiguous or could be for the whole family\n"
        "- type: must be exactly one of:\n"
        "    Birthday, Anniversary, Renewal, Subscription, Reminder, Meal / Dining,\n"
        "    Concert / Show, Holiday / Travel, Air Travel, Party, School, School Holiday,\n"
        "    Bank Holiday, Sport / Activity, Medical, Meeting, Shopping, Family, Other\n"
        "  flight or airport = Air Travel; trip/hotel/holiday = Holiday / Travel\n"
        "- repeats_yearly: true only for birthdays or anniversaries\n"
        "- notes: include booking references and key details\n"
        "- msg_text: a short, friendly iMessage reminder for this event (emoji natural, under 200 chars).\n"
        "- msg_reminder_texts: one iMessage text per reminder for this event's type, in timing order.\n"
        "  Write each to fit its timing (e.g. 'tomorrow at 2pm', 'today at 2pm', 'in 3 hours').\n"
        "  Use emoji naturally; keep each under 200 chars. Match the count in the type defaults below.\n"
        "  Timing reference per type:\n"
        + "".join(
            "  {}: [{}]\n".format(t, ",".join(fe._r_compact(r) for r in rs))
            for t, rs in fe.TYPE_DEFAULTS.items()
        )
        + "Return ONLY the JSON object. No other text."
    )



def _enqueue(recipient: str, message: str, source: str = "event_intake") -> None:
    try:
        import shared.queue_sqlite as queue_sqlite
        queue_sqlite.enqueue([{
            "id":               str(uuid.uuid4()),
            "recipient":        recipient,
            "message":          message,
            "priority":         1,
            "queued_at":        datetime.now().isoformat(timespec="seconds"),
            "send_after":       datetime.now().isoformat(timespec="seconds"),
            "source":           source,
            "status":           "pending",
            "announcement_key": None,
            "sent_at":          None,
        }])
    except Exception as exc:
        log.error("event_intake: _enqueue failed recipient=%s: %s", recipient, exc)


def _admin_identity() -> Optional[str]:
    """Read contacts.json and return Admin's first identity."""
    contacts_path = BASE / "shared" / "contacts.json"
    try:
        with open(contacts_path) as f:
            data = json.load(f)
        for c in data.get("contacts", []):
            if "admin" in [t.lower() for t in c.get("tags", [])]:
                ids = c.get("identities", [])
                return ids[0] if ids else None
    except Exception as exc:
        log.error("event_intake: _admin_identity failed: %s", exc)
    return None


def _identity_to_who_key(identity: str) -> Optional[str]:
    """Map an iMessage identity to a who-key ('admin'/'adult2'/'child1'), or None."""
    contacts_path = BASE / "shared" / "contacts.json"
    try:
        with open(contacts_path) as f:
            data = json.load(f)
        for c in data.get("contacts", []):
            if identity in c.get("identities", []):
                for tag in c.get("tags", []):
                    if tag.lower() in fe.WHO_KEYS:
                        return tag.lower()
    except Exception as exc:
        log.error("event_intake: _identity_to_who_key failed: %s", exc)
    return None



def _add_to_review(parsed: dict, sender_identity: str, raw_text: str) -> str:
    """Write a bot review item to family_events_review.json.

    Maps Gemini output to the proposed dict format used by approve_review(),
    overriding send_to/cal_alert/msg_reminders with section defaults and
    ensuring the sender's who-key is included in the who list.

    Returns the item key (e.g. "bot-20261115-143022").
    """
    now = datetime.now()
    key = "bot-" + now.strftime("%Y%m%d-%H%M%S")

    section = fe.section_for(parsed.get("type", "Other"))
    sec_def = fe.SECTION_DEFAULTS.get(section, fe.SECTION_DEFAULTS["other"])
    who = list(parsed.get("who") or [])
    sender_key = _identity_to_who_key(sender_identity)
    if sender_key and sender_key not in who:
        who.append(sender_key)

    _type_msg    = fe.TYPE_DEFAULTS.get(parsed.get("type", "Other"))
    _reminder_to = who if who else None
    _base_rems   = _type_msg if _type_msg else sec_def["msg"]
    _rem_texts = parsed.get("msg_reminder_texts") or []
    msg_reminders = [
        {**dict(r), "to": _reminder_to, **({"text": _rem_texts[i]} if i < len(_rem_texts) else {})}
        for i, r in enumerate(_base_rems)
    ]

    proposed = {
        "who":           who,
        "send_to":       "Both",
        "cal_alert":     sec_def["cal"],
        "msg_reminders": msg_reminders,
        "type":          parsed.get("type", "Other"),
        "show_as":       parsed.get("show_as", "Busy"),
        "section":       section,
        "title":         parsed.get("title", ""),
        "start_date":    parsed.get("start_date", ""),
        "start_time":    parsed.get("start_time"),
        "end_date":      parsed.get("end_date") or parsed.get("start_date", ""),
        "end_time":      parsed.get("end_time"),
        "all_day":       parsed.get("all_day", False),
        "location":      parsed.get("location"),
        "notes":         parsed.get("notes"),
        "msg_text":      parsed.get("msg_text", ""),
        "repeats_yearly": parsed.get("repeats_yearly", False),
        "timezone":      parsed.get("timezone", None),
    }
    item = {
        "key":          key,
        "source":       "bot",
        "kind":         "new",
        "status":       "pending",
        "proposed":     proposed,
        "fingerprint":  fe.fingerprint(proposed),
        "first_seen":   now.isoformat(timespec="seconds"),
        "last_seen":    now.isoformat(timespec="seconds"),
        "entry_id":     None,
        "changes":      [],
        "requested_by": sender_identity,
        "raw_text":     raw_text,
    }
    with fe.locked(fe.REVIEW_PATH, {"items": []}) as rv:
        rv.setdefault("items", [])
        rv["items"].append(item)
    return key


def _pending_bot_items() -> list:
    """Return all pending bot review items, oldest first."""
    try:
        rv = fe.load_review()
        return [
            i for i in rv.get("items", [])
            if i.get("source") == "bot" and i.get("status") == "pending"
        ]
    except Exception as exc:
        log.error("event_intake: _pending_bot_items failed: %s", exc)
        return []


def _key_suffix(key: str) -> str:
    """Return the HHMMSS part of a bot key ('143022' from 'bot-20261115-143022')."""
    return key.rsplit("-", 1)[-1] if "-" in key else key



class EventIntakeHandler:
    """Handles +event / new event <text> — Gemini parse → review queue → Admin notification."""

    def handle(self, sender_identity: str, params=None, **kw) -> Optional[str]:
        from shared.gemini_client import gemini_call

        text = (params or {}).get("text", "").strip()
        if not text:
            return (
                "📅 Send: +event followed by your event details\n"
                "Example: +event Child1 dentist appointment Thursday 3pm at Example Dental"
            )

        if len(text.split()) < 8:
            return (
                "⚠️ Not enough detail — please include the event description, "
                "who it\'s for, date, and time.\n"
                "Example: +event Child1 dentist appointment Thursday 3pm at Example Dental"
            )

        try:
            result = gemini_call(
                contact_id="20261005-0001",
                system_prompt=_build_system_prompt(),
                user_message=text,
                response_format="text",
                timeout=20.0,
            )
        except Exception as exc:
            log.error("event_intake: gemini_call raised: %s", exc)
            return "⚠️ Couldn't reach Gemini — please try again shortly."

        if not result.ok:
            log.warning("event_intake: Gemini error: %s", result.error)
            return "⚠️ Couldn't parse your event — please try again or contact Admin directly."

        try:
            raw = result.text.strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            log.error(
                "event_intake: JSON parse failed: %s — raw: %.300s", exc, result.text
            )
            return "⚠️ Couldn't understand the event format. Try rephrasing and send again."

        try:
            key    = _add_to_review(parsed, sender_identity, text)
            suffix = _key_suffix(key)
            log.info("event_intake: added review item %s from %s", key, sender_identity)
        except Exception as exc:
            log.error("event_intake: failed to add to review queue: %s", exc)
            return "⚠️ Failed to save your request — please try again."

        admin_id = _admin_identity()
        _bot_notify = fe.load_config()["settings"].get("bot_review_notify", True)
        if admin_id and _bot_notify:
            title    = parsed.get("title") or "(untitled)"
            sd       = parsed.get("start_date") or "?"
            st       = parsed.get("start_time") or "all day"
            who      = ", ".join(parsed.get("who") or []) or "family"
            etype    = parsed.get("type") or "Other"
            loc      = parsed.get("location")

            msg = (
                f"📅 New event request\n"
                f"From: {sender_identity}\n"
                f"Title: {title}\n"
                f"Date: {sd}  Time: {st}\n"
                f"Who: {who}  Type: {etype}"
            )
            if loc:
                msg += f"\nLocation: {loc}"
            msg += f"\n\nReply: confirm {suffix}  or  reject {suffix}"
            _enqueue(admin_id, msg)
        elif not admin_id:
            log.error("event_intake: could not resolve Admin identity — no notification sent")
        else:
            log.info("event_intake: bot_review_notify is off — skipping immediate Admin notification for %s", key)

        title    = parsed.get("title") or "event"
        date_str = parsed.get("start_date") or "unknown date"
        return (
            f"✅ Received — '{title}' ({date_str}) is queued for Admin to review. "
            "You'll hear back shortly!"
        )



class ConfirmEventHandler:
    """Handles 'confirm [id]' from Admin — approves a pending bot review entry."""

    def handle(self, sender_identity: str, params=None, **kw) -> Optional[str]:
        entry_id = (params or {}).get("entry_id", "").strip().lower()
        return _resolve_event(entry_id, sender_identity, approve=True)



class RejectEventHandler:
    """Handles 'reject [id]' from Admin — rejects a pending bot review entry."""

    def handle(self, sender_identity: str, params=None, **kw) -> Optional[str]:
        entry_id = (params or {}).get("entry_id", "").strip().lower()
        return _resolve_event(entry_id, sender_identity, approve=False)



def _resolve_event(
    entry_id: str, sender_identity: str, approve: bool
) -> Optional[str]:
    pending = _pending_bot_items()
    if not pending:
        return "📭 No events pending review."

    if entry_id:
        match = next(
            (i for i in pending if _key_suffix(i["key"]) == entry_id), None
        )
        if match is None:
            id_list = ", ".join(_key_suffix(i["key"]) for i in pending)
            return f"❓ No pending event with ID '{entry_id}'. Pending: {id_list}"
    else:
        match = pending[-1]

    key    = match["key"]
    title  = match.get("proposed", {}).get("title") or "(untitled)"
    req_by = match.get("requested_by")

    if approve:
        try:
            fe.approve_review(key, edits=None, actor=sender_identity)
            log.info("event_intake: review item %s approved by %s", key, sender_identity)
        except fe.StoreError as exc:
            return f"⚠️ Could not approve: {exc}"
        except Exception as exc:
            log.error("event_intake: approve_review failed key=%s: %s", key, exc)
            return "⚠️ Approval failed — check logs."

        reply_to_admin = f"✅ '{title}' confirmed and added to the family calendar."

        if req_by and req_by.lower() != sender_identity.lower():
            _enqueue(
                req_by,
                f"✅ Your event request '{title}' has been confirmed and "
                "will be added to the family calendar! 🎉",
            )
    else:
        try:
            fe.reject_review(key)
            log.info("event_intake: review item %s rejected by %s", key, sender_identity)
        except fe.StoreError as exc:
            return f"⚠️ Could not reject: {exc}"
        except Exception as exc:
            log.error("event_intake: reject_review failed key=%s: %s", key, exc)
            return "⚠️ Rejection failed — check logs."

        reply_to_admin = f"🗑️ '{title}' rejected."

        if req_by and req_by.lower() != sender_identity.lower():
            _enqueue(
                req_by,
                f"❌ Your event request '{title}' wasn't added to the calendar this time.",
            )

    remaining = len(_pending_bot_items())
    suffix    = f"  ({remaining} more pending)" if remaining else ""
    return reply_to_admin + suffix
