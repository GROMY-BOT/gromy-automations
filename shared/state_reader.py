"""
state_reader.py
Shared safe state file reader for MYAPP-SVR v2 automations.
Import this in any script that needs to read a state JSON file.

Usage:
    from shared.state_reader import read_state, StateResult

    result = read_state("school_state.json", max_age_minutes=120)

    if not result.ok:
        log.warning(f"School state not usable: {result.reason}")
        # handle gracefully — use fallback or skip
    else:
        events = result.data["events"]
"""

import fcntl
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

STATE_DIR = os.path.expanduser("~/Automations-v2/state")


@dataclass
class StateResult:
    """
    Returned by read_state(). Always check .ok before using .data.

    Attributes:
        ok       : True if data is present and usable
        data     : The full parsed JSON dict, or {} if not ok
        status   : Value of meta.status from the file ("ok", "warn", "error", "stale")
        reason   : Human-readable explanation if not ok, else None
        age_mins : How many minutes since last_updated, or None if unknown
        service  : Value of meta.service from the file, or None
    """
    ok: bool
    data: dict = field(default_factory=dict)
    status: str = "unknown"
    reason: Optional[str] = None
    age_mins: Optional[float] = None
    service: Optional[str] = None


def read_state(
    filename: str,
    max_age_minutes: int = 120,
    state_dir: str = STATE_DIR,
) -> StateResult:
    """
    Safely read a v2 state JSON file.

    Checks (in order):
        1. File exists
        2. File is valid JSON
        3. File has a meta block
        4. meta.status is not "error"
        5. meta.last_updated is within max_age_minutes

    Args:
        filename        : State file name e.g. "school_state.json"
        max_age_minutes : How old (in minutes) the data can be before flagged stale.
                          Pass 0 to skip the age check.
        state_dir       : Override the default state directory (useful for testing)

    Returns:
        StateResult with .ok True if data is safe to use, False otherwise.
        .data always contains the parsed JSON even when .ok is False,
        so callers can choose to use stale data if they prefer.
    """

    filepath = os.path.join(state_dir, filename)

    if not os.path.exists(filepath):
        return StateResult(
            ok=False,
            status="missing",
            reason=f"State file not found: {filepath}",
        )

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        return StateResult(
            ok=False,
            status="corrupt",
            reason=f"State file is not valid JSON: {e}",
        )
    except OSError as e:
        return StateResult(
            ok=False,
            status="unreadable",
            reason=f"Could not read state file: {e}",
        )

    meta = data.get("meta")
    if not meta or not isinstance(meta, dict):
        return StateResult(
            ok=False,
            data=data,
            status="no_meta",
            reason="State file has no 'meta' block — may be a v1 file",
        )

    service = meta.get("service")
    file_status = meta.get("status", "unknown")
    last_updated_str = meta.get("last_updated")

    if file_status == "error":
        return StateResult(
            ok=False,
            data=data,
            status="error",
            reason=f"Collector reported error: {meta.get('error', 'no detail')}",
            service=service,
        )

    age_mins = None
    if last_updated_str and max_age_minutes > 0:
        try:
            last_updated = datetime.fromisoformat(last_updated_str)
            age_mins = (datetime.now() - last_updated).total_seconds() / 60
            if age_mins > max_age_minutes:
                return StateResult(
                    ok=False,
                    data=data,
                    status="stale",
                    reason=(
                        f"State file is {age_mins:.0f} minutes old "
                        f"(max allowed: {max_age_minutes})"
                    ),
                    age_mins=age_mins,
                    service=service,
                )
        except ValueError:
            pass

    return StateResult(
        ok=True,
        data=data,
        status=file_status,
        reason=None,
        age_mins=age_mins,
        service=service,
    )


def write_system_status(
    service_name: str,
    status: str,
    error: Optional[str] = None,
    state_dir: str = STATE_DIR,
) -> None:
    """
    Write this service's own entry to system_state.json.
    Call this at the end of every collector/orchestrator run.

    Args:
        service_name : e.g. "school_collector", "tesco_collector"
        status       : "ok", "warn", or "error"
        error        : Error message string if status is "error", else None
        state_dir    : Override default state directory (str or Path both accepted)
    """
    filepath = Path(state_dir) / "system_state.json"
    now      = datetime.now().isoformat(timespec="seconds")

    filepath.parent.mkdir(parents=True, exist_ok=True)
    lockpath = filepath.with_suffix(".lock")
    with open(lockpath, "w") as _lf:
        fcntl.flock(_lf, fcntl.LOCK_EX)
        try:
            existing_state: dict = {}
            if filepath.exists():
                try:
                    existing_state = json.loads(filepath.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    pass

            existing_state.setdefault("meta",     {"version": "2.0"})
            existing_state.setdefault("services", {})

            existing_state["services"][service_name] = {
                "last_run":      now,
                "status":        status,
                "last_error":    error if status in ("error", "warn") else None,
                "last_error_at": now   if status in ("error", "warn") else None,
            }
            existing_state["meta"]["last_updated"] = now

            tmp = filepath.with_suffix(".tmp")
            tmp.write_text(json.dumps(existing_state, indent=2), encoding="utf-8")
            os.replace(tmp, filepath)
        finally:
            fcntl.flock(_lf, fcntl.LOCK_UN)


if __name__ == "__main__":
    import tempfile

    tmp = tempfile.mkdtemp()

    def run_test(label, filename, content, max_age=120):
        path = os.path.join(tmp, filename)
        if content is not None:
            with open(path, "w") as f:
                if isinstance(content, str):
                    f.write(content)
                else:
                    json.dump(content, f)
        result = read_state(filename, max_age_minutes=max_age, state_dir=tmp)
        status = "✅ PASS" if (result.ok == expected_ok) else "❌ FAIL"
        print(f"{status}  {label}")
        print(f"       ok={result.ok}, status={result.status}, reason={result.reason}")
        print()

    print("=== state_reader.py self-test ===\n")

    expected_ok = False
    run_test("Missing file", "missing.json", None)

    expected_ok = False
    run_test("Corrupt JSON", "corrupt.json", "{not valid json")

    expected_ok = False
    run_test("No meta block", "no_meta.json", {"events": []})

    expected_ok = False
    run_test("Collector error status", "error_status.json", {
        "meta": {
            "service": "test",
            "version": "2.0",
            "last_updated": datetime.now().isoformat(timespec="seconds"),
            "status": "error",
            "error": "Login failed"
        },
        "events": []
    })

    expected_ok = False
    stale_time = (datetime.now() - timedelta(hours=3)).isoformat(timespec="seconds")
    run_test("Stale data", "stale.json", {
        "meta": {
            "service": "test",
            "version": "2.0",
            "last_updated": stale_time,
            "status": "ok",
            "error": None
        },
        "events": []
    }, max_age=60)

    expected_ok = True
    run_test("Healthy file", "healthy.json", {
        "meta": {
            "service": "test_service",
            "version": "2.0",
            "last_updated": datetime.now().isoformat(timespec="seconds"),
            "status": "ok",
            "error": None
        },
        "events": [{"date": "2026-09-21", "item": "Sport B"}]
    })

    write_system_status("test_collector", "ok", state_dir=tmp)
    write_system_status("school_collector", "error", "Login failed", state_dir=tmp)
    with open(os.path.join(tmp, "system_state.json")) as f:
        ss = json.load(f)
    assert ss["services"]["test_collector"]["status"] == "ok"
    assert ss["services"]["school_collector"]["status"] == "error"
    print("✅ PASS  write_system_status — two entries written correctly\n")

    print("=== All tests complete ===")
