
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

try:
    from .handler_base import HandlerBase
except ImportError:
    class HandlerBase:
        def resolve_sender(self, identity):
            return None

        def error_response(self):
            return "⚠️ Something went wrong"

try:
    from shared.myapp_logger import get_logger
    log = get_logger("service_control", "handler")
except Exception:
    import logging
    log = logging.getLogger("service_control")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import shared.queue_sqlite as queue_sqlite
HOME = Path.home()
LAUNCH_AGENTS = HOME / "Library" / "LaunchAgents"
STATE_DIR = ROOT / "state"
COOLDOWN_PATH = STATE_DIR / "service_control_last.json"
COOLDOWN_SECS = 15
LAUNCHCTL, KILL, PGREP = "/bin/launchctl", "/bin/kill", "/usr/bin/pgrep"
PKILL = "/usr/bin/pkill"
TC_JOB_PATTERN = "transcriber.run_job"
TC_SHARE = "/Volumes/CloudDrive"
TC_PYTHON = str(HOME / "Automations-v2" / "transcriber" / "venv" / "bin" / "python")

RUNNERS = {
    "venv_python": str(ROOT / "collectors" / "venv" / "bin" / "python3"),
    "homebrew_python": "/opt/homebrew/bin/python3",
    "node": "/opt/homebrew/bin/node",
}


@dataclass(frozen=True)
class Service:
    code: str
    name: str
    label: Optional[str]
    script: str
    runner: str
    base: int
    keepalive: bool = False
    proposed: bool = False
    daemon: bool = False


