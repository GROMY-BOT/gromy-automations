#!/usr/bin/env python3
"""
meraki_controller.py  —  MYAPP-SVR v2 Meraki Controller
─────────────────────────────────────────────────────────
Layer 1 — Controller only.
Executes Meraki API calls for network device management.
Command-triggered by orchestrator — NOT scheduled via launchd.

DOES NOT send iMessages or compose message text.
Returns structured JSON to stdout. Orchestrator parses result and
composes all iMessage responses.

Usage (called by orchestrator as subprocess):
  python meraki_controller.py --command block   --group kids
  python meraki_controller.py --command unblock --group kids
  python meraki_controller.py --command status  --group kids
  python meraki_controller.py --command ssid_on
  python meraki_controller.py --command ssid_on --minutes 30
  python meraki_controller.py --command ssid_off

SSID timed override (ssid_on --minutes N):
  This script enables the SSID and returns immediately.
  The orchestrator is responsible for setting a threading.Timer to call
  ssid_off after N minutes. This script does NOT manage the timer.

Exit codes:
  0 — success (result["success"] == True)
  1 — failure (result["success"] == False, result["error"] set)
"""

import argparse
import json
import os
import tempfile
import sys
import time
from datetime import datetime
from pathlib import Path

import requests


BASE_DIR    = Path.home() / "Automations-v2"
STATE_DIR   = BASE_DIR / "state"
STATE_FILE  = STATE_DIR / "meraki_state.json"
GROUPS_FILE = BASE_DIR / "shared" / "meraki_groups.json"


sys.path.insert(0, str(BASE_DIR))
from shared.myapp_logger import get_logger
from shared.credentials import get as _cred_get

log = get_logger("meraki", "collector")


class MerakiNetworkError(Exception):
    """
    Raised when the Meraki API is unreachable after all ENETDOWN retries.

    Root cause is typically macOS DarkWake: iMessages arrive via Apple's
    privileged APNs keep-alive while general TCP sockets return [Errno 50]
    ENETDOWN until the system is fully awake.  _get/_put/_post retry up to
    3 times (5 s apart) before raising this.  main() catches it and emits a
    clean JSON error so the handler surfaces a useful iMessage rather than a
    stack trace.
    """


MERAKI_API_KEY = _cred_get("meraki", "api_key") or ""

NETWORK_ID  = "L_000000000000000000"
SSID_NUMBER = 1


BASE_URL = "https://api.meraki.com/api/v1"



def _headers() -> dict:
    return {
        "X-Cisco-Meraki-API-Key": MERAKI_API_KEY,
        "Content-Type": "application/json",
    }


def _is_enetdown(exc: Exception) -> bool:
    """True when a ConnectionError is [Errno 50] ENETDOWN (DarkWake network not yet up)."""
    cause = str(exc)
    return "Errno 50" in cause or "Network is down" in cause or "ENETDOWN" in cause


def _get(path: str, params: dict = None):
    url = f"{BASE_URL}{path}"
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=_headers(), params=params, timeout=15)
        except requests.exceptions.ConnectionError as exc:
            if _is_enetdown(exc):
                if attempt < 2:
                    log.warning(f"GET {path} — ENETDOWN (attempt {attempt+1}/3), waiting 5s…")
                    time.sleep(5)
                    continue
                log.error(f"GET {path} — ENETDOWN after 3 attempts")
                raise MerakiNetworkError(f"Network unavailable after 3 attempts (GET {path})") from exc
            raise
        if resp.status_code == 429:
            wait = int(resp.headers.get("Retry-After", 2))
            log.warning(f"Rate limited on GET {path} — retrying in {wait}s")
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError(f"GET {path} failed after 3 attempts")


