#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Files added folders ("sources")
shared/family_sources.py

"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from shared import family_activity as activity
from shared import family_events_store as fe

BASE_DIR = Path(os.environ.get("MYAPP_BASE", Path.home() / "Automations-v2"))
STATE = BASE_DIR / "state" / "family_files_sources.json"
HOME_DIR = Path.home()
VOLUMES = Path("/Volumes")
PEOPLE = list(fe.WHO_KEYS)
OWNER = "admin"
TYPES = {"nas": "NAS", "mac": "Mac folder"}
DOCS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv"}
IMAGES = {".jpg", ".jpeg", ".png", ".gif", ".heic"}
MAX_FILES = 5000
SCAN_HOURS = (8, 10, 12, 14, 16)
SCAN_UNTIL = 17
SF_DATALESS = 0x40000000


class SourceError(ValueError):
    pass



def roots(kind: str) -> dict:
    """Top-level places for each type: {name shown: path}. A top level itself can never be added."""
    out = {}
    if kind == "nas":
        if VOLUMES.is_dir():
            for p in sorted(VOLUMES.iterdir()):
                if not p.is_symlink() and os.path.ismount(p):
                    out[p.name] = p
        cloud = HOME_DIR / "Library" / "CloudStorage"
        if cloud.is_dir():
            for p in sorted(cloud.glob("OneDrive*")):
                if p.is_dir():
                    out[p.name] = p
    elif kind == "mac":
        out["Home"] = HOME_DIR
    return out


def _allowed_name(name: str, kind: str, depth: int) -> bool:
    """Hidden folders and anything holding this system's own code and keys are never offered."""
    if name.startswith((".", "~$", "@", "#")) or name.lower().startswith("automations"):
        return False
    return not (kind == "mac" and depth == 0 and name in ("Library", "Applications"))


def _locate(kind: str, rel: str):
    """'<top name>/sub/folder' -> (path, parts). Refuses anything that leaves its top level."""
    if kind not in TYPES:
        raise SourceError("Choose NAS or Mac folder.")
    parts = [p for p in str(rel or "").split("/") if p]
    top = roots(kind).get(parts[0]) if parts else None
    if top is None:
        raise SourceError("That folder is not available.")
    for depth, name in enumerate(parts[1:]):
        if name == ".." or not _allowed_name(name, kind, depth):
            raise SourceError("That folder cannot be added.")
    path = top.joinpath(*parts[1:])
    real, root = path.resolve(), top.resolve()
    if real != root and root not in real.parents:
        raise SourceError("That folder cannot be added.")
    return path, parts


def browse(kind: str, rel: str = "") -> list:
    """Sub-folder names for the picker."""
    if not rel:
        return list(roots(kind))
    path, parts = _locate(kind, rel)
    try:
        with os.scandir(path) as it:
            return sorted((e.name for e in it if e.is_dir(follow_symlinks=False)
                           and _allowed_name(e.name, kind, len(parts) - 1)), key=str.lower)
    except OSError:
        raise SourceError("That folder could not be opened.") from None



def load() -> dict:
    try:
        d = json.loads(STATE.read_text())
    except FileNotFoundError:
        d = {}
    d.setdefault("next", 1)
    d.setdefault("sources", {})
    return d


@contextmanager
def _edit():
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(str(STATE) + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            d = load()
            yield d
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False))
            os.replace(tmp, STATE)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _people(v) -> list:
    out = [p for p in PEOPLE if p in (v or [])]
    if not out:
        raise SourceError("Tick at least one person. Nothing was saved.")
    return out


def _label(kind: str, parts: list) -> str:
    return f"{TYPES[kind]} \u00b7 {parts[-1]}"


def add(kind: str, rel: str, access, subfolders=True, docs=True, images=True, who="Admin") -> str:
    path, parts = _locate(kind, rel)
    if len(parts) < 2:
        raise SourceError("Pick a folder inside it. The whole drive cannot be added.")
    if not path.is_dir():
        raise SourceError("That folder is not available.")
    if not docs and not images:
        raise SourceError("Tick at least one kind of file to index.")
    with _edit() as d:
        if any(s["path"] == str(path) for s in d["sources"].values()):
            raise SourceError("That folder has already been added.")
        sid = f"S-{d['next']:03d}"
        d["next"] += 1
        d["sources"][sid] = {"type": kind, "path": str(path), "rel": "/".join(parts), "label": _label(kind, parts),
                             "access": _people(access), "subfolders": bool(subfolders), "docs": bool(docs),
                             "images": bool(images), "paused": False, "scanned": None, "offline": False,
                             "files": {}, "added_at": datetime.now().isoformat(timespec="seconds")}
    activity.log("Source added", d["sources"][sid]["label"], "Access: " + ", ".join(_people(access)), who)
    return sid