SERVICES = [
    Service("SC", "School Collector", "com.myapp.v2.collector.school", "collectors/school_collector.py", "venv_python", 9500),
    Service("SP", "Spond Collector", "com.myapp.v2.spondcollector", "collectors/spond_collector.py", "venv_python", 9520),
    Service("TS", "Tesco Scraper", "com.myapp.v2.collector.tesco", "collectors/tesco_scraper.mjs", "node", 9540),
    Service("FE", "Family Events Collector", "com.myapp.v2.collector.familyevents.sync", "collectors/family_events_collector.py", "venv_python", 9560),
    Service("WC", "Work Calendar Collector", "com.myapp.v2.collector.grantworkcal", "collectors/work_cal_collector.py", "venv_python", 9580),
    Service("CR", "Adult2 Calendar Collector", "com.myapp.v2.collector.adult2cal", "collectors/personal_cal_collector.py", "venv_python", 9600),
    Service("CG", "Admin Calendar Collector", "com.myapp.v2.collector.grantpersonalcal", "collectors/personal_cal_collector.py", "venv_python", 9620),
    Service("CM", "Child1 Calendar Collector",  "com.myapp.v2.collector.madipersonalcal",  "collectors/personal_cal_collector.py", "venv_python", 9630),
    Service("TR", "Train Collector", "com.myapp.v2.collector.train", "collectors/train_collector.py", "venv_python", 9640),
    Service("NM", "NAS Monitor", "com.myapp.v2.collector.nas.hourly", "collectors/nas_monitor.py", "venv_python", 9660),
    Service("PI", "Put.io Collector", "com.myapp.v2.putiocollector", "collectors/putio_collector.py", "homebrew_python", 9680),
    Service("PX", "Plex Collector", None, "collectors/plex_collector.py", "homebrew_python", 9700),
    Service("IB", "iMessage Bot", "com.myapp.v2.imessagebot", "delivery/imessage_bot.py", "homebrew_python", 9720, keepalive=True),
    Service("QD", "Queue Drain", "com.myapp.v2.queuedrain", "delivery/queue_drain.py", "homebrew_python", 9740, keepalive=True),
    Service("LA", "Log Aggregator", "com.myapp.v2.logaggregator", "watchdog/log_aggregator.py", "homebrew_python", 9760, keepalive=True),
    Service("WD", "Watchdog", "com.myapp.v2.watchdog", "watchdog/myapp_watchdog.py", "homebrew_python", 9780),
    Service("MR", "Morning Report", "com.myapp.v2.morningreport", "watchdog/morning_report.py", "homebrew_python", 9800),
    Service("CW", "Calendar Writer", "com.myapp.v2.calendarwriter", "delivery/calendar_writer.py", "venv_python", 9820, proposed=True),
    Service("ER", "Event Reminders", "com.myapp.v2.eventreminders", "delivery/event_reminder_dispatcher.py", "venv_python", 9840, proposed=True),
    Service("WA", "Web Console", "com.myapp.v2.webadmin2", "webadmin2/app.py", "homebrew_python", 9860, keepalive=True, proposed=True),
    Service("F1", "F1 Collector",       "com.myapp.v2.collector.f1",          "collectors/f1_collector.py",         "homebrew_python", 9880),
    Service("NC", "NAS DSM Collector", "com.myapp.v2.collector.nas.dsm",         "collectors/nas_dsm_collector.py",    "homebrew_python", 9910),
    Service("SD", "Sports Dispatcher",  "com.myapp.v2.sportsdispatcher",      "delivery/sports_dispatcher.py",      "homebrew_python", 9920),
    Service("PH", "Photos Collector",   "com.myapp.v2.collector.photos",      "collectors/photos_collector.py",     "homebrew_python", 9940),
    Service("FM", "File Mover",        "com.myapp.v2.filemover",             "collectors/file_mover.py",          "homebrew_python", 9950),
    Service("OA", "Online Agent",       "com.myapp.v2.online_agent.sync.day", "online-agent/sync/cf_sync.py",       "homebrew_python", 9960),
    Service("CT", "Console Tunnel",     None,                                 "online-agent/tunnel/ct_runner.py",   "homebrew_python", 9980),
    Service("CC", "CMDB Compiler",      "com.myapp.v2.cmdb.compiler",         "cmdb/compiler.py",                   "homebrew_python", 9990),
    Service("BD", "Backup Daily",       "com.myapp.v2.backup.daily",          "watchdog/backup_scripts.py",         "homebrew_python", 9970),
    Service("TL", "Telemetry Server",   "com.myapp.v2.telemetry",             "telemetry/telemetry_server.py",      "homebrew_python", 9900, keepalive=True, daemon=True),
    Service("TC", "Meeting Transcriber", "com.myapp.v2.transcriber", "transcriber/app.py", "homebrew_python", 9890, keepalive=True),
]
BY_CODE = {s.code: s for s in SERVICES}

REFUSED = {
    ("k", "IB"): "🛑 Denied. Killing the iMessage Bot would leave the system unable to hear you. Use rIB to restart it.",
    ("k", "BD"): "🛑 Denied. Killing a running backup leaves a partial directory on the NAS. Use xBD to restart it.",
    ("x", "IB"): "❌ xIB is not allowed for iMessage Bot (it runs all the time). Use rIB.",
    ("x", "QD"): "❌ xQD is not allowed for Queue Drain (it runs all the time). Use rQD.",
    ("x", "LA"): "❌ xLA is not allowed for Log Aggregator (it runs all the time). Use rLA.",
    ("x", "WA"): "❌ xWA is not allowed for Web Console (it runs all the time). Use rWA.",
    ("x", "TL"): "❌ xTL is not allowed for Telemetry Server (it runs all the time). Use rTL.",
}
KILLABLE = {s.code: s for s in SERVICES if ("k", s.code) not in REFUSED}
FORCE_RUNNABLE = {s.code: s for s in SERVICES if ("x", s.code) not in REFUSED}

BARE, KILLED, NOT_RUNNING, RESTARTED, FORCE_RUN, DENIED = 0, 1, 2, 3, 4, 5
FMT_UNKNOWN, FMT_CODES = 9001, 9002