def _put(path: str, payload: dict) -> dict:
    url = f"{BASE_URL}{path}"
    for attempt in range(3):
        try:
            resp = requests.put(url, headers=_headers(), json=payload, timeout=15)
        except requests.exceptions.ConnectionError as exc:
            if _is_enetdown(exc):
                if attempt < 2:
                    log.warning(f"PUT {path} — ENETDOWN (attempt {attempt+1}/3), waiting 5s…")
                    time.sleep(5)
                    continue
                log.error(f"PUT {path} — ENETDOWN after 3 attempts")
                raise MerakiNetworkError(f"Network unavailable after 3 attempts (PUT {path})") from exc
            raise
        if resp.status_code == 429:
            wait = int(resp.headers.get("Retry-After", 2))
            log.warning(f"Rate limited on PUT {path} — retrying in {wait}s")
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError(f"PUT {path} failed after 3 attempts")


def _post(path: str, payload: dict = None) -> dict:
    url = f"{BASE_URL}{path}"
    for attempt in range(3):
        try:
            resp = requests.post(url, headers=_headers(), json=payload or {}, timeout=15)
        except requests.exceptions.ConnectionError as exc:
            if _is_enetdown(exc):
                if attempt < 2:
                    log.warning(f"POST {path} — ENETDOWN (attempt {attempt+1}/3), waiting 5s…")
                    time.sleep(5)
                    continue
                log.error(f"POST {path} — ENETDOWN after 3 attempts")
                raise MerakiNetworkError(f"Network unavailable after 3 attempts (POST {path})") from exc
            raise
        if resp.status_code == 429:
            wait = int(resp.headers.get("Retry-After", 2))
            log.warning(f"Rate limited on POST {path} — retrying in {wait}s")
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError(f"POST {path} failed after 3 attempts")



def get_client_info(mac: str) -> dict | None:
    """
    Find a client by MAC address in the last 24 hours.
    Returns Meraki client dict or None if not found.

    Key fields returned by Meraki:
      id                 — Meraki client ID (used for policy/deauth calls)
      mac                — MAC address
      status             — "Online" | "Offline"
      ip                 — current IP address
      recentDeviceName   — friendly name of AP client is/was connected to
      recentDeviceSerial — serial of that AP (used for deauth targeting)
      wirelessCapabilities — present if wireless client; None if wired
      vlan               — VLAN number
    """
    try:
        clients = _get(
            f"/networks/{NETWORK_ID}/clients",
            params={"timespan": 86400, "perPage": 1000}
        )
        mac_lower = mac.lower()
        for client in clients:
            if client.get("mac", "").lower() == mac_lower:
                return client
        return None
    except MerakiNetworkError:
        raise
    except Exception as e:
        log.error(f"get_client_info failed for {mac}: {e}")
        return None


def get_client_policy(client_id: str) -> str | None:
    """
    Fetch the current device policy for a client.
    Returns policy string (e.g. "Blocked", "Normal") or None on failure.
    """
    try:
        data = _get(f"/networks/{NETWORK_ID}/clients/{client_id}/policy")
        return data.get("devicePolicy")
    except MerakiNetworkError:
        raise
    except Exception as e:
        log.warning(f"get_client_policy failed for {client_id}: {e}")
        return None



def _poll(check, tries=5, delay=3):
    """
    Read-back verification helper. check() returns (ok, seen).
    Polls up to `tries` times, `delay` seconds apart, to allow for Meraki
    propagation. Returns (ok, last_seen).
    """
    seen = None
    for i in range(tries):
        try:
            ok, seen = check()
        except MerakiNetworkError:
            raise
        except Exception as e:
            ok, seen = False, f"read-back error: {e}"
        if ok:
            return True, seen
        if i < tries - 1:
            time.sleep(delay)
    return False, seen


def _group_error(success, results):
    """Error text for a group command whose changes were not all confirmed."""
    if success:
        return None
    bad = [r.get("device", "?") for r in results if r.get("status") == "error"]
    return "Change not confirmed by Meraki for: " + (", ".join(bad) if bad else "unknown device")


