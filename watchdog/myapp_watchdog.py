#!/opt/homebrew/bin/python3
"""
MYAPP-SVR v2 — Watchdog
watchdog/myapp_watchdog.py

Data-driven health checks at 07:15, 10:00, 15:00, 19:00.
Sends iMessage directly to Admin (bypasses queue — reliable even if queue_drain fails).

Health check philosophy
───────────────────────
"The script ran" is NOT health.
"The script ran AND produced valid, current, non-empty data" IS health.

Three check types per service:
  system_state  — reads system_state.json; checks status + last_run staleness
  state_file    — reads service's own state file; checks meta.last_updated staleness
  process       — pgrep check for KeepAlive daemons

Error clearing
──────────────
  When a service that was previously alerted recovers cleanly, the watchdog
  sends a recovery message and removes it from watchdog_state.json.
  No duplicate alerts are sent for the same failure.

Multiple failures in same cycle → ONE combined message (format 7631).
Separate cycles → separate messages.

Remote restart (--mode restart --service NAME)
──────────────────────────────────────────────
  Called by AdminHandler when Admin sends "restart {service_name}".
  plist-managed: launchctl unload → load
  command-triggered: subprocess.run with mode flag
  Replies to Admin with result.

Modes
─────
  --mode check    Run health checks (default; used by plist)
  --mode restart  --service NAME  Restart a named service
  --mode status   Print watchdog_state.json and exit

Plists
──────
  com.myapp.v2.watchdog.plist  — 07:15, 10:00, 15:00, 19:00 daily
  Install at Step 8 — do NOT load before shadow run
"""

import argparse
import fcntl
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger
from shared.imessage_send import send_imessage as _shared_send_imessage
from shared.state_reader import write_system_status

log = get_logger("myapp_watchdog", "watchdog")

SYSTEM_STATE_PATH  = BASE / "state" / "system_state.json"
WATCHDOG_STATE_PATH = BASE / "state" / "watchdog_state.json"
ERRORS_LOG         = BASE / "logs"  / "errors.log"
LAUNCHAGENTS       = Path.home() / "Library" / "LaunchAgents"
BACKUP_SENTINEL    = BASE / "state" / ".backup_ok"

ADMIN_IDENTITY = "admin@example.com"


SERVICE_REGISTRY = {
    "school_collector": {
        "check":           "system_state",
        "staleness_hours": 25,
        "plist":           "com.myapp.v2.collector.school",
        "restart":         "plist",
    },
    "family_events_collector": {
        "check":           "system_state",
        "staleness_hours": 2,
        "plist":           "com.myapp.v2.collector.familyevents.sync",
        "restart":         "plist",
    },
    "nas_monitor": {
        "check":           "system_state",
        "staleness_hours": 2,
        "quiet_window":    {"start": 22, "end": 7},
        "plist":           "com.myapp.v2.collector.nas.hourly",
        "restart":         "plist",
    },
    "work_cal_collector": {
        "check":           "system_state",
        "staleness_hours": 24,
        "plist":           "com.myapp.v2.collector.grantworkcal",
        "restart":         "plist",
    },
    "personal_cal_collector_adult2": {
        "check":           "system_state",
        "staleness_hours": 24,
        "plist":           "com.myapp.v2.collector.adult2cal",
        "restart":         "plist",
    },
    "personal_cal_collector_admin_personal": {
        "check":           "system_state",
        "staleness_hours": 24,
        "plist":           "com.myapp.v2.collector.grantpersonalcal",
        "restart":         "plist",
    },
    "personal_cal_collector_child1": {
        "check":           "system_state",
        "staleness_hours": 24,
        "plist":           "com.myapp.v2.collector.madipersonalcal",
        "restart":         "plist",
    },
    "train_collector": {
        "check":           "system_state",
        "staleness_hours": 25,
        "plist":           None,
        "restart":         "command",
        "restart_cmd":     [sys.executable,
                            str(BASE / "collectors" / "train_collector.py"),
                            "--mode", "seed"],
    },
    "spond_collector": {
        "check":           "system_state",
        "staleness_hours": 24,
        "plist":           "com.myapp.v2.spondcollector",
        "restart":         "plist",
    },
    "putio_collector": {
        "check":           "system_state",
        "staleness_hours": 6,
        "quiet_window":    {"start": 22, "end": 7},
        "plist":           "com.myapp.v2.putiocollector",
        "restart":         "plist",
    },
    "plex_collector": {
        "check":           "system_state",
        "staleness_hours": None,
        "skip_status":     False,
        "plist":           None,
        "restart":         "command",
        "restart_cmd":     [sys.executable,
                            str(BASE / "collectors" / "plex_collector.py"),
                            "--mode", "scan"],
    },
    "tesco_collector": {
        "check":           "state_file",
        "state_file":      "tesco_state.json",
        "staleness_hours": 25,
        "plist":           "com.myapp.v2.collector.tesco",
        "restart":         "plist",
    },
    "nas_dsm_collector": {
        "check":           "state_file",
        "state_file":      "nas_dsm_state.json",
        "staleness_hours": 1,
        "plist":           "com.myapp.v2.collector.nas.dsm",
        "restart":         "plist",
    },
    "imessage_bot": {
        "check":           "process",
        "process_name":    "imessage_bot.py",
        "plist":           "com.myapp.v2.imessagebot",
        "restart":         "plist",
    },
    "queue_drain": {
        "check":           "process",
        "process_name":    "queue_drain.py",
        "plist":           "com.myapp.v2.queuedrain",
        "restart":         "plist",
    },
    "log_aggregator": {
        "check":           "process",
        "process_name":    "log_aggregator.py",
        "plist":           "com.myapp.v2.logaggregator",
        "restart":         "plist",
    },
    "backup_scripts": {
        "check":           "backup_sentinel",
        "staleness_hours": 25,
        "plist":           None,
        "restart":         None,
    },
}