_CMD = re.compile(r"\s*([krx])([a-z]{2})\s*", re.I)
_BARE = re.compile(r"\s*([a-z]{2})\s*", re.I)


def parse_command(text: str):
    """'kSC' / 'xsc' -> ('k', 'SC').  Anything else -> None.  (Three letters exactly: the code is two.)"""
    m = _CMD.fullmatch(text or "")
    return (m.group(1).lower(), m.group(2).upper()) if m else None


_FAILED_PREFIXES = ("⚠️", "⛔", "⏳", "❓", "❌", "🛑")


def reply_ok(text: str) -> bool:
    """True unless the reply is a refusal, a warning or a wait-a-moment (used by the web console to colour its message)."""
    return not str(text).startswith(_FAILED_PREFIXES)


def classify_live(svc: "Service", entry) -> dict:
    """One service's live state from its launchd entry: None (job not loaded) or (pid or None, last exit status text).
    running = a process exists.  idle = loaded and waiting for its next run.  down = should always run but has no process.
    failed = its last run ended with an error or was killed.  notloaded = launchd does not have the job."""
    if entry is None:
        return {"state": "notloaded", "pid": None, "exit": None, "text": "not loaded"}
    pid, status = entry
    try:
        code = int(status)
    except (TypeError, ValueError):
        code = 0
    if pid is not None:
        return {"state": "running", "pid": pid, "exit": None, "text": "running"}
    if svc.keepalive:
        return {"state": "down", "pid": None, "exit": code, "text": "DOWN"}
    if code == 0:
        return {"state": "idle", "pid": None, "exit": 0, "text": "idle"}
    return {"state": "failed", "pid": None, "exit": code,
            "text": f"killed ({-code})" if code < 0 else f"exit {code}"}


def parse_bare(text: str):
    m = _BARE.fullmatch(text or "")
    return m.group(1).upper() if m and m.group(1).upper() in BY_CODE else None



def _real_run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as ex:
        return 1, "", str(ex)


