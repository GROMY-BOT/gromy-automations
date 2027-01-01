
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
import sys

BASE = Path.home() / "Automations-v2"
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger

log = get_logger("nas_dsm", "ui")

STATE_FILE        = BASE / "state" / "nas_dsm_state.json"
FAN_SCHEDULE_FILE = BASE / "state" / "fan_schedule.json"
CONTROLLER        = BASE / "collectors" / "nas_dsm_controller.py"
PYTHON            = "/opt/homebrew/bin/python3"
SCHEDULER         = BASE / "collectors" / "nas_fan_scheduler.py"
FAN_SCHED_PLIST   = Path.home() / "Library/LaunchAgents/com.myapp.v2.nas.fanschedule.plist"

FAN_LABELS = {
    "coolfan":  ("Cool Mode",  "#0ea5e9"),
    "quietfan": ("Quiet Mode", "#a78bfa"),
    "fullfan":  ("Full Speed", "#ef4444"),
}


def _read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def _patch_state_key(key: str, value) -> None:
    """Atomically update one top-level key in the state file after a mutation."""
    try:
        state = _read_state()
        state[key] = value
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
        tmp.replace(STATE_FILE)
        log.debug("state patched: %s", key)
    except Exception as exc:
        log.warning("_patch_state_key(%s) failed: %s", key, exc)


def _state_age(state: dict) -> str:
    try:
        updated = state["meta"]["last_updated"]
        then = datetime.fromisoformat(updated)
        now  = datetime.now(timezone.utc)
        secs = int((now - then).total_seconds())
        if secs < 90:
            return f"{secs}s ago"
        if secs < 3600:
            return f"{secs // 60}m ago"
        return f"{secs // 3600}h ago"
    except Exception:
        return "unknown"


def _uptime_str(sys_info: dict) -> str:
    val = sys_info.get("up_time", "")
    if val:
        try:
            parts = val.split(":")
            total_hours = int(parts[0])
            days  = total_hours // 24
            hours = total_hours % 24
            if days:
                return f"{days}d {hours}h"
            return f"{total_hours}h"
        except Exception:
            return str(val)
    return "--"


def _fmt_tasks(tasks: list) -> tuple:
    """Return (time_str, days_str, enabled)."""
    if not tasks:
        return "--", "", False
    t = tasks[0]
    enabled = t.get("enabled", False)
    hour    = t.get("hour", 0)
    minute  = t.get("min",  0)
    wdays   = t.get("weekdays", "")
    if wdays == "0,1,2,3,4,5,6":
        days_str = "Every day"
    elif wdays == "1,2,3,4,5":
        days_str = "Weekdays"
    elif wdays == "0,6":
        days_str = "Weekends"
    elif wdays:
        day_names = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"]
        days_str = " ".join(day_names[int(d)] for d in wdays.split(",") if d.strip().isdigit())
    else:
        days_str = ""
    return f"{hour:02d}:{minute:02d}", days_str, enabled


def _temp_color(temp) -> str:
    if temp is None:
        return "var(--t3)"
    t = int(temp)
    if t >= 50:
        return "var(--err)"
    if t >= 42:
        return "var(--warn)"
    return "var(--ok)"



def _read_fan_schedule() -> dict:
    """Return fan_schedule.json content, initialising defaults if missing."""
    default = {
        "schedules": {
            "fullfan":  {"time": "", "enabled": False},
            "coolfan":  {"time": "", "enabled": False},
            "quietfan": {"time": "", "enabled": False},
        }
    }
    try:
        return json.loads(FAN_SCHEDULE_FILE.read_text())
    except Exception:
        return default


def _write_fan_schedule(schedule: dict) -> None:
    tmp = FAN_SCHEDULE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(schedule, indent=2, ensure_ascii=False))
    tmp.replace(FAN_SCHEDULE_FILE)


