
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
import sys

BASE = Path.home() / "Automations-v2"
sys.path.insert(0, str(BASE))

from commands.handler_base import HandlerBase
from shared.myapp_logger import get_logger

log = get_logger("nas_dsm", "handler")

STATE_FILE        = BASE / "state" / "nas_dsm_state.json"
FAN_SCHEDULE_FILE = BASE / "state" / "fan_schedule.json"
STALE_MIN         = 30
CONFIRM_SEC  = 60

FAN_LABELS = {
    "fullfan":  "Full Speed",
    "coolfan":  "Cool Mode",
    "quietfan": "Quiet Mode",
}

FAN_SUB_MAP = {
    "fan_full":  "full",
    "fan_cool":  "cool",
    "fan_quiet": "quiet",
}

_NAS_MENU = (
    "🖥️  NAS — Commands\n"
    "────────────────\n"
    "NASST  - NAS Status\n"
    "SHNAS  - Shutdown\n"
    "TPO    - Toggle Power Off\n"
    "FSF    - Set Fan to Full\n"
    "FSC    - Set Fan to Cool\n"
    "FSQ    - Set Fan to Quiet\n"
    "NWOL   - Wake NAS\n"
    "────────────────────"
)



def _read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception as exc:
        log.warning("Could not read nas_dsm_state.json: %s", exc)
        return {}


def _state_age_minutes(state: dict):
    try:
        updated = state["meta"]["last_updated"]
        then = datetime.fromisoformat(updated)
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
        now  = datetime.now(timezone.utc)
        return (now - then).total_seconds() / 60
    except Exception:
        return None


def _is_stale(state: dict, threshold_min: float = STALE_MIN) -> bool:
    age = _state_age_minutes(state)
    return age is None or age > threshold_min


def _fan_label(state: dict) -> str:
    raw = state.get("fan_speed", {}).get("dual_fan_speed", "unknown")
    return FAN_LABELS.get(raw, raw)


