#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Files library
shared/family_files.py

"""
from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from shared import family_activity as activity
from shared import family_events_store as fe
from shared import family_review as review
from shared import family_sources as sources
from shared import ff_keywords as kw
from shared import fe_attachments as fa

BASE_DIR = Path(os.environ.get("MYAPP_BASE", Path.home() / "Automations-v2"))
HOME = BASE_DIR / "family_files"
UPLOADS, STAGING, TEXT = HOME / "uploads", HOME / "_staging", HOME / "text"
STATE = BASE_DIR / "state" / "family_files.json"
OCR = Path(__file__).with_name("ff_ocr.swift")

PEOPLE = list(fe.WHO_KEYS)
OWNER = "admin"
MAX_TEXT = 200_000
READ_MAX = 50 * 1024 * 1024


class FilesError(ValueError):
    pass



def _delete(path: Path) -> bool:
    """Remove one of OUR files. Refuses links and anything that does not resolve to inside family_files/."""
    path = Path(path)
    if path.is_symlink():
        raise FilesError("Refused: that is a shortcut, not a file in Family Files.")
    real, root = path.resolve(), HOME.resolve()
    if root not in real.parents:
        raise FilesError("Refused: that file is outside Family Files.")
    if not real.is_file():
        return False
    real.unlink()
    parent = real.parent
    if parent.parent == UPLOADS.resolve() and not any(parent.iterdir()):
        parent.rmdir()
    return True



def _load() -> dict:
    try:
        d = json.loads(STATE.read_text())
    except FileNotFoundError:
        d = {}
    d.setdefault("next", 1)
    d.setdefault("files", {})
    d.setdefault("events", {})
    return d


@contextmanager
def _edit():
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(str(STATE) + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            d = _load()
            yield d
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False))
            os.replace(tmp, STATE)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)



def invited(e: dict) -> list:
    """Who an entry invites. With a calendar invite that is 'Who'. Messages only: whoever a reminder goes to."""
    who = [k for k in e.get("who") or [] if k in PEOPLE]
    if e.get("send_to") in ("Cal", "Both") and e.get("section") != fe.PERSONAL:
        return who
    out = []
    for r in list(e.get("msg_reminders") or []) + [e.get("attach_reminder")]:
        if not isinstance(r, dict):
            continue
        to = r.get("to")
        if r is e.get("attach_reminder") and not to:
            continue
        out += [k for k in (to or who) if k in PEOPLE]
    return list(dict.fromkeys(out))


def access_of(base: list, meta: dict, owner: bool = True) -> list:
    """owner: the owner is included by default (not for added folders, whose own ticks decide)."""
    s = (set(base) | ({OWNER} if owner else set()) | set(meta.get("add") or [])) - set(meta.get("remove") or [])
    return [p for p in PEOPLE if p in s]


def can_see(item: dict, person: str) -> bool:
    return person in item["access"]



def _entries() -> dict:
    return {e["id"]: e for e in fe.load_config().get("entries", [])}


def _origin_entry(m: dict, entries: dict):
    """The invite a kept copy came from. Matched on creation time too, so a reused ID never passes on access."""
    o = m.get("origin") or {}
    e = entries.get(o.get("eid"))
    return e if e and e.get("created_at") == o.get("created_at") else None


def _ekey(eid: str, stored: str) -> str:
    return f"ev:{eid}:{stored}"


def _event_fields(e: dict) -> dict:
    return {"event": e.get("title") or "", "when": e.get("start_date") or "", "time": e.get("start_time") or "",
            "location": e.get("location") or ""}


def _title_from(name: str) -> str:
    stem = os.path.splitext(fa.display_name(name))[0]
    return re.sub(r"[_\-]+", " ", stem).strip().capitalize() or "File"


def _migrate_folder_keys() -> None:
    """Once: folder files used to be keyed by source. Carry their edits, text and Review state to the new keys."""
    if _load().get("folder_keys") == 2:
        return
    moved = []
    with _edit() as d:
        if d.get("folder_keys") == 2:
            return
        for sid, s in sources.load()["sources"].items():
            for rel in s["files"]:
                old = f"src:{sid}:{hashlib.sha256(rel.encode('utf-8', 'surrogateescape')).hexdigest()[:20]}"
                new = sources.key_of(s["path"].rstrip("/") + "/" + rel)
                if old in d["events"]:
                    m = d["events"].pop(old)
                    d["events"].setdefault(new, m)
                a, b = _text_path(old), _text_path(new)
                for src_path, dst in ((a, b), (a.with_suffix(".kw.json"), b.with_suffix(".kw.json"))):
                    if src_path.is_file() and not dst.is_file():
                        os.replace(src_path, dst)
                moved.append((old, new))
        d["folder_keys"] = 2
    for old, new in moved:
        review.rename(old, new)


def items() -> list:
    _migrate_folder_keys()
    d, entries, out = _load(), _entries(), []
    kept = {(m["origin"]["eid"], m["origin"]["file"]): k for k, m in d["files"].items() if m.get("origin")}
    for e in entries.values():
        for r in e.get("attachments") or []:
            p = fa.path_of(e["id"], r)
            if (e["id"], r["file"]) in kept or not p.is_file():
                continue
            key = _ekey(e["id"], r["file"])
            m = d["events"].get(key, {})
            until = None
            if not e.get("repeats_yearly"):
                try:
                    last = date.fromisoformat(e.get("end_date") or e.get("start_date") or "")
                    until = (last + timedelta(days=fa.KEEP_DAYS_AFTER_END)).isoformat()
                except ValueError:
                    pass
            out.append(dict(_event_fields(e), key=key, source="event", file=r["file"], name=r.get("name") or r["file"],
                            size=r.get("size"), title=m.get("title") or e.get("title") or _title_from(r["file"]),
                            nicknames=m.get("nicknames") or [], notes=m.get("notes") or "",
                            keywords=m.get("keywords"), details=m.get("details"), kinds=m.get("kinds"), base=invited(e), access=access_of(invited(e), m),
                            until=until, keep=False, expires=None, path=str(p)))
    for k, m in d["files"].items():
        p = UPLOADS / k / m["file"]
        e = _origin_entry(m, entries)
        base = invited(e) if e else (m.get("origin") or {}).get("base", [])
        it = dict(key=k, source="kept" if m.get("origin") else "upload", file=m["file"], name=m["name"],
                  size=m.get("size"), title=m.get("title") or _title_from(m["name"]),
                  nicknames=m.get("nicknames") or [], notes=m.get("notes") or "", keywords=m.get("keywords"), details=m.get("details"), kinds=m.get("kinds"),
                  base=base, access=access_of(base, m), until=m.get("expires"), keep=bool(m.get("origin")),
                  expires=m.get("expires"), path=str(p), missing=not p.is_file())
        if e:
            it.update(_event_fields(e))
        out.append(it)
    for f in sources.files():
        m = d["events"].get(f["key"], {})
        name = f["rel"].rsplit("/", 1)[-1]
        out.append(dict(key=f["key"], source="folder", file=name, name=name, size=f["size"],
                        title=m.get("title") or _title_from(name), nicknames=m.get("nicknames") or [],
                        notes=m.get("notes") or "", keywords=m.get("keywords"), details=m.get("details"), kinds=m.get("kinds"), base=f["access"],
                        access=access_of(f["access"], m, owner=False), until=None, keep=False, expires=None, path=f["path"],
                        sid=f["sid"], folder=f["label"], rel=f["rel"], mtime=f["mtime"], cloud=f["cloud"],
                        offline=f["offline"]))
    out.sort(key=lambda i: i["title"].lower())
    return out


def get(key: str) -> dict:
    it = next((i for i in items() if i["key"] == key), None)
    if not it:
        raise FilesError("That file is no longer in the library.")
    return it



def add_upload(name: str, chunks) -> str:
    """Store a manual upload. Same size and type limits as event attachments."""
    fa.check_name_size(name, 1)
    STAGING.mkdir(parents=True, exist_ok=True)
    tmp = STAGING / os.urandom(16).hex()
    size, h = 0, hashlib.sha256()
    try:
        with open(tmp, "wb") as f:
            for c in chunks:
                size += len(c)
                if size >= fa.MAX_BYTES:
                    raise fa.AttachmentError(f"{fa.display_name(name)} is too big. Files must be under 20 MB, so it was not added.")
                h.update(c)
                f.write(c)
        fa.check_name_size(name, size)
    except Exception:
        _delete(tmp)
        raise
    with _edit() as d:
        key = f"FF-{d['next']:03d}"
        d["next"] += 1
        stored = fa.stored_name(key, name, h.hexdigest())
        (UPLOADS / key).mkdir(parents=True, exist_ok=True)
        os.replace(tmp, UPLOADS / key / stored)
        d["files"][key] = {"file": stored, "name": fa.display_name(name), "size": size, "sha256": h.hexdigest(),
                           "added_at": datetime.now().isoformat(timespec="seconds"), "title": _title_from(name)}
    return key


def _clean_words(v, n, ln) -> list:
    return list(dict.fromkeys(str(x).strip()[:ln] for x in (v or []) if str(x).strip()))[:n]


def _text_path(key: str) -> Path:
    return TEXT / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".txt")


def save(key: str, data: dict, who: str = "Admin") -> str:
    """Save title, nicknames, notes, access, expiry and approved details. Returns the item's (possibly new) key."""
    it = get(key)
    access = data.get("access")
    expires = data.get("expires") or None
    if access is not None and not {p for p in access if p in PEOPLE}:
        raise FilesError("Tick at least one person. Nothing was saved.")
    if expires:
        try:
            if date.fromisoformat(expires) < date.today():
                raise FilesError("The expiry date is in the past. The file would be deleted straight away.")
        except ValueError:
            raise FilesError("The expiry date is not a date.") from None
    with _edit() as d:
        bucket = d["events"] if it["source"] in ("event", "folder") else d["files"]
        m = bucket.setdefault(key, {})
        if "title" in data:
            m["title"] = str(data["title"]).strip()[:120]
        if "nicknames" in data:
            m["nicknames"] = _clean_words(data["nicknames"], 10, 40)
        if "notes" in data:
            m["notes"] = str(data["notes"]).strip()[:1000]
        for field, n, ln in (("keywords", 40, 60), ("details", 30, 160), ("kinds", 6, 30)):
            if field in data:
                if data[field] is None:
                    m.pop(field, None)
                else:
                    m[field] = _clean_words(data[field], n, ln)
        if access is not None:
            want = {p for p in access if p in PEOPLE}
            default = set(it["base"]) | (set() if it["source"] == "folder" else {OWNER})
            m["add"] = sorted(want - default)
            m["remove"] = sorted(default - want)
        if "expires" in data and it["source"] in ("upload", "kept"):
            m["expires"] = expires
    now = get(key)
    changed = [w for w in ("title", "nicknames", "notes", "expires", "keywords", "details", "kinds") if it.get(w) != now.get(w)]
    if now["access"] != it["access"]:
        activity.log("Access changed", now["title"], "Now: " + ", ".join(now["access"]), who)
    if changed:
        activity.log("Edited", now["title"], ", ".join(changed), who)
    return key