def _regen_fan_schedule_plist(schedule: dict) -> dict:
    """Regenerate ~/Library/LaunchAgents/com.myapp.v2.nas.fanschedule.plist
    from the enabled entries in schedule, then reload it via launchctl.
    Returns {success, message}."""
    import subprocess

    schedules = schedule.get("schedules", {})
    intervals: list[tuple[int, int]] = []
    for entry in schedules.values():
        if entry.get("enabled") and entry.get("time"):
            try:
                h, m = map(int, entry["time"].split(":"))
                intervals.append((h, m))
            except Exception:
                pass

    subprocess.run(["launchctl", "unload", str(FAN_SCHED_PLIST)],
                   capture_output=True)

    if not intervals:
        try:
            FAN_SCHED_PLIST.unlink(missing_ok=True)
        except Exception:
            pass
        return {"success": True, "message": "Fan schedule plist removed (no active entries)"}

    interval_xml = "\n        ".join(
        f"<dict><key>Hour</key><integer>{h}</integer>"
        f"<key>Minute</key><integer>{m}</integer></dict>"
        for h, m in intervals
    )
    logs_dir = BASE / "logs" / "launchd"
    plist_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.myapp.v2.nas.fanschedule</string>
    <key>ProgramArguments</key>
    <array>
        <string>{PYTHON}</string>
        <string>{SCHEDULER}</string>
    </array>
    <key>WorkingDirectory</key>
    <string>{BASE}</string>
    <key>StartCalendarInterval</key>
    <array>
        {interval_xml}
    </array>
    <key>RunAtLoad</key>
    <false/>
    <key>StandardOutPath</key>
    <string>{logs_dir}/nas.fanschedule.launchd.log</string>
    <key>StandardErrorPath</key>
    <string>{logs_dir}/nas.fanschedule.launchd.log</string>