def _fmt_time(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def _task_line(task: dict) -> str:
    if not task.get("enabled"):
        return "not set"
    return _fmt_time(task.get("hour", 0), task.get("min", 0))


def _read_fan_schedule() -> dict:
    """Return schedules dict from fan_schedule.json, or empty dict on error."""
    try:
        return json.loads(FAN_SCHEDULE_FILE.read_text()).get("schedules", {})
    except Exception as exc:
        log.warning("fan_schedule.json unreadable: %s", exc)
        return {}


def _fan_sched_line(schedules: dict, key: str) -> str:
    """Return 'HH:MM (On)' or 'HH:MM (Off)' or 'not set' for a fan schedule entry."""
    entry = schedules.get(key, {})
    t = entry.get("time", "").strip()
    enabled = entry.get("enabled", False)
    if not t:
        return "not set"
    state = "On" if enabled else "Off"
    return f"{t} ({state})"



def _get_cpu_ram() -> tuple[str, str]:
    """Return (cpu_pct_str, ram_pct_str) from nas_dsm_state.json utilization key."""
    try:
        state = json.loads(STATE_FILE.read_text())
        util = state.get("utilization", {})
        cpu = util.get("cpu_usage_pct")
        ram = util.get("ram_usage_pct")
        cpu_str = f"{round(cpu)}%" if cpu is not None else "?"
        ram_str = f"{round(ram)}%" if ram is not None else "?"
        return cpu_str, ram_str
    except Exception as exc:
        log.warning("utilization read failed: %s", exc)
        return "?", "?"



class NasHandler(HandlerBase):
    """
    NAS DSM iMessage commands — Admin only.

    Dispatches on params["sub"]:
      menu        → NAS command menu
      status      → Full status (NASST)
      shutdown    → Prompt for confirmation (returns tuple for orchestrator)
      do_shutdown → Execute shutdown after confirmation
      reboot      → Prompt for confirmation
      do_reboot   → Execute reboot after confirmation
      cancel      → Cancelled action acknowledgement
      fan_full    → Set fan to Full Speed (FSF)
      fan_cool    → Set fan to Cool Mode (FSC)
      fan_quiet   → Set fan to Quiet Mode (FSQ)
      fan_status  → Show current fan mode
      tpo         → Toggle power-off schedule
      wol         → Wake on LAN (NWOL)
      schedule    → Show power schedule
    """

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        contact = self.resolve_sender(sender_identity)
        if not contact or contact.get("friendly_name", "").lower() != "admin":
            log.warning("NasHandler: access denied for %s", sender_identity)
            return self.error_response()

        sub = (params or {}).get("sub", "menu")
        log.debug("NasHandler: sub=%r  sender=%s", sub, sender_identity)

        dispatch = {
            "menu":        self._nas_menu,
            "status":      self._nas_status,
            "shutdown":    self._shutdown_prompt,
            "do_shutdown": self._do_shutdown,
            "reboot":      self._reboot_prompt,
            "do_reboot":   self._do_reboot,
            "cancel":      self._cancel_action,
            "fan_full":    lambda: self._set_fan("full"),
            "fan_cool":    lambda: self._set_fan("cool"),
            "fan_quiet":   lambda: self._set_fan("quiet"),
            "fan_status":  self._fan_status,
            "tpo":         self._toggle_power_off,
            "wol":         self._wake_on_lan,
            "schedule":    self._schedule,
        }

        fn = dispatch.get(sub, self._nas_menu)
        try:
            return fn()
        except Exception as exc:
            log.error("NasHandler sub=%r raised: %s", sub, exc, exc_info=True)
            return self.error_response()


    def _nas_menu(self) -> str:
        return _NAS_MENU

    def _nas_status(self) -> str:
        state = _read_state()
        if not state:
            return "⚠️ MYAPP-NAS state file unreadable. Check collector."
        if _is_stale(state):
            age = _state_age_minutes(state)
            age_str = f"{age:.0f}min ago" if age is not None else "unknown"
            return f"⚠️ MYAPP-NAS state stale (last update: {age_str}). Check collector."

        si       = state.get("system_info", {})
        dt       = state.get("disk_temps", {})
        fan_raw  = state.get("fan_speed", {}).get("dual_fan_speed", "unknown")
        fan_lbl  = FAN_LABELS.get(fan_raw, fan_raw)
        sys_temp = si.get("sys_temp", "?")
        uptime   = si.get("up_time", "?")
        model    = si.get("model", "DS1522+")
        fw       = si.get("firmware_ver", "?")

        disks = dt.get("disks", [])
        drive_lines = ""
        for d in disks:
            name = d.get("name", "Drive ?")
            temp = d.get("temp", "?")
            drive_lines += f"\n      {name} - {temp}°"

        fsched     = _read_fan_schedule()
        full_line  = _fan_sched_line(fsched, "fullfan")
        cool_line  = _fan_sched_line(fsched, "coolfan")
        quiet_line = _fan_sched_line(fsched, "quietfan")

        cpu_pct, mem_pct = _get_cpu_ram()

        return (
            f"🖥️  MYAPP NAS\n"
            f"────────────\n"
            f"🪭 {fan_lbl}\n"
            f"🌡️ System - {sys_temp}°"
            f"{drive_lines}\n"
            f"📊 CPU     - {cpu_pct}\n"
            f"📈 RAM    - {mem_pct}\n"
            f"\n"
            f":: Fan Schedule ::\n"
            f"🔥 - {full_line}\n"
            f"🧊 - {cool_line}\n"
            f"🤫 - {quiet_line}\n"
            f"────────────"
        )

    def _shutdown_prompt(self):
        msg = (
            "⚠️ Shut down MYAPP-NAS?\n"
            "Reply YES to confirm (60s timeout)\n"
            "Any other reply cancels."
        )
        pending_ctx = {
            "cmd":         "nas",
            "step":        "confirm_shutdown",
            "data":        {"action": "shutdown"},
            "timeout_sec": CONFIRM_SEC,
        }
        return (msg, pending_ctx)

    def _do_shutdown(self) -> str:
        from collectors.nas_dsm_controller import shutdown
        result = shutdown()
        if result.get("success"):
            return "✅ MYAPP-NAS shutdown initiated."
        return f"⚠️ Shutdown failed: {result.get('error', 'unknown error')}"

    def _reboot_prompt(self):
        msg = (
            "⚠️ Reboot MYAPP-NAS?\n"
            "Reply YES to confirm (60s timeout)\n"
            "Any other reply cancels."
        )
        pending_ctx = {
            "cmd":         "nas",
            "step":        "confirm_reboot",
            "data":        {"action": "reboot"},
            "timeout_sec": CONFIRM_SEC,
        }
        return (msg, pending_ctx)

    def _do_reboot(self) -> str:
        from collectors.nas_dsm_controller import reboot
        result = reboot()
        if result.get("success"):
            return "✅ MYAPP-NAS reboot initiated."
        return f"⚠️ Reboot failed: {result.get('error', 'unknown error')}"

    def _cancel_action(self) -> str:
        return "Cancelled."

    def _set_fan(self, level: str) -> str:
        from collectors.nas_dsm_controller import set_fan_speed
        result = set_fan_speed(level)
        if result.get("success"):
            label = result.get("label", level)
            return f"✅ NAS fan speed set to {label}"
        return f"⚠️ Fan speed change failed: {result.get('error', 'unknown error')}"

    def _fan_status(self) -> str:
        state = _read_state()
        if not state or _is_stale(state):
            return "⚠️ NAS state unavailable — check collector."
        label = _fan_label(state)
        return f"NAS fan speed: {label}"

    def _toggle_power_off(self) -> str:
        from collectors.nas_dsm_controller import set_power_schedule
        state = _read_state()
        ps = state.get("power_schedule", {}) if state else {}
        poff = ps.get("poweroff_tasks", [])
        if not poff:
            return "⚠️ No power-off schedule task found in state."
        currently_enabled = bool(poff[0].get("enabled", False))
        new_state = not currently_enabled
        result = set_power_schedule(enable_poweroff=new_state)
        if result.get("success"):
            status = "enabled" if new_state else "disabled"
            sched  = result.get("schedule", {})
            tasks  = sched.get("poweroff_tasks", [])
            if tasks and new_state:
                t = tasks[0]
                time_str = _fmt_time(t.get("hour", 0), t.get("min", 0))
                return f"✅ Auto power-off {status} ({time_str})"
            return f"✅ Auto power-off {status}"
        return f"⚠️ TPO failed: {result.get('error', 'unknown error')}"

    def _wake_on_lan(self) -> str:
        try:
            from shared.nas_wol import handle_wol
            result = handle_wol()
            if result.get("success"):
                return f"✅ {result.get('message', 'WoL packet sent')}"
            return f"⚠️ WoL failed: {result.get('error', 'unknown error')}"
        except Exception as exc:
            log.error("WoL import/call failed: %s", exc)
            return f"⚠️ WoL failed: {exc}"

    def _schedule(self) -> str:
        state = _read_state()
        if not state or _is_stale(state):
            return "⚠️ NAS state unavailable — check collector."
        fsched     = _read_fan_schedule()
        full_line  = _fan_sched_line(fsched, "fullfan")
        cool_line  = _fan_sched_line(fsched, "coolfan")
        quiet_line = _fan_sched_line(fsched, "quietfan")
        return (
            f"NAS Fan Schedule\n"
            f"🔥 Full Speed: {full_line}\n"
            f"🧊 Cool Mode:  {cool_line}\n"
            f"🤫 Quiet Mode: {quiet_line}"
        )
