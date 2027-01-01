#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Google Photos Collector
collectors/photos_collector.py

Two-step upload per file:
  1. POST raw bytes → get upload token
  2. POST batchCreate with token → confirm media item created
  3. Move file to NAS on confirmed success only

Auth: OAuth2 photoslibrary.appendonly.
      First-time auth: run photos_auth.py on a machine with a browser,
      copy resulting token to ~/Automations-v2/shared/google_photos_token.json.
      Token auto-refreshes on every run thereafter.

NAS unavailable: leaves files in place, writes warn status, tries next run.
"""

import json
import logging
import mimetypes
import os
import uuid
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request

HERE       = Path(__file__).parent
BASE       = HERE.parent
SHARED     = BASE / "shared"
STATE_DIR  = BASE / "state"
LOG_DIR    = BASE / "logs" / "collector"

SOURCE_DIR = Path("/Volumes/Share1/Sync-Ready")
DEST_DIR   = Path("/Volumes/CloudDrive/Photos/Moved")
NAS_MOUNT  = Path("/Volumes/Share1")
CREDS_FILE = SHARED / "google_photos_credentials.json"
TOKEN_FILE = SHARED / "google_photos_token.json"
STATE_FILE = STATE_DIR / "photos_state.json"

SCOPES          = ["https://www.googleapis.com/auth/photoslibrary.appendonly"]
UPLOAD_URL      = "https://photoslibrary.googleapis.com/v1/uploads"
BATCH_URL       = "https://photoslibrary.googleapis.com/v1/mediaItems:batchCreate"
TIMEOUT_UPLOAD  = 300
TIMEOUT_API     = 30

PHOTO_EXTS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".tiff", ".tif",
    ".bmp", ".heic", ".heif", ".raw", ".arw", ".cr2", ".nef",
    ".mp4", ".mov", ".avi", ".wmv", ".mkv", ".m4v", ".3gp",
}

LOG_DIR.mkdir(parents=True, exist_ok=True)
log = logging.getLogger("photos_collector")
log.setLevel(logging.INFO)
log.propagate = False
if not log.handlers:
    _fmt = logging.Formatter(
        "%(asctime)s  [COLLECTOR/PHOTOS]  %(levelname)-8s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    _fh = logging.FileHandler(LOG_DIR / "photos_collector.log")
    _fh.setFormatter(_fmt)
    log.addHandler(_fh)
    if sys.stdout.isatty():
        _sh = logging.StreamHandler(sys.stdout)
        _sh.setFormatter(_fmt)
        log.addHandler(_sh)

sys.path.insert(0, str(BASE))
import shared.queue_sqlite as queue_sqlite
try:
    from shared.state_reader import write_system_status
except Exception:
    def write_system_status(service, status, error=None): pass

def _enqueue_message(text: str) -> None:
    """Enqueue a notification for Admin via SQLite message queue (state/message_queue.db)."""
    try:
        now = datetime.now().isoformat(timespec="seconds")
        queue_sqlite.enqueue([{
            "id":         str(uuid.uuid4()),
            "recipient":  "admin@example.com",
            "message":    text,
            "priority":   2,
            "queued_at":  now,
            "send_after": now,
            "source":     "photos_collector",
            "status":     "pending",
            "sent_at":    None,
        }])
    except Exception as e:
        log.warning(f"Could not enqueue message: {e}")

def _prune_state(state: dict) -> int:
    """Remove fully-completed entries (moved=True) to keep the state file small.
    Called at startup before scanning for new files.
    Entries with uploaded but not yet moved are kept (failed-move retry path).
    """
    before = len(state.get("uploaded", {}))
    state["uploaded"] = {
        k: v for k, v in state.get("uploaded", {}).items()
        if not v.get("moved")
    }
    return before - len(state["uploaded"])


def _load_state() -> dict:
    try:
        if STATE_FILE.exists():
            return json.loads(STATE_FILE.read_text())
    except Exception:
        pass
    return {"meta": {}, "uploaded": {}}

def _save_state(state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2))
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log.warning(f"Could not save state: {e}")

def _file_key(path: Path) -> str:
    st = path.stat()
    return f"{path.name}_{st.st_size}_{int(st.st_mtime)}"

def _load_credentials() -> Credentials:
    if not TOKEN_FILE.exists():
        raise RuntimeError(
            f"Token file not found: {TOKEN_FILE}\n"
            "Run photos_auth.py on a machine with a browser first."
        )
    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if creds.expired and creds.refresh_token:
        log.info("Refreshing OAuth token...")
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json())
        log.info("Token refreshed and saved.")
    return creds

def _mime(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"

def _upload_file(path: Path, creds: Credentials) -> str:
    """Upload raw bytes → return upload token. Raises on failure."""
    log.info(f"  Uploading {path.name} ({path.stat().st_size:,} bytes)...")
    headers = {
        "Authorization":             f"Bearer {creds.token}",
        "Content-Type":              "application/octet-stream",
        "X-Goog-Upload-Content-Type": _mime(path),
        "X-Goog-Upload-Protocol":    "raw",
    }
    with open(path, "rb") as f:
        r = requests.post(UPLOAD_URL, headers=headers, data=f, timeout=TIMEOUT_UPLOAD)
    r.raise_for_status()
    token = r.text.strip()
    if not token:
        raise RuntimeError("Upload returned empty token")
    return token

def _create_media_item(filename: str, upload_token: str, creds: Credentials) -> str:
    """Create media item from upload token → return media item ID. Raises on failure."""
    headers = {
        "Authorization": f"Bearer {creds.token}",
        "Content-Type":  "application/json",
    }
    body = {
        "newMediaItems": [{
            "simpleMediaItem": {
                "fileName":    filename,
                "uploadToken": upload_token,
            }
        }]
    }
    r = requests.post(BATCH_URL, headers=headers, json=body, timeout=TIMEOUT_API)
    r.raise_for_status()
    data = r.json()
    results = data.get("newMediaItemResults", [])
    if not results:
        raise RuntimeError("batchCreate returned no results")
    result = results[0]
    status = result.get("status", {})
    msg = status.get("message", "")
    if msg not in ("Success", "OK", ""):
        code = status.get("code", "?")
        raise RuntimeError(f"batchCreate failed: {msg} (code {code})")
    media_id = result.get("mediaItem", {}).get("id", "")
    log.info(f"  Media item created: {media_id or '(no id)'}")
    return media_id

def main():
    log.info("─── Google Photos collector starting ───")
    state = _load_state()

    pruned = _prune_state(state)
    if pruned:
        log.info(f"Pruned {pruned} completed entr{'y' if pruned == 1 else 'ies'} from state")
        _save_state(state)

    if not NAS_MOUNT.exists() or not any(NAS_MOUNT.iterdir()):
        log.warning("NAS not mounted — skipping run")
        write_system_status("photos_collector", "warn", "NAS not mounted")
        return

    DEST_DIR.mkdir(parents=True, exist_ok=True)

    try:
        creds = _load_credentials()
    except Exception as e:
        log.error(f"Auth failed: {e}")
        write_system_status("photos_collector", "error", str(e))
        _enqueue_message(f"📷 Photos collector: auth failed\n{e}")
        return

    if not SOURCE_DIR.exists():
        log.warning(f"Source folder not found: {SOURCE_DIR}")
        write_system_status("photos_collector", "warn", "Source folder missing")
        return

    files = [
        p for p in SOURCE_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in PHOTO_EXTS
        and not p.name.startswith(".")
    ]
    log.info(f"Found {len(files)} photo/video file(s) to process")

    if not files:
        log.info("Nothing to upload.")
        write_system_status("photos_collector", "ok")
        return

    uploaded_count = 0
    moved_count    = 0
    failed         = []

    for path in sorted(files):
        key = _file_key(path)
        existing = state["uploaded"].get(key, {})

        if existing.get("moved"):
            log.debug(f"  Skipping {path.name} (already moved)")
            continue

        if existing.get("media_id") and not existing.get("moved"):
            log.info(f"  {path.name}: upload confirmed, retrying move...")
            dest = DEST_DIR / path.name
            try:
                shutil.copy(str(path), str(dest)); os.unlink(str(path))
                state["uploaded"][key]["moved"] = True
                state["uploaded"][key]["moved_at"] = datetime.now().isoformat()
                _save_state(state)
                moved_count += 1
                log.info(f"  Moved {path.name} → {dest}")
            except Exception as e:
                log.error(f"  Move failed for {path.name}: {e}")
                failed.append(path.name)
            continue

        try:
            upload_token = _upload_file(path, creds)
            media_id     = _create_media_item(path.name, upload_token, creds)
            uploaded_count += 1

            state["uploaded"][key] = {
                "filename":    path.name,
                "media_id":    media_id,
                "uploaded_at": datetime.now().isoformat(),
                "moved":       False,
            }
            _save_state(state)

            dest = DEST_DIR / path.name
            shutil.copy(str(path), str(dest)); os.unlink(str(path))
            state["uploaded"][key]["moved"]    = True
            state["uploaded"][key]["moved_at"] = datetime.now().isoformat()
            _save_state(state)
            moved_count += 1
            log.info(f"  ✓ {path.name} uploaded and moved")

        except Exception as e:
            log.error(f"  ✗ {path.name} failed: {e}")
            failed.append(path.name)

    state["meta"]["last_run"]   = datetime.now().isoformat()
    state["meta"]["last_count"] = uploaded_count
    _save_state(state)

    summary_parts = []
    if uploaded_count: summary_parts.append(f"{uploaded_count} uploaded")
    if moved_count:    summary_parts.append(f"{moved_count} moved to NAS")
    if failed:         summary_parts.append(f"{len(failed)} failed")
    summary = ", ".join(summary_parts) or "nothing to do"

    if failed:
        write_system_status("photos_collector", "warn", f"{len(failed)} file(s) failed")
        fail_list = "\n".join(f"  ⚠️ {f}" for f in failed[:5])
        _enqueue_message(f"📷 Photos: {summary}\n{fail_list}")
    else:
        write_system_status("photos_collector", "ok")
        if uploaded_count or moved_count:
            _enqueue_message(f"📷 Photos: {summary}")

    log.info(f"─── Done: {summary} ───")

if __name__ == "__main__":
    main()