def _real_spawn(cmd):
    subprocess.Popen(cmd, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _queue_ready(now: float) -> int:
    """How many queued messages are due to send right now (pending and send_after passed)."""
    try:
        return queue_sqlite.ready_count()
    except Exception:
        return 0


class ServiceControl:
    def __init__(self, run: Callable = _real_run, spawn: Callable = _real_spawn, clock: Callable = time.time,
                 uid: Optional[int] = None, queue_ready: Callable = _queue_ready, cooldown_path: Path = COOLDOWN_PATH,
                 plist_exists: Callable = lambda p: Path(p).exists(), delay_secs: int = 3):
        self.run, self.spawn, self.clock = run, spawn, clock
        self.uid = os.getuid() if uid is None else uid
        self.queue_ready, self.cooldown_path, self.plist_exists, self.delay = queue_ready, cooldown_path, plist_exists, delay_secs
        self.last_format_id: Optional[int] = None

    def _fmt(self, svc: Optional[Service], offset: int, fixed: Optional[int] = None) -> int:
        self.last_format_id = fixed if fixed is not None else svc.base + offset
        return self.last_format_id

    def plist(self, svc: Service) -> Optional[str]:
        if not svc.label:
            return None
        if svc.daemon:
            return f"/Library/LaunchDaemons/{svc.label}.plist"
        return str(LAUNCH_AGENTS / f"{svc.label}.plist")

    def pid_of(self, svc: Service) -> Optional[int]:
        if svc.label:
            if svc.daemon:
                rc, out, _ = self.run([LAUNCHCTL, "print", f"system/{svc.label}"])
                if rc != 0:
                    return None
                for line in out.splitlines():
                    s = line.strip()
                    if s.startswith("pid ="):
                        val = s.split("=", 1)[1].strip()
                        return int(val) if val.isdigit() else None
                return None
            rc, out, _ = self.run([LAUNCHCTL, "list"])
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 3 and parts[-1] == svc.label:
                    return int(parts[0]) if parts[0].isdigit() else None
            return None
        rc, out, _ = self.run([PGREP, "-f", svc.script])
        pids = [int(p) for p in out.split() if p.isdigit() and int(p) != os.getpid()]
        return pids[0] if pids else None

    def _load_recent(self) -> dict:
        try:
            return json.loads(self.cooldown_path.read_text())
        except (OSError, ValueError):
            return {}

    def _recent(self, action: str, code: str) -> bool:
        return self.clock() - float(self._load_recent().get(f"{action}{code}", 0)) < COOLDOWN_SECS

    def _mark(self, action: str, code: str) -> None:
        data = self._load_recent()
        now = self.clock()
        data[f"{action}{code}"] = now
        data = {k: v for k, v in data.items() if now - float(v) < 3600}
        try:
            self.cooldown_path.parent.mkdir(parents=True, exist_ok=True)
            self.cooldown_path.write_text(json.dumps(data))
        except OSError:
            pass

    def _refused(self, action: str, code: str) -> str:
        """The reply for an action that does not exist for this service.  Text only: nothing is run, looked up or read."""
        text = REFUSED.get((action, code))
        if text is None:
            return self.unknown(code)
        self._fmt(BY_CODE[code], DENIED if action == "k" else FORCE_RUN)
        return text

    def _queue_guard(self, svc: Service) -> Optional[str]:
        if svc.code != "QD":
            return None
        n = self.queue_ready(self.clock())
        if n:
            return (f"⛔ Queue Drain has {n} message{'s' if n != 1 else ''} ready to send. Stopping it now would send "
                    f"{'them' if n != 1 else 'it'} twice. Try again in a minute.")
        return None

    def unknown(self, code: str) -> str:
        self._fmt(None, 0, FMT_UNKNOWN)
        return f"❓ Unknown service code {code}. Send admin for the list."

    def codes_text(self) -> str:
        self._fmt(None, 0, FMT_CODES)
        lines = ["🔧 Service codes"] + [f"{s.code}  {s.name}" + (" (always on)" if s.keepalive else "") for s in SERVICES]
        lines.append("k kill · r restart · x force run, for example kSC")
        return "\n".join(lines)

    def tools_text(self) -> str:
        sep = "\u2500" * 12
        return (
            "\U0001f6e0\ufe0f  Tools \u2014 Commands\n"
            + sep + "\n"
            "\n"
            "IB  iMessage Bot\n"
            "OA  Online Agent\n"
            "CT  Console Tunnel\n"
            "\n"
            "AW  Caffeinate\n"
            "BD  Backup Daily\n"
            "\n"
            "PX  Plex Scan\n"
            "FM  File Mover\n"
            "NM  NAS Monitor\n"
            "\n"
            "TC  Transcriber\n"
            "\n"
            "PI  Put.io Collector\n"
            "PH  Photos Collector\n"
            "\n"
            + sep + "\n"
            "k kill \u00b7 r restart \u00b7 x force run"
        )

    def prompt(self, code: str) -> str:
        svc = BY_CODE.get(code)
        if not svc:
            return self.unknown(code)
        self._fmt(svc, BARE)
        lines = [f"🔧 {svc.name} ({code})"]
        for act, words in (("k", "kill"), ("r", "restart"), ("x", "force run now")):
            lines.append(f"{act}{code} {words}" if (act, code) not in REFUSED else
                         f"{act}{code} is not allowed" + (" (use rIB)" if (act, code) == ("k", "IB") else
                                                          " (it runs all the time)" if act == "x" else ""))
        return "\n".join(lines)

    def _kill_transcriber(self, svc: Service) -> str:
        """kTC. Unload first so launchd cannot bring the service back, then make sure the process is gone, then clear any
        job process (they are separate processes and would otherwise carry on using memory). Order matters: the web
        service must be gone before its jobs are killed, or the worker would record a killed job as failed."""
        plist = self.plist(svc)
        pid = self.pid_of(svc)
        if plist and self.plist_exists(plist):
            self.run([LAUNCHCTL, "unload", plist])
        if pid is not None:
            rc, _, err = self.run([KILL, "-9", str(pid)])
            if rc != 0 and self.pid_of(svc) is not None:
                return f"⚠️ Could not stop {svc.name} (PID {pid}): {err.strip()[:80] or 'kill failed'}"
        self.run([PKILL, "-9", "-f", TC_JOB_PATTERN])
        if pid is None:
            self._fmt(svc, NOT_RUNNING)
            return f"⚪ {svc.name} was not running. Job processes cleared and the service is unloaded."
        self._fmt(svc, KILLED)
        log.warning(f"kTC: stopped {svc.name} PID {pid} and unloaded it")
        return (f"💀 {svc.name} stopped (PID {pid}).\nIt stays stopped until you send rTC.\n"
                f"A job in progress resumes from its last saved stage.")

    def _restart_transcriber(self, svc: Service) -> str:
        """rTC. Same order as kTC (unload, stop service, clear jobs), then load again. A job that was running is picked up
        from its last saved stage by the service on start."""
        plist = self.plist(svc)
        if not plist or not self.plist_exists(plist):
            return f"⚠️ {svc.name}: no plist at {plist}"
        pid = self.pid_of(svc)
        self.run([LAUNCHCTL, "unload", plist])
        if pid is not None:
            self.run([KILL, "-9", str(pid)])
        self.run([PKILL, "-9", "-f", TC_JOB_PATTERN])
        time.sleep(1)
        rc, _, err = self.run([LAUNCHCTL, "load", plist])
        if rc != 0:
            return f"⚠️ {svc.name} did not reload: {err.strip()[:80] or 'launchctl load failed'}"
        self._fmt(svc, RESTARTED)
        log.warning("rTC: restarted Meeting Transcriber")
        return f"🔄 {svc.name} restarted.\nA job in progress resumes from its last saved stage."

    def _scan_transcriber_folder(self, svc: Service) -> str:
        """xTC. Not a restart: runs transcriber.sweep --force as a detached process so the reply is immediate even if a large file
        has to be copied. The sweep itself verifies copies, moves originals to Audio/_processed and queues the jobs; the usual
        'ready for your review' ping follows once a transcript is ready."""
        if not os.path.ismount(TC_SHARE):
            self._fmt(svc, NOT_RUNNING)
            return "⚠️ Audio folder not scanned: the OneDrive share is not mounted on the mini."
        v2 = str(ROOT)
        cmd = (f"cd {v2} && PYTHONPATH={v2} {TC_PYTHON} -B -m transcriber.sweep --force "
               f">> {v2}/logs/transcriber/sweep.log 2>&1")
        self.spawn(["/bin/sh", "-c", cmd])
        self._fmt(svc, FORCE_RUN)
        log.warning("xTC: forced scan of the transcriber Audio folder started")
        return ("🔎 Scanning the Audio folder now.\nNew recordings are copied and queued, then you get a ping when each "
                "transcript is ready. Files changed in the last 3 minutes are left for the next scan.")

    def kill(self, code: str) -> str:
        svc = KILLABLE.get(code)
        if svc is None:
            return self._refused("k", code)
        if self._recent("k", code):
            return f"⏳ k{code} was just run. Give it a moment."
        guard = self._queue_guard(svc)
        if guard:
            return guard
        self._mark("k", code)
        if svc.code == "TC":
            return self._kill_transcriber(svc)
        pid = self.pid_of(svc)
        if pid is None:
            self._fmt(svc, NOT_RUNNING)
            return f"⚪ {svc.name} is not running"
        sig = "-15" if code == "CT" else "-9"
        rc, _, err = self.run([KILL, sig, str(pid)])
        if rc != 0:
            return f"⚠️ Could not kill {svc.name} (PID {pid}): {err.strip()[:80] or 'kill failed'}"
        self._fmt(svc, KILLED)
        log.warning(f"k{code}: killed {svc.name} PID {pid}")
        return f"💀 {svc.name} killed (PID {pid})" + ("\nlaunchd will start it again." if svc.keepalive else "")

    def restart(self, code: str) -> str:
        svc = BY_CODE.get(code)
        if not svc:
            return self.unknown(code)
        if self._recent("r", code):
            return f"⏳ r{code} was just run. Give it a moment."
        if svc.code == "IB":
            self._mark("r", code)
            self.spawn(["/bin/sh", "-c", f"sleep {self.delay}; {LAUNCHCTL} kickstart -k gui/{self.uid}/{svc.label}"])
            self._fmt(svc, RESTARTED)
            log.warning("rIB: bot restart scheduled")
            return f"🔄 {svc.name} restarting. Back in about 10 seconds."
        guard = self._queue_guard(svc)
        if guard:
            return guard
        self._mark("r", code)
        if svc.code == "TC":
            return self._restart_transcriber(svc)
        pid = self.pid_of(svc)
        if pid is not None:
            self.run([KILL, "-9", str(pid)])
        plist = self.plist(svc)
        if plist is None:
            self._fmt(svc, RESTARTED)
            return f"🔄 {svc.name} stopped. It has no schedule to reload; use x{code} to run it."
        if not self.plist_exists(plist):
            return f"⚠️ {svc.name}: no plist at {plist}"
        rc1, _, e1 = self.run([LAUNCHCTL, "unload", plist])
        rc2, _, e2 = self.run([LAUNCHCTL, "load", plist])
        if rc2 != 0:
            return f"⚠️ {svc.name} did not reload: {(e2 or e1).strip()[:80] or 'launchctl load failed'}"
        self._fmt(svc, RESTARTED)
        log.warning(f"r{code}: restarted {svc.name}")
        return f"🔄 {svc.name} restarted" + ("" if svc.keepalive else "\nNext run at its usual time.")

    def live_states(self) -> dict:
        """What every service is doing right now, from a single `launchctl list` (read only, changes nothing).
        If launchd cannot be read, every state is 'unknown' rather than a false 'not loaded'."""
        rc, out, _ = self.run([LAUNCHCTL, "list"])
        table = {}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] != "PID":
                table[parts[-1]] = (int(parts[0]) if parts[0].isdigit() else None, parts[1])
        states = {}
        for svc in SERVICES:
            if not table:
                states[svc.code] = {"state": "unknown", "pid": None, "exit": None, "text": "unknown"}
            elif svc.label is None:
                pid = self.pid_of(svc)
                states[svc.code] = ({"state": "running", "pid": pid, "exit": None, "text": "running"} if pid is not None
                                    else {"state": "idle", "pid": None, "exit": 0, "text": "idle"})
            elif svc.daemon:
                rc2, out2, _ = self.run([LAUNCHCTL, "print", f"system/{svc.label}"])
                if rc2 != 0:
                    states[svc.code] = {"state": "notloaded", "pid": None, "exit": None, "text": "not loaded"}
                else:
                    pid = None
                    for ln in out2.splitlines():
                        s = ln.strip()
                        if s.startswith("pid = "):
                            try: pid = int(s.split("=")[1].strip())
                            except ValueError: pass
                    if pid is not None:
                        states[svc.code] = {"state": "running", "pid": pid, "exit": None, "text": "running"}
                    else:
                        states[svc.code] = {"state": "down", "pid": None, "exit": None, "text": "DOWN"}
            else:
                states[svc.code] = classify_live(svc, table.get(svc.label))
        return states

    def restart_verified(self, code: str, wait: int = 20, sleep: Callable = time.sleep) -> str:
        """Restart for callers that STAY ALIVE (the web console).  For a service that runs all the time it records the
        process ID, asks launchd to kill and start it (kickstart -k), then checks that the old process is gone and a
        different one is running, and says so.  Other services get the normal restart.  Never used for rIB by iMessage:
        the bot cannot watch itself being restarted, so that path replies first (see restart())."""
        svc = BY_CODE.get(code)
        if not svc:
            return self.unknown(code)
        if not (svc.label and svc.keepalive):
            return self.restart(code)
        if self._recent("r", code):
            return f"⏳ r{code} was just run. Give it a moment."
        guard = self._queue_guard(svc)
        if guard:
            return guard
        self._mark("r", code)
        old = self.pid_of(svc)
        domain = "system" if svc.daemon else f"gui/{self.uid}"
        if svc.daemon:
            if old is None:
                rc, _, err = self.run(["/usr/bin/sudo", "-n", LAUNCHCTL, "kickstart", f"{domain}/{svc.label}"])
                if rc != 0:
                    return (f"⚠️ {svc.name} is not running and could not be started: "
                            f"{err.strip()[:80] or 'sudo launchctl kickstart failed — check /etc/sudoers.d/myapp-launchctl'}")
            else:
                rc, _, err = self.run([KILL, "-15", str(old)])
                if rc != 0:
                    return f"⚠️ {svc.name} did not restart: could not signal PID {old}: {err.strip()[:80]}"
        else:
            rc, _, err = self.run([LAUNCHCTL, "kickstart", "-k", f"{domain}/{svc.label}"])
            if rc != 0:
                return f"⚠️ {svc.name} did not restart: {err.strip()[:80] or 'launchctl kickstart failed'}"
        for _ in range(max(1, wait)):
            new = self.pid_of(svc)
            if new is not None and new != old:
                self._fmt(svc, RESTARTED)
                log.warning(f"r{code}: restarted {svc.name} (verified) PID {old} -> {new}")
                return f"🔄 {svc.name} restarted (PID {old if old is not None else '-'} → {new})"
            sleep(1)
        return (f"⚠️ {svc.name}: the restart was sent but a new process did not appear within {wait} seconds "
                f"(it was PID {old if old is not None else '-'}). Check it.")

    def force_run(self, code: str) -> str:
        svc = FORCE_RUNNABLE.get(code)
        if svc is None:
            return self._refused("x", code)
        if self._recent("x", code):
            return f"⏳ x{code} was just run. Give it a moment."
        self._mark("x", code)
        if svc.code == "TC":
            return self._scan_transcriber_folder(svc)
        if svc.label:
            rc, _, err = self.run([LAUNCHCTL, "kickstart", "-k", f"gui/{self.uid}/{svc.label}"])
            if rc != 0:
                return f"⚠️ {svc.name} did not start: {err.strip()[:80] or 'launchctl kickstart failed'}"
        else:
            pid = self.pid_of(svc)
            if pid is not None:
                sig = "-15" if code == "CT" else "-9"
                self.run([KILL, sig, str(pid)])
                if code == "CT":
                    import time as _t; _t.sleep(2)
            self.spawn([RUNNERS[svc.runner], str(ROOT / svc.script)])
        self._fmt(svc, FORCE_RUN)
        log.warning(f"x{code}: force run {svc.name}")
        return f"⚡ {svc.name} force run started"

    def dispatch(self, action: str, code: str) -> str:
        return {"k": self.kill, "r": self.restart, "x": self.force_run}[action](code)