def keep(key: str, who: str = "Admin") -> str:
    """'Keep in library': give an event attachment its own copy, so the 7-day purge does not take it."""
    it = get(key)
    if it["source"] != "event":
        return key
    activity.log("Kept in library", it["title"], "", who)
    eid = key.split(":", 2)[1]
    src = Path(it["path"])
    with _edit() as d:
        nk = f"FF-{d['next']:03d}"
        d["next"] += 1
        stored = fa.stored_name(nk, it["name"], hashlib.sha256(src.read_bytes()).hexdigest())
        (UPLOADS / nk).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, UPLOADS / nk / stored)
        m = d["events"].pop(key, {})
        m.update(file=stored, name=it["name"], size=it["size"], title=it["title"],
                 added_at=datetime.now().isoformat(timespec="seconds"),
                 origin={"eid": eid, "file": it["file"], "base": it["base"],
                         "created_at": _entries()[eid].get("created_at")})
        d["files"][nk] = m
    if _text_path(key).is_file():
        shutil.copyfile(_text_path(key), _text_path(nk))
        _delete(_text_path(key))
    review.rename(key, nk)
    return nk


def unkeep(key: str, who: str = "Admin") -> str:
    """Drop the kept copy. Only while the invite still has the file, so unticking never loses the only copy."""
    it = get(key)
    if it["source"] != "kept":
        return key
    with _edit() as d:
        m = d["files"][key]
        o = m["origin"]
        e = _origin_entry(m, _entries())
        if not e or not any(r["file"] == o["file"] and fa.path_of(e["id"], r).is_file() for r in e.get("attachments") or []):
            raise FilesError("This is now the only copy. Use Delete if you no longer want it.")
        nk = _ekey(o["eid"], o["file"])
        d["events"][nk] = {k: m[k] for k in ("title", "nicknames", "notes", "keywords", "details", "kinds", "add", "remove") if k in m}
        _delete(UPLOADS / key / m["file"])
        del d["files"][key]
    activity.log("Kept copy removed", it["title"], "", who)
    if _text_path(key).is_file():
        shutil.copyfile(_text_path(key), _text_path(nk))
        _delete(_text_path(key))
    review.rename(key, nk)
    return nk


