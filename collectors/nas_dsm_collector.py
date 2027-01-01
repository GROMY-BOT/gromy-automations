
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import urllib.request
import urllib.parse
import urllib.error
import time
import ssl

BASE        = Path.home() / "Automations-v2"
STATE_DIR   = BASE / "state"
STATE_FILE  = STATE_DIR / "nas_dsm_state.json"
sys.path.insert(0, str(BASE))

try:
    from shared.state_reader import write_system_status as _write_system_status
except Exception:
    def _write_system_status(service, status, error=None): pass

from shared.credentials import get_service as _get_service
from shared.myapp_logger import get_logger

log = get_logger("nas_dsm", "collector")



_RETRY_ATTEMPTS  = 3
_RETRY_DELAY_S   = 5
_TRANSIENT_ERRNOS = {
    50,
    51,
    54,
    60,
    64,
    65,
}

_ssl_ctx = ssl.create_default_context()
_ssl_ctx.check_hostname = False
_ssl_ctx.verify_mode = ssl.CERT_NONE

class DSMClient:
    """Minimal Synology DSM HTTP API client using only stdlib."""

    def __init__(self, host: str, port: int, username: str, password: str,
                 https: bool = False, verbose: bool = False):
        scheme = "https" if https else "http"
        self.base_url   = f"{scheme}://{host}:{port}/webapi"
        self.username   = username
        self.password   = password
        self.verbose    = verbose
        self._sid: str | None = None

    def _get(self, path: str, params: dict) -> dict:
        qs  = urllib.parse.urlencode(params)
        url = f"{self.base_url}/{path}?{qs}"
        if self.verbose:
            log.debug("GET %s", url)
        for attempt in range(_RETRY_ATTEMPTS):
            try:
                with urllib.request.urlopen(url, timeout=15, context=_ssl_ctx) as resp:
                    raw = resp.read().decode()
                parsed = json.loads(raw)
                if self.verbose:
                    log.debug("RESP %s", json.dumps(parsed))
                return parsed
            except urllib.error.URLError as exc:
                _transient = isinstance(exc.reason, OSError) and exc.reason.errno in _TRANSIENT_ERRNOS
                if _transient and attempt < _RETRY_ATTEMPTS - 1:
                    log.debug("DSM GET attempt %d/%d failed (%s) — retrying in %ds",
                              attempt + 1, _RETRY_ATTEMPTS, exc, _RETRY_DELAY_S)
                    time.sleep(_RETRY_DELAY_S)
                else:
                    raise ConnectionError(f"DSM unreachable: {exc}") from exc
        raise ConnectionError("DSM unreachable: max retries exceeded")

    def _post(self, path: str, params: dict) -> dict:
        body = urllib.parse.urlencode(params).encode()
        url  = f"{self.base_url}/{path}"
        if self.verbose:
            log.debug("POST %s  body=%s", url, params)
        req  = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        for attempt in range(_RETRY_ATTEMPTS):
            try:
                with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx) as resp:
                    raw = resp.read().decode()
                parsed = json.loads(raw)
                if self.verbose:
                    log.debug("RESP %s", json.dumps(parsed))
                return parsed
            except urllib.error.URLError as exc:
                _transient = isinstance(exc.reason, OSError) and exc.reason.errno in _TRANSIENT_ERRNOS
                if _transient and attempt < _RETRY_ATTEMPTS - 1:
                    log.debug("DSM POST attempt %d/%d failed (%s) — retrying in %ds",
                              attempt + 1, _RETRY_ATTEMPTS, exc, _RETRY_DELAY_S)
                    time.sleep(_RETRY_DELAY_S)
                else:
                    raise ConnectionError(f"DSM unreachable: {exc}") from exc
        raise ConnectionError("DSM unreachable: max retries exceeded")

    def login(self) -> None:
        resp = self._get("auth.cgi", {
            "api":      "SYNO.API.Auth",
            "version":  "3",
            "method":   "login",
            "account":  self.username,
            "passwd":   self.password,
            "session":  "DSM",
            "format":   "sid",
        })
        if not resp.get("success"):
            code = resp.get("error", {}).get("code", "?")
            raise PermissionError(f"DSM login failed (error code {code})")
        self._sid = resp["data"]["sid"]
        log.debug("DSM login OK  sid=%s...", self._sid[:8] if self._sid else "?")

    def logout(self) -> None:
        if not self._sid:
            return
        try:
            self._get("auth.cgi", {
                "api":     "SYNO.API.Auth",
                "version": "3",
                "method":  "logout",
                "session": "DSM",
                "_sid":    self._sid,
            })
        except Exception:
            pass
        self._sid = None

    def _api(self, api: str, version: int, method: str,
             extra: dict | None = None) -> dict:
        params: dict = {
            "api":     api,
            "version": str(version),
            "method":  method,
            "_sid":    self._sid,
        }
        if extra:
            params.update(extra)
        resp = self._get("entry.cgi", params)
        if not resp.get("success"):
            code = resp.get("error", {}).get("code", "?")
            raise RuntimeError(f"{api}.{method} failed (code {code})")
        return resp.get("data", {})

    def get_fan_speed(self) -> dict:
        return self._api("SYNO.Core.Hardware.FanSpeed", 1, "get")

    def get_power_schedule(self) -> dict:
        return self._api("SYNO.Core.Hardware.PowerSchedule", 1, "load")

    def get_system_info(self) -> dict:
        try:
            return self._api("SYNO.Core.System", 1, "info")
        except RuntimeError:
            try:
                return self._api("SYNO.Core.System", 1, "get")
            except RuntimeError:
                return {}

    def get_disk_temps(self) -> dict:
        """
        Returns {"avg": int|None, "disks": [{"name": str, "temp": int, "model": str, "status": str}]}
        Uses SYNO.Storage.CGI.Storage v1 load_info — confirmed working DS1522+ DSM 7.4.
        temp field is a direct integer °C on each disk object.
        """
        try:
            data = self._api("SYNO.Storage.CGI.Storage", 1, "load_info")
        except RuntimeError:
            return {"avg": None, "disks": [], "error": "API unavailable"}

        disks_raw = data.get("disks", [])
        disks = []
        for d in disks_raw:
            name   = d.get("name",  d.get("id", "?"))
            temp   = d.get("temp")
            model  = d.get("model", d.get("vendor", ""))
            status = d.get("overview_status", d.get("status", ""))
            if temp is not None:
                try:
                    temp = int(temp)
                except (ValueError, TypeError):
                    temp = None
            disks.append({"name": name, "temp": temp, "model": model, "status": status})

        temps = [d["temp"] for d in disks if d["temp"] is not None]
        avg   = round(sum(temps) / len(temps)) if temps else None
        if self.verbose:
            log.debug("disk_temps: avg=%s  disks=%s", avg, disks)
        return {"avg": avg, "disks": disks}
    def get_utilization(self) -> dict:
        """Fetch CPU and RAM usage percentages via SYNO.Core.System.Utilization."""
        data = self._api("SYNO.Core.System.Utilization", 1, "get")
        cpu_pct = data.get("cpu", {}).get("user_load", 0) + data.get("cpu", {}).get("system_load", 0)
        mem = data.get("memory", {})
        ram_pct = mem.get("real_usage", mem.get("memory_real_usage", None))
        return {
            "cpu_usage_pct": round(cpu_pct, 1),
            "ram_usage_pct": round(float(ram_pct), 1) if ram_pct is not None else None,
        }

    def get_network_ip(self) -> dict:
        """
        Returns {"ip": str|None}
        Uses SYNO.Core.Network.Interface v1 method=list (not "get" — code 103).
        DSM returns data as a list: [{ifname, ip, mask, speed, status, type}, ...].
        Primary = first non-loopback, non-zero IPv4 (bond0 wins as first entry).
        """
        try:
            data = self._api("SYNO.Core.Network.Interface", 1, "list")
        except RuntimeError:
            return {"ip": None, "error": "API unavailable"}

        ifaces = data if isinstance(data, list) else data.get("interfaces", [])
        primary_ip = None
        for iface in ifaces:
            ip = iface.get("ip", "")
            if ip and not ip.startswith("127.") and ip != "0.0.0.0":
                primary_ip = ip
                break
        if self.verbose:
            log.debug("network: ip=%s  ifaces=%s", primary_ip, ifaces)
        return {"ip": primary_ip}


