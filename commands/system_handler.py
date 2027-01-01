
from __future__ import annotations
import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .handler_base import HandlerBase, SHARED_DIR, STATE_DIR, BASE_DIR
from .message_utils import fmt_time, today_in_london
from shared.myapp_logger import get_logger

log = get_logger("system_handler", "handler")

TZ        = ZoneInfo("Europe/London")
LOGS_DIR  = BASE_DIR / "logs"

F1_BUNDLE_CODES = [6751, 6761, 6771, 6781, 6791, 6801, 6811]
F1_BUNDLE_ID    = 6750
NODE      = Path("/opt/homebrew/bin/node")
TESCO_SCR = BASE_DIR / "collectors" / "tesco_scraper.mjs"



_SECTIONS = [
    (":::: 📅 Agenda ::::", [
        ("today / tomorrow / week",              None, ("today", "tomorrow", "week", "nextweek")),
        ("bank / holidays",                      None, ("holiday", "school_holiday")),
    ]),
    (":::: 🏫 School ::::", [
        ("timetable (today · tomorrow · full · week) / fixtures", None, ("timetable", "fixtures")),
        ("piano / lamda",                        None, ("piano", "lamda")),
        ("team / pickup",                        None, ("team", "pickup")),
        ("holidays",                             None, ("school_holiday",)),
    ]),
    (":::: 📅 Events ::::", [
        ("events / sports",                      None, ("events", "sports")),
        ("",                                       None, ("reminders",)),
        ("reminders (AI reminders)",               None, ("reminders",)),
    ]),
    (":::: 🏁 F1 ::::", [
        ("f1 + : next / results / standings / live / tv / schedule", None, ("f1",)),
    ]),
    (":::: 🛒 Shopping ::::", [
        ("tesco / clubcard",                       "tesco", ("tesco", "tesco_club")),
    ]),
    (":::: 🚆 Train ::::", [
        ("train home",                           "train", ("train",)),
        ("train London",                         "train", ("train",)),
    ]),
    (":::: 📅 Calendar ::::", [
        ("cal / meeting details",                "cal feeds", ("cal", "meeting")),
    ]),
    (":::: 🔧 Service Control ::::", [
        ("admin / meraki / NAS / tools",          "service_codes", ("service_kill", "service_restart", "service_force", "service_codes", "nas")),
    ]),
]

_ADMIN_SECTION = [
    ("status / errors / admin",                  "admin"),
    ("block / unblock / kids status",            "meraki"),
    ("kidson / kidsoff",                         "meraki"),
]


def _denied(contact: dict) -> set[str]:
    return set(contact.get("denied_commands", []))


def _can_run(contact: dict, command: str) -> bool:
    """Same rule as Orchestrator._allowed: denied wins; an empty or missing allowed_commands (or '*') allows
    everything not denied. The help menu uses it so it only lists what the contact can actually run (C10)."""
    if command in contact.get("denied_commands", []):
        return False
    allowed = contact.get("allowed_commands", [])
    if not allowed or "*" in allowed:
        return True
    return command in allowed



class HelpHandler(HandlerBase):
    """
    Personalised help menu — shows only commands the sender can use.
    Never a dead end: unknown/denied command always routes here.
    """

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



class StatusHandler(HandlerBase):
    """
    System status — all services + NAS (1011, Admin only).

    ✅ ran clean  ⚠️ ran with errors  🛑 did not run
    iMessage bot always 🤡 (if it's down there's no reply).
    """

    STATUS_ICON = {"ok": "✅", "error": "⚠️", "not_yet_run": "🛑"}

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()

            state    = self.load_state("system_state.json") or {}
            services = state.get("services", {})

            lines = ["🖥 MYAPP — System Status", ""]

            for name, info in services.items():
                icon    = self.STATUS_ICON.get(info.get("status", "not_yet_run"), "🛑")
                display = name.replace("_", " ").title()
                lines.append(f"{icon} {display}")
                last_run = info.get("last_run")
                if last_run:
                    try:
                        dt = datetime.fromisoformat(last_run).astimezone(TZ)
                        lines.append(f"     --Last run: {fmt_time(dt)}")
                    except ValueError:
                        pass
                err = info.get("last_error")
                if err and info.get("status") == "error":
                    lines.append(f"   ⚠️ {err[:80]}")
                lines.append("")

            if not services:
                lines.append("No service data yet")

            lines.append("")
            lines.append("🤡 iMessage Bot 🦍")

            return "\n".join(lines).rstrip()

        except Exception as exc:
            log.exception("StatusHandler: %s", exc)
            return self.error_response()