def update(sid: str, data: dict, who="Admin") -> None:
    with _edit() as d:
        s = d["sources"].get(sid)
        if not s:
            raise SourceError("That source is no longer there.")
        changed = []
        if "access" in data and _people(data["access"]) != s["access"]:
            s["access"] = _people(data["access"])
            changed.append("access: " + ", ".join(s["access"]))
        for k in ("subfolders", "docs", "images"):
            if k in data and bool(data[k]) != s[k]:
                s[k], s["scanned"] = bool(data[k]), None
                changed.append(f"{k}: {'on' if s[k] else 'off'}")
                if k == "subfolders" and not s[k]:
                    s["files"] = {r: f for r, f in s["files"].items() if "/" not in r}
        if not s["docs"] and not s["images"]:
            raise SourceError("Tick at least one kind of file to index.")
        for k, exts in (("docs", DOCS), ("images", IMAGES)):
            if not s[k]:
                s["files"] = {r: f for r, f in s["files"].items() if os.path.splitext(r)[1].lower() not in exts}
        if "paused" in data and bool(data["paused"]) != s["paused"]:
            s["paused"] = bool(data["paused"])
            changed.append("paused" if s["paused"] else "resumed")
        label = s["label"]
    if changed:
        activity.log("Source changed", label, "; ".join(changed), who)


def remove(sid: str, who="Admin") -> None:
    """Forget the folder. Only our own record of it goes; the folder and its files are not touched."""
    with _edit() as d:
        s = d["sources"].pop(sid, None)
    if not s:
        raise SourceError("That source is no longer there.")
    activity.log("Source removed", s["label"], "The folder and its files were not touched", who)



def _online(path: Path) -> bool:
    if VOLUMES in path.parents:
        share = VOLUMES / path.relative_to(VOLUMES).parts[0]
        if not os.path.ismount(share):
            return False
    return path.is_dir()


def _walk(s: dict, held: frozenset = frozenset()) -> dict:
    top, found, counted = Path(s["path"]), {}, 0
    exts = (DOCS if s["docs"] else set()) | (IMAGES if s["images"] else set())

    def fail(err):
        if Path(err.filename or "") == top:
            raise err

    for folder, dirs, names in os.walk(top, onerror=fail, followlinks=False):
        here = Path(folder)
        depth = s["rel"].count("/") + len(here.relative_to(top).parts)
        dirs[:] = sorted(n for n in dirs if _allowed_name(n, s["type"], depth) and not (here / n).is_symlink())
        if not s["subfolders"]:
            dirs[:] = []
        for n in sorted(names):
            p = here / n
            if n.startswith((".", "~$")) or os.path.splitext(n)[1].lower() not in exts:
                continue
            try:
                st = p.lstat()
            except OSError:
                continue
            if p.is_symlink():
                continue
            found[p.relative_to(top).as_posix()] = [st.st_size, int(st.st_mtime),
                                                    bool(getattr(st, "st_flags", 0) & SF_DATALESS)]
            counted += str(p) not in held
            if counted >= MAX_FILES:
                return found
    return found


def scan(sid: str) -> None:
    s = load()["sources"].get(sid)
    if not s:
        return
    found, problem = None, ""
    if _online(Path(s["path"])):
        try:
            found = _walk(s, _held_inside(sid, s))
        except PermissionError:
            problem = "No permission"
        except OSError:
            problem = "Offline"
    else:
        problem = "Offline"
    with _edit() as d:
        cur = d["sources"].get(sid)
        if not cur or cur["path"] != s["path"] or any(cur[k] != s[k] for k in ("subfolders", "docs", "images")):
            return
        cur["scanned"] = datetime.now().isoformat(timespec="seconds")
        was, old = cur["offline"], cur["files"]
        cur["offline"] = problem or False
        if found is not None:
            cur["files"] = found
        new, gone = (len(set(found) - set(old)), len(set(old) - set(found))) if found is not None else (0, 0)
    if problem and not was:
        activity.log("Source unavailable", s["label"], problem + ". The index is kept")
    elif new or gone:
        activity.log("Folder scanned", s["label"], f"{new} new, {gone} no longer there")