def _is_admin(contact) -> bool:
    return bool(contact) and str(contact.get("friendly_name", "")).lower() == "admin"


class _ServiceHandler(HandlerBase):
    ACTION = ""

    def __init__(self, *a, control: Optional[ServiceControl] = None, **k):
        try:
            super().__init__(*a, **k)
        except TypeError:
            super().__init__()
        self.control = control or ServiceControl()
        self.format_id: Optional[int] = None

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        try:
            contact = self.resolve_sender(sender_identity)
            if not _is_admin(contact):
                log.warning(f"{self.ACTION}: refused for non-Admin sender {sender_identity!r}")
                return self.error_response()
            params = params or {}
            code = str(params.get("code") or "").upper()
            if not code:
                parsed = parse_command(str(params.get("text") or ""))
                code = parsed[1] if parsed else ""
            if not re.fullmatch(r"[A-Z]{2}", code):
                return self.control.codes_text()
            reply = self.control.dispatch(self.ACTION, code)
            self.format_id = self.control.last_format_id
            return reply
        except Exception as exc:
            log.exception("Unhandled error in %s: %s", type(self).__name__, exc)
            return self.error_response()


class ServiceKillHandler(_ServiceHandler):
    ACTION = "k"


class ServiceRestartHandler(_ServiceHandler):
    ACTION = "r"