def set_policy(client_id: str, policy: str, group_policy_id: str = None) -> bool:
    """
    Set device policy, then READ IT BACK from Meraki. Returns True only once
    Meraki confirms the policy. For built-in policies ("Blocked", "Normal")
    pass the name only; for custom group policies pass group_policy_id too.
    """
    try:
        if group_policy_id:
            body = {"devicePolicy": "Group policy", "groupPolicyId": group_policy_id}
        else:
            body = {"devicePolicy": policy}
        _put(f"/networks/{NETWORK_ID}/clients/{client_id}/policy", body)
    except MerakiNetworkError:
        raise
    except Exception as e:
        log.error(f"set_policy({policy}) failed for {client_id}: {e}")
        return False

    def check():
        data = _get(f"/networks/{NETWORK_ID}/clients/{client_id}/policy")
        dp = data.get("devicePolicy")
        if group_policy_id:
            gid = str(data.get("groupPolicyId") or "")
            return (dp == "Group policy" and gid == str(group_policy_id)), {"devicePolicy": dp, "groupPolicyId": gid}
        return dp == policy, {"devicePolicy": dp}

    ok, seen = _poll(check, tries=4, delay=2)
    if ok:
        log.info(f"Policy -> {policy} (id={group_policy_id}) CONFIRMED for client {client_id}")
        return True
    log.error(f"Policy -> {policy} NOT confirmed for client {client_id}: Meraki shows {seen}")
    return False


def deauth_client(client_id: str, ap_serial: str) -> bool:
    """
    Deauthenticate a wireless client from its current AP.
    Forces immediate reconnect so new policy takes effect without waiting.

    Returns True on success or if not applicable (wired/offline — no ap_serial).
    Returns False if deauth API call fails (policy change still applied).

    NOTE: If this raises unexpected errors, verify the deauth endpoint against
    the Meraki API v1 dashboard:
    POST /networks/{networkId}/clients/{clientId}/deauthenticate
    """
    if not ap_serial:
        log.info(f"deauth_client: no AP serial for {client_id} — skipping (wired or offline)")
        return True
    try:
        _post(f"/networks/{NETWORK_ID}/clients/{client_id}/deauthenticate")
        log.info(f"Deauthed client {client_id} (AP serial: {ap_serial})")
        return True
    except Exception as e:
        log.warning(f"deauth_client failed for {client_id}: {e} — policy change still applies")
        return False



def load_groups() -> dict:
    """Load shared/meraki_groups.json. Returns groups dict."""
    try:
        data = json.loads(GROUPS_FILE.read_text())
        return data.get("groups", {})
    except Exception as e:
        log.error(f"Failed to load meraki_groups.json: {e}")
        return {}


def _get_blockable_devices(group_name: str) -> dict:
    """Return {name: mac} for devices subject to block/unblock."""
    groups = load_groups()
    group  = groups.get(group_name, {})
    if isinstance(group, dict) and "devices" in group:
        return group.get("devices", {})
    return {k: v for k, v in group.items() if isinstance(v, str)}


def _get_all_status_devices(group_name: str) -> dict:
    """Return {name: mac} for ALL devices (blockable + status_only)."""
    groups = load_groups()
    group  = groups.get(group_name, {})
    if isinstance(group, dict) and "devices" in group:
        result = dict(group.get("devices", {}))
        result.update(group.get("status_only", {}))
        return result
    return {k: v for k, v in group.items() if isinstance(v, str)}


def _get_unblock_policy(group_name: str) -> tuple:
    """Return (policy_name, policy_id) to apply on unblock."""
    groups = load_groups()
    group  = groups.get(group_name, {})
    if isinstance(group, dict):
        return group.get("unblock_policy", "Normal"), group.get("unblock_policy_id")
    return "Normal", None