class ErrorsHandler(HandlerBase):
    """Recent errors from errors.log (1021, Admin only). ~500 char hard cap."""

    CHAR_CAP = 480

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()

            errors_log = LOGS_DIR / "errors.log"
            if not errors_log.exists():
                return "⚠️ MYAPP — Recent Errors\n\nNo errors in the last 24 hours ✅"

            cutoff = datetime.now(tz=TZ) - timedelta(hours=24)
            recent: list[str] = []
            seen: set[str] = set()

            try:
                lines = errors_log.read_text(encoding="utf-8", errors="replace").splitlines()
            except Exception:
                return self.no_data_response("Error log")

            for raw in reversed(lines[-200:]):
                line = raw.strip()
                if not line:
                    continue
                key = line[:60]
                if key in seen:
                    continue
                seen.add(key)
                recent.append(line)
                if len(recent) >= 10:
                    break

            if not recent:
                return "⚠️ MYAPP — Recent Errors\n\nNo errors in the last 24 hours ✅"

            header   = "⚠️ MYAPP — Recent Errors\n"
            body     = "\n".join(reversed(recent))
            footer   = f"\n{len(recent)} error(s) in last 24 hours"
            full     = header + body + footer

            return full[:self.CHAR_CAP] if len(full) > self.CHAR_CAP else full

        except Exception as exc:
            log.exception("ErrorsHandler: %s", exc)
            return self.error_response()



class AdminHandler(HandlerBase):
    """Admin command reference list (1031, Admin only)."""

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        if self.resolve_sender(sender_identity) is None:
            return self.error_response()
        return (
            "🛠 Admin — Service Controls\n"
            "──────────────\n"
            ":::: 🔎 Collectors ::::\n"
            "SC  School Collector\n"
            "SP  Spond Collector\n"
            "TS  Tesco Scraper\n"
            "FE  Family Events\n"
            "WC  Work Calendar\n"
            "CR  Adult2 Calendar\n"
            "CG  Admin Calendar\n"
            "TR  Train Collector\n"
            "NM  NAS Monitor\n"
            "PI  Put.io Collector\n"
            "PH  Photos Collector\n"
            "\n"
            ":::: 🚚 Delivery ::::\n"
            "QD  Queue Drain\n"
            "LA  Log Aggregator\n"
            "WA  Web Console\n"
            "\n"
            ":::: 📅 Calendar ::::\n"
            "CW  Calendar Writer\n"
            "ER  Event Reminders\n"
            "\n"
            ":::: 🐕 Watchdog ::::\n"
            "WD  Watchdog\n"
            "MR  Morning Report\n"
            "\n"
            ":::: 🛠️ Tools ::::\n"
            "IB  iMessage Bot\n"
            "CT  Console Tunnel\n"
            "PX  Plex Scan\n"
            "F1  F1 Collector\n"
            "SD  Sports Dispatcher\n"
            "FM  File Mover\n"\
            "CC  CMDB Compiler\n"\
            "OA  Online Agent\n"            "TL  Telemetry Server\n"
            "AW  Caffeinate\n"
            "BD  Backup Daily\n"
            "\n"
            "──────────────\n"
            "k kill · r restart · x force run"
        )