class ServiceForceRunHandler(_ServiceHandler):
    ACTION = "x"


class ServiceCodeHandler(HandlerBase):
    """Bare code (SC) -> what k / r / x do for it.  `admin codes` -> the full list.  Admin only."""

    def __init__(self, *a, control: Optional[ServiceControl] = None, **k):
        try:
            super().__init__(*a, **k)
        except TypeError:
            super().__init__()
        self.control = control or ServiceControl()

    def handle(self, sender_identity: str, params: dict | None = None) -> str:
        contact = self.resolve_sender(sender_identity)
        if not _is_admin(contact):
            return self.error_response()
        p = params or {}
        if p.get("sub") == "tools_menu":
            return self.control.tools_text()
        code = str(p.get("code") or "").upper()
        return self.control.prompt(code) if code else self.control.codes_text()



def check_report(control: Optional[ServiceControl] = None, exists: Callable = lambda p: Path(p).exists()) -> list:
    c = control or ServiceControl()
    rc, listing, _ = c.run([LAUNCHCTL, "list"])
    loaded = {line.split()[-1] for line in listing.splitlines() if len(line.split()) >= 3}
    rows = []
    for s in SERVICES:
        plist = c.plist(s)
        rows.append({
            "code": s.code, "name": s.name, "proposed": s.proposed, "keepalive": s.keepalive,
            "plist": ("ok" if exists(plist) else "MISSING") if plist else "none (direct run)",
            "loaded": ("yes" if s.label in loaded else "NO") if s.label else "n/a",
            "script": "ok" if exists(str(ROOT / s.script)) else "MISSING",
            "runner": "ok" if (s.label or exists(RUNNERS[s.runner])) else "MISSING",
            "pid": c.pid_of(s),
        })
    return rows