def remove(key: str, who: str = "Admin") -> None:
    """Delete an upload or kept copy on request. Event attachments are managed in Family Events."""
    if key.startswith("ev:"):
        raise FilesError("This file belongs to an invite. Remove it in Family Events.")
    if key.startswith("src:"):
        raise FilesError("Files in added folders are never deleted from here.")
    with _edit() as d:
        m = d["files"].get(key)
        if not m:
            raise FilesError("That file is no longer in the library.")
        _delete(UPLOADS / key / m["file"])
        del d["files"][key]
    _delete(_text_path(key))
    activity.log("Deleted", m.get("title") or m.get("name"), "", who)


def purge(today: date | None = None) -> int:
    """Delete uploads past their expiry date, abandoned uploads, and text whose file has gone."""
    today = today or date.today()
    n = 0
    with _edit() as d:
        for key, m in list(d["files"].items()):
            exp = m.get("expires")
            if exp and date.fromisoformat(exp) < today:
                _delete(UPLOADS / key / m["file"])
                del d["files"][key]
                activity.log("Deleted on expiry date", m.get("title") or m.get("name"))
                n += 1
    if STAGING.is_dir():
        for p in STAGING.iterdir():
            if datetime.now().timestamp() - p.stat().st_mtime > 24 * 3600:
                n += _delete(p)
    live = {_text_path(i["key"]) for i in items()}
    live |= {t.with_suffix(".kw.json") for t in live}
    if TEXT.is_dir():
        for p in [*TEXT.glob("*.txt"), *TEXT.glob("*.kw.json")]:
            if p not in live:
                _delete(p)
    return n