</dict>
</plist>"""

    FAN_SCHED_PLIST.write_text(plist_xml)
    result = subprocess.run(["launchctl", "load", str(FAN_SCHED_PLIST)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        log.error("launchctl load fanschedule failed: %s", result.stderr)
        return {"success": False, "error": f"launchctl load failed: {result.stderr.strip()}"}

    log.info("fan schedule plist regenerated with %d entries", len(intervals))
    return {"success": True, "message": f"Fan schedule plist updated ({len(intervals)} active entries)"}


def handle_set_fan_schedule(fan_level: str, time_str: str) -> dict:
    """Save a new scheduled time for a fan level and regenerate the plist."""
    if fan_level not in ("fullfan", "coolfan", "quietfan"):
        return {"success": False, "error": f"Unknown fan_level '{fan_level}'"}
    try:
        h, m = map(int, time_str.split(":"))
        total = h * 60 + m
        if total < 7 * 60 or total > 22 * 60:
            return {"success": False, "error": "Time must be between 07:00 and 22:00"}
    except Exception:
        return {"success": False, "error": f"Invalid time '{time_str}'"}
    try:
        schedule = _read_fan_schedule()
        schedule.setdefault("schedules", {}).setdefault(fan_level, {})["time"] = f"{h:02d}:{m:02d}"
        _write_fan_schedule(schedule)
        plist_result = _regen_fan_schedule_plist(schedule)
        return {"success": True, "message": f"Schedule time saved", "plist": plist_result}
    except Exception as exc:
        log.error("handle_set_fan_schedule error: %s", exc)
        return {"success": False, "error": str(exc)}


def handle_toggle_fan_schedule(fan_level: str, enabled: bool, time_str: str = "") -> dict:
    """Enable or disable the scheduled run for a fan level.
    If time_str is provided, validate and save it atomically with the toggle."""
    if fan_level not in ("fullfan", "coolfan", "quietfan"):
        return {"success": False, "error": f"Unknown fan_level '{fan_level}'"}
    try:
        schedule = _read_fan_schedule()
        entry = schedule.setdefault("schedules", {}).setdefault(fan_level, {})
        if time_str:
            try:
                h, m = map(int, time_str.split(":"))
                total = h * 60 + m
                if total < 7 * 60 or total > 22 * 60:
                    return {"success": False, "error": "Time must be between 07:00 and 22:00"}
                entry["time"] = f"{h:02d}:{m:02d}"
            except Exception:
                return {"success": False, "error": f"Invalid time '{time_str}'"}
        if enabled and not entry.get("time"):
            return {"success": False, "error": "Set a time before enabling the schedule"}
        entry["enabled"] = enabled
        _write_fan_schedule(schedule)
        plist_result = _regen_fan_schedule_plist(schedule)
        return {"success": True, "message": f"Schedule {'enabled' if enabled else 'disabled'}", "plist": plist_result}
    except Exception as exc:
        log.error("handle_toggle_fan_schedule error: %s", exc)
        return {"success": False, "error": str(exc)}



def handle_set_fan(level: str) -> dict:
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location("nas_dsm_controller", CONTROLLER)
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        result = mod.set_fan_speed(level)
        if result.get("success"):
            dsm_level = result.get("level", level)
            state = _read_state()
            if "fan_speed" in state:
                state["fan_speed"]["dual_fan_speed"] = dsm_level
                _patch_state_key("fan_speed", state["fan_speed"])
        return result
    except Exception as exc:
        log.error("handle_set_fan error: %s", exc)
        return {"success": False, "error": str(exc)}


def handle_shutdown() -> dict:
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location("nas_dsm_controller", CONTROLLER)
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.shutdown()
    except Exception as exc:
        log.error("handle_shutdown error: %s", exc)
        return {"success": False, "error": str(exc)}


def handle_reboot() -> dict:
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location("nas_dsm_controller", CONTROLLER)
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.reboot()
    except Exception as exc:
        log.error("handle_reboot error: %s", exc)
        return {"success": False, "error": str(exc)}


def handle_toggle_schedule(task_type: str, enabled: bool) -> dict:
    """Toggle power-on or power-off schedule enabled state.
    task_type: 'poweron' | 'poweroff'
    enabled:   desired new state (True = enable, False = disable)
    """
    import importlib.util
    if task_type not in ("poweron", "poweroff"):
        return {"success": False, "error": f"Unknown task_type '{task_type}'"}
    try:
        spec = importlib.util.spec_from_file_location("nas_dsm_controller", CONTROLLER)
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        kwargs = {}
        if task_type == "poweron":
            kwargs["enable_poweron"] = enabled
        else:
            kwargs["enable_poweroff"] = enabled
        result = mod.set_power_schedule(**kwargs)
        if result.get("success"):
            _patch_state_key("power_schedule", result.get("schedule", {}))
        return result
    except Exception as exc:
        log.error("handle_toggle_schedule error: %s", exc)
        return {"success": False, "error": str(exc)}



def handle_wol() -> dict:
    """Send a WOL magic packet to the NAS (192.0.2.77).

    Delegates to shared.nas_wol.handle_wol() — single source of truth.
    ARCH-LAYER-02 (2026-11-22).
    """
    from shared.nas_wol import handle_wol as _shared_handle_wol
    return _shared_handle_wol()

def build_page(state: dict | None = None) -> str:
    if state is None:
        state = _read_state()

    meta       = state.get("meta", {})
    sys_info   = state.get("system_info", {})
    fan        = state.get("fan_speed", {})
    sched      = state.get("power_schedule", {})
    disk_data  = state.get("disk_temps", {})
    net_data   = state.get("network", {})

    is_ok      = meta.get("status") == "ok"
    fan_raw    = fan.get("dual_fan_speed", "unknown")
    fan_name, fan_color = FAN_LABELS.get(fan_raw, (fan_raw.replace("_"," ").title(), "var(--t2)"))
    fan_sched   = _read_fan_schedule()
    fan_entries = fan_sched.get("schedules", {})
    age_str    = _state_age(state)
    now_str    = datetime.now().strftime("%H:%M")

    model      = sys_info.get("model", "DS1522+")
    dsm_ver    = sys_info.get("firmware_ver", "--")
    uptime     = _uptime_str(sys_info)
    sys_temp   = sys_info.get("sys_temp")
    sys_tempwarn = sys_info.get("sys_tempwarn", False)
    cpu_str    = (f"{sys_info.get('cpu_vendor','')} {sys_info.get('cpu_series','')}".strip() or "--")
    ram_mb     = sys_info.get("ram_size", "--")
    serial     = sys_info.get("serial", "--")
    fw_date    = sys_info.get("firmware_date", "--")
    primary_ip = net_data.get("ip") or "--"

    dot_cls = "d-ok" if is_ok else "d-err"
    status_lbl = "Online" if is_ok else "Error"

    temp_badge = ""
    if sys_temp is not None:
        tc = "b-warn" if (sys_tempwarn or int(sys_temp) >= 55) else "b-muted"
        temp_badge = f'<span class="bdg {tc}">{sys_temp}&#176;C</span>'

    status_bar = (
        '<div style="display:flex;align-items:center;justify-content:space-between;'
        'background:var(--card-bg,rgba(18,20,26,.95));backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);border:1px solid var(--cb);border-radius:var(--r);'
        'padding:.7rem 1.1rem;margin-bottom:.875rem;flex-wrap:wrap;gap:.5rem">'
        '<div style="display:flex;align-items:center;gap:.7rem;flex-wrap:wrap">'
        f'<div style="display:flex;align-items:center;gap:.4rem">'
        f'<span class="dot {dot_cls}"></span>'
        f'<span style="font-size:.8rem;font-weight:600">{status_lbl}</span></div>'
        '<span style="color:var(--cb)">|</span>'
        f'<span style="font-size:.8rem;font-weight:600">{model}</span>'
        f'<span style="font-size:.76rem;color:var(--t2)">{dsm_ver}</span>'
        '<span style="color:var(--cb)">|</span>'
        f'<span style="font-size:.76rem;color:var(--t2)">&#128423; {primary_ip}</span>'
        '<span style="color:var(--cb)">|</span>'
        f'<span style="font-size:.76rem;color:var(--t2)">&#8679; {uptime}</span>'
        f'{temp_badge}'
        '</div>'
        f'<span style="font-size:.7rem;color:var(--t3)">state {age_str} &middot; auto-refresh 15m</span>'
        '</div>'
    )

    err_parts = []
    if meta.get("error"):
        err_parts.append(meta["error"])
    if fan.get("error"):
        err_parts.append(f"Fan: {fan['error']}")
    if sched.get("error"):
        err_parts.append(f"Schedule: {sched['error']}")
    err_banner = ""
    if err_parts:
        msg = " &nbsp;|&nbsp; ".join(err_parts)
        err_banner = (
            '<div style="background:rgba(239,68,68,.1);border:1px solid rgba(239,68,68,.2);'
            'border-radius:var(--r);padding:.6rem 1rem;margin-bottom:.875rem;'
            f'font-size:.78rem;color:#f87171"><strong>DSM Error:</strong> {msg}</div>'
        )

    def fan_btn(key, label, color):
        active = (fan_raw == key)
        if active:
            sty = f"background:{color}22;border:1px solid {color}55;color:{color};font-weight:600"
        else:
            sty = "background:transparent;border:1px solid var(--cb);color:var(--t2)"
        return (
            f'<button class="btn" style="{sty};width:100%;justify-content:center;'
            f'font-size:.78rem;padding:.4rem" onclick="setFan(\'{key}\')">' 
            f'{label}</button>'
        )
    fan_card = (
        '<div class="card">'
        '<div class="card-h">Fan Speed'
        f'<span style="font-size:.76rem;font-weight:400;color:{fan_color}">{fan_name}</span>'
        '</div>'
        '<div class="card-b" style="display:flex;flex-direction:column;gap:.4rem;padding:.875rem 1.1rem">'
        + fan_btn("fullfan",  "&#9889; Full Speed", "#ef4444")
        + fan_btn("coolfan",  "&#10052; Cool Mode",  "#0ea5e9")
        + fan_btn("quietfan", "&#9671; Quiet Mode", "#a78bfa")
        + '</div></div>'
    )

    poweron_tasks  = sched.get("poweron_tasks",  [])
    poweroff_tasks = sched.get("poweroff_tasks", [])
    on_time,  on_days,  on_enabled  = _fmt_tasks(poweron_tasks)
    off_time, off_days, off_enabled = _fmt_tasks(poweroff_tasks)

    def sched_row(icon, label, time_s, days_s, enabled, task_type):
        if time_s == "--":
            return (
                f'<tr><td style="color:var(--t2);font-size:.74rem;padding:.4rem .5rem .4rem 0;'
                f'white-space:nowrap">{icon}&nbsp;{label}</td>'
                f'<td colspan="3" style="font-size:.74rem;color:var(--t3)">--</td></tr>'
            )
        new_state = "false" if enabled else "true"
        if enabled:
            tog_sty = "background:rgba(34,197,94,.12);border-color:rgba(34,197,94,.4);color:#4ade80"
            tog_lbl = "&#10003;&nbsp;On"
        else:
            tog_sty = "background:transparent;border-color:var(--cb);color:var(--t3)"
            tog_lbl = "&#9675;&nbsp;Off"
        toggle_btn = (
            f'<button class="btn btn-sm" '
            f'style="font-size:.65rem;padding:.15rem .45rem;{tog_sty}" '
            f'onclick="toggleSchedule(\'{task_type}\',{new_state})">{tog_lbl}</button>'
        )
        return (
            f'<tr>'
            f'<td style="color:var(--t2);font-size:.74rem;padding:.4rem .5rem .4rem 0;white-space:nowrap">{icon}&nbsp;{label}</td>'
            f'<td style="font-size:.82rem;font-weight:600;color:var(--text)">{time_s}</td>'
            f'<td style="font-size:.72rem;color:var(--t2);padding:0 .4rem">{days_s}</td>'
            f'<td>{toggle_btn}</td>'
            f'</tr>'
        )
    sched_card = (
        '<div class="card" style="flex:1">'
        '<div class="card-h">Power Schedule</div>'
        '<div class="card-b" style="padding:.75rem 1.1rem">'
        '<table style="width:100%;border-collapse:collapse"><tbody>'
        + sched_row("&#9650;", "Power ON",  on_time,  on_days,  on_enabled,  "poweron")
        + sched_row("&#9660;", "Power OFF", off_time, off_days, off_enabled, "poweroff")
        + '</tbody></table></div></div>'
    )

    sys_temp_str = f"{sys_temp}&#176;C" if sys_temp is not None else "--"
    if sys_tempwarn and sys_temp is not None:
        sys_temp_str += " &#9888;"

    def si_row(label, val, style=""):
        return (
            f'<tr>'
            f'<td style="color:var(--t2);font-size:.74rem;padding:.33rem .5rem .33rem 0;white-space:nowrap;width:5.5rem">{label}</td>'
            f'<td style="font-size:.78rem;color:var(--text);font-weight:500{(";"+style) if style else ""}">{val}</td>'
            f'</tr>'
        )

    ip_style = "font-family:monospace;font-size:.75rem" if primary_ip != "--" else ""

    sys_rows = "".join([
        si_row("Model",    model),
        si_row("IP",       primary_ip, ip_style),
        si_row("DSM",      dsm_ver),
        si_row("Uptime",   uptime),
        si_row("CPU",      cpu_str),
        si_row("RAM",      f"{ram_mb}&nbsp;MB" if ram_mb != "--" else "--"),
        si_row("Sys Temp", sys_temp_str,
               f"color:{_temp_color(sys_temp)}" if sys_temp is not None else ""),
        si_row("FW Date",  fw_date),
        si_row("Serial",   serial),
    ])

    sys_card = (
        '<div class="card" style="flex:1">'
        '<div class="card-h">System Info</div>'
        '<div class="card-b" style="padding:.75rem 1.1rem">'
        f'<table style="width:100%;border-collapse:collapse"><tbody>{sys_rows}</tbody></table>'
        '</div></div>'
    )

    disks      = disk_data.get("disks", [])
    avg_temp   = disk_data.get("avg")
    disk_error = disk_data.get("error", "")

    import re as _re
    disks = sorted(
        disks,
        key=lambda d: int(_re.search(r'\d+', d.get('name', '0')).group())
        if _re.search(r'\d+', d.get('name', '0')) else 999
    )

    if disk_error and not disks:
        tiles_html = f'<span style="color:var(--t3);font-size:.78rem">{disk_error}</span>'
    elif not disks:
        tiles_html = '<span style="color:var(--t3);font-size:.78rem">No disk data</span>'
    else:
        tiles_html = ""
        for d in disks:
            t       = d.get("temp")
            tc      = _temp_color(t)
            t_str   = f"{t}&#176;C" if t is not None else "--"
            dname   = d.get("name", "?")
            model_s = (d.get("model") or "")[:22]
            status  = d.get("status", "")
            if status not in ("normal", ""):
                dot_d = "d-warn"
            elif t is not None and int(t) >= 42:
                dot_d = "d-warn"
            elif t is not None:
                dot_d = "d-ok"
            else:
                dot_d = "d-off"
            tiles_html += (
                '<div style="background:rgba(255,255,255,.035);border:1px solid var(--cb);'
                'border-radius:8px;padding:.45rem .8rem;display:flex;align-items:center;'
                'justify-content:space-between;gap:.6rem">'
                f'<div style="display:flex;align-items:center;gap:.35rem">'
                f'<span class="dot {dot_d}"></span>'
                f'<div>'
                f'<div style="font-size:.72rem;font-weight:600;color:var(--text);line-height:1.3">{dname}</div>'
                f'<div style="font-size:.6rem;color:var(--t3);line-height:1.2;white-space:nowrap;'
                f'overflow:hidden;text-overflow:ellipsis;max-width:9rem">{model_s}</div>'
                f'</div></div>'
                f'<div style="font-size:.95rem;font-weight:700;color:{tc};white-space:nowrap">{t_str}</div>'
                '</div>'
            )

    if avg_temp is not None:
        atc = _temp_color(avg_temp)
        avg_col = (
            '<div style="display:flex;flex-direction:column;justify-content:center;'
            'align-items:flex-start;padding-right:1.2rem;border-right:1px solid var(--cb);'
            'min-width:7.5rem;flex-shrink:0">'
            '<div style="font-size:.65rem;color:var(--t2);text-transform:uppercase;'
            'letter-spacing:.06em;margin-bottom:.2rem">Average</div>'
            f'<div style="font-size:2.2rem;font-weight:800;color:{atc};line-height:1">{avg_temp}&#176;C</div>'
            '</div>'
        )
    else:
        avg_col = (
            '<div style="display:flex;flex-direction:column;justify-content:center;'
            'padding-right:1.2rem;border-right:1px solid var(--cb);min-width:7.5rem;flex-shrink:0">'
            '<div style="font-size:.68rem;color:var(--t3)">No data</div></div>'
        )

    disk_card = (
        '<div class="card" style="flex:1">'
        '<div class="card-h">Drive Temperatures</div>'
        '<div class="card-b" style="padding:.75rem 1.1rem">'
        '<div style="display:flex;align-items:stretch;gap:1.1rem">'
        + avg_col
        + f'<div style="flex:1;display:flex;flex-direction:column;gap:.35rem">{tiles_html}</div>'
        + '</div></div></div>'
    )


    def fsched_col(key, label, color, entry):
        """One column in the fan schedule card."""
        t_val   = entry.get("time", "")
        enabled = entry.get("enabled", False)
        time_inp = (
            f'<input type="time" id="fstime_{key}" value="{t_val}" '
            f'data-saved="{t_val}" '
            f'min="07:00" max="22:00" '
            f'style="width:5.6rem;padding:.3rem .4rem;font-size:.76rem;'
            f'background:var(--bg2);border:1px solid var(--cb);border-radius:6px;'
            f'color:var(--t1)" '
            f'onchange="saveFanSchedule(\'{key}\', this.value)" '
            f'oninput="clearTimeout(window._fstimer_{key});window._fstimer_{key}=setTimeout(()=>saveFanSchedule(\'{key}\',this.value),700)">'
        )
        if enabled:
            tog_sty = f"background:{color}22;border:1px solid {color}55;color:{color}"
            tog_lbl = "On"
        else:
            tog_sty = "background:transparent;border:1px solid var(--cb);color:var(--t2)"
            tog_lbl = "Off"
        toggle_btn = (
            f'<button class="btn" id="fstog_{key}"'
            f' style="{tog_sty};width:3rem;justify-content:center;'
            f'font-size:.76rem;padding:.3rem .35rem" '
            f'onclick="toggleFanSchedule(\'{key}\', this)">'
            f'{tog_lbl}</button>'
        )
        return (
            f'<div style="display:flex;flex-direction:column;align-items:center;gap:.25rem;'
            f'flex:1;min-width:0">'
            f'<span style="font-size:.7rem;color:{color};white-space:nowrap">{label}</span>'
            f'<div style="display:flex;gap:.3rem;align-items:center">'
            f'{time_inp}{toggle_btn}'
            f'</div>'
            f'</div>'
        )

    fan_sched_card = (
        '<div class="card" style="flex:1">'
        '<div class="card-h">Fan Schedule</div>'
        '<div class="card-b" style="display:flex;gap:.25rem;align-items:flex-start">'
        + fsched_col("fullfan",  "&#9889; Full Speed", "#ef4444", fan_entries.get("fullfan",  {}))
        + fsched_col("coolfan",  "&#10052; Cool Mode",  "#0ea5e9", fan_entries.get("coolfan",  {}))
        + fsched_col("quietfan", "&#9671; Quiet Mode", "#a78bfa", fan_entries.get("quietfan", {}))
        + '</div></div>'
    )

    danger = (
        '<div class="card" style="border-color:rgba(239,68,68,.2);flex-shrink:0">'
        '<div class="card-h" style="color:var(--err)">&#9888; Danger Zone</div>'
        '<div class="card-b">'
        '<div style="display:flex;justify-content:center;gap:.5rem;flex-wrap:wrap">'
        '<button class="btn btn-g" onclick="nasAction(\'reboot\')" '
        'style="color:var(--warn);border-color:rgba(245,158,11,.3)">&#8635; Reboot NAS</button>'
        '<button class="btn" onclick="sendWOL()" '
        'style="color:#4ade80;border-color:rgba(74,222,128,.35);background:rgba(74,222,128,.08)">'
        '&#9889; WOL</button>'
        '<button class="btn btn-d" onclick="nasAction(\'shutdown\')">&#9211; Shutdown NAS</button>'
        '</div>'
        '<div style="font-size:.7rem;color:var(--t3);margin-top:.45rem;text-align:center">'
        'Reboot / Shutdown require confirmation. WOL sends a magic packet.</div>'
        '</div></div>'
    )

    bottom_row = (
        '<div style="display:flex;gap:.75rem;align-items:stretch;margin-top:.75rem;flex-wrap:wrap">'
        + fan_sched_card + danger +
        '</div>'
    )

    header = (
        '<style>.ph{display:none}</style>'
        '<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:.75rem">'
        '<div>'
        '<div style="font-size:1.1rem;font-weight:700">NAS Control</div>'
        '<div style="font-size:.7rem;color:var(--t3)">MYAPP-NAS &middot; DS1522+</div>'
        '</div>'
        f'<span style="font-size:.75rem;color:var(--t2)">Refreshed at {now_str} &middot; auto-refresh every 15 min</span>'
        '<button class="btn btn-g btn-sm" onclick="location.reload()">&#8635; Refresh</button>'
        '</div>'
    )

    three_col = (
        '<div style="display:grid;grid-template-columns:'
        'minmax(190px,1fr) minmax(240px,1.5fr) minmax(190px,1fr);'
        'gap:.75rem;align-items:stretch">'
        f'<div style="display:flex;flex-direction:column;gap:.5rem;height:100%">{fan_card}{sched_card}</div>'
        f'<div style="display:flex;flex-direction:column">{disk_card}</div>'
        f'<div style="display:flex;flex-direction:column">{sys_card}</div>'
        '</div>'
    )

    js = """
