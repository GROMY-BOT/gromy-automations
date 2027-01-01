#!/usr/bin/env python3
"""
MYAPP-SVR v2 — `f1 live` on demand from a short snapshot of the F1 live timing hub
shared/f1_live.py

Why (3 Oct 2026): `f1 live` read a file written only by the OpenF1 live tracker, and only for Race and Sprint, so
practice and qualifying always answered "no session in progress", and OpenF1 refuses us during every live
session anyway. The live timing hub hands over its complete current state when you Subscribe (see f1_hub.py), so
there is no stream to keep running: when someone asks, take a snapshot, format it, reply. Snapshots are cached
for 15 seconds so several requests share one connection; after a failure we do not try again for 10 seconds.

The reply always says how current the data is ("as at 08:31:22" from the hub's own heartbeat) and warns if the
timing looks stale, so a snapshot that turns out NOT to be live would show itself instead of silently giving old
positions. If the hub cannot be reached the handler says live timing is unavailable.

States (from the hub's SessionStatus):
  live       Started                     order + lap (race) or time left (practice, qualifying) + flags
  suspended  Aborted                     red flag, session stopped
  break      Finished between Q parts    "Q1 finished - Q2 to follow"
  over       Finished / Finalised / Ends the order, marked as finished (official results follow)
  idle       over, and the hub's last heartbeat is 90+ minutes old: no session is live
  pre        Inactive                    not started yet, with the start time
  unknown    anything else

Record shapes are confirmed for practice and qualifying; race gap fields (GapToLeader etc.), LapCount, TrackStatus
and RaceControlMessages are read defensively because no live race snapshot has been seen yet.

Python 3.9 compatible.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from shared import f1_hub, f1_official
except ImportError:
    import f1_hub
    import f1_official

REQUESTS_PATH = Path(__file__).resolve().parent.parent / "state" / "f1_live_requests.json"
CACHE_SECONDS = 15
FAIL_BACKOFF = 10
CONNECT_TIMEOUT = 4
READ_TIMEOUT = 6
STALE_SECONDS = 120
NO_LIVE_AFTER_MIN = 90

_lock = threading.Lock()
_cache = {"t": 0.0, "snap": None, "fail_until": 0.0}

_TRACK = {"2": "Yellow flag", "4": "Safety car", "5": "Red flag", "6": "Virtual safety car",
          "7": "Virtual safety car ending"}


def now_local() -> datetime:
    return datetime.now()



def get_snapshot(max_age=CACHE_SECONDS, fetch=None, clock=time.time):
    """The hub's state, from the cache if it is under `max_age` seconds old, else a fresh short connection.
    None if the hub cannot be reached (and no new attempt for FAIL_BACKOFF seconds)."""
    with _lock:
        now = clock()
        if _cache["snap"] is not None and now - _cache["t"] < max_age:
            return _cache["snap"]
        if now < _cache["fail_until"]:
            return None
        fn = fetch or (lambda: f1_hub.fetch_snapshot(timeout=READ_TIMEOUT, connect_timeout=CONNECT_TIMEOUT))
        snap = fn()
        if snap:
            _cache.update(t=clock(), snap=snap, fail_until=0.0)
        else:
            _cache["fail_until"] = clock() + FAIL_BACKOFF
        return snap or None



def _parse_utc(text):
    """ISO time with Z and 1-7 fractional digits -> naive UTC datetime, or None."""
    if not text:
        return None
    try:
        t = str(text).replace("Z", "+00:00")
        if "." in t:
            head, rest = t.split(".", 1)
            digits = ""
            for ch in rest:
                if not ch.isdigit():
                    break
                digits += ch
            t = head + "." + digits[:6].ljust(6, "0") + rest[len(digits):]
        d = datetime.fromisoformat(t)
        return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d
    except Exception:
        return None


def heartbeat_local(snap):
    u = _parse_utc(((snap or {}).get("Heartbeat") or {}).get("Utc"))
    return f1_official.utc_to_local(u) if u else None


def session_info(snap):
    s = f1_hub.snapshot_session(snap)
    info = s["info"]
    start, _ = f1_official.session_utc(info)
    td = (snap or {}).get("TimingData")
    return {"round": s["round"], "name": s["name"], "type": s["type"],
            "meeting": (info.get("Meeting") or {}).get("Name"),
            "status": f1_hub.snapshot_status(snap),
            "start_local": f1_official.utc_to_local(start) if start else None,
            "part": td.get("SessionPart") if isinstance(td, dict) else None,
            "key": f"{s['round']}|{s['name']}"}


def live_state(snap, now) -> str:
    info = session_info(snap)
    status = info["status"]
    if status == "Started":
        return "live"
    if status == "Aborted":
        return "suspended"
    if status == "Inactive":
        return "pre"
    if status in f1_hub.FINISHED:
        if info["type"] == "Qualifying" and status == "Finished" and info["part"] in (1, 2):
            return "break"
        hb = heartbeat_local(snap)
        if hb and now - hb > timedelta(minutes=NO_LIVE_AFTER_MIN):
            return "idle"
        return "over"
    return "unknown"


def _rows(snap, name):
    timing = (snap or {}).get("TimingData") or {}
    entries = f1_official.parse_classification(timing, (snap or {}).get("DriverList") or {})
    is_race = name in ("Race", "Sprint")
    out = []
    for e in entries[: (5 if is_race else 10)]:
        if is_race:
            raw = (timing.get("Lines") or {}).get(e["number"]) or {}
            tail = "OUT" if e["retired"] else ("leader" if e["pos"] == 1 else (e["gap"] or ""))
            if raw.get("InPit") and not e["retired"]:
                tail = (tail + " (pit)").strip()
        else:
            tail = e["best_lap"] or ""
        out.append(f"P{e['pos'] or '?'} {e['code']}  {tail}".rstrip())
    return out


def _lap_text(snap):
    lc = (snap or {}).get("LapCount") or {}
    cur, tot = lc.get("CurrentLap"), lc.get("TotalLaps")
    if cur and tot:
        return f"Lap {cur}/{tot}"
    return f"Lap {cur}" if cur else ""


def _remaining(snap, now_utc):
    c = (snap or {}).get("ExtrapolatedClock") or {}
    try:
        h, m, s = [int(x) for x in str(c.get("Remaining")).split(":")]
    except (TypeError, ValueError):
        return ""
    secs = h * 3600 + m * 60 + s
    if c.get("Extrapolating"):
        u = _parse_utc(c.get("Utc"))
        if u:
            secs -= max(0, (now_utc - u).total_seconds())
    secs = max(0, int(secs))
    if secs >= 3600:
        return f"⏱ {secs // 3600}:{(secs % 3600) // 60:02d}:{secs % 60:02d} left"
    return f"⏱ {secs // 60}:{secs % 60:02d} left"


def _track_line(snap):
    ts = (snap or {}).get("TrackStatus") or {}
    code, msg = str(ts.get("Status") or ""), ts.get("Message")
    if code in _TRACK:
        return f"⚠️ {_TRACK[code]}"
    if code and code != "1" and msg and msg != "AllClear":
        return f"⚠️ {msg}"
    return ""


def _rc_lines(snap, n=2):
    rc = (snap or {}).get("RaceControlMessages") or {}
    msgs = rc.get("Messages") if isinstance(rc, dict) else None
    if isinstance(msgs, dict):
        msgs = [msgs[k] for k in sorted(msgs, key=lambda k: int(k) if str(k).isdigit() else 0)]
    if not isinstance(msgs, list):
        return []
    notable = [m for m in msgs[-6:] if isinstance(m, dict) and m.get("Category") in ("SafetyCar", "Flag")]
    return [f"⚑ {str(m.get('Message', ''))[:70]}" for m in notable[-n:]]


def _next_session_line(now):
    try:
        store = f1_official.load_store()
        best = None
        for r, name, s in f1_official._sessions_of(store):
            if not s.get("start_utc"):
                continue
            start = f1_official.utc_to_local(f1_official._from_iso(s["start_utc"]))
            if start > now and (best is None or start < best[0]):
                best = (start, name)
        if best:
            return f"Next: {best[1]} {best[0]:%a %d %b %H:%M}"
    except Exception:
        pass
    return ""


def format_live(snap, race_name=None, now=None) -> str:
    now = now or now_local()
    info = session_info(snap)
    state = live_state(snap, now)
    name = info["name"] or "Session"
    title = f"🏎 {race_name or info['meeting'] or 'F1'} — {name}"
    hb = heartbeat_local(snap)
    now_utc = now.astimezone(timezone.utc).replace(tzinfo=None)

    if state == "idle":
        out = f"🏎 No session is live right now.\nThe last one was {name} — send f1 results."
        nxt = _next_session_line(now)
        return out + ("\n" + nxt if nxt else "")
    if state == "pre":
        t = info["start_local"]
        return f"{title}\nNot started yet" + (f" (starts {t:%H:%M})" if t else "") + "."

    is_race = name in ("Race", "Sprint")
    sub, warn = [], ""
    if state == "live":
        if name == "Qualifying" and info["part"]:
            title += f" (Q{info['part']})"
        sub.append(_lap_text(snap) if is_race else _remaining(snap, now_utc))
        if hb:
            sub.append(f"as at {hb:%H:%M:%S}")
            age = (now - hb).total_seconds()
            if age > STALE_SECONDS:
                warn = f"⚠️ Timing is {int(age // 60)} min old — it may not be live"
    elif state == "suspended":
        sub.append("🔴 Red flag — session suspended")
        if hb:
            sub.append(f"as at {hb:%H:%M:%S}")
    elif state == "break":
        sub.append(f"⏸ Q{info['part']} finished — Q{int(info['part']) + 1} to follow")
    elif state == "over":
        sub.append("🏁 Finished" + (f" · timing as at {hb:%H:%M}" if hb else "") + " (official results follow)")
    else:
        sub.append(f"Live timing status: {info['status'] or 'unknown'}")

    lines = [title]
    head2 = " · ".join(x for x in sub if x)
    if head2:
        lines.append(head2)
    if warn:
        lines.append(warn)
    rows = _rows(snap, name)
    if not rows:
        return "\n".join(lines + ["", "Position data not yet available — try again in a moment."])
    lines += [""] + rows
    if state in ("live", "suspended"):
        extra = ([_track_line(snap)] if _track_line(snap) else []) + _rc_lines(snap)
        if extra:
            lines += [""] + extra
    return "\n".join(lines)



def allow_request(sender: str, session_key: str, limit: int, path=None) -> bool:
    """True and counted, or False when `sender` has used `limit` requests in this session. The counts reset by
    themselves when the session changes."""
    p = Path(path or REQUESTS_PATH)
    try:
        with open(p) as f:
            d = json.load(f)
    except Exception:
        d = {}
    if d.get("session") != session_key or not isinstance(d.get("counts"), dict):
        d = {"session": session_key, "counts": {}}
    n = int(d["counts"].get(sender, 0))
    if n >= limit:
        return False
    d["counts"][sender] = n + 1
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(p) + ".tmp")
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, p)
    except OSError:
        pass
    return True
