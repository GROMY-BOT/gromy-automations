
from __future__ import annotations
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .handler_base import HandlerBase
from .message_utils import fmt_time
from shared.myapp_logger import get_logger

log = get_logger("meraki_handler", "handler")

TZ = ZoneInfo("Europe/London")
CONTROLLER = Path.home() / "Automations-v2" / "collectors" / "meraki_controller.py"
TIMEOUT_SECS = 60


def _run(args: list[str]) -> tuple[bool, str]:
    """
    Run meraki_controller.py with args. Returns (success, stderr_or_empty).
    Blocking — Meraki API calls complete in 1–3 seconds.
    """
    try:
        result = subprocess.run(
            ["/opt/homebrew/bin/python3", str(CONTROLLER)] + args,
            capture_output=True, text=True,
            timeout=TIMEOUT_SECS,
        )
        if result.returncode != 0:
            err = result.stderr.strip()
            if not err:
                try:
                    err = json.loads(result.stdout).get("error") or ""
                except Exception:
                    err = result.stdout.strip()[:200]
            log.error("meraki_controller failed: %s", err)
            return False, err
        return True, result.stdout.strip()
    except subprocess.TimeoutExpired:
        log.error("meraki_controller timed out after %ds", TIMEOUT_SECS)
        return False, "timeout"
    except Exception as exc:
        log.error("Failed to launch meraki_controller: %s", exc)
        return False, str(exc)



def _group_devices(state: dict, group: str) -> dict:
    """Return device dict for a group from meraki_state.json."""
    return state.get("groups", {}).get(group, {}).get("devices", {})


def _fmt_block_result(state: dict, group: str) -> str:
    devices = _group_devices(state, group)
    if not devices:
        return f"⚠️ No devices found in group '{group}'"
    label = group.title()
    lines = [f"🔒 {label} — Blocked"]
    for name, info in devices.items():
        policy = info.get("policy", "")
        if policy == "Blocked":
            lines.append(f"{name} — 🔒")
        else:
            lines.append(f"{name} — ⚠️ Policy unclear")
    return "\n".join(lines)


def _fmt_unblock_result(state: dict, group: str) -> str:
    devices = _group_devices(state, group)
    if not devices:
        return f"⚠️ No devices found in group '{group}'"
    label = group.title()
    lines = [f"🔓 {label} — Unblocked"]
    for name, info in devices.items():
        online = info.get("online", False)
        ap     = info.get("last_ap_serial") or ""
        if online:
            suffix = f" (via {ap})" if ap else ""
            lines.append(f"{name} — 🔓 Normal{suffix}")
        else:
            lines.append(f"{name} — 🔓 Normal (offline — applies on reconnect)")
    return "\n".join(lines)


def _fmt_status(state: dict, group: str) -> str:
    devices = _group_devices(state, group)
    if not devices:
        return f"⚠️ No devices found in group '{group}'"
    label = group.title()
    lines = [f"📡 {label} — Status"]
    for name, info in devices.items():
        online = info.get("online", False)
        ip     = info.get("ip") or ""
        policy = info.get("policy", "Normal")
        dot    = "🟢" if online else "🔴"
        ip_str = f" ({ip})" if ip and online else ""
        pol_str = f" [Blocked]" if policy == "Blocked" else ""
        lines.append(f"{name} — {dot}{ip_str}{pol_str}")
    return "\n".join(lines)


def _fmt_ssid_on(minutes: int | None) -> str:
    if minutes:
        off_at = datetime.now(tz=TZ) + timedelta(minutes=minutes)
        return f"📶 @Kids — On ({minutes} mins)\nSchedule restored at {fmt_time(off_at)}"
    return "📶 @Kids — On\nMeraki schedule active — dashboard controls availability"


def _fmt_ssid_off() -> str:
    return "📴 @Kids — Off\nNormal schedule restored"



class BlockHandler(HandlerBase):
    """block {group} — 6001"""
    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()
            group = (params or {}).get("group", "kids")
            ok, err = _run(["--command", "block", "--group", group])
            if not ok:
                return f"⚠️ Block failed: {err or 'unknown error'}"
            state = self.load_state("meraki_state.json") or {}
            return _fmt_block_result(state, group)
        except Exception as exc:
            log.exception("BlockHandler: %s", exc)
            return self.error_response()


class UnblockHandler(HandlerBase):
    """unblock {group} — 6011"""
    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()
            group = (params or {}).get("group", "kids")
            ok, out = _run(["--command", "unblock", "--group", group])
            if not ok:
                return f"⚠️ Unblock failed: {out or 'unknown error'}"
            import json as _json
            try:
                data    = _json.loads(out)
                results = data.get("results", [])
                policy  = results[0].get("policy", "No-YouTube") if results else "No-YouTube"
            except Exception:
                return "⚠️ Unblock failed: could not parse response"
            if not results:
                return f"⚠️ No devices found in group '{group}'"
            lines = [f"🔓 Kids — {policy}"]
            for dev in results:
                name   = dev.get("device", "?")
                ok_set = dev.get("policy_set", False)
                if ok_set:
                    lines.append(f"{name} — ✓")
                else:
                    lines.append(f"{name} — ⚠️ policy not applied")
            return "\n".join(lines)
        except Exception as exc:
            log.exception("UnblockHandler: %s", exc)
            return self.error_response()