<script>
const _tc = document.createElement('div');
_tc.className = 'tc'; document.body.appendChild(_tc);
function showToast(msg, cls) {
  const t = document.createElement('div');
  t.className = 'tst ' + cls;
  t.textContent = msg;
  _tc.appendChild(t);
  setTimeout(() => t.remove(), 4500);
}
async function setFan(level) {
  const labels = {coolfan:'Cool Mode', quietfan:'Quiet Mode', fullfan:'Full Speed'};
  if (!confirm('Set fan to ' + (labels[level]||level) + '?')) return;
  try {
    const r = await fetch('/api/nas/fan', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({level})
    });
    const d = await r.json();
    if (d.success) { showToast('Fan set to ' + (d.label||level), 't-ok'); setTimeout(() => location.reload(), 1200); }
    else showToast('Error: ' + (d.error||'unknown'), 't-er');
  } catch(e) { showToast('Request failed: ' + e, 't-er'); }
}
async function saveFanSchedule(level, timeVal) {
  const inp = document.getElementById('fstime_' + level);
  // Validate: 07:00–22:00 only
  const parts = (timeVal || '').split(':').map(Number);
  const h = parts[0] || 0, m = parts[1] || 0;
  const mins = h * 60 + m;
  if (!timeVal || isNaN(mins) || mins < 7 * 60 || mins > 22 * 60) {
    showToast('Time must be between 07:00 and 22:00', 't-er');
    // Reset the input to the last server-saved value (stored in data-saved)
    if (inp) inp.value = inp.dataset.saved || '';
    return;
  }
  try {
    const r = await fetch('/api/nas/fanschedule/set', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({fan_level: level, time: timeVal})
    });
    const d = await r.json();
    if (d.success) {
      showToast('\u26a1 Fan schedule saved', 't-ok');
      if (inp) inp.dataset.saved = timeVal;  // update saved baseline
    } else {
      showToast('Error: ' + (d.error || 'unknown'), 't-er');
      if (inp) inp.value = inp.dataset.saved || '';
    }
  } catch(e) { showToast('Request failed: ' + e, 't-er'); }
}
async function toggleFanSchedule(level, btn) {
  const isOn = btn.textContent.trim() === 'On';
  const newEnabled = !isOn;
  const inp = document.getElementById('fstime_' + level);
  const timeVal = inp ? inp.value : '';
  // If enabling, validate the displayed time client-side first
  if (newEnabled && timeVal) {
    const parts = timeVal.split(':').map(Number);
    const mins = (parts[0] || 0) * 60 + (parts[1] || 0);
    if (isNaN(mins) || mins < 7 * 60 || mins > 22 * 60) {
      showToast('Time must be between 07:00 and 22:00', 't-er');
      return;
    }
  }
  try {
    // Always pass the current input time — server saves it atomically with the toggle
    const body = {fan_level: level, enabled: newEnabled};
    if (timeVal) body.time = timeVal;
    const r = await fetch('/api/nas/fanschedule/toggle', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    const d = await r.json();
    if (d.success) {
      if (inp && timeVal) inp.dataset.saved = timeVal;
      showToast('Fan schedule ' + (newEnabled ? 'enabled' : 'disabled'), 't-ok');
      setTimeout(() => location.reload(), 800);
    } else {
      showToast('Error: ' + (d.error || 'unknown'), 't-er');
    }
  } catch(e) { showToast('Request failed: ' + e, 't-er'); }
}
async function toggleSchedule(type, enabled) {
  const name = type === 'poweron' ? 'Power ON' : 'Power OFF';
  const action = enabled ? 'enable' : 'disable';
  if (!confirm(action.charAt(0).toUpperCase()+action.slice(1)+' '+name+' schedule?')) return;
  try {
    const r = await fetch('/api/nas/schedule/toggle', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({type, enabled})
    });
    const d = await r.json();
    if (d.success) { showToast(name+' '+action+'d', 't-ok'); setTimeout(() => location.reload(), 1200); }
    else showToast('Error: '+(d.error||'unknown'), 't-er');
  } catch(e) { showToast('Request failed: '+e, 't-er'); }
}
async function sendWOL() {
  if (!confirm('Send Wake-on-LAN magic packet to MYAPP-NAS (192.0.2.77)?')) return;
  try {
    const r = await fetch('/api/nas/wol', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({})
    });
    const d = await r.json();
    if (d.success) showToast(d.message || 'WOL packet sent', 't-ok');
    else showToast('Error: ' + (d.error || 'unknown'), 't-er');
  } catch(e) { showToast('Request failed: ' + e, 't-er'); }
}
async function nasAction(action) {
  const label = action === 'shutdown' ? 'SHUT DOWN' : 'REBOOT';
  if (!confirm('Are you sure you want to ' + label + ' MYAPP-NAS?')) return;
  try {
    const r = await fetch('/api/nas/' + action, {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({confirm:true})
    });
    const d = await r.json();
    if (d.success) showToast(d.message || (label + ' initiated'), 't-ok');
    else showToast('Error: ' + (d.error||'unknown'), 't-er');
  } catch(e) { showToast('Request failed: ' + e, 't-er'); }
}
</script>"""

    return header + status_bar + err_banner + three_col + bottom_row + js
