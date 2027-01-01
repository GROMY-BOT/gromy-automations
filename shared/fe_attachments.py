#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Events attachments
shared/fe_attachments.py

"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import time
from datetime import date, datetime, timedelta
from pathlib import Path

BASE_DIR = Path(os.environ.get("MYAPP_BASE", Path.home() / "Automations-v2"))
ROOT = BASE_DIR / "attachments"

MAX_BYTES = 20 * 1024 * 1024
MAX_FILES = 5
KEEP_DAYS_AFTER_END = 7
STAGING_HOURS = 24
ALLOWED_EXT = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv",
               ".jpg", ".jpeg", ".png", ".gif", ".heic")


class AttachmentError(ValueError):
    pass


def _safe_id(eid: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "-", str(eid or "")).strip("-")
    if not s or s.startswith("_"):
        raise AttachmentError("Bad entry id.")
    return s


def display_name(name: str) -> str:
    """The original file name with paths and control characters removed (shown on screen and in Outlook)."""
    n = str(name or "").replace("\\", "/").split("/")[-1]
    n = re.sub(r"[\x00-\x1f\x7f]+", "", n).strip().lstrip(".")
    stem, ext = os.path.splitext(n)
    return (stem[:80] or "file") + ext.lower()


def stored_name(eid: str, name: str, digest: str) -> str:
    stem, ext = os.path.splitext(display_name(name))
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:40] or "file"
    return f"{_safe_id(eid)}_{slug}_{digest[:8]}{ext.lower()}"


def check_name_size(name: str, size: int) -> None:
    n = display_name(name)
    if os.path.splitext(n)[1] not in ALLOWED_EXT:
        raise AttachmentError(f"{n}: that file type is not allowed. Use " + ", ".join(e[1:] for e in ALLOWED_EXT) + ".")
    if size >= MAX_BYTES:
        raise AttachmentError(f"{n} is {size / 1048576:.1f} MB. Files must be under 20 MB, so it was not added.")
    if size <= 0:
        raise AttachmentError(f"{n} is empty.")


def stage(name: str, chunks) -> dict:
    """Write an upload (an iterable of byte chunks) to the staging folder. Stops as soon as it reaches 20 MB."""
    check_name_size(name, 1)
    d = ROOT / "_staging"
    d.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(16)
    path, size, h = d / token, 0, hashlib.sha256()
    try:
        with open(path, "wb") as f:
            for c in chunks:
                size += len(c)
                if size >= MAX_BYTES:
                    raise AttachmentError(f"{display_name(name)} is too big. Files must be under 20 MB, so it was not added.")
                h.update(c)
                f.write(c)
        check_name_size(name, size)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    meta = {"name": display_name(name), "size": size, "sha256": h.hexdigest()}
    (d / (token + ".json")).write_text(json.dumps(meta))
    return {"token": token, "name": meta["name"], "size": size}


def path_of(eid: str, rec: dict) -> Path:
    return ROOT / _safe_id(eid) / os.path.basename(str(rec.get("file") or ""))


def paths_for(e: dict) -> list:
    """The entry's attachment files that exist on disk."""
    return [p for p in (path_of(e["id"], r) for r in e.get("attachments") or []) if p.is_file()]


def resolve(eid: str, current: list, wanted: list) -> list:
    """Turn the form's list ({file:..} to keep, {token:..} newly uploaded) into the records to store.
    Everything is checked before anything is moved. Files no longer wanted are removed by sweep()."""
    if not isinstance(wanted, list):
        raise AttachmentError("Attachments are not in the expected form.")
    have = {r["file"]: r for r in current or []}
    keep, moves = [], []
    for w in wanted:
        if not isinstance(w, dict):
            raise AttachmentError("Attachments are not in the expected form.")
        if w.get("token"):
            token = str(w["token"])
            src = ROOT / "_staging" / token
            if not re.fullmatch(r"[0-9a-f]{32}", token) or not src.is_file():
                raise AttachmentError("An uploaded file has expired. Remove it and choose it again.")
            meta = json.loads(Path(str(src) + ".json").read_text())
            rec = {"file": stored_name(eid, meta["name"], meta["sha256"]), "name": meta["name"],
                   "size": meta["size"], "added_at": datetime.now().isoformat(timespec="seconds")}
            moves.append((src, rec))
        elif w.get("file") in have:
            rec = have[w["file"]]
        else:
            continue
        if rec["file"] not in [k["file"] for k in keep]:
            keep.append(rec)
    if len(keep) > MAX_FILES:
        raise AttachmentError(f"At most {MAX_FILES} files can be attached to an entry.")
    for src, rec in moves:
        dst = path_of(eid, rec)
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)
        Path(str(src) + ".json").unlink(missing_ok=True)
    return keep


def expired(e: dict, today: date) -> bool:
    if e.get("repeats_yearly"):
        return False
    try:
        last = date.fromisoformat(e.get("end_date") or e.get("start_date") or "")
    except ValueError:
        return False
    return today > last + timedelta(days=KEEP_DAYS_AFTER_END)


def sweep(entries: list, outbox: Path | None = None, now: float | None = None) -> int:
    """Delete files nobody refers to: purged or removed attachments, deleted entries, old staging and outbox copies.
    A file is left alone for an hour after it was written, so a save in progress is never caught."""
    now = now or time.time()
    wanted = {e["id"]: {r["file"] for r in e.get("attachments") or []} for e in entries}
    n = 0

    def old(p: Path, hours: float) -> bool:
        return now - p.stat().st_ctime > hours * 3600

    if ROOT.is_dir():
        for d in ROOT.iterdir():
            if not d.is_dir():
                continue
            for p in d.iterdir():
                if d.name == "_staging":
                    dead = old(p, STAGING_HOURS)
                else:
                    dead = p.name not in wanted.get(d.name, set()) and (d.name not in wanted or old(p, 1))
                if dead:
                    p.unlink(missing_ok=True)
                    n += 1
            if d.name != "_staging" and not any(d.iterdir()):
                d.rmdir()
    if outbox and outbox.is_dir():
        for d in outbox.glob("fe-*"):
            if old(d, STAGING_HOURS):
                shutil.rmtree(d, ignore_errors=True)
                n += 1
    return n