class StatusHandler(HandlerBase):
    """kids status / wifi status — 6021"""
    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()
            group = (params or {}).get("group", "kids")
            ok, out = _run(["--command", "status", "--group", group])
            if not ok:
                return f"⚠️ Status check failed: {out or 'unknown error'}"
            import json as _json
            try:
                data = _json.loads(out)
                results = data.get("results", [])
            except Exception:
                return f"⚠️ Status check failed: could not parse response"
            if not results:
                return "⚠️ No devices found in kids group"
            lines = ["📡 Kids — Status"]
            for dev in sorted(results, key=lambda d: d.get("device", "")):
                name    = dev.get("device", "?")
                online  = dev.get("online", False)
                policy  = dev.get("policy") or ""
                dot     = "🟢" if online else "🔴"
                pol_str = " [Blocked]" if policy == "Blocked" else ""
                lines.append(f"{dot} {name}{pol_str}")
            return "\n".join(lines)
        except Exception as exc:
            log.exception("StatusHandler: %s", exc)
            return self.error_response()


class KidsOnHandler(HandlerBase):
    """kidson [N] — 6031. Timer managed by orchestrator at Step 5."""
    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()
            minutes = (params or {}).get("minutes")
            if minutes:
                args = ["--command", "ssid_on", "--minutes", str(minutes)]
            else:
                args = ["--command", "ssid_on", "--schedule"]
            ok, err = _run(args)
            if not ok:
                return f"⚠️ SSID on failed: {err or 'unknown error'}"
            return _fmt_ssid_on(minutes)
        except Exception as exc:
            log.exception("KidsOnHandler: %s", exc)
            return self.error_response()


class KidsOffHandler(HandlerBase):
    """kidsoff — 6041"""
    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()
            ok, err = _run(["--command", "ssid_off"])
            if not ok:
                return f"⚠️ SSID off failed: {err or 'unknown error'}"
            return _fmt_ssid_off()
        except Exception as exc:
            log.exception("KidsOffHandler: %s", exc)
            return self.error_response()

class YoutubeHandler(HandlerBase):
    """youtube [N] / noyoutube — YouTube policy commands (Admin only)"""

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()

            action  = (params or {}).get("action", "status")
            minutes = (params or {}).get("minutes")

            if action == "on" and minutes:
                ok, out = _run(["--command", "youtube_on", "--group", "kids",
                                "--minutes", str(minutes)])
                if not ok:
                    return f"\u26a0\ufe0f YouTube on failed: {out or 'unknown error'}"
                import json as _j
                try:
                    results = _j.loads(out).get("results", [])
                except Exception:
                    return "\u26a0\ufe0f YouTube on failed: could not parse response"
                off_at = datetime.now(tz=TZ) + timedelta(minutes=minutes)
                lines  = [f"\U0001f4fa YouTube \u2014 On ({minutes} mins)",
                           f"No-YouTube restores at {fmt_time(off_at)}", ""]
                for dev in sorted(results, key=lambda d: d.get("device", "")):
                    dot = "\U0001f7e2" if dev.get("policy_set") else "\u26a0\ufe0f"
                    lines.append(f"{dot} {dev.get('device', '?')}")
                return "\n".join(lines)

            elif action == "off":
                ok, out = _run(["--command", "youtube_off", "--group", "kids"])
                if not ok:
                    return f"\u26a0\ufe0f No-YouTube failed: {out or 'unknown error'}"
                import json as _j
                try:
                    results = _j.loads(out).get("results", [])
                except Exception:
                    return "\u26a0\ufe0f No-YouTube failed: could not parse response"
                lines = ["\U0001f6ab No-YouTube applied"]
                for dev in sorted(results, key=lambda d: d.get("device", "")):
                    dot = "\u2713" if dev.get("policy_set") else "\u26a0\ufe0f"
                    lines.append(f"{dot} {dev.get('device', '?')}")
                return "\n".join(lines)

            else:
                ok, out = _run(["--command", "youtube_status", "--group", "kids"])
                if not ok:
                    return f"\u26a0\ufe0f YouTube status failed: {out or 'unknown error'}"
                import json as _j
                try:
                    results = _j.loads(out).get("results", [])
                except Exception:
                    return "\u26a0\ufe0f YouTube status failed: could not parse response"
                lines = ["\U0001f4fa YouTube Status"]
                for dev in sorted(results, key=lambda d: d.get("device", "")):
                    name  = dev.get("device", "?")
                    no_yt = dev.get("no_youtube")
                    if no_yt is None:
                        dot, label = "\u26ab", "offline"
                    elif no_yt:
                        dot, label = "\U0001f534", "No-YouTube"
                    else:
                        dot, label = "\U0001f7e2", "YouTube enabled"
                    lines.append(f"{dot} {name} \u2014 {label}")
                return "\n".join(lines)

        except Exception as exc:
            log.exception("YoutubeHandler: %s", exc)
            return self.error_response()

class MerakiMenuHandler(HandlerBase):
    """meraki — show all available Meraki commands (Admin only)"""

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            if self.resolve_sender(sender_identity) is None:
                return self.error_response()
            return (
                "📶 Meraki — Commands\n"
                "────────────\n"
                "\n"
                ":::: 📡 Status ::::\n"
                "  kids status\n"
                "\n"
                ":::: 📶 SSID ::::\n"
                "  kidson — on (per schedule)\n"
                "  kidson N — on for N mins\n"
                "  kidsoff — off immediately\n"
                "\n"
                ":::: 🔒 Block / Unblock ::::\n"
                "  block kids — block all devices\n"
                "  unblock kids — restore No-📺\n"
                "\n"
                ":::: 📺 YouTube ::::\n"
                "  youtube — status on all devices\n"
                "  youtube N — allow for N mins\n"
                "  noyoutube — No-YouTube now\n"
                "────────────"
            )
        except Exception as exc:
            log.exception("MerakiMenuHandler: %s", exc)
            return self.error_response()
