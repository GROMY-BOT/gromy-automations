
from __future__ import annotations

import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import urllib.request
import urllib.parse
import urllib.error
import time
import ssl

BASE       = Path.home() / "Automations-v2"
STATE_FILE = BASE / "state" / "nas_dsm_state.json"
sys.path.insert(0, str(BASE))

from shared.credentials import get_service as _get_service
from shared.myapp_logger import get_logger

log = get_logger("nas_dsm", "controller")

FAN_LEVELS = {"cool": "coolfan", "quiet": "quietfan", "full": "fullfan"}
FAN_LABELS = {"coolfan": "Cool Mode", "quietfan": "Quiet Mode", "fullfan": "Full Speed"}



def _patch_state(key: str, value) -> None:
    """Atomically patch one top-level key in nas_dsm_state.json.

    Preserves all other keys; updates meta.last_updated timestamp.
    Silently skips if the state file doesn't exist yet (collector hasn't run).
    """
    try:
        if not STATE_FILE.exists():
            log.debug("_patch_state: state file not yet created, skipping")
            return
        state = json.loads(STATE_FILE.read_text())
        state[key] = value
        state.setdefault("meta", {})["last_updated"] = (
            datetime.now(timezone.utc).isoformat(timespec="seconds")
        )
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
        tmp.replace(STATE_FILE)
        log.info("state patched: key=%s", key)
    except Exception as exc:
        log.warning("_patch_state failed for key '%s': %s", key, exc)



_RETRY_ATTEMPTS   = 3
_RETRY_DELAY_S    = 5
_TRANSIENT_ERRNOS = {50, 51, 54, 60, 64, 65}

_ssl_ctx = ssl.create_default_context()
_ssl_ctx.check_hostname = False
_ssl_ctx.verify_mode = ssl.CERT_NONE


class _DSMClient:
    def __init__(self, host: str, port: int, username: str, password: str,
                 https: bool = True):
        scheme = "https" if https else "http"
        self.base_url  = f"{scheme}://{host}:{port}/webapi"
        self.username  = username
        self.password  = password
        self._ssl_ctx  = _ssl_ctx if https else None
        self._sid: str | None = None

    def _get(self, path: str, params: dict) -> dict:
        qs  = urllib.parse.urlencode(params)
        url = f"{self.base_url}/{path}?{qs}"
        for attempt in range(_RETRY_ATTEMPTS):
            try:
                with urllib.request.urlopen(url, timeout=20, context=self._ssl_ctx) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.URLError as exc:
                _transient = isinstance(exc.reason, OSError) and exc.reason.errno in _TRANSIENT_ERRNOS
                if _transient and attempt < _RETRY_ATTEMPTS - 1:
                    log.warning("DSM GET attempt %d/%d failed (%s) — retrying in %ds",
                                attempt + 1, _RETRY_ATTEMPTS, exc, _RETRY_DELAY_S)
                    time.sleep(_RETRY_DELAY_S)
                else:
                    raise ConnectionError(f"DSM unreachable: {exc}") from exc
        raise ConnectionError("DSM unreachable: max retries exceeded")

    def _post(self, path: str, params: dict) -> dict:
        body = urllib.parse.urlencode(params).encode()
        url  = f"{self.base_url}/{path}"
        req  = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        for attempt in range(_RETRY_ATTEMPTS):
            try:
                with urllib.request.urlopen(req, timeout=20, context=self._ssl_ctx) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.URLError as exc:
                _transient = isinstance(exc.reason, OSError) and exc.reason.errno in _TRANSIENT_ERRNOS
                if _transient and attempt < _RETRY_ATTEMPTS - 1:
                    log.warning("DSM POST attempt %d/%d failed (%s) — retrying in %ds",
                                attempt + 1, _RETRY_ATTEMPTS, exc, _RETRY_DELAY_S)
                    time.sleep(_RETRY_DELAY_S)
                else:
                    raise ConnectionError(f"DSM unreachable: {exc}") from exc
        raise ConnectionError("DSM unreachable: max retries exceeded")

    def login(self) -> None:
        resp = self._get("auth.cgi", {
            "api": "SYNO.API.Auth", "version": "3", "method": "login",
            "account": self.username, "passwd": self.password,
            "session": "DSM", "format": "sid",
        })
        if not resp.get("success"):
            raise PermissionError(f"DSM login failed (code {resp.get('error', {}).get('code', '?')})")
        self._sid = resp["data"]["sid"]

    def logout(self) -> None:
        if not self._sid:
            return
        try:
            self._get("auth.cgi", {"api": "SYNO.API.Auth", "version": "3",
                                   "method": "logout", "session": "DSM", "_sid": self._sid})
        except Exception:
            pass
        self._sid = None

    def _api_get(self, api: str, version: int, method: str,
                 extra: dict | None = None) -> dict:
        """GET-based API call — used for reads."""
        params: dict = {"api": api, "version": str(version),
                        "method": method, "_sid": self._sid}
        if extra:
            params.update(extra)
        resp = self._get("entry.cgi", params)
        if not resp.get("success"):
            raise RuntimeError(
                f"{api}.{method} failed (code {resp.get('error', {}).get('code', '?')})")
        return resp.get("data", {})

    def _api_post(self, api: str, version: int, method: str,
                  extra: dict | None = None) -> dict:
        """POST-based API call — used for mutations and schedule load/save."""
        params: dict = {"api": api, "version": str(version),
                        "method": method, "_sid": self._sid}
        if extra:
            params.update(extra)
        resp = self._post("entry.cgi", params)
        if not resp.get("success"):
            raise RuntimeError(
                f"{api}.{method} failed (code {resp.get('error', {}).get('code', '?')})")
        return resp.get("data", {})