def block_group(group_name: str) -> dict:
    """
    Set all clients in group to Blocked policy.
    Returns structured result dict — no message text.
    Orchestrator composes the iMessage response from this dict.
    """
    devices = _get_blockable_devices(group_name)
    if not devices:
        return {"success": False, "command": "block", "group": group_name,
                "error": f"Unknown group: {group_name}", "results": []}

    results = []
    for device_name, mac in devices.items():
        client = get_client_info(mac)
        if client is None:
            results.append({
                "device":     device_name,
                "mac":        mac,
                "action":     "block",
                "status":     "offline_or_not_found",
                "policy_set": False,
            })
            continue

        ok = set_policy(client["id"], "Blocked")
        ap_serial = client.get("recentDeviceSerial", "")
        deauth_ok = deauth_client(client["id"], ap_serial) if ok else False
        results.append({
            "device":     device_name,
            "mac":        mac,
            "action":     "block",
            "status":     "ok" if ok else "error",
            "policy_set": ok,
            "deauthed":   deauth_ok,
            "client_id":  client["id"],
        })

    _save_group_state(group_name, "block", results)
    success = all(r["policy_set"] or r.get("status", r.get("online")) == "offline_or_not_found" for r in results)
    blocked = sum(1 for r in results if r["policy_set"])
    log.info(f"block_group({group_name}): {blocked}/{len(results)} blocked")
    return {"success": success, "command": "block", "group": group_name,
            "results": results, "error": _group_error(success, results)}


def unblock_group(group_name: str) -> dict:
    """
    Set all clients in group to Normal policy, then deauth from current AP.
    Deauth forces immediate reconnect so new policy takes effect without waiting.
    Handles edge cases: offline, wired, no AP serial — continues regardless.
    Returns structured result dict — no message text.
    Orchestrator composes the iMessage response from this dict.
    """
    devices = _get_blockable_devices(group_name)
    if not devices:
        return {"success": False, "command": "unblock", "group": group_name,
                "error": f"Unknown group: {group_name}", "results": []}

    unblock_pol, unblock_pol_id = _get_unblock_policy(group_name)

    results = []
    for device_name, mac in devices.items():
        client = get_client_info(mac)
        if client is None:
            results.append({
                "device":     device_name,
                "mac":        mac,
                "action":     "unblock",
                "policy":     unblock_pol,
                "status":     "offline_or_not_found",
                "policy_set": False,
                "deauthed":   False,
            })
            continue

        policy_ok = set_policy(client["id"], unblock_pol, unblock_pol_id)
        ap_serial = client.get("recentDeviceSerial", "")
        deauth_ok = deauth_client(client["id"], ap_serial) if policy_ok else False

        results.append({
            "device":     device_name,
            "mac":        mac,
            "action":     "unblock",
            "policy":     unblock_pol,
            "status":     "ok" if policy_ok else "error",
            "policy_set": policy_ok,
            "deauthed":   deauth_ok,
            "ap":         client.get("recentDeviceName") or ap_serial or "unknown",
            "client_id":  client["id"],
        })

    _save_group_state(group_name, "unblock", results)
    success  = all(r["policy_set"] or r.get("status", r.get("online")) == "offline_or_not_found" for r in results)
    unblocked = sum(1 for r in results if r["policy_set"])
    log.info(f"unblock_group({group_name}): {unblocked}/{len(results)} unblocked")
    return {"success": success, "command": "unblock", "group": group_name,
            "results": results, "error": _group_error(success, results)}


def status_group(group_name: str) -> dict:
    """
    Query current connection state, policy, and IP for each client in group.
    Returns structured result dict — no message text.
    Orchestrator composes the iMessage response from this dict.
    """
    devices = _get_all_status_devices(group_name)
    if not devices:
        return {"success": False, "command": "status", "group": group_name,
                "error": f"Unknown group: {group_name}", "results": []}

    results = []
    for device_name, mac in devices.items():
        client = get_client_info(mac)
        if client is None:
            results.append({
                "device":          device_name,
                "mac":             mac,
                "online":          False,
                "ip":              None,
                "policy":          None,
                "connection_type": None,
                "ap":              None,
                "vlan":            None,
            })
            continue

        policy = get_client_policy(client["id"])

        results.append({
            "device":          device_name,
            "mac":             mac,
            "online":          client.get("status") == "Online",
            "ip":              client.get("ip"),
            "policy":          policy,
            "connection_type": "wifi" if client.get("wirelessCapabilities") else "wired",
            "ap":              client.get("recentDeviceName", ""),
            "vlan":            client.get("vlan"),
        })

    _save_group_state(group_name, "status", results)
    return {"success": True, "command": "status", "group": group_name,
            "results": results, "error": None}