def _write_state(data: dict, error: str | None = None) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state = {
        "meta": {
            "last_updated": now,
            "status":     "error" if error else "ok",
            "error":      error,
            "collector":  "nas_dsm_collector.py",
        },
        "fan_speed":      data.get("fan_speed", {}),
        "power_schedule": data.get("power_schedule", {}),
        "system_info":    data.get("system_info", {}),
        "disk_temps":     data.get("disk_temps", {}),
        "network":        data.get("network", {}),
        "utilization":    data.get("utilization", {}),
    }
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    tmp.replace(STATE_FILE)
    log.info("nas_dsm_state.json written  status=%s", state["meta"]["status"])
    _write_system_status("nas_dsm_collector", "error" if error else "ok", error)


def main(verbose: bool = False, mode: str = "full") -> int:
    nas = _get_service("nas_dsm")
    if not nas:
        msg = "credentials.json missing 'nas_dsm' key"
        log.error(msg)
        _write_state({}, error=msg)
        return 1

    host     = nas.get("host", "192.0.2.77")
    port      = int(nas.get("port", 5001))
    use_https = bool(nas.get("https", True))
    username  = nas.get("username", "")
    password  = nas.get("password", "")

    client = DSMClient(host, port, username, password, https=use_https, verbose=verbose)
    data: dict = {}

    try:
        client.login()

        if mode == "full":
            try:
                data["fan_speed"] = client.get_fan_speed()
                log.info("fan_speed: %s", data["fan_speed"])
            except Exception as exc:
                log.warning("get_fan_speed failed: %s", exc)
                data["fan_speed"] = {"error": str(exc)}
    
            try:
                data["power_schedule"] = client.get_power_schedule()
                if verbose:
                    log.info("power_schedule raw: %s",
                             json.dumps(data["power_schedule"], indent=2))
            except Exception as exc:
                log.warning("get_power_schedule failed: %s", exc)
                data["power_schedule"] = {"error": str(exc)}
        else:
            log.debug("fast mode -- skipping fan_speed + power_schedule")
            if STATE_FILE.exists():
                try:
                    _prev = json.loads(STATE_FILE.read_text())
                    data.setdefault("fan_speed",      _prev.get("fan_speed", {}))
                    data.setdefault("power_schedule", _prev.get("power_schedule", {}))
                except Exception:
                    pass

        try:
            data["system_info"] = client.get_system_info()
            log.info("system_info ok  model=%s",
                     data["system_info"].get("model", "?"))
        except Exception as exc:
            log.warning("get_system_info failed: %s", exc)
            data["system_info"] = {"error": str(exc)}

        try:
            data["disk_temps"] = client.get_disk_temps()
            log.info("disk_temps: avg=%s  count=%d",
                     data["disk_temps"].get("avg"),
                     len(data["disk_temps"].get("disks", [])))
        except Exception as exc:
            log.warning("get_disk_temps failed: %s", exc)
            data["disk_temps"] = {"error": str(exc)}

        try:
            data["network"] = client.get_network_ip()
            log.info("network: ip=%s", data["network"].get("ip"))
        except Exception as exc:
            log.warning("get_network_ip failed: %s", exc)
            data["network"] = {"error": str(exc)}

        try:
            data["utilization"] = client.get_utilization()
            log.info("utilization: cpu=%s%%  ram=%s%%",
                     data["utilization"].get("cpu_usage_pct"),
                     data["utilization"].get("ram_usage_pct"))
        except Exception as exc:
            log.warning("get_utilization failed: %s", exc)
            data["utilization"] = {"error": str(exc)}

        client.logout()
        _write_state(data)
        return 0

    except (ConnectionError, PermissionError) as exc:
        log.error("DSM connection/auth error: %s", exc)
        _write_state(data, error=str(exc))
        return 1
    except Exception as exc:
        log.exception("Unexpected error: %s", exc)
        _write_state(data, error=str(exc))
        return 1
    finally:
        try:
            client.logout()
        except Exception:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MYAPP NAS DSM collector")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Log raw API responses")
    parser.add_argument(
        "--mode",
        choices=["fast", "full"],
        default="full",
        help=(
            "fast: CPU/RAM/temps/network only (high-frequency, cheap calls). "
            "full: all metrics including fan_speed + power_schedule (default)."
        ),
    )
    args = parser.parse_args()
    sys.exit(main(verbose=args.verbose, mode=args.mode))
