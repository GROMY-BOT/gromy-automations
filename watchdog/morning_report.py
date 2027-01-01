#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Morning Report
watchdog/morning_report.py

Sends a daily email to Admin at 07:30 summarising all issues since the
last report was sent. Configurable days via the web admin portal
(/morning-report page) — script skips sending on unchecked days.

Coverage window
───────────────
  Always covers from last_sent_at → now.
  If days are skipped, the next send covers the entire gap.
  Monthly scrub on 1st: issues older than 30 days are pruned regardless
  of whether a report has been sent — prevents unbounded growth.

Config (state/morning_report_state.json)
────────────────────────────────────────
  {
    "send_days": [0,1,2,3,4,5,6],   // 0=Mon … 6=Sun; all days by default
"""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger

def _write_system_state(service_name: str, status: str, error: str = None) -> None:
    """Write this service's heartbeat to system_state.json."""
    import json
    from datetime import datetime, timezone
    from pathlib import Path
    _path = Path(__file__).parent.parent / "state" / "system_state.json"
    try:
        data = json.loads(_path.read_text()) if _path.exists() else {}
        now_iso = datetime.now(timezone.utc).isoformat()
        data.setdefault("services", {})[service_name] = {
            "last_run":      now_iso,
            "status":        status,
            "last_error":    error if status in ("error", "warn") else None,
            "last_error_at": now_iso if status in ("error", "warn") else None,
        }
        _path.write_text(json.dumps(data, indent=2))
    except Exception as _e:
        pass


from delivery.email_sender import send_email

log = get_logger("morning_report", "watchdog")

REPORT_STATE_PATH = BASE / "state" / "morning_report_state.json"
ERRORS_LOG        = BASE / "logs"  / "errors.log"
SYSTEM_STATE_PATH = BASE / "state" / "system_state.json"
ADMIN_EMAIL       = "admin@example.com"
MAX_ERROR_LINES   = 100
SCRUB_DAYS        = 30

SERVICE_DESCRIPTIONS = {
    "school_collector":             "Scrapes SOCS/Firefly for Child1's timetable and fixtures",
    "family_events_collector":      "Reads Family_Events.xlsx from OneDrive",
    "nas_monitor":                  "Monitors 6 NAS SMB mounts",
    "work_cal_collector":           "Fetches Admin's work calendar",
    "adult2_cal_collector":           "Fetches Adult2's Outlook Live calendar",
    "admin_personal_cal_collector": "Fetches Admin's personal Outlook Live calendar",
    "train_collector":              "Seeds Darwin train data (commute route)",
    "spond_collector":              "Fetches Child1's Townsville sport_a fixtures from Spond",
    "putio_collector":              "Downloads completed files from put.io to NAS",
    "tesco_scraper":                "Scrapes Tesco prices for tracked items",
    "plex_collector":               "Triggers Plex library scan",
    "imessage_bot":                 "Polls chat.db and routes iMessages (KeepAlive daemon)",
    "queue_drain":                  "Drains outbound message queue (KeepAlive daemon)",
    "log_aggregator":               "Aggregates logs to master.log (KeepAlive daemon)",
}

DIAGNOSTIC_COMMANDS = {
    "school_collector":             "python3 ~/Automations-v2/collectors/school_collector.py 2>&1 | tail -50",
    "family_events_collector":      "python3 ~/Automations-v2/collectors/family_events_collector.py 2>&1 | tail -30",
    "nas_monitor":                  "python3 ~/Automations-v2/collectors/nas_monitor.py 2>&1 | tail -30",
    "work_cal_collector":           "python3 ~/Automations-v2/collectors/work_cal_collector.py 2>&1 | tail -30",
    "adult2_cal_collector":           "python3 ~/Automations-v2/collectors/personal_cal_collector.py --calendar adult2 2>&1 | tail -30",
    "admin_personal_cal_collector": "python3 ~/Automations-v2/collectors/personal_cal_collector.py --calendar admin_personal 2>&1 | tail -30",
    "train_collector":              "python3 ~/Automations-v2/collectors/train_collector.py --mode seed 2>&1 | tail -30",
    "spond_collector":              "python3 ~/Automations-v2/collectors/spond_collector.py 2>&1 | tail -30",
    "putio_collector":              "python3 ~/Automations-v2/collectors/putio_collector.py --mode run 2>&1 | tail -30",
    "tesco_scraper":                "node ~/Automations-v2/collectors/tesco_scraper.mjs 2>&1 | tail -30",
    "plex_collector":               "python3 ~/Automations-v2/collectors/plex_collector.py --mode scan 2>&1 | tail -30",
    "imessage_bot":                 "tail -50 ~/Automations-v2/logs/delivery/imessage_bot.log",
    "queue_drain":                  "tail -50 ~/Automations-v2/logs/delivery/queue_drain.log",
    "log_aggregator":               "tail -50 ~/Automations-v2/logs/aggregator/log_aggregator.log",
}



def _load_report_state() -> dict:
    if not REPORT_STATE_PATH.exists():
        return {
            "send_days":        [0, 1, 2, 3, 4, 5, 6],
            "last_sent_at":     None,
            "last_sent_issues": 0,
        }
    try:
        with open(REPORT_STATE_PATH) as f:
            return json.load(f)
    except Exception:
        return {
            "send_days":        [0, 1, 2, 3, 4, 5, 6],
            "last_sent_at":     None,
            "last_sent_issues": 0,
        }


def _save_report_state(state: dict) -> None:
    REPORT_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT_STATE_PATH, "w") as f:
        json.dump(state, f, indent=2)