def get_ssid() -> dict:
    """GET current config for SSID_NUMBER."""
    return _get(f"/networks/{NETWORK_ID}/wireless/ssids/{SSID_NUMBER}")


def put_ssid(payload: dict) -> dict:
    """PUT updated config for SSID_NUMBER."""
    return _put(f"/networks/{NETWORK_ID}/wireless/ssids/{SSID_NUMBER}", payload)


def get_ssid_schedule() -> dict:
    """GET the Scheduled Availability config (enabled flag + ranges) for SSID_NUMBER."""
    return _get(f"/networks/{NETWORK_ID}/wireless/ssids/{SSID_NUMBER}/schedules")


def put_ssid_schedule(payload: dict) -> dict:
    """PUT Scheduled Availability config, e.g. {"enabled": False}."""
    return _put(f"/networks/{NETWORK_ID}/wireless/ssids/{SSID_NUMBER}/schedules", payload)


def _verify_ssid(ssid_enabled, sched_enabled=None):
    """Read back the SSID (and optionally Scheduled Availability) until it matches."""
    def check():
        seen = {"ssid_enabled": get_ssid().get("enabled")}
        ok = seen["ssid_enabled"] == ssid_enabled
        if sched_enabled is not None:
            seen["schedule_enabled"] = get_ssid_schedule().get("enabled")
            ok = ok and seen["schedule_enabled"] == sched_enabled
        return ok, seen
    return _poll(check)


def _verify_fail(command, ssid_name, want, seen, extra=""):
    msg = f"Meraki did not confirm the change (wanted {want}; Meraki shows {seen}){extra}"
    log.error(f"{command}: {msg}")
    return {"success": False, "command": command, "ssid_name": ssid_name,
            "verified": False, "error": msg}


def _rollback_schedule(saved_schedule):
    """Put Scheduled Availability back to its saved value (default Enabled)."""
    try:
        enabled = saved_schedule.get("enabled", True) if saved_schedule else True
        put_ssid_schedule({"enabled": enabled})
        log.info(f"Rolled back Scheduled Availability to enabled={enabled}")
    except Exception as e:
        log.error(f"ROLLBACK FAILED - Scheduled Availability may be left disabled: {e}")


def ssid_on(minutes: int = None, use_schedule: bool = False) -> dict:
    """
    Enable SSID. Every change is READ BACK from Meraki before success is reported.

    use_schedule=True (kidson, no number): enable the SSID, leave the schedule alone.
    use_schedule=False (kidson N): suspend Scheduled Availability and enable the
    SSID; the orchestrator restores it via ssid_restore when the timer expires.
    If the change cannot be confirmed the schedule is rolled back.
    """
    suspended = False
    saved_schedule = None
    try:
        current        = get_ssid()
        saved_schedule = get_ssid_schedule()
        ssid_name      = current.get("name", "")

        _prior = _load_state().get("ssid", {}).get("saved_schedule")
        if not use_schedule and _prior:
            saved_schedule = _prior

        if use_schedule:
            put_ssid({"enabled": True})
            ok, seen = _verify_ssid(True)
            if not ok:
                return _verify_fail("ssid_on", ssid_name, {"ssid_enabled": True}, seen)
            _save_ssid_state("ssid_on_schedule", ssid_name, saved_schedule, None)
            log.info(f"SSID '{ssid_name}' enabled and CONFIRMED - Meraki schedule retained")
        else:
            suspended = True
            put_ssid_schedule({"enabled": False})
            put_ssid({"enabled": True})
            ok, seen = _verify_ssid(True, False)
            if not ok:
                _rollback_schedule(saved_schedule)
                return _verify_fail("ssid_on", ssid_name,
                                    {"ssid_enabled": True, "schedule_enabled": False}, seen,
                                    " - schedule put back")
            _save_ssid_state("ssid_on", ssid_name, saved_schedule, minutes)
            log.info(f"SSID '{ssid_name}' enabled, schedule suspended - CONFIRMED"
                     + (f" - orchestrator timer for {minutes}min" if minutes else ""))

        return {
            "success":        True,
            "verified":       True,
            "command":        "ssid_on",
            "ssid_name":      ssid_name,
            "enabled":        True,
            "minutes":        minutes,
            "use_schedule":   use_schedule,
            "schedule_saved": saved_schedule is not None,
            "error":          None,
        }
    except MerakiNetworkError:
        raise
    except Exception as e:
        if suspended:
            _rollback_schedule(saved_schedule)
        log.error(f"ssid_on failed: {e}")
        return {"success": False, "command": "ssid_on", "error": str(e)}