def _main(argv) -> int:
    if "--check" in argv:
        print(f"{'code':<5}{'service':<26}{'plist':<18}{'loaded':<8}{'script':<9}{'running':<8}")
        for r in check_report():
            tag = " (proposed)" if r["proposed"] else ""
            print(f"{r['code']:<5}{r['name'] + tag:<26}{r['plist']:<18}{r['loaded']:<8}{r['script']:<9}{r['pid'] or '-':<8}")
        return 0
    if "--dry" in argv:
        text = " ".join(a for a in argv if a not in ("--dry",) and not a.endswith(".py"))
        parsed = parse_command(text)
        if not parsed:
            print("usage: service_control_handler.py --dry kSC"); return 1
        shown = []

        def fake_run(cmd, timeout=15):
            if cmd[:2] in ([LAUNCHCTL, "list"], [PGREP, "-f"]):
                return _real_run(cmd, timeout)
            shown.append(" ".join(cmd)); return 0, "", ""
        c = ServiceControl(run=fake_run, spawn=lambda cmd: shown.append("(detached) " + " ".join(cmd)),
                           cooldown_path=Path("/tmp/service_control_dry.json"))
        print(c.dispatch(*parsed))
        print("would run:" if shown else "would run nothing")
        for s in shown: print("  ", s)
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
