#!/opt/homebrew/bin/python3
"""
MYAPP-SVR v2 — Plex Webhook Receiver
collectors/plex_webhook_receiver.py

"""

from __future__ import annotations

import email
import email.policy
import http.server
import json
import os
import signal
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional


BASE_DIR    = Path.home() / "Automations-v2"
STATE_DIR   = BASE_DIR / "state"
STATE_FILE  = STATE_DIR / "plex_activity_state.json"

sys.path.insert(0, str(BASE_DIR))
from shared.myapp_logger    import get_logger
from shared.state_reader    import write_system_status
from shared.credentials     import get as _cred_get

log = get_logger("plex_webhook_receiver", "collector")


LISTEN_HOST       = "127.0.0.1"
LISTEN_PORT       = 32410
PLEX_URL          = "http://127.0.0.1:32400"
POLL_INTERVAL_SEC = 300

PLEX_TOKEN: Optional[str] = _cred_get("plex", "token")
if not PLEX_TOKEN:
    raise RuntimeError("plex.token not found in shared/credentials.json")

PLAYING_EVENTS = {"media.play", "media.resume"}
STOPPED_EVENTS = {"media.pause", "media.stop"}


_state_lock = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _write_state(patch: dict) -> None:
    """Atomically merge patch into the existing plex_activity_state.json."""
    with _state_lock:
        try:
            with open(STATE_FILE) as f:
                state = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            state = {
                "meta":             {},
                "is_playing":       False,
                "active_sessions":  [],
                "last_event":       None,
            }

        state.update(patch)
        state["meta"]["service"]      = "plex_webhook_receiver"
        state["meta"]["version"]      = "1.0.0"
        state["meta"]["last_updated"] = _now()

        fd, tmp_path = tempfile.mkstemp(dir=STATE_DIR, suffix=".tmp")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as fh:
                json.dump(state, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            os.unlink(tmp_path)
            raise
        os.replace(tmp_path, STATE_FILE)
        dir_fd = os.open(str(STATE_DIR), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)



def _parse_plex_webhook(body: bytes, content_type: str) -> Optional[dict]:
    """
    Parse a Plex webhook multipart/form-data body.
    Returns the decoded JSON payload dict, or None on parse error.

    Plex sends: Content-Type: multipart/form-data; boundary=...
    with a single part named 'payload' containing the JSON.
    """
    try:
        mime_header = f"Content-Type: {content_type}\r\n\r\n".encode()
        msg = email.message_from_bytes(mime_header + body, policy=email.policy.compat32)

        for part in msg.walk():
            cd = part.get_param("name", header="content-disposition")
            if cd == "payload":
                raw = part.get_payload(decode=True)
                return json.loads(raw.decode("utf-8"))
    except Exception as e:
        log.warning(f"Webhook parse error: {e}")
    return None


def _handle_event(payload: dict) -> None:
    """Process a parsed Plex webhook payload and update state."""
    event      = payload.get("event", "unknown")
    metadata   = payload.get("Metadata", {})
    player     = payload.get("Player", {})
    account    = payload.get("Account", {})

    title      = metadata.get("title", "Unknown")
    media_type = metadata.get("type", "unknown")
    show       = metadata.get("grandparentTitle")
    player_name = player.get("title", "Unknown player")
    user_name  = account.get("title", "Unknown user")

    if media_type == "episode" and show:
        display_title = f"{show} — {title}"
    else:
        display_title = title

    log.info(f"Webhook: {event} | {display_title} | {player_name} ({user_name})")

    is_playing = event in PLAYING_EVENTS
    if event in STOPPED_EVENTS:
        is_playing = False

    _write_state({
        "is_playing": is_playing,
        "last_event": {
            "event":        event,
            "title":        display_title,
            "media_type":   media_type,
            "player":       player_name,
            "user":         user_name,
            "rating_key":   metadata.get("ratingKey"),
            "section_type": metadata.get("librarySectionType"),
            "at":           _now(),
        },
    })
    write_system_status("plex_webhook_receiver", "ok")


class _WebhookHandler(http.server.BaseHTTPRequestHandler):
    """Minimal HTTP handler — only POST /webhook is handled."""

    def log_message(self, fmt: str, *args) -> None:
        pass

    def do_GET(self) -> None:
        """Health check endpoint."""
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self) -> None:
        if self.path != "/webhook":
            self.send_response(404)
            self.end_headers()
            return

        content_len  = int(self.headers.get("Content-Length", 0))
        content_type = self.headers.get("Content-Type", "")
        body         = self.rfile.read(content_len)

        self.send_response(200)
        self.end_headers()

        payload = _parse_plex_webhook(body, content_type)
        if payload:
            try:
                _handle_event(payload)
            except Exception as e:
                log.error(f"Event handler error: {e}")
        else:
            log.warning("Received webhook but could not parse payload")