def ssid_restore() -> dict:
    """
    Re-enable Scheduled Availability, keep the SSID enabled, and READ BACK both
    from Meraki. Called when the kidson N timer expires. Success = confirmed.
    """
    try:
        state          = _load_state()
        saved_schedule = state.get("ssid", {}).get("saved_schedule")
        current        = get_ssid()
        ssid_name      = current.get("name", "")

        sched_enabled = saved_schedule.get("enabled", True) if saved_schedule else True
        put_ssid_schedule({"enabled": sched_enabled})
        put_ssid({"enabled": True})
        ok, seen = _verify_ssid(True, sched_enabled)
        if not ok:
            return _verify_fail("ssid_restore", ssid_name,
                                {"ssid_enabled": True, "schedule_enabled": sched_enabled}, seen)
        _save_ssid_state("ssid_restore", ssid_name, saved_schedule, None)
        log.info(f"SSID '{ssid_name}' schedule restored - CONFIRMED, SSID remains on")

        return {
            "success":           True,
            "verified":          True,
            "command":           "ssid_restore",
            "ssid_name":         ssid_name,
            "enabled":           True,
            "schedule_restored": True,
            "error":             None,
        }
    except MerakiNetworkError:
        raise
    except Exception as e:
        log.error(f"ssid_restore failed: {e}")
        return {"success": False, "command": "ssid_restore", "error": str(e)}


def ssid_off() -> dict:
    """
    Restore Scheduled Availability, disable the SSID, and READ BACK both from
    Meraki. Success = confirmed.
    """
    try:
        current   = get_ssid()
        ssid_name = current.get("name", "")

        state          = _load_state()
        saved_schedule = state.get("ssid", {}).get("saved_schedule")

        sched_enabled = saved_schedule.get("enabled", True) if saved_schedule else True
        put_ssid_schedule({"enabled": sched_enabled})
        put_ssid({"enabled": False})
        ok, seen = _verify_ssid(False, sched_enabled)
        if not ok:
            return _verify_fail("ssid_off", ssid_name,
                                {"ssid_enabled": False, "schedule_enabled": sched_enabled}, seen)
        _save_ssid_state("ssid_off", ssid_name, saved_schedule, None)
        log.info(f"SSID '{ssid_name}' disabled - CONFIRMED, schedule restored")

        return {
            "success":           True,
            "verified":          True,
            "command":           "ssid_off",
            "ssid_name":         ssid_name,
            "enabled":           False,
            "schedule_restored": True,
            "error":             None,
        }
    except MerakiNetworkError:
        raise
    except Exception as e:
        log.error(f"ssid_off failed: {e}")
        return {"success": False, "command": "ssid_off", "error": str(e)}



def _atomic_write_json(path: Path, data: dict) -> None:
    """Write JSON atomically: mkstemp → fchmod 600 → write → fsync → os.replace → dir-fsync."""
    import os, tempfile, json as _json
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            _json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, str(path))
        dfd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {"meta": {}, "groups": {}, "ssid": {}}


