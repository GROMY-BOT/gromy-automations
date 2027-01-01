#!/usr/bin/env python3

from __future__ import annotations
import json
import sys
import importlib.util
from datetime import datetime
from pathlib import Path

BASE = Path.home() / "Automations-v2"
sys.path.insert(0, str(BASE))

from shared.myapp_logger import get_logger

log = get_logger("nas_dsm", "fan_scheduler")

SCHEDULE_FILE = BASE / "state" / "fan_schedule.json"
CONTROLLER    = BASE / "collectors" / "nas_dsm_controller.py"


def _load_schedule() -> dict:
    try:
        return json.loads(SCHEDULE_FILE.read_text())
    except Exception as exc:
        log.error("fan_scheduler: cannot read schedule: %s", exc)
        return {}


def main() -> None:
    now = datetime.now()
    current_time = f"{now.hour:02d}:{now.minute:02d}"
    log.info("fan_scheduler: running at %s", current_time)

    schedules = _load_schedule().get("schedules", {})

    matched_level = None
    for fan_level, entry in schedules.items():
        if entry.get("enabled") and entry.get("time") == current_time:
            matched_level = fan_level
            break

    if not matched_level:
        log.info("fan_scheduler: no enabled entry matches %s — nothing to do", current_time)
        return

    log.info("fan_scheduler: applying %s (scheduled at %s)", matched_level, current_time)
    try:
        spec = importlib.util.spec_from_file_location("nas_dsm_controller", str(CONTROLLER))
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        result = mod.set_fan_speed(matched_level)
        if result.get("success"):
            log.info("fan_scheduler: OK — %s", result)
        else:
            log.error("fan_scheduler: set_fan_speed failed — %s", result)
    except Exception as exc:
        log.error("fan_scheduler: exception applying %s: %s", matched_level, exc)


if __name__ == "__main__":
    main()
