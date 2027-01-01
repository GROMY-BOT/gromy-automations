#!/opt/homebrew/bin/python3
"""
MYAPP-SVR v2 — EWeLink Collector
collectors/ewelink_collector.py

"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import signal
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, date
from pathlib import Path
from typing import Dict, Optional


BASE_DIR   = Path.home() / "Automations-v2"
STATE_DIR  = BASE_DIR / "state"
STATE_FILE   = STATE_DIR / "ewelink_state.json"
DEVICES_FILE = BASE_DIR  / "shared" / "ewelink_devices.json"

sys.path.insert(0, str(BASE_DIR))

from shared.myapp_logger  import get_logger
from shared.state_reader  import write_system_status
from shared.credentials   import get as _cred_get
from shared.announcements import check_announced, register_pending
from shared               import queue_sqlite

log = get_logger("ewelink_collector", "collector")


REGION         = "eu"
REST_BASE      = "https://eu-apia.coolkit.cc"
WS_URL         = "wss://eu-pconnect3.coolkit.cc:8080/api/ws"

HEARTBEAT_SEC             = 90
RECONNECT_SEC             = 30
TOKEN_REFRESH_BEFORE_SEC  = 300
WS_AUTH_FAIL_LIMIT        = 3

RECIPIENTS = {
    "admin": "admin@example.com",
    "adult2":  "adult2@example.com",
}
FORMAT_ID_ADMIN = 9971
FORMAT_ID_ADULT2  = 9972


APP_ID: str     = _cred_get("ewelink", "app_id")
APP_SECRET: str = _cred_get("ewelink", "app_secret")

if not APP_ID or not APP_SECRET:
    raise RuntimeError(
        "ewelink.app_id or ewelink.app_secret not found in shared/credentials.json"
    )


_state_lock        = threading.Lock()
_access_token: Optional[str] = None
_token_expiry: float = 0.0
_user_apikey:  Optional[str] = None
_device_names: Dict[str, str]  = {}
_running = True
_ws       = None
_ws_auth_failures  = 0


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")



def _write_state(patch: dict) -> None:
    """Atomically merge patch into ewelink_state.json."""
    with _state_lock:
        try:
            with open(STATE_FILE) as f:
                state = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            state = {
                "meta": {
                    "service":      "ewelink_collector",
                    "version":      "1.0.0",
                    "last_updated": _now_iso(),
                    "status":       "not_yet_run",
                    "error":        None,
                },
                "devices":  {},
                "token_ok": False,
                "ws_ok":    False,
            }

        if "meta" in patch:
            state["meta"].update(patch.pop("meta"))
        state.update(patch)
        state["meta"]["last_updated"] = _now_iso()

        data = json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8")
        fd, tmp = tempfile.mkstemp(dir=STATE_DIR)
        try:
            os.fchmod(fd, 0o644)
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, STATE_FILE)



def _sign_body(body_json: str) -> str:
    """HMAC-SHA256(body_json_string, app_secret) -> base64. Used in REST API Authorization headers."""
    sig = hmac.new(
        APP_SECRET.encode("utf-8"),
        body_json.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(sig).decode("utf-8")


def _fetch_token() -> bool:
    """
    POST /v2/user/refresh with body {rt: <refresh_token>}.
    Stores access_token + apikey in module globals and updates credentials.json.
    Falls back to credentials.user_apikey if the refresh response omits the user object.
    Returns True on success.

    Prerequisites: run collectors/ewelink_auth_setup.py once to seed the token.
    """
    global _access_token, _token_expiry, _user_apikey
    import urllib.request
    import urllib.error
    from shared.credentials import get as _cget, set as _cset

    refresh_token = _cget("ewelink", "refresh_token")
    if not refresh_token:
        msg = "No refresh_token in credentials — run: collectors/ewelink_auth_setup.py"
        log.error(msg)
        _write_state({"meta": {"status": "error", "error": "no refresh_token"}, "token_ok": False})
        write_system_status("ewelink_collector", "error", "no refresh_token")
        return False

    nonce        = uuid.uuid4().hex[:8]
    ts           = int(time.time())
    payload      = json.dumps({"rt": refresh_token})
    body         = payload.encode("utf-8")
    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Sign {_sign_body(payload)}",
        "X-CK-Appid":    APP_ID,
        "X-CK-Nonce":    nonce,
        "X-CK-Ts":       str(ts),
        "X-CK-Version":  "8",
    }
    url = f"{REST_BASE}/v2/user/refresh"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body_text = e.read().decode("utf-8", errors="replace")
        log.error(f"Token fetch HTTP error {e.code}: {body_text}")
        _write_state({"meta": {"status": "error", "error": f"token HTTP {e.code}"}})
        write_system_status("ewelink_collector", "error", f"token HTTP {e.code}")
        return False
    except Exception as e:
        log.error(f"Token fetch failed: {e}")
        _write_state({"meta": {"status": "error", "error": str(e)}})
        write_system_status("ewelink_collector", "error", str(e))
        return False

    if data.get("error", -1) != 0:
        msg = data.get("msg", "unknown")
        log.error(f"Token exchange error: {data.get('error')} {msg}")
        _write_state({"meta": {"status": "error", "error": f"token error {msg}"}})
        write_system_status("ewelink_collector", "error", f"token error {msg}")
        return False

    token_data    = data["data"]
    _access_token = token_data["at"]
    _user_apikey  = (
        token_data.get("user", {}).get("apikey", "")
        or _cget("ewelink", "user_apikey")
        or ""
    )
    expires_in    = int(token_data.get("atExpiredTime", 86400 * 30))
    _token_expiry = time.time() + expires_in
    _cset("ewelink", "access_token",  token_data["at"], "ewelink_collector")
    if token_data.get("rt"):
        _cset("ewelink", "refresh_token", token_data["rt"], "ewelink_collector")

    log.info(f"Token obtained. Apikey={_user_apikey or 'n/a'}  Expires in {expires_in}s")
    _write_state({"token_ok": True, "meta": {"status": "ok", "error": None}})
    write_system_status("ewelink_collector", "ok")
    return True


def _token_needs_refresh() -> bool:
    return time.time() >= (_token_expiry - TOKEN_REFRESH_BEFORE_SEC)



def _fetch_user_apikey(access_token: str) -> Optional[str]:
    """
    Retrieve the user apikey (UUID) required for the WS userOnline handshake.

    Strategy:
      1. GET /v2/user/profile  (Bearer auth)
         -> returns apikey directly for higher-tier appids
         -> returns EWeLink error 407 for lower-tier appids: fall through
      2. GET /v2/device/thing  -- device objects embed owner apikey
         -> thingList may be empty on some appid tiers: fall through
      3. GET /v2/family        -- family object embeds owner apikey
         -> confirmed working on developer-tier appids

    Returns the apikey string on success, None on failure.
    """
    import urllib.request
    import urllib.error

    def _get(url: str) -> Optional[dict]:
        nonce = uuid.uuid4().hex[:8]
        ts    = int(time.time())
        headers = {
            "Authorization": f"Bearer {access_token}",
            "X-CK-Appid":    APP_ID,
            "X-CK-Nonce":    nonce,
            "X-CK-Ts":       str(ts),
            "X-CK-Version":  "8",
        }
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            body_text = e.read().decode("utf-8", errors="replace")
            log.warning(f"HTTP {e.code} from {url}: {body_text}")
            return None
        except Exception as e:
            log.warning(f"Request to {url} failed: {e}")
            return None

    data = _get(f"{REST_BASE}/v2/user/profile")
    if data is not None:
        err = data.get("error", -1)
        if err == 0:
            apikey = data.get("data", {}).get("user", {}).get("apikey", "")
            if apikey:
                log.info(f"User apikey from /v2/user/profile: {apikey[:8]}…")
                return apikey
        elif err != 407:
            log.error(f"User profile error {err}: {data.get('msg', '')}")
            return None

    log.info("Falling back to /v2/device/thing to retrieve user apikey ...")
    data = _get(f"{REST_BASE}/v2/device/thing?num=1&beginIndex=0")
    if data is not None and data.get("error", -1) == 0:
        for item in data.get("data", {}).get("thingList", []):
            apikey = item.get("itemData", {}).get("apikey", "")
            if apikey:
                log.info(f"User apikey from /v2/device/thing: {apikey[:8]}…")
                return apikey

    log.info("Falling back to /v2/family to retrieve user apikey ...")
    data = _get(f"{REST_BASE}/v2/family")
    if data is None:
        log.error("Family request failed — cannot retrieve user apikey")
        return None

    if data.get("error", -1) != 0:
        log.error(f"Family error {data.get('error')}: {data.get('msg', '')}")
        return None

    for family in data.get("data", {}).get("familyList", []):
        apikey = family.get("apikey", "")
        if apikey:
            log.info(f"User apikey from /v2/family: {apikey[:8]}…")
            return apikey

    log.error("Family response contained no apikey")
    return None


def _queue_leak_alert(device_id: str, device_name: str) -> None:
    """
    Fire iMessage alerts to Admin and Adult2 for a water leak event.
    Uses SQLite queue (priority 2, no send_after restriction -- 24/7).
    Dedup via announcements.py with daily key.
    """
    today   = str(date.today())
    ann_key = f"ewelink|water_leak|{device_id}|{today}"

    if check_announced(ann_key):
        log.info(f"Water leak alert already sent today for {device_id} -- skipping (dedup)")
        return

    register_pending(
        key=ann_key,
        type_="water_leak",
        source="ewelink_collector",
        tags=["admin", "adult2"],
        payload={
            "device_id":   device_id,
            "device_name": device_name,
            "detected_at": _now_iso(),
        },
    )

    label   = device_name or device_id
    message = (
        f"\U0001f6a8 Water leak detected!\n"
        f"Sensor: {label}\n"
        f"Time: {datetime.now().strftime('%H:%M on %d %b %Y')}\n"
        f"Check immediately."
    )

    now_iso = _now_iso()
    entries = [
        {
            "id":               str(uuid.uuid4()),
            "status":           "pending",
            "recipient":        RECIPIENTS["admin"],
            "message":          message,
            "priority":         2,
            "queued_at":        now_iso,
            "send_after":       now_iso,
            "source":           "ewelink_collector",
            "format_id":        FORMAT_ID_ADMIN,
            "announcement_key": ann_key,
        },
        {
            "id":               str(uuid.uuid4()),
            "status":           "pending",
            "recipient":        RECIPIENTS["adult2"],
            "message":          message,
            "priority":         2,
            "queued_at":        now_iso,
            "send_after":       now_iso,
            "source":           "ewelink_collector",
            "format_id":        FORMAT_ID_ADULT2,
            "announcement_key": ann_key,
        },
    ]
    queue_sqlite.enqueue(entries)
    log.warning(f"WATER LEAK ALERT queued for {label} -- admin + adult2")



def _on_open(ws) -> None:
    log.info("WebSocket connected -- sending userOnline handshake")
    nonce = uuid.uuid4().hex[:8]
    ts    = int(time.time())
    handshake = {
        "action":   "userOnline",
        "at":       _access_token,
        "apikey":   _user_apikey or "",
        "appid":    APP_ID,
        "nonce":    nonce,
        "ts":       ts,
        "version":  8,
        "sequence": str(ts),
    }
    ws.send(json.dumps(handshake))


def _on_message(ws, message: str) -> None:
    global _ws_auth_failures

    if message == "pong":
        log.debug("WS pong received")
        return

    try:
        data = json.loads(message)
    except json.JSONDecodeError:
        log.warning(f"WS non-JSON message: {message[:200]}")
        return

    action = data.get("action", "")
    error  = data.get("error", 0)

    if action == "userOnline" or "config" in data:
        if error == 0:
            _ws_auth_failures = 0
            log.info("WS handshake OK -- monitoring devices in real time")
            _write_state({"ws_ok": True, "meta": {"status": "ok", "error": None}})
            write_system_status("ewelink_collector", "ok")
        else:
            log.error(f"WS handshake failed: error={error} msg={data.get('reason', '')}")
            _write_state({"ws_ok": False,
                          "meta": {"status": "error", "error": f"WS handshake {error}"}})
            write_system_status("ewelink_collector", "error", f"WS handshake {error}")
            if error == 400:
                _ws_auth_failures += 1
                log.warning(
                    f"WS 400 auth failure #{_ws_auth_failures}/{WS_AUTH_FAIL_LIMIT} "
                    f"(apikey={_user_apikey or 'missing'})"
                )
                if _ws_auth_failures >= WS_AUTH_FAIL_LIMIT:
                    log.error(
                        "3 consecutive WS 400 failures -- restarting to fetch "
                        "user_apikey from /v2/user/profile"
                    )
                    ws.close()
                    sys.exit(0)
            ws.close()
        return

    if action in ("update", "sysmsg"):
        device_id   = data.get("deviceid", "")
        params      = data.get("params", {})
        device_name = _device_names.get(device_id) or data.get("name", device_id)

        if not device_id:
            return

        log.debug(f"Device update: {device_id} params={params}")

        _write_state({
            "devices": {
                device_id: {
                    "name":         device_name,
                    "params":       params,
                    "last_updated": _now_iso(),
                }
            }
        })

        if "water" in params:
            water_val = params["water"]
            if water_val == 1:
                log.warning(f"Water leak detected on {device_id} ({device_name})")
                _queue_leak_alert(device_id, device_name)
            elif water_val == 0:
                log.info(f"Water sensor {device_id} ({device_name}) reports CLEAR")
                write_system_status("ewelink_collector", "ok")
        return

    if error in (401, 406):
        log.warning(f"WS auth error {error} -- refreshing token and reconnecting")
        global _access_token
        _access_token = None
        ws.close()
        return

    log.debug(f"WS message (unhandled action={action!r}): {str(data)[:200]}")


def _on_error(ws, error) -> None:
    log.error(f"WS error: {error}")
    _write_state({"ws_ok": False,
                  "meta": {"status": "error", "error": str(error)}})
    write_system_status("ewelink_collector", "error", str(error))


def _on_close(ws, close_status_code, close_msg) -> None:
    log.info(f"WS closed: code={close_status_code} msg={close_msg}")
    _write_state({"ws_ok": False})



def _heartbeat_loop(stop_event: threading.Event) -> None:
    """Send 'ping' every HEARTBEAT_SEC seconds while WS is open."""
    while not stop_event.wait(HEARTBEAT_SEC):
        try:
            if _ws is not None:
                _ws.send("ping")
                log.debug("WS ping sent")
        except Exception as e:
            log.debug(f"Heartbeat ping failed (WS may be reconnecting): {e}")



def _run_ws_session() -> None:
    """Create and run one WebSocket session (blocking until closed)."""
    global _ws
    try:
        import websocket
    except ImportError:
        log.error(
            "websocket-client not installed. "
            "Run: /opt/homebrew/bin/pip3 install websocket-client --break-system-packages"
        )
        time.sleep(60)
        return

    app = websocket.WebSocketApp(
        WS_URL,
        on_open=_on_open,
        on_message=_on_message,
        on_error=_on_error,
        on_close=_on_close,
    )
    _ws = app
    app.run_forever(ping_interval=0)
    _ws = None


def _handle_signal(sig, frame) -> None:
    global _running
    log.info(f"Signal {sig} received -- shutting down")
    _running = False
    if _ws is not None:
        try:
            _ws.close()
        except Exception:
            pass


def main() -> None:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT,  _handle_signal)
    global _user_apikey, _device_names

    if DEVICES_FILE.exists():
        try:
            with open(DEVICES_FILE) as _f:
                _device_names = json.load(_f)
            log.info(f"Loaded {len(_device_names)} device name(s) from {DEVICES_FILE.name}")
        except Exception as _e:
            log.warning(f"Could not load {DEVICES_FILE.name}: {_e}")

    log.info("EWeLink collector starting (EW=9970)")

    if not STATE_FILE.exists():
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        _write_state({
            "meta": {
                "service":      "ewelink_collector",
                "version":      "1.0.0",
                "last_updated": _now_iso(),
                "status":       "not_yet_run",
                "error":        None,
            },
            "devices":  {},
            "token_ok": False,
            "ws_ok":    False,
        })

    stop_heartbeat = threading.Event()
    heartbeat_thread = threading.Thread(
        target=_heartbeat_loop,
        args=(stop_heartbeat,),
        daemon=True,
        name="ewelink-heartbeat",
    )
    heartbeat_thread.start()

    while _running:
        if not _access_token or _token_needs_refresh():
            log.info("Fetching OAuth2 token ...")
            if not _fetch_token():
                log.error(f"Token fetch failed -- retrying in {RECONNECT_SEC}s")
                time.sleep(RECONNECT_SEC)
                continue

        if not _user_apikey:
            log.info("user_apikey not in credentials -- fetching from /v2/user/profile ...")
            from shared.credentials import set as _cset
            apikey = _fetch_user_apikey(_access_token)
            if apikey:
                _user_apikey = apikey
                _cset("ewelink", "user_apikey", apikey, "ewelink_collector")
                log.info("user_apikey saved to credentials")
            else:
                log.error(
                    "Failed to fetch user_apikey from /v2/user/profile -- "
                    "userOnline handshake will fail (will retry after restart)"
                )

        log.info(f"Connecting to {WS_URL} ...")
        _run_ws_session()

        if _running:
            log.info(f"WS session ended -- reconnecting in {RECONNECT_SEC}s")
            time.sleep(RECONNECT_SEC)

    stop_heartbeat.set()
    log.info("EWeLink collector stopped")


if __name__ == "__main__":
    main()