def _save_group_state(group_name: str, action: str, results: list):
    """Persist group action results to meraki_state.json."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state = _load_state()
    now   = datetime.now().isoformat(timespec="seconds")

    devices_state = {}
    for r in results:
        inferred_policy = (
            "Blocked" if action == "block"   and r.get("policy_set") else
            "Normal"  if action == "unblock" and r.get("policy_set") else
            r.get("policy")
        )
        devices_state[r["device"]] = {
            "mac":                r["mac"],
            "last_action":        action,
            "last_action_at":     now,
            "last_action_status": r.get("status", r.get("online")),
            "policy":             inferred_policy,
        }

    state.setdefault("groups", {})[group_name] = {
        "last_action":    action,
        "last_action_at": now,
        "devices":        devices_state,
    }
    state["meta"] = {
        "service":      "meraki_controller",
        "version":      "2.0",
        "last_updated": now,
        "status":       "ok",
        "error":        None,
    }
    _atomic_write_json(STATE_FILE, state)


def _save_ssid_state(action: str, ssid_name: str, saved_schedule, minutes):
    """Persist SSID action to meraki_state.json."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state = _load_state()
    now   = datetime.now().isoformat(timespec="seconds")

    state["ssid"] = {
        "number":         SSID_NUMBER,
        "name":           ssid_name,
        "enabled":        action == "ssid_on",
        "last_action":    action,
        "last_action_at": now,
        "minutes":        minutes if action == "ssid_on" else None,
        "saved_schedule": saved_schedule if action == "ssid_on" else None,
    }
    state["meta"] = {
        "service":      "meraki_controller",
        "version":      "2.0",
        "last_updated": now,
        "status":       "ok",
        "error":        None,
    }
    _atomic_write_json(STATE_FILE, state)


def youtube_on(group_name: str, minutes: int = None) -> dict:
    """Apply Normal policy to ALL devices (blockable + status_only), deauth each."""
    devices = _get_all_status_devices(group_name)
    if not devices:
        return {"success": False, "command": "youtube_on", "group": group_name,
                "error": f"Unknown group: {group_name}", "results": []}
    results = []
    for device_name, mac in devices.items():
        client = get_client_info(mac)
        if client is None:
            results.append({"device": device_name, "mac": mac,
                            "status": "offline_or_not_found", "policy_set": False, "deauthed": False})
            continue
        policy_ok = set_policy(client["id"], "Normal")
        ap_serial = client.get("recentDeviceSerial", "")
        deauth_ok = deauth_client(client["id"], ap_serial) if policy_ok else False
        results.append({"device": device_name, "mac": mac,
                        "status": "ok" if policy_ok else "error",
                        "policy_set": policy_ok, "deauthed": deauth_ok})
    success = all(r["policy_set"] or r["status"] == "offline_or_not_found" for r in results)
    log.info(f"youtube_on({group_name}): Normal applied, timer={minutes}min")
    return {"success": success, "command": "youtube_on", "group": group_name,
            "results": results, "minutes": minutes, "error": _group_error(success, results)}


def youtube_off(group_name: str) -> dict:
    """Apply No-YouTube policy (ID 100) to ALL devices, deauth each."""
    devices = _get_all_status_devices(group_name)
    if not devices:
        return {"success": False, "command": "youtube_off", "group": group_name,
                "error": f"Unknown group: {group_name}", "results": []}
    results = []
    for device_name, mac in devices.items():
        client = get_client_info(mac)
        if client is None:
            results.append({"device": device_name, "mac": mac,
                            "status": "offline_or_not_found", "policy_set": False, "deauthed": False})
            continue
        policy_ok = set_policy(client["id"], "No-YouTube", "100")
        ap_serial = client.get("recentDeviceSerial", "")
        deauth_ok = deauth_client(client["id"], ap_serial) if policy_ok else False
        results.append({"device": device_name, "mac": mac,
                        "status": "ok" if policy_ok else "error",
                        "policy_set": policy_ok, "deauthed": deauth_ok})
    success = all(r["policy_set"] or r["status"] == "offline_or_not_found" for r in results)
    log.info(f"youtube_off({group_name}): No-YouTube applied to {len(results)} devices")
    return {"success": success, "command": "youtube_off", "group": group_name,
            "results": results, "error": _group_error(success, results)}