def _ocr(path: Path) -> str:
    """Apple Vision through a small Swift script: photos, HEIC and scanned PDFs."""
    r = subprocess.run(["/usr/bin/swift", str(OCR), str(path)], capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise FilesError("Text recognition failed.")
    return r.stdout


def read_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".txt", ".csv"):
        return path.read_text(errors="replace")[:MAX_TEXT]
    if ext == ".pdf":
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            t = "\n".join(pg.extract_text() or "" for pg in pdf.pages[:100])
        return t if len(t.strip()) > 20 else _ocr(path)
    if ext == ".docx":
        import docx
        doc = docx.Document(str(path))
        return "\n".join([p.text for p in doc.paragraphs] +
                         [" | ".join(c.text for c in r.cells) for tb in doc.tables for r in tb.rows])
    if ext == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        return "\n".join(" | ".join(str(c) for c in row if c is not None)
                         for ws in wb.worksheets for row in ws.iter_rows(max_row=500, values_only=True))
    if ext == ".pptx":
        with zipfile.ZipFile(path) as z:
            return "\n".join(" ".join(re.findall(r"<a:t>([^<]*)</a:t>", z.read(n).decode("utf-8", "replace")))
                             for n in sorted(z.namelist()) if re.match(r"ppt/slides/slide\d+\.xml$", n))
    if ext == ".doc":
        return subprocess.run(["/usr/bin/textutil", "-convert", "txt", "-stdout", str(path)],
                              capture_output=True, text=True, timeout=60).stdout
    if ext in (".jpg", ".jpeg", ".png", ".gif", ".heic"):
        return _ocr(path)
    return ""