class UpdateTescoHandler(HandlerBase):
    """Trigger Tesco scraper async (1041, Admin only). Async — reply on success."""

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()

            if not NODE.exists():
                return "⚠️ Node not found — cannot run Tesco scraper"
            if not TESCO_SCR.exists():
                return "⚠️ Tesco scraper not found"

            subprocess.Popen(
                [str(NODE), str(TESCO_SCR)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return "🛒 Tesco scraper started — prices will update within 2 mins"

        except Exception as exc:
            log.exception("UpdateTescoHandler: %s", exc)
            return self.error_response()



class SubscriptionHandler(HandlerBase):
    """
    Handles s{id} (subscribe) and u{id} (unsubscribe).

    Validates:
      1. Contact can access that format_id (audience + denied_commands)
      2. Format is subscription-eligible (from message_formats.json)
      3. Contact's tier is in eligible_tiers for that format

    Success → updates contacts.json (adds/removes format_id from subscriptions).
    Failure → logs to state/subscription_requests.json, returns help message.

    NOTE: After modifying contacts.json, the orchestrator should call
    handler.reload_contacts() on all handlers that cache contacts.
    """

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if contact is None:
                return self.error_response()

            action    = (params or {}).get("action", "subscribe")
            format_id = (params or {}).get("format_id")
            if format_id is None:
                return self.error_response()

            if format_id == F1_BUNDLE_ID:
                if "f1" not in contact.get("subscription_eligible", []):
                    return "F1 broadcasts aren't available for your account"
                self._update_subscriptions_bulk(contact, F1_BUNDLE_CODES, action)
                if action == "subscribe":
                    return (
                        "🏎️ F1 bundle — all on\n"
                        "TV Guide every Friday morning\n"
                        "Session & race reminders\n"
                        "Practice, qualifying & race results\n"
                        "Race day brief\n"
                        "\n"
                        "Tip: each message has its own unsubscribe code\n"
                        "u6750 to remove all"
                    )
                else:
                    return (
                        "✅ F1 bundle — all off\n"
                        "All 7 F1 broadcasts removed.\n"
                        "\n"
                        "s6750 to resubscribe"
                    )

            formats = _load_formats()
            fmt_entry = formats.get(str(format_id))

            if fmt_entry is None:
                self._log_failed(sender_identity, action, format_id, "format_not_found")
                return f"s{format_id} is not a valid subscription code — send help for options"

            if not fmt_entry.get("subscription_eligible"):
                self._log_failed(sender_identity, action, format_id, "not_eligible")
                return f"Format {format_id} is not available for subscription"

            tier = contact.get("status", "greylist")
            eligible_tiers = fmt_entry.get("eligible_tiers", [])
            if tier not in eligible_tiers:
                self._log_failed(sender_identity, action, format_id, "tier_not_eligible")
                return f"Your account level can't subscribe to that format"

            self._update_subscription(contact, format_id, action)

            if action == "subscribe":
                return f"✅ Subscribed — you'll receive format {format_id} updates"
            else:
                return f"✅ Unsubscribed from format {format_id}"

        except Exception as exc:
            log.exception("SubscriptionHandler: %s", exc)
            return self.error_response()

    def _update_subscriptions_bulk(self, contact: dict, format_ids: list, action: str) -> None:
        """Bulk locked update — adds or removes multiple format IDs in one transaction."""
        contacts_path = SHARED_DIR / "contacts.json"
        lock_path     = Path(str(contacts_path) + ".lock")
        backup_dir    = SHARED_DIR / "contacts_backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "w") as _lf:
            fcntl.flock(_lf, fcntl.LOCK_EX)
            try:
                raw  = contacts_path.read_text(encoding="utf-8")
                data = json.loads(raw)
                for c in data.get("contacts", []):
                    if c.get("contact_id") == contact.get("contact_id"):
                        subs = c.get("subscriptions", [])
                        for fid in format_ids:
                            if action == "subscribe" and fid not in subs:
                                subs.append(fid)
                            elif action == "unsubscribe" and fid in subs:
                                subs.remove(fid)
                        c["subscriptions"] = subs
                        break
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                (backup_dir / f"contacts.json.{ts}").write_text(raw, encoding="utf-8")
                tmp = Path(str(contacts_path) + ".tmp")
                tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, contacts_path)
            finally:
                fcntl.flock(_lf, fcntl.LOCK_UN)
        self.reload_contacts()

    def _update_subscription(self, contact: dict, format_id: int, action: str) -> None:
        """Locked, atomic update of subscriptions in contacts.json.

        Holds an exclusive fcntl lock on contacts.json.lock for the full
        read-modify-write cycle so that a concurrent write from the console or
        the broadcasts tick cannot overwrite this change, and vice-versa.
        Backs up the existing file to shared/contacts_backups/ before writing.
        """
        contacts_path = SHARED_DIR / "contacts.json"
        lock_path     = Path(str(contacts_path) + ".lock")
        backup_dir    = SHARED_DIR / "contacts_backups"
        backup_dir.mkdir(parents=True, exist_ok=True)

        with open(lock_path, "w") as _lf:
            fcntl.flock(_lf, fcntl.LOCK_EX)
            try:
                raw  = contacts_path.read_text(encoding="utf-8")
                data = json.loads(raw)

                for c in data.get("contacts", []):
                    if c.get("contact_id") == contact.get("contact_id"):
                        subs = c.get("subscriptions", [])
                        if action == "subscribe" and format_id not in subs:
                            subs.append(format_id)
                        elif action == "unsubscribe" and format_id in subs:
                            subs.remove(format_id)
                        c["subscriptions"] = subs
                        break

                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                (backup_dir / f"contacts.json.{ts}").write_text(raw, encoding="utf-8")
                tmp = Path(str(contacts_path) + ".tmp")
                tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, contacts_path)
            finally:
                fcntl.flock(_lf, fcntl.LOCK_UN)
        self.reload_contacts()

    def _log_failed(self, identity: str, action: str, format_id: int, reason: str) -> None:
        """Log failed/declined subscribe/unsubscribe to subscription_requests.json."""
        path = STATE_DIR / "subscription_requests.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"requests": []}
            data["requests"].append({
                "identity": identity,
                "action": action,
                "format_id": format_id,
                "reason": reason,
                "ts": datetime.now(tz=TZ).isoformat(),
            })
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:
            log.warning("Failed to log subscription request: %s", exc)


def _load_formats() -> dict:
    """Load message_formats.json, keyed by format_id string."""
    path = SHARED_DIR / "message_formats.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.error("Cannot load message_formats.json: %s", exc)
        return {}



def log_unknown_sender(identity: str, message: str) -> None:
    """
    Record an inbound message from an unknown sender.
    Called by orchestrator before any handler. No reply is sent.
    Writes to state/unknown_senders.json.
    """
    path = STATE_DIR / "unknown_senders.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"senders": []}
        senders = data.get("senders", [])
        now_iso = datetime.now(tz=TZ).isoformat()

        existing = next((s for s in senders if s["identity"] == identity), None)
        if existing:
            existing["last_seen"]    = now_iso
            existing["message_count"] = existing.get("message_count", 0) + 1
        else:
            senders.append({
                "identity":     identity,
                "first_seen":   now_iso,
                "last_seen":    now_iso,
                "message_count": 1,
            })

        data["senders"] = senders
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        log.warning("Failed to log unknown sender %s: %s", identity, exc)