def youtube_status(group_name: str) -> dict:
    """Check current policy on ALL devices — report whether No-YouTube is applied."""
    NO_YOUTUBE_ID = "100"
    devices = _get_all_status_devices(group_name)
    if not devices:
        return {"success": False, "command": "youtube_status", "group": group_name,
                "error": f"Unknown group: {group_name}", "results": []}
    results = []
    for device_name, mac in devices.items():
        client = get_client_info(mac)
        if client is None:
            results.append({"device": device_name, "mac": mac,
                            "online": False, "policy": "offline", "no_youtube": None})
            continue
        try:
            data   = _get(f"/networks/{NETWORK_ID}/clients/{client['id']}/policy")
            policy = data.get("devicePolicy", "Normal")
            pol_id = str(data.get("groupPolicyId") or "")
            no_yt  = pol_id == NO_YOUTUBE_ID
        except MerakiNetworkError:
            raise
        except Exception as e:
            log.warning(f"youtube_status: policy check failed for {device_name}: {e}")
            policy, pol_id, no_yt = "Unknown", "", None
        results.append({"device": device_name, "mac": mac,
                        "online": client.get("status") == "Online",
                        "policy": policy, "policy_id": pol_id, "no_youtube": no_yt})
    return {"success": True, "command": "youtube_status", "group": group_name,
            "results": results, "error": None}



def main():
    parser = argparse.ArgumentParser(description="MYAPP Meraki Controller")
    parser.add_argument("--command", required=True,
                        choices=["block", "unblock", "status", "ssid_on", "ssid_off", "ssid_restore", "youtube_on", "youtube_off", "youtube_status"],
                        help="Action to execute")
    parser.add_argument("--group",   help="Device group name from meraki_groups.json (e.g. kids)")
    parser.add_argument("--minutes", type=int,
                        help="SSID timed override — orchestrator sets timer; passed here for state only")
    parser.add_argument("--schedule", action="store_true",
                        help="Enable SSID using Meraki dashboard schedule (no override)")
    args = parser.parse_args()

    if not MERAKI_API_KEY:
        out = {"success": False, "error": "MERAKI_API_KEY environment variable not set"}
        print(json.dumps(out))
        sys.exit(1)

    if not NETWORK_ID:
        out = {"success": False, "error": "NETWORK_ID not configured in meraki_controller.py"}
        print(json.dumps(out))
        sys.exit(1)

    if args.command in ("block", "unblock", "status") and not args.group:
        out = {"success": False, "error": f"--group is required for command: {args.command}"}
        print(json.dumps(out))
        sys.exit(1)

    if args.command in ("ssid_on", "ssid_off") and SSID_NUMBER is None:
        out = {"success": False, "error": "SSID_NUMBER not configured in meraki_controller.py"}
        print(json.dumps(out))
        sys.exit(1)

    log.info(f"=== Meraki: {args.command}"
             + (f" group={args.group}" if args.group else "")
             + (f" minutes={args.minutes}" if args.minutes else "") + " ===")

    dispatch = {
        "block":          lambda: block_group(args.group),
        "unblock":        lambda: unblock_group(args.group),
        "status":         lambda: status_group(args.group),
        "ssid_on":        lambda: ssid_on(args.minutes, use_schedule=args.schedule),
        "ssid_off":       lambda: ssid_off(),
        "ssid_restore":   ssid_restore,
        "youtube_on":     lambda: youtube_on(args.group or "kids", args.minutes),
        "youtube_off":    lambda: youtube_off(args.group or "kids"),
        "youtube_status": lambda: youtube_status(args.group or "kids"),
    }

    try:
        result = dispatch[args.command]()
    except MerakiNetworkError as exc:
        log.error(f"Meraki command '{args.command}': network unavailable after retries — {exc}")
        result = {
            "success": False,
            "command": args.command,
            "error":   "MYAPP-SVR can't reach Meraki — server network unavailable, try again",
            "results": [],
        }

    print(json.dumps(result, indent=2))
    sys.exit(0 if result.get("success") else 1)


if __name__ == "__main__":
    main()