_busy: set = set()
_lock = threading.Lock()
_todo: queue.Queue = queue.Queue()
_worker = None


_read_already: dict = {}


def index(key: str, path: str) -> None:
    """Read one file's text. Cloud-only and very large files are left alone (reading would download them)."""
    p, text = Path(path), ""
    try:
        st = p.stat()
        sig = (p.name.lower(), st.st_size, int(st.st_mtime))
        donor = _read_already.get(sig)
        if donor and donor != key and key.startswith("src:") and _text_path(donor).is_file():
            TEXT.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(_text_path(donor), _text_path(key))
            return
        if st.st_size < READ_MAX and not getattr(st, "st_flags", 0) & sources.SF_DATALESS:
            text = read_text(p)[:MAX_TEXT]
    except FileNotFoundError:
        return
    except Exception:
        text = ""
    TEXT.mkdir(parents=True, exist_ok=True)
    _text_path(key).write_text(text)
    if text and key.startswith("src:"):
        _read_already[sig] = key
    review.parsed(key)


def _work() -> None:
    while True:
        key, path = _todo.get()
        try:
            index(key, path)
        except Exception:
            pass
        finally:
            with _lock:
                _busy.discard(key)


def index_later(listing: list) -> None:
    """Queue unread files for the single background reader, our own files first."""
    global _worker
    with _lock:
        if _worker is None:
            _worker = threading.Thread(target=_work, daemon=True)
            _worker.start()
        for it in listing:
            if it["source"] == "folder" and _text_path(it["key"]).is_file():
                _read_already.setdefault((it["name"].lower(), it["size"], it["mtime"]), it["key"])
        for it in sorted(listing, key=lambda i: i["source"] == "folder"):
            k = it["key"]
            if k in _busy or it.get("missing") or it.get("cloud") or it.get("offline") or _text_path(k).is_file():
                continue
            _busy.add(k)
            _todo.put((k, it["path"]))


def text_of(key: str):
    """None while not yet read."""
    p = _text_path(key)
    return p.read_text(errors="replace") if p.is_file() else None


def analysis(key: str, filename: str):
    """Type, keywords and details worked out from the text already read. None until the file has been read."""
    tp = _text_path(key)
    if not tp.is_file():
        return None
    cache = tp.with_suffix(".kw.json")
    stamp = [kw.RULES_VERSION, tp.stat().st_mtime_ns, filename]
    try:
        d = json.loads(cache.read_text())
        if d.pop("stamp") == stamp:
            return d
    except (OSError, ValueError, KeyError):
        pass
    d = kw.analyse(tp.read_text(errors="replace"), filename)
    cache.write_text(json.dumps(dict(d, stamp=stamp), ensure_ascii=False))
    return d


def card(it: dict) -> dict:
    """What is known about a file: your edits where you made them, otherwise automatic."""
    a = analysis(it["key"], it["name"]) or {"kinds": [], "keywords": [], "details": [], "refs": []}
    return {"kinds": a["kinds"] if it.get("kinds") is None else it["kinds"], "refs": a["refs"],
            "keywords": a["keywords"] if it.get("keywords") is None else it["keywords"],
            "details": a["details"] if it.get("details") is None else it["details"],
            "edited": [f for f in ("keywords", "details", "kinds") if it.get(f) is not None]}


def search(q: str, person: str = OWNER, manage: bool = False) -> list:
    """Keys that match every word, among the files this person may see (manage: all, for the console). Looks inside files too."""
    words = str(q or "").lower().split()
    out = []
    for it in items():
        if not manage and not can_see(it, person):
            continue
        c = card(it)
        hay = " ".join([it["title"], it["name"], " ".join(it["nicknames"]), it["notes"], it.get("event", ""),
                        it.get("location", ""), " ".join(c["kinds"]), " ".join(c["keywords"]), " ".join(c["details"]),
                        text_of(it["key"]) or ""]).lower()
        if all(w in hay or (len(w) > 3 and w.endswith("s") and w[:-1] in hay) for w in words):
            out.append(it["key"])
    return out