def send_imessage(handle: str, message: str) -> bool:
    """Delegate to shared/imessage_send.py (argument-passing, not interpolation).
    SEC-003 fix 2026-10-28: replaced private interpolated implementation."""
    return _shared_send_imessage(handle, message, log=log)



def _load_system_state() -> dict:
    if not SYSTEM_STATE_PATH.exists():
        return {"services": {}}
    try:
        with open(SYSTEM_STATE_PATH) as f:
            return json.load(f)
    except Exception as e:
        log.error(f"Failed to read system_state.json: {e}")
        return {"services": {}}



def _load_watchdog_state() -> dict:
    if not WATCHDOG_STATE_PATH.exists():
        return {"alerted_services": {}, "last_run": None}
    try:
        with open(WATCHDOG_STATE_PATH) as f:
            return json.load(f)
    except Exception:
        return {"alerted_services": {}, "last_run": None}


def _save_watchdog_state(state: dict) -> None:
    WATCHDOG_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(WATCHDOG_STATE_PATH, "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            json.dump(state, f, indent=2)
            fcntl.flock(f, fcntl.LOCK_UN)
    except Exception as e:
        log.error(f"Failed to save watchdog state: {e}")



def _effective_age_hours(last_dt: datetime, now: datetime, quiet_start_h: int, quiet_end_h: int) -> float:
    """
    Age in hours between last_dt and now, with quiet-window periods subtracted.
    quiet_start_h > quiet_end_h means the window crosses midnight (e.g. 22 → 7).
    """
    total_secs = (now - last_dt).total_seconds()
    if total_secs <= 0:
        return 0.0

    quiet_secs = 0.0
    day = last_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= now:
        if quiet_start_h > quiet_end_h:
            w_start = day.replace(hour=quiet_start_h, minute=0, second=0, microsecond=0)
            w_end   = (day + timedelta(days=1)).replace(hour=quiet_end_h, minute=0, second=0, microsecond=0)
        else:
            w_start = day.replace(hour=quiet_start_h, minute=0, second=0, microsecond=0)
            w_end   = day.replace(hour=quiet_end_h,   minute=0, second=0, microsecond=0)
        overlap_s = max(w_start, last_dt)
        overlap_e = min(w_end, now)
        if overlap_e > overlap_s:
            quiet_secs += (overlap_e - overlap_s).total_seconds()
        day += timedelta(days=1)

    return max(total_secs - quiet_secs, 0) / 3600



def _check_system_state_service(name: str, cfg: dict, sys_state: dict) -> str | None:
    """Returns failure description or None if healthy."""
    entry = sys_state.get("services", {}).get(name)

    if entry is None:
        return f"no data in system_state.json (never run?)"

    status = entry.get("status", "ok")
    if status == "error" and not cfg.get("skip_status"):
        error = entry.get("last_error") or "unknown error"
        return f"status=error — {error}"

    staleness_hours = cfg.get("staleness_hours")
    if staleness_hours is None:
        return None

    last_run = entry.get("last_run")
    if not last_run:
        return "no last_run timestamp"

    try:
        last_dt = datetime.fromisoformat(last_run.replace("Z", "+00:00"))
        if last_dt.tzinfo is not None:
            last_dt = last_dt.replace(tzinfo=None)
        qw = cfg.get("quiet_window")
        if qw:
            age_hours = _effective_age_hours(last_dt, datetime.now(), qw["start"], qw["end"])
        else:
            age_hours = (datetime.now() - last_dt).total_seconds() / 3600
        if age_hours > staleness_hours:
            return f"stale — last run {age_hours:.1f}h ago (threshold {staleness_hours}h)"
    except Exception as e:
        return f"could not parse last_run: {e}"

    return None


def _check_state_file_service(name: str, cfg: dict) -> str | None:
    """Check a service's own state file for staleness."""
    state_file = BASE / "state" / cfg["state_file"]
    if not state_file.exists():
        return f"{cfg['state_file']} not found (never run?)"

    try:
        with open(state_file) as f:
            data = json.load(f)
        last_updated = (
            data.get("meta", {}).get("last_updated")
            or data.get("last_updated")
        )
        if not last_updated:
            return "no last_updated in state file"

        last_dt = datetime.fromisoformat(last_updated.replace("Z", ""))
        if last_dt.tzinfo is not None:
            last_dt = last_dt.replace(tzinfo=None)
        qw = cfg.get("quiet_window")
        if qw:
            age_hours = _effective_age_hours(last_dt, datetime.now(), qw["start"], qw["end"])
        else:
            age_hours = (datetime.now() - last_dt).total_seconds() / 3600
        staleness = cfg.get("staleness_hours", 25)
        if age_hours > staleness:
            return f"stale — last updated {age_hours:.1f}h ago (threshold {staleness}h)"
        status = data.get("meta", {}).get("status", "ok")
        if status == "error":
            error = data.get("meta", {}).get("error", "unknown")
            return f"status=error — {error}"
    except Exception as e:
        return f"failed to read state file: {e}"

    return None


def _check_process(name: str, cfg: dict) -> str | None:
    """Check if a KeepAlive process is running."""
    process_name = cfg.get("process_name", name)
    result = subprocess.run(
        ["pgrep", "-f", process_name],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        return f"process not running ({process_name})"
    return None


def _check_launchd_exit(plist_label: str) -> str | None:
    """Return failure description if launchd reports non-zero LastExitStatus, else None."""
    try:
        result = subprocess.run(
            ["launchctl", "list", plist_label],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            return None
        for line in result.stdout.splitlines():
            line = line.strip()
            if line.startswith('"LastExitStatus"'):
                val = line.split("=", 1)[-1].strip().rstrip(";").strip()
                try:
                    code = int(val)
                    if code != 0:
                        if code == 15:
                            return None
                        return f"launchd exit code {code} (last run failed)"
                except ValueError:
                    pass
        return None
    except Exception as ex:
        return None


def _check_backup_sentinel(cfg: dict) -> str | None:
    """REC-06: Check mtime of .backup_ok sentinel written by backup_scripts.py.
    Returns failure description if sentinel is absent or older than staleness_hours."""
    staleness_hours = cfg.get("staleness_hours", 25)
    if not BACKUP_SENTINEL.exists():
        return (
            f"{BACKUP_SENTINEL.name} not found "
            "\N{EM DASH} backup has never completed successfully"
        )
    try:
        mtime  = datetime.fromtimestamp(BACKUP_SENTINEL.stat().st_mtime)
        age_h  = (datetime.now() - mtime).total_seconds() / 3600
        if age_h > staleness_hours:
            last_ok = mtime.strftime("%a %d %b %H:%M")
            return (
                f"no successful backup in {age_h:.1f}h "
                f"(last: {last_ok}, threshold: {staleness_hours}h)"
            )
    except Exception as exc:
        return f"could not read sentinel mtime: {exc}"
    return None


def check_all_services() -> dict[str, str]:
    """
    Run all health checks. Returns {service_name: failure_description}.
    Empty dict = all healthy.
    """
    sys_state = _load_system_state()
    failures  = {}

    for name, cfg in SERVICE_REGISTRY.items():
        check_type = cfg.get("check")
        failure    = None

        try:
            if check_type == "system_state":
                failure = _check_system_state_service(name, cfg, sys_state)
            elif check_type == "state_file":
                failure = _check_state_file_service(name, cfg)
            elif check_type == "process":
                failure = _check_process(name, cfg)
            elif check_type == "backup_sentinel":
                failure = _check_backup_sentinel(cfg)
            plist_label = cfg.get("plist")
            if plist_label and not failure:
                failure = _check_launchd_exit(plist_label)
        except Exception as e:
            failure = f"watchdog check error: {e}"
            log.error(f"Error checking {name}: {e}", exc_info=True)

        if failure:
            failures[name] = failure
            log.warning(f"UNHEALTHY: {name} — {failure}")
        else:
            log.debug(f"OK: {name}")

    return failures



def _build_recovery(recovered: list[str]) -> str:
    """Build recovery notification message."""
    lines = ["✅ MYAPP — Services Recovered", ""]
    for name in recovered:
        lines.append(f"✅ {name}")
    return "\n".join(lines)


def _build_alert(failures: dict[str, str]) -> str:
    """Build format 7631 combined watchdog alert message."""
    now  = datetime.now().strftime("%H:%M")
    lines = [f"⚠️ MYAPP Watchdog — {now}"]
    lines.append("")
    for name, reason in sorted(failures.items()):
        lines.append(f"🛑 {name}")
        lines.append(f"   {reason}")
    return "\n".join(lines)



def run_checks() -> None:
    log.info("=== Watchdog check cycle ===")
    now = datetime.now().isoformat(timespec="seconds")

    failures      = check_all_services()
    watchdog_state = _load_watchdog_state()
    alerted       = watchdog_state.get("alerted_services", {})

    new_failures = {k: v for k, v in failures.items() if k not in alerted}

    recovered = [k for k in alerted if k not in failures]

    if new_failures:
        msg = _build_alert(new_failures)
        ok  = send_imessage(ADMIN_IDENTITY, msg)
        if ok:
            for name, reason in new_failures.items():
                alerted[name] = {"alerted_at": now, "error": reason}
            log.info(f"Alert sent: {list(new_failures.keys())}")
        else:
            log.error("Failed to send watchdog alert")

    if recovered:
        msg = _build_recovery(recovered)
        ok  = send_imessage(ADMIN_IDENTITY, msg)
        if ok:
            for name in recovered:
                del alerted[name]
            log.info(f"Recovery sent: {recovered}")

    watchdog_state["alerted_services"] = alerted
    watchdog_state["last_run"]         = now
    watchdog_state["last_failure_count"] = len(failures)
    _save_watchdog_state(watchdog_state)

    if not failures:
        log.info("All services healthy")
    else:
        log.info(
            f"Check complete — {len(failures)} failure(s), "
            f"{len(new_failures)} new, {len(recovered)} recovered"
        )



def restart_service(service_name: str) -> str:
    """
    Restart a named service. Returns a reply string for Admin.
    Called by AdminHandler via: python3 myapp_watchdog.py --mode restart --service NAME
    """
    cfg = SERVICE_REGISTRY.get(service_name)
    if cfg is None:
        return f"⚠️ Unknown service: {service_name}"

    restart_type = cfg.get("restart")

    if restart_type == "plist":
        plist_label = cfg.get("plist")
        if not plist_label:
            return f"⚠️ No plist configured for {service_name}"
        plist_path = LAUNCHAGENTS / f"{plist_label}.plist"
        if not plist_path.exists():
            return f"⚠️ Plist not found: {plist_path.name}"
        try:
            subprocess.run(
                ["launchctl", "unload", str(plist_path)],
                capture_output=True, timeout=10
            )
            time.sleep(2)
            result = subprocess.run(
                ["launchctl", "load", str(plist_path)],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                log.info(f"Restarted {service_name} via plist")
                return f"✅ {service_name} restarted via launchctl"
            else:
                err = result.stderr.strip()
                log.error(f"Restart failed for {service_name}: {err}")
                return f"❌ Restart failed for {service_name}: {err}"
        except Exception as e:
            return f"❌ Restart error for {service_name}: {e}"

    elif restart_type == "command":
        cmd = cfg.get("restart_cmd")
        if not cmd:
            return f"⚠️ No restart command configured for {service_name}"
        try:
            result = subprocess.Popen(cmd)
            log.info(f"Launched {service_name} (pid={result.pid})")
            return f"✅ {service_name} launched (pid={result.pid})"
        except Exception as e:
            return f"❌ Failed to launch {service_name}: {e}"

    return f"⚠️ {service_name} does not support remote restart"



def main() -> None:
    parser = argparse.ArgumentParser(description="MYAPP watchdog")
    parser.add_argument(
        "--mode",
        choices=["check", "restart", "status"],
        default="check",
    )
    parser.add_argument("--service", help="Service name (for --mode restart)")
    args = parser.parse_args()

    if args.mode == "check":
        run_checks()
        write_system_status("myapp_watchdog", "ok")

    elif args.mode == "restart":
        if not args.service:
            print("--service NAME required for restart mode")
            sys.exit(1)
        reply = restart_service(args.service)
        print(reply)
        send_imessage(ADMIN_IDENTITY, reply)

    elif args.mode == "status":
        state = _load_watchdog_state()
        print(json.dumps(state, indent=2))


if __name__ == "__main__":
    main()