def _load_system_state() -> dict:
    if not SYSTEM_STATE_PATH.exists():
        return {"services": {}}
    try:
        with open(SYSTEM_STATE_PATH) as f:
            return json.load(f)
    except Exception:
        return {"services": {}}


def _get_unhealthy_services(sys_state: dict, since: datetime) -> list[dict]:
    """Return services with errors or stale last_run since the given datetime."""
    from watchdog.myapp_watchdog import SERVICE_REGISTRY, _check_system_state_service, _check_state_file_service

    unhealthy = []
    for name, cfg in SERVICE_REGISTRY.items():
        check_type = cfg.get("check")
        failure    = None

        if check_type == "system_state":
            failure = _check_system_state_service(name, cfg, sys_state)
        elif check_type == "state_file":
            failure = _check_state_file_service(name, cfg)

        if failure:
            unhealthy.append({
                "name":        name,
                "description": SERVICE_DESCRIPTIONS.get(name, ""),
                "failure":     failure,
                "diagnostic":  DIAGNOSTIC_COMMANDS.get(name, ""),
            })

    return unhealthy



def _read_errors_since(since: datetime) -> list[str]:
    """Read error lines from errors.log written after since."""
    if not ERRORS_LOG.exists():
        return []
    lines  = []
    try:
        with open(ERRORS_LOG) as f:
            for line in f:
                line = line.rstrip()
                if not line:
                    continue
                try:
                    ts_str   = line[:19]
                    line_dt  = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
                    if line_dt >= since and "ERROR" in line:
                        lines.append(line)
                except ValueError:
                    continue
    except Exception as e:
        log.error(f"Failed to read errors.log: {e}")

    return lines[-MAX_ERROR_LINES:]



def _monthly_scrub_if_needed() -> str:
    """On 1st of month, note it in the report. Actual scrub done by backup_scripts.py."""
    if datetime.now().day == 1:
        return "\n📅 Monthly scrub: issues older than 30 days have been cleared.\n"
    return ""