_scanning: set = set()
_lock = threading.Lock()


def _due(scanned, now: datetime) -> bool:
    """Has a scan slot passed since this folder was last looked at? A never-scanned folder is always due."""
    if not scanned:
        return True
    past = [h for h in SCAN_HOURS if h <= now.hour]
    if not past or now.hour >= SCAN_UNTIL:
        return False
    return datetime.fromisoformat(scanned) < now.replace(hour=past[-1], minute=0, second=0, microsecond=0)


def scan_later(force: str = "") -> None:
    """Re-scan anything due at the latest scan time, or the one asked for."""
    now = datetime.now()
    for sid, s in load()["sources"].items():
        due = _due(s["scanned"], now)
        if s["paused"] or not (sid == force or (not force and due)):
            continue
        with _lock:
            if sid in _scanning:
                continue
            _scanning.add(sid)

        def run(k=sid):
            try:
                scan(k)
            finally:
                with _lock:
                    _scanning.discard(k)
        threading.Thread(target=run, daemon=True).start()



def key_of(path: str) -> str:
    """One key per file on disk, whichever added folder it was found through."""
    return "src:" + hashlib.sha256(path.encode("utf-8", "surrogateescape")).hexdigest()[:24]


def _prefix(s: dict) -> str:
    return s["path"].rstrip("/") + "/"


def _covers(s: dict, path: str) -> bool:
    """Is this file one that folder is set to index?"""
    mine, ext = _prefix(s), os.path.splitext(path)[1].lower()
    return (path.startswith(mine) and (s["subfolders"] or "/" not in path[len(mine):])
            and ext in (DOCS if s["docs"] else set()) | (IMAGES if s["images"] else set()))


def _inside(src: dict, sid: str) -> list:
    """Folders added inside this one."""
    return [o for k, o in src.items() if k != sid and _prefix(o).startswith(_prefix(src[sid]))]


def _held_inside(sid: str, s: dict) -> frozenset:
    src = load()["sources"]
    if sid not in src:
        return frozenset()
    return frozenset(_prefix(o) + rel for o in _inside(src, sid) for rel in o["files"])


def files() -> list:
    """Every indexed file, once, owned by the deepest added folder containing it. Reads our index only."""
    src = load()["sources"]
    out = []
    for sid, s in src.items():
        if s["paused"]:
            continue
        inner = _inside(src, sid)
        for rel, (size, mtime, cloud) in s["files"].items():
            full = _prefix(s) + rel
            if any(_covers(o, full) for o in inner):
                continue
            out.append({"key": key_of(full), "sid": sid, "rel": rel, "path": full, "size": size, "mtime": mtime,
                        "cloud": cloud, "access": s["access"], "label": s["label"], "offline": s["offline"]})
    return out


def safe_path(sid: str, path: str) -> bool:
    """True if the file still resolves to inside its added folder (no shortcut leading elsewhere)."""
    s = load()["sources"].get(sid)
    if not s or s["paused"]:
        return False
    p = Path(path)
    return not p.is_symlink() and Path(s["path"]).resolve() in p.resolve().parents


def overview() -> list:
    src = load()["sources"]
    counts: dict = {}
    for f in files():
        counts[f["sid"]] = counts.get(f["sid"], 0) + 1
    out = []
    for sid, s in sorted(src.items(), key=lambda kv: kv[1]["path"].lower()):
        above = [o for o, x in src.items() if o != sid and s["path"].startswith(x["path"].rstrip("/") + "/")]
        out.append({k: s[k] for k in ("type", "rel", "label", "access", "subfolders", "docs", "images", "paused",
                                      "scanned", "offline")} |
                   {"id": sid, "count": len(s["files"]) if s["paused"] else counts.get(sid, 0), "nested": len(above),
                    "full": len(set(_prefix(s) + r for r in s["files"]) - _held_inside(sid, s)) >= MAX_FILES})
    return out