def _poll_sessions() -> None:
    """
    Poll Plex /status/sessions to get active sessions.
    Used as a 5-minute heartbeat fallback in case webhooks are missed.
    """
    try:
        url = f"{PLEX_URL}/status/sessions?X-Plex-Token={PLEX_TOKEN}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())

        container  = data.get("MediaContainer", {})
        size       = int(container.get("size", 0))
        sessions   = container.get("Metadata", []) or []

        active = []
        for s in sessions:
            media_type = s.get("type", "unknown")
            title      = s.get("title", "Unknown")
            show       = s.get("grandparentTitle")
            player     = (s.get("Player") or {}).get("title", "Unknown player")
            user       = (s.get("User") or {}).get("title", "Unknown user")
            state      = (s.get("Player") or {}).get("state", "unknown")
            display    = f"{show} — {title}" if (media_type == "episode" and show) else title
            active.append({
                "title":      display,
                "media_type": media_type,
                "player":     player,
                "user":       user,
                "state":      state,
            })

        is_playing = size > 0
        log.debug(f"Fallback poll: {size} active session(s)")

        _write_state({
            "is_playing":      is_playing,
            "active_sessions": active,
            "meta":            {"last_polled_at": _now()},
        })
        write_system_status("plex_webhook_receiver", "ok")

    except urllib.error.URLError as e:
        log.warning(f"Fallback poll failed (Plex unreachable?): {e}")
    except Exception as e:
        log.error(f"Fallback poll error: {e}")


def _poll_loop(stop_event: threading.Event) -> None:
    """Background thread: poll every POLL_INTERVAL_SEC until stop_event is set."""
    log.info(f"Fallback poll started — interval {POLL_INTERVAL_SEC}s")
    _poll_sessions()
    while not stop_event.wait(POLL_INTERVAL_SEC):
        _poll_sessions()
    log.info("Fallback poll stopped")



_server_ref: Optional[http.server.HTTPServer] = None
_stop_event: threading.Event = threading.Event()


def _handle_sigterm(sig, frame) -> None:
    log.info("SIGTERM received — shutting down")
    _stop_event.set()
    if _server_ref:
        threading.Thread(target=_server_ref.shutdown, daemon=True).start()



def main() -> None:
    global _server_ref

    signal.signal(signal.SIGTERM, _handle_sigterm)
    signal.signal(signal.SIGINT,  _handle_sigterm)

    if not STATE_FILE.exists():
        _write_state({
            "is_playing":      False,
            "active_sessions": [],
            "last_event":      None,
        })

    poll_thread = threading.Thread(
        target=_poll_loop,
        args=(_stop_event,),
        daemon=True,
        name="plex-fallback-poll",
    )
    poll_thread.start()

    server = http.server.HTTPServer((LISTEN_HOST, LISTEN_PORT), _WebhookHandler)
    _server_ref = server
    server.socket.setsockopt(6, 1, 1)

    log.info(f"Plex webhook receiver listening on {LISTEN_HOST}:{LISTEN_PORT}/webhook")
    log.info(f"Fallback poll interval: {POLL_INTERVAL_SEC}s")
    log.info("Configure Plex: Settings → Webhooks → http://127.0.0.1:32410/webhook")
    write_system_status("plex_webhook_receiver", "ok")

    try:
        server.serve_forever()
    except Exception as e:
        if not _stop_event.is_set():
            log.error(f"Server error: {e}")
            write_system_status("plex_webhook_receiver", "error", str(e))
            raise

    _stop_event.set()
    log.info("Plex webhook receiver stopped")


if __name__ == "__main__":
    main()