def build_report(since: datetime, unhealthy: list[dict], error_lines: list[str]) -> tuple[str, str]:
    """Returns (subject, body)."""
    now        = datetime.now()
    day_name   = now.strftime("%A")
    date_str   = now.strftime("%d %b %Y")
    since_str  = since.strftime("%d %b %Y %H:%M") if since else "system start"
    issue_count = len(unhealthy)

    status_emoji = "✅" if issue_count == 0 else "⚠️"
    subject = f"{status_emoji} MYAPP Morning Report — {day_name} {date_str}"

    lines = []
    lines.append(f"MYAPP-SVR v2 — Morning Report")
    lines.append(f"Generated: {now.strftime('%d %b %Y at %H:%M')}")
    lines.append(f"Covers: {since_str} → now")
    lines.append("=" * 60)

    lines.append("")
    if issue_count == 0:
        lines.append("✅ All services healthy — nothing to report.")
    else:
        lines.append(f"⚠️  {issue_count} service(s) need attention:")
        lines.append("")
        for svc in unhealthy:
            lines.append(f"🛑 {svc['name']}")
            if svc["description"]:
                lines.append(f"   What it does: {svc['description']}")
            lines.append(f"   Issue: {svc['failure']}")
            if svc["diagnostic"]:
                lines.append(f"   Diagnose with:")
                lines.append(f"   {svc['diagnostic']}")
            lines.append("")

    lines.append("=" * 60)
    lines.append(f"ERROR LOG (since {since_str})")
    lines.append("=" * 60)
    if error_lines:
        lines.append("")
        lines.append(f"{len(error_lines)} error line(s):")
        lines.append("")
        lines.extend(error_lines)
    else:
        lines.append("")
        lines.append("No errors logged in this period.")

    scrub_notice = _monthly_scrub_if_needed()
    if scrub_notice:
        lines.append("")
        lines.append(scrub_notice)

    if issue_count > 0:
        lines.append("")
        lines.append("=" * 60)
        lines.append("TROUBLESHOOTING")
        lines.append("=" * 60)
        lines.append("")
        lines.append("SSH into MYAPP-SVR and run the diagnostic command above")
        lines.append("for each failing service. Paste the output into Claude")
        lines.append("or Gemini to begin troubleshooting.")
        lines.append("")
        lines.append("SSH: ssh gadult2@example.com")

    body = "\n".join(lines)
    return subject, body



def run() -> None:
    now          = datetime.now()
    report_state = _load_report_state()

    today_weekday = now.weekday()
    send_days     = report_state.get("send_days", list(range(7)))

    if today_weekday not in send_days:
        day_name = now.strftime("%A")
        log.info(f"Morning report skipped — {day_name} not in send_days {send_days}")
        _write_system_state("morning_report", "ok")
        return

    last_sent_str = report_state.get("last_sent_at")
    if last_sent_str:
        since = datetime.fromisoformat(last_sent_str)
    else:
        since = now - timedelta(hours=24)

    scrub_cutoff = now - timedelta(days=SCRUB_DAYS)
    if since < scrub_cutoff:
        since = scrub_cutoff
        log.info(f"Coverage window capped at {SCRUB_DAYS} days")

    log.info(f"Morning report — coverage: {since.strftime('%d %b %Y %H:%M')} → now")

    sys_state   = _load_system_state()
    unhealthy   = _get_unhealthy_services(sys_state, since)
    error_lines = _read_errors_since(since)

    subject, body = build_report(since, unhealthy, error_lines)
    ok = send_email(to=ADMIN_EMAIL, subject=subject, body=body)

    if ok:
        report_state["last_sent_at"]     = now.isoformat(timespec="seconds")
        report_state["last_sent_issues"] = len(unhealthy)
        _save_report_state(report_state)
        log.info(f"Morning report sent — {len(unhealthy)} issue(s), {len(error_lines)} error lines")
        _write_system_state("morning_report", "ok")
    else:
        log.error("Failed to send morning report email")
        _write_system_state("morning_report", "error", "Failed to send morning report email")


if __name__ == "__main__":
    run()
