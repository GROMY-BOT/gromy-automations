#!/usr/bin/env python3
"""
log_aggregator.py
MYAPP-SVR v2 - Log Aggregator Daemon

Runs permanently. Tails all service logs and writes every line to master.log
with a [LAYER/SERVICE] prefix. Filters WARN/ERROR lines to errors.log.

Tracks read position per file (inode + offset) in aggregator_state.json so
it picks up exactly where it left off after a restart — no replayed history,
no missed lines.

Run via launchd (KeepAlive=true). Do not run directly in production.
For testing: python3 log_aggregator.py --test
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
import sys
sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
from shared.state_reader import write_system_status as _write_system_state
from logging.handlers import TimedRotatingFileHandler
import logging


BASE_DIR       = os.path.expanduser("~/Automations-v2")
LOG_DIR        = os.path.join(BASE_DIR, "logs")
MASTER_LOG     = os.path.join(LOG_DIR, "master.log")
ERRORS_LOG     = os.path.join(LOG_DIR, "errors.log")
AGG_LOG        = os.path.join(LOG_DIR, "aggregator", "aggregator.log")
STATE_FILE     = os.path.join(LOG_DIR, "aggregator", "aggregator_state.json")

POLL_INTERVAL  = 2
ERROR_KEYWORDS = ("WARNING", "ERROR", "CRITICAL")

WATCH_LOGS = {
    "COLLECTOR/SCHOOL":        os.path.join(LOG_DIR, "collector", "school.log"),
    "COLLECTOR/FAMILY":        os.path.join(LOG_DIR, "collector", "family_events.log"),
    "COLLECTOR/TESCO":         os.path.join(LOG_DIR, "collector", "tesco.log"),
    "COLLECTOR/TRAIN":         os.path.join(LOG_DIR, "collector", "train.log"),
    "COLLECTOR/NAS":           os.path.join(LOG_DIR, "collector", "nas.log"),
    "COLLECTOR/NAS_DSM":       os.path.join(LOG_DIR, "collector", "nas_dsm.log"),
    "COLLECTOR/CALINVITE":     os.path.join(LOG_DIR, "collector", "calendar_invite.log"),
    "COLLECTOR/PHOTOS":        os.path.join(LOG_DIR, "collector", "photos_collector.log"),
    "COLLECTOR/PLEX":          os.path.join(LOG_DIR, "collector", "plex.log"),
    "COLLECTOR/MERAKI":        os.path.join(LOG_DIR, "collector", "meraki.log"),
    "COLLECTOR/F1":            os.path.join(LOG_DIR, "collector", "f1_collector.log"),
    "COLLECTOR/FIXTURE":       os.path.join(LOG_DIR, "collector", "fixture_feed.log"),
    "COLLECTOR/SPOND":         os.path.join(LOG_DIR, "collector", "spond_collector.log"),
    "COLLECTOR/WORK_CAL":      os.path.join(LOG_DIR, "collector", "work_cal_collector.log"),
    "COLLECTOR/PERSONAL_CAL":       os.path.join(LOG_DIR, "collector", "personal_cal_collector.log"),
    "COLLECTOR/PERSONAL_CAL_ADMIN": os.path.join(LOG_DIR, "collector", "personal_cal_collector_admin_personal.log"),
    "COLLECTOR/PERSONAL_CAL_ADULT2":  os.path.join(LOG_DIR, "collector", "personal_cal_collector_adult2.log"),
    "COLLECTOR/PERSONAL_CAL_CHILD1":  os.path.join(LOG_DIR, "collector", "personal_cal_collector_child1.log"),
    "ORCHESTRATOR":            os.path.join(LOG_DIR, "orchestrator", "orchestrator.log"),
    "HANDLER/SYSTEM":          os.path.join(LOG_DIR, "handler", "system_handler.log"),
    "HANDLER/SERVICE_CTRL":    os.path.join(LOG_DIR, "handler", "service_control.log"),
    "HANDLER/TRAIN":           os.path.join(LOG_DIR, "handler", "train_handler.log"),
    "HANDLER/TIMETABLE":       os.path.join(LOG_DIR, "handler", "timetable_handler.log"),
    "HANDLER/TIMETABLE_FMT":   os.path.join(LOG_DIR, "handler", "timetable_format.log"),
    "HANDLER/EVENTS":          os.path.join(LOG_DIR, "handler", "events_handler.log"),
    "HANDLER/CAL":             os.path.join(LOG_DIR, "handler", "cal_handler.log"),
    "HANDLER/TESCO":           os.path.join(LOG_DIR, "handler", "tesco_handler.log"),
    "HANDLER/SPORTS":          os.path.join(LOG_DIR, "handler", "sports_handler.log"),
    "HANDLER/F1":              os.path.join(LOG_DIR, "handler", "f1_handler.log"),
    "HANDLER/F1_BROADCAST":    os.path.join(LOG_DIR, "handler", "f1_broadcast.log"),
    "HANDLER/FIXTURE":         os.path.join(LOG_DIR, "handler", "fixtures_handler.log"),
    "HANDLER/FIXTURE_ALERT":   os.path.join(LOG_DIR, "handler", "fixture_alert.log"),
    "HANDLER/MERAKI":          os.path.join(LOG_DIR, "handler", "meraki_handler.log"),
    "HANDLER/PLEX":            os.path.join(LOG_DIR, "handler", "plex_handler.log"),
    "HANDLER/NAS_DSM":         os.path.join(LOG_DIR, "handler", "nas_dsm.log"),
    "HANDLER/NAS_FAIL":        os.path.join(LOG_DIR, "handler", "nas_failure.log"),
    "HANDLER/MORNING":         os.path.join(LOG_DIR, "handler", "morning_reminder.log"),
    "HANDLER/WEEKLY_SUM":      os.path.join(LOG_DIR, "handler", "weekly_summary.log"),
    "HANDLER/WATCHDOG_ALERT":  os.path.join(LOG_DIR, "handler", "watchdog_alert.log"),
    "HANDLER/FAILURE":         os.path.join(LOG_DIR, "handler", "failure_alert.log"),
    "HANDLER/WEEK":            os.path.join(LOG_DIR, "handler", "week_handler.log"),
    "HANDLER/TODAY":           os.path.join(LOG_DIR, "handler", "today_handler.log"),
    "HANDLER/PICKUP":          os.path.join(LOG_DIR, "handler", "pickup_handler.log"),
    "HANDLER/HOLIDAY":         os.path.join(LOG_DIR, "handler", "holiday_handler.log"),
    "HANDLER/BROADCAST":       os.path.join(LOG_DIR, "handler", "broadcast_base.log"),
    "HANDLER/TEAM_SEL":        os.path.join(LOG_DIR, "handler", "team_selection_alert.log"),
    "DELIVERY/IMESSAGE":       os.path.join(LOG_DIR, "delivery", "imessage_bot.log"),
    "DELIVERY/CALENDAR":       os.path.join(LOG_DIR, "delivery", "calendar_writer.log"),
    "DELIVERY/QUEUE":          os.path.join(LOG_DIR, "delivery", "queue_drain.log"),
    "DELIVERY/EMAIL":          os.path.join(LOG_DIR, "delivery", "email_sender.log"),
    "DELIVERY/EVENTS":         os.path.join(LOG_DIR, "delivery", "event_reminders.log"),
    "DELIVERY/SPORTS":         os.path.join(LOG_DIR, "delivery", "sports_dispatcher.log"),
    "DELIVERY/ANALYTICS":      os.path.join(LOG_DIR, "delivery", "request_analytics.log"),
    "WATCHDOG":                os.path.join(LOG_DIR, "watchdog", "myapp_watchdog.log"),
    "WATCHDOG/BACKUP":         os.path.join(LOG_DIR, "watchdog", "backup_scripts.log"),
    "WATCHDOG/MORNING":        os.path.join(LOG_DIR, "watchdog", "morning_report.log"),
    "WATCHDOG/BROADCAST":      os.path.join(LOG_DIR, "watchdog", "broadcast_runner.log"),
    "WATCHDOG/F1_BROADCAST":   os.path.join(LOG_DIR, "watchdog", "f1_broadcast_runner.log"),
    "CONTROLLER/NAS_DSM":      os.path.join(LOG_DIR, "controller", "nas_dsm.log"),
    "FAN_SCHED/NAS_DSM":       os.path.join(LOG_DIR, "fan_scheduler", "nas_dsm.log"),
    "UI/NAS_DSM":              os.path.join(LOG_DIR, "ui", "nas_dsm.log"),
    "ONLINE_AGENT/CF_SYNC":    os.path.join(LOG_DIR, "online-agent", "cf_sync.log"),
    "ONLINE_AGENT/CT":         os.path.join(LOG_DIR, "online-agent", "ct_runner.log"),
    "SHARED/GEMINI_L4":        os.path.join(LOG_DIR, "shared", "gemini_l4.log"),
    "SHARED/ANNOUNCEMENTS":    os.path.join(LOG_DIR, "shared", "announcements.log"),
    "WEBADMIN":                os.path.join(LOG_DIR, "watchdog", "webadmin.log"),
    "TELEMETRY":               os.path.join(LOG_DIR, "telemetry.log"),
    "ANALYTICS/IMESSAGE":      os.path.join(LOG_DIR, "analytics", "imessage_analytics.log"),
}


def _setup_agg_logger() -> logging.Logger:
    os.makedirs(os.path.dirname(AGG_LOG), exist_ok=True)
    logger = logging.getLogger("aggregator")
    logger.setLevel(logging.DEBUG)
    if logger.handlers:
        return logger
    handler = TimedRotatingFileHandler(
        AGG_LOG, when="midnight", backupCount=30, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter(
        "%(asctime)s  [AGGREGATOR]  %(levelname)-7s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    logger.addHandler(handler)
    logger.propagate = False
    return logger



def _setup_output_loggers():
    os.makedirs(LOG_DIR, exist_ok=True)

    master = logging.getLogger("master")
    master.setLevel(logging.DEBUG)
    if not master.handlers:
        h = TimedRotatingFileHandler(
            MASTER_LOG, when="midnight", backupCount=30, encoding="utf-8"
        )
        h.setFormatter(logging.Formatter("%(message)s"))
        master.addHandler(h)
    master.propagate = False

    errors = logging.getLogger("errors")
    errors.setLevel(logging.DEBUG)
    if not errors.handlers:
        h = TimedRotatingFileHandler(
            ERRORS_LOG, when="midnight", backupCount=30, encoding="utf-8"
        )
        h.setFormatter(logging.Formatter("%(message)s"))
        errors.addHandler(h)
    errors.propagate = False

    return master, errors



def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_state(state: dict) -> None:
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)



def tail_file(label: str, filepath: str, state: dict,
              master_log, errors_log, agg_log) -> None:
    """
    Read any new lines from filepath since last position.
    Write each line to master.log with [label] prefix.
    Write WARN/ERROR lines to errors.log too.
    Update state with new inode + offset.
    """
    if not os.path.exists(filepath):
        return

    try:
        current_inode = os.stat(filepath).st_ino
    except OSError:
        return

    file_state = state.get(filepath, {})
    last_inode  = file_state.get("inode", None)
    last_offset = file_state.get("offset", 0)

    if last_inode is not None and current_inode != last_inode:
        agg_log.info(f"Rotation detected for {label} — resetting offset")
        last_offset = 0

    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            f.seek(last_offset)
            new_lines = f.readlines()
            new_offset = f.tell()
    except OSError as e:
        agg_log.warning(f"Could not read {filepath}: {e}")
        return

    for line in new_lines:
        line = line.rstrip("\n")
        if not line:
            continue

        if f"[{label}]" not in line:
            prefixed = f"{line}  [{label}]"
        else:
            prefixed = line

        master_log.info(prefixed)

        if any(kw in line for kw in ERROR_KEYWORDS):
            errors_log.info(prefixed)

    state[filepath] = {"inode": current_inode, "offset": new_offset}



LAUNCHD_LOG_DIR  = os.path.join(BASE_DIR, "logs", "launchd")
LAUNCHD_MAX_DAYS = 30


def cleanup_launchd_logs(agg_log) -> None:
    """
    Delete launchd log files in logs/launchd/ older than LAUNCHD_MAX_DAYS.
    Launchd writes these directly via StandardOutPath so Python cannot rotate
    them — we clean them up here instead.
    """
    if not os.path.isdir(LAUNCHD_LOG_DIR):
        return
    cutoff = time.time() - (LAUNCHD_MAX_DAYS * 86400)
    deleted = 0
    for fname in os.listdir(LAUNCHD_LOG_DIR):
        fpath = os.path.join(LAUNCHD_LOG_DIR, fname)
        try:
            if os.path.isfile(fpath) and os.path.getmtime(fpath) < cutoff:
                os.remove(fpath)
                deleted += 1
        except OSError as e:
            agg_log.warning(f"Could not remove old launchd log {fname}: {e}")
    if deleted:
        agg_log.info(f"Cleaned up {deleted} launchd log file(s) older than {LAUNCHD_MAX_DAYS} days")



def run(test_mode: bool = False) -> None:
    agg_log = _setup_agg_logger()
    master_log, errors_log = _setup_output_loggers()

    agg_log.info("Log aggregator starting")
    agg_log.info(f"Watching {len(WATCH_LOGS)} log files, polling every {POLL_INTERVAL}s")
    agg_log.info(f"master.log → {MASTER_LOG}")
    agg_log.info(f"errors.log → {ERRORS_LOG}")

    state         = load_state()
    iterations    = 0
    last_cleanup  = None

    while True:
        for label, filepath in WATCH_LOGS.items():
            tail_file(label, filepath, state, master_log, errors_log, agg_log)

        save_state(state)
        _write_system_state("log_aggregator", "ok")
        iterations += 1

        today = datetime.now().date()
        if last_cleanup != today:
            cleanup_launchd_logs(agg_log)
            last_cleanup = today

        if test_mode and iterations >= 3:
            agg_log.info("Test mode — exiting after 3 iterations")
            break

        time.sleep(POLL_INTERVAL)



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MYAPP v2 Log Aggregator")
    parser.add_argument(
        "--test",
        action="store_true",
        help="Run 3 poll iterations then exit (for testing)"
    )
    args = parser.parse_args()
    run(test_mode=args.test)