def _make_client() -> _DSMClient:
    nas = _get_service("nas_dsm")
    if not nas:
        raise KeyError("credentials.json missing 'nas_dsm' key")
    return _DSMClient(
        host      = nas.get("host", "192.0.2.77"),
        port      = int(nas.get("port", 5001)),
        username  = nas.get("username", ""),
        password  = nas.get("password", ""),
        https     = bool(nas.get("https", True)),
    )



def set_fan_speed(level: str) -> dict:
    """level: 'cool' | 'quiet' | 'full'  (DS1522+ confirmed values: coolfan/quietfan/fullfan).

    Flow: login → set → read back confirmed state → logout → patch state file.
    """
    dsm_level = FAN_LEVELS.get(level.lower(), level)
    if dsm_level not in FAN_LABELS:
        return {"success": False,
                "error": f"Unknown fan level '{level}'. Use: cool, quiet, full"}
    client = _make_client()
    try:
        client.login()
        client._api_post("SYNO.Core.Hardware.FanSpeed", 1, "set",
                         {"dual_fan_speed": dsm_level})
        confirmed = client._api_get("SYNO.Core.Hardware.FanSpeed", 1, "get")
        log.info("Fan speed set -> %s  confirmed=%s", dsm_level, confirmed)
        _patch_state("fan_speed", confirmed)
        return {"success": True, "level": dsm_level, "label": FAN_LABELS[dsm_level]}
    except Exception as exc:
        log.error("set_fan_speed failed: %s", exc)
        return {"success": False, "error": str(exc)}
    finally:
        try:
            client.logout()
        except Exception:
            pass


def shutdown() -> dict:
    client = _make_client()
    try:
        client.login()
        client._api_post("SYNO.Core.System", 1, "shutdown")
        log.warning("NAS shutdown initiated")
        return {"success": True, "message": "NAS shutdown initiated"}
    except Exception as exc:
        log.error("shutdown failed: %s", exc)
        return {"success": False, "error": str(exc)}
    finally:
        try:
            client.logout()
        except Exception:
            pass


def reboot() -> dict:
    client = _make_client()
    try:
        client.login()
        client._api_post("SYNO.Core.System", 1, "reboot")
        log.warning("NAS reboot initiated")
        return {"success": True, "message": "NAS reboot initiated"}
    except Exception as exc:
        log.error("reboot failed: %s", exc)
        return {"success": False, "error": str(exc)}
    finally:
        try:
            client.logout()
        except Exception:
            pass


def set_power_schedule(
        enable_poweron: bool | None = None,
        enable_poweroff: bool | None = None,
        poweron_hour: int | None = None,
        poweron_min: int | None = None,
        poweroff_hour: int | None = None,
        poweroff_min: int | None = None,
        weekdays: str = "0,1,2,3,4,5,6",
) -> dict:
    """Toggle or reschedule the NAS auto power-on / power-off tasks.

    Single DSM session: login → load → modify → save → load (confirm) → logout.
    Patches state file with confirmed schedule so the UI updates immediately.
    Args default to None = keep existing value.
    """
    client = _make_client()
    try:
        client.login()

        current = client._api_post("SYNO.Core.Hardware.PowerSchedule", 1, "load")

        tasks = copy.deepcopy(current)
        if tasks.get("poweron_tasks"):
            t = tasks["poweron_tasks"][0]
            if enable_poweron  is not None: t["enabled"] = bool(enable_poweron)
            if poweron_hour    is not None: t["hour"]    = int(poweron_hour)
            if poweron_min     is not None: t["min"]     = int(poweron_min)
            if weekdays        is not None: t["weekdays"] = weekdays
        if tasks.get("poweroff_tasks"):
            t = tasks["poweroff_tasks"][0]
            if enable_poweroff is not None: t["enabled"] = bool(enable_poweroff)
            if poweroff_hour   is not None: t["hour"]    = int(poweroff_hour)
            if poweroff_min    is not None: t["min"]     = int(poweroff_min)
            if weekdays        is not None: t["weekdays"] = weekdays

        client._api_post("SYNO.Core.Hardware.PowerSchedule", 1, "save", {
            "poweroff_tasks": json.dumps(tasks.get("poweroff_tasks", [])),
            "poweron_tasks":  json.dumps(tasks.get("poweron_tasks",  [])),
        })

        confirmed = client._api_post("SYNO.Core.Hardware.PowerSchedule", 1, "load")
        log.info("Power schedule confirmed: %s", json.dumps(confirmed))
        _patch_state("power_schedule", confirmed)
        return {"success": True, "schedule": confirmed}

    except Exception as exc:
        log.error("set_power_schedule failed: %s", exc)
        return {"success": False, "error": str(exc)}
    finally:
        try:
            client.logout()
        except Exception:
            pass
