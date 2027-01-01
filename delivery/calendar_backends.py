#!/usr/bin/env python3
"""
MYAPP-SVR v2 - calendar backends
delivery/calendar_backends.py

The calendar writer talks to a backend through this small interface, so the
calendar can be swapped without touching the sync logic. Today there is one real
backend, Outlook through Microsoft Graph.

    create(ev)  -> uid            make a new entry, return its id
    update(ev)  -> None           change an existing entry (ev.uid set)
    delete(ev)  -> None           remove an entry (ev.uid + ev.calendar set)
    find(ev)    -> uid | None     duplicate guard: same summary on the same day, skipping ids in `exclude`

Backends: OutlookGraphBackend (Microsoft Graph, personal account), DryRunBackend (logs what it would do),
FakeBackend (tests). The Apple Calendar backend (osascript) was removed on 20 Dec 2026.

"""
from __future__ import annotations

import base64
import json
import logging
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

@dataclass
class CalEvent:
    calendar: str
    summary: str
    start: datetime
    end: datetime
    all_day: bool = False
    location: str = ""
    notes: str = ""
    alert_minutes: Optional[int] = None
    show_as: str = "Busy"
    yearly: bool = False
    uid: str = ""
    attendees: list = field(default_factory=list)
    start_tz: Optional[str] = None
    end_tz: Optional[str] = None
    start_local: Optional[datetime] = None
    end_local: Optional[datetime] = None


_log = logging.getLogger("delivery.calendar_writer")


class BackendError(Exception):
    pass


class NotFoundError(BackendError):
    """The calendar entry no longer exists in the calendar (someone deleted it by hand)."""


class AuthError(BackendError):
    """Sign-in to the calendar service is broken and a person must fix it; the writer stops the run instead of failing every entry."""


class CalendarBackend:
    name = "base"

    def create(self, ev: CalEvent) -> str: raise NotImplementedError
    def update(self, ev: CalEvent) -> None: raise NotImplementedError
    def delete(self, ev: CalEvent) -> None: raise NotImplementedError
    def find(self, ev: CalEvent, exclude: set = frozenset()) -> Optional[str]: raise NotImplementedError
    def list_attachments(self, uid: str) -> list: raise NotImplementedError
    def add_attachment(self, uid: str, name: str, data: bytes) -> str: raise NotImplementedError
    def remove_attachment(self, uid: str, att_id: str) -> None: raise NotImplementedError
    def set_attendees(self, uid: str, emails: list) -> None: raise NotImplementedError
    def sync_attendees(self, uid: str, wanted: list, managed: list) -> tuple: raise NotImplementedError


class OutlookGraphBackend(CalendarBackend):
    """Outlook.com calendar of user@example.com through Microsoft Graph (personal account, delegated sign-in).

    uid  = the Graph event id (long, opaque).  Graph's own iCalUId is NOT the Apple UID, so existing ledger entries
           are moved over once by delivery/graph_adopt.py.
    All-day: Graph wants the END as the next midnight (exclusive), so an entry on one day is start=D, end=D+1 and an
           entry 15-19 Feb is start=15, end=20.  (CalEvent carries the LAST day inclusive for all-day entries.)
    Timed: local London time with the Windows zone name "GMT Standard Time" (the store already converts other zones to London).
    Invites: attendees are added at create only; Graph then emails the invitation, and emails
           updates / cancellations to attendees when the organiser changes or deletes the event. That cannot be turned off.
    Safe to retry: every create carries one transactionId for all its attempts, so a retried POST cannot make a duplicate.
    """
    name = "outlook"
    GRAPH = "https://graph.microsoft.com/v1.0"
    SHOW = {"Free": "free", "Busy": "busy", "Out of Office": "oof"}
    SEL = "id,subject,start,end,isAllDay,showAs,isReminderOn,reminderMinutesBeforeStart,type,recurrence,attendees,iCalUId"

    def __init__(self, auth=None, transport=None, tz_name: str = "GMT Standard Time", sleep=time.sleep,
                 timeout: int = 30, max_tries: int = 4, **_ignored):
        self._auth = auth
        self._transport = transport or self._urllib_transport
        self.tz_name = tz_name
        self._sleep = sleep
        self.timeout = timeout
        self.max_tries = max_tries
        self._cals: dict = {}

    def _auth_obj(self):
        if self._auth is None:
            from shared.ms_graph_auth import GraphAuth
            self._auth = GraphAuth()
        return self._auth

    def _urllib_transport(self, method, url, body, headers):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data, headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {}), dict(r.headers)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                j = json.loads(raw) if raw else {}
            except ValueError:
                j = {}
            return e.code, j, dict(e.headers or {})

    def _req(self, method: str, path_or_url: str, body=None, headers: dict | None = None) -> dict:
        root = str(Path(__file__).resolve().parent.parent)
        if root not in sys.path:
            sys.path.insert(0, root)
        from shared.ms_graph_auth import GraphAuthError
        auth = self._auth_obj()
        url = path_or_url if path_or_url.startswith("http") else self.GRAPH + path_or_url
        relogged = False
        for attempt in range(1, self.max_tries + 1):
            try:
                tok = auth.token()
            except GraphAuthError as ex:
                raise AuthError(str(ex)) if ex.permanent else BackendError(str(ex)) from None
            h = {"Authorization": "Bearer " + tok, "Content-Type": "application/json", **(headers or {})}
            try:
                st, j, rh = self._transport(method, url, body, h)
            except (urllib.error.URLError, OSError, TimeoutError) as ex:
                if attempt == self.max_tries:
                    raise BackendError(f"Graph unreachable: {type(ex).__name__}") from None
                self._sleep(2 ** attempt)
                continue
            if st < 400:
                return j or {}
            if st == 401 and not relogged:
                relogged = True
                auth.invalidate()
                continue
            if st in (429, 500, 502, 503, 504) and attempt < self.max_tries:
                ra = {k.lower(): v for k, v in (rh or {}).items()}.get("retry-after")
                self._sleep(min(int(ra), 60) if ra and str(ra).isdigit() else 2 ** attempt)
                continue
            err = (j or {}).get("error", {}) if isinstance(j, dict) else {}
            code, msg = err.get("code", ""), str(err.get("message", ""))[:200]
            if st == 404 or code in ("ErrorItemNotFound", "ErrorInvalidIdMalformed"):
                raise NotFoundError(f"Graph {st} {code}: {msg}")
            if st == 401:
                raise AuthError(f"Graph refused the sign-in (401) - {msg}")
            raise BackendError(f"Graph {st} {code}: {msg}")
        raise BackendError("Graph: out of retries")

    @staticmethod
    def _q(**kw) -> str:
        return urllib.parse.urlencode(kw, quote_via=urllib.parse.quote)

    def _pages(self, path: str, headers: dict | None = None):
        url = path
        while url:
            j = self._req("GET", url, headers=headers)
            yield from j.get("value", [])
            url = j.get("@odata.nextLink")

    def calendar_id(self, name: str) -> str:
        if not self._cals:
            for c in self._pages("/me/calendars?" + self._q(**{"$select": "id,name,isDefaultCalendar", "$top": "100"})):
                self._cals[c["name"].strip().lower()] = c["id"]
        cid = self._cals.get((name or "").strip().lower())
        if not cid:
            raise BackendError(f"Outlook calendar {name!r} not found")
        return cid

    def ensure_calendar(self, name: str) -> str:
        try:
            return self.calendar_id(name)
        except BackendError:
            c = self._req("POST", "/me/calendars", {"name": name})
            self._cals[name.strip().lower()] = c["id"]
            return c["id"]

    def delete_calendar(self, name: str) -> None:
        cid = self.calendar_id(name)
        self._req("DELETE", "/me/calendars/" + urllib.parse.quote(cid, safe=""))
        self._cals.pop(name.strip().lower(), None)

    def _times(self, ev: CalEvent) -> tuple:
        if ev.all_day:
            s = ev.start.replace(hour=0, minute=0, second=0, microsecond=0)
            e = ev.end.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            if e <= s:
                e = s + timedelta(days=1)
            return ({"dateTime": s.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
                    {"dateTime": e.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"})
        return (self._in_zone(ev.start, ev.start_tz, ev.start_local), self._in_zone(ev.end, ev.end_tz, ev.end_local))

    def _in_zone(self, uk_clock: datetime, tz: Optional[str], local: Optional[datetime] = None) -> dict:
        """Old entries (no zone): the UK clock time. With a zone: the clock time as entered when we have it (Outlook then
        applies that zone's daylight-saving rules for that date), otherwise the UK time converted into the zone."""
        fmt = "%Y-%m-%dT%H:%M:%S"
        if not tz:
            return {"dateTime": uk_clock.strftime(fmt), "timeZone": self.tz_name}
        name = self.tz_name if tz == "Europe/London" else tz
        if local is not None:
            return {"dateTime": local.strftime(fmt), "timeZone": name}
        if tz == "Europe/London":
            return {"dateTime": uk_clock.strftime(fmt), "timeZone": name}
        from zoneinfo import ZoneInfo
        conv = uk_clock.replace(tzinfo=ZoneInfo("Europe/London")).astimezone(ZoneInfo(tz)).replace(tzinfo=None)
        return {"dateTime": conv.strftime(fmt), "timeZone": name}

    def payload(self, ev: CalEvent, create: bool) -> dict:
        start, end = self._times(ev)
        p = {"subject": ev.summary, "isAllDay": bool(ev.all_day), "start": start, "end": end,
             "location": {"displayName": ev.location or ""},
             "body": {"contentType": "text", "content": ev.notes or ""},
             "showAs": self.SHOW.get(ev.show_as, "busy"),
             "isReminderOn": ev.alert_minutes is not None}
        if ev.alert_minutes is not None:
            p["reminderMinutesBeforeStart"] = abs(int(ev.alert_minutes))
        if create:
            if ev.yearly:
                s = ev.start
                p["recurrence"] = {"pattern": {"type": "absoluteYearly", "interval": 1, "dayOfMonth": s.day, "month": s.month},
                                   "range": {"type": "noEnd", "startDate": s.strftime("%Y-%m-%d")}}
            if ev.attendees:
                p["attendees"] = [{"emailAddress": {"address": a}, "type": "required"} for a in ev.attendees]
        return p

    def create(self, ev: CalEvent) -> str:
        body = self.payload(ev, create=True)
        body["transactionId"] = str(uuid.uuid4())
        j = self._req("POST", "/me/calendars/" + urllib.parse.quote(self.calendar_id(ev.calendar), safe="") + "/events", body)
        return j["id"]

    def update(self, ev: CalEvent) -> None:
        self._req("PATCH", "/me/events/" + urllib.parse.quote(ev.uid, safe=""), self.payload(ev, create=False))

    def delete(self, ev: CalEvent) -> None:
        try:
            self._req("DELETE", "/me/events/" + urllib.parse.quote(ev.uid, safe=""))
        except NotFoundError:
            _log.info(f"DELETE {ev.summary!r}: already gone from Outlook")

    def find(self, ev: CalEvent, exclude: set = frozenset()) -> Optional[str]:
        d = ev.start.replace(hour=0, minute=0, second=0, microsecond=0)
        q = self._q(startDateTime=(d - timedelta(days=1)).strftime("%Y-%m-%dT00:00:00"),
                    endDateTime=(d + timedelta(days=2)).strftime("%Y-%m-%dT00:00:00"),
                    **{"$select": "id,subject,start,isAllDay", "$top": "100"})
        want = (ev.summary or "").strip().lower()
        for e in self._pages(f"/me/calendars/{urllib.parse.quote(self.calendar_id(ev.calendar), safe='')}/calendarView?{q}",
                             headers={"Prefer": f'outlook.timezone="{self.tz_name}"'}):
            if e["id"] not in exclude and (e.get("subject") or "").strip().lower() == want and e["start"]["dateTime"][:10] == d.strftime("%Y-%m-%d"):
                return e["id"]
        return None

    SIMPLE_MAX = 3 * 1024 * 1024
    CHUNK = 12 * 320 * 1024

    def _ev(self, uid: str) -> str:
        return "/me/events/" + urllib.parse.quote(uid, safe="")

    def list_attachments(self, uid: str) -> list:
        return [{"id": a["id"], "name": a.get("name", "")}
                for a in self._pages(self._ev(uid) + "/attachments?" + self._q(**{"$select": "id,name"}))]

    def add_attachment(self, uid: str, name: str, data: bytes) -> str:
        if len(data) < self.SIMPLE_MAX:
            j = self._req("POST", self._ev(uid) + "/attachments",
                          {"@odata.type": "#microsoft.graph.fileAttachment", "name": name,
                           "contentBytes": base64.b64encode(data).decode()})
            return j["id"]
        j = self._req("POST", self._ev(uid) + "/attachments/createUploadSession",
                      {"AttachmentItem": {"attachmentType": "file", "name": name, "size": len(data)}})
        for i in range(0, len(data), self.CHUNK):
            part = data[i:i + self.CHUNK]
            self._put_chunk(j["uploadUrl"], part, f"bytes {i}-{i + len(part) - 1}/{len(data)}")
        for a in self.list_attachments(uid):
            if a["name"] == name:
                return a["id"]
        raise BackendError(f"Graph: the upload of {name!r} did not arrive")

    def _put_chunk(self, url: str, part: bytes, content_range: str) -> None:
        req = urllib.request.Request(url, part, {"Content-Length": str(len(part)), "Content-Range": content_range,
                                                 "Content-Type": "application/octet-stream"}, method="PUT")
        try:
            with urllib.request.urlopen(req, timeout=max(self.timeout, 120)) as r:
                r.read()
        except urllib.error.HTTPError as e:
            raise BackendError(f"Graph upload failed ({e.code})") from None
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise BackendError(f"Graph upload failed: {type(e).__name__}") from None

    def remove_attachment(self, uid: str, att_id: str) -> None:
        try:
            self._req("DELETE", self._ev(uid) + "/attachments/" + urllib.parse.quote(att_id, safe=""))
        except NotFoundError:
            pass

    def set_attendees(self, uid: str, emails: list) -> None:
        self._req("PATCH", self._ev(uid),
                  {"attendees": [{"emailAddress": {"address": a}, "type": "required"} for a in emails]})

    def sync_attendees(self, uid: str, wanted: list, managed: list) -> tuple:
        """Make the family guests (`managed` addresses) match `wanted`. Guests added by hand in Outlook are kept.
        Nothing is sent to Graph when the list already matches. Returns (added, removed)."""
        now = self._req("GET", self._ev(uid) + "?" + self._q(**{"$select": "attendees"})).get("attendees") or []
        addr = lambda a: ((a.get("emailAddress") or {}).get("address") or "").lower()
        have, want, ours = {addr(a) for a in now}, {a.lower() for a in wanted}, {a.lower() for a in managed}
        added, removed = sorted(want - have), sorted((have & ours) - want)
        if added or removed:
            keep = [{k: a[k] for k in ("emailAddress", "type") if k in a} for a in now if addr(a) not in removed]
            self._req("PATCH", self._ev(uid),
                      {"attendees": keep + [{"emailAddress": {"address": a}, "type": "required"} for a in added]})
        return added, removed

    def list_events(self, calendar: str) -> list:
        """Every single event and series master in the calendar, times in London."""
        q = self._q(**{"$select": self.SEL, "$top": "100"})
        return list(self._pages(f"/me/calendars/{urllib.parse.quote(self.calendar_id(calendar), safe='')}/events?{q}",
                                headers={"Prefer": f'outlook.timezone="{self.tz_name}"'}))

    def delete_by_prefix(self, calendar: str, prefix: str) -> int:
        n = 0
        for e in self.list_events(calendar):
            if prefix in (e.get("subject") or ""):
                self._req("DELETE", "/me/events/" + urllib.parse.quote(e["id"], safe=""))
                n += 1
        return n

    def read_back(self, calendar: str, uid: str) -> dict:
        e = self._req("GET", "/me/events/" + urllib.parse.quote(uid, safe="") + "?" + self._q(**{"$select": self.SEL}),
                      headers={"Prefer": f'outlook.timezone="{self.tz_name}"'})
        return {"allday": str(e.get("isAllDay")), "start": e["start"]["dateTime"], "end": e["end"]["dateTime"],
                "availability": e.get("showAs"), "alarms": "1" if e.get("isReminderOn") else "0",
                "trigger": str(-int(e["reminderMinutesBeforeStart"])) if e.get("isReminderOn") else ""}


class DryRunBackend(CalendarBackend):
    """Prints what would happen and changes nothing."""
    name = "dry-run"

    def __init__(self, log=print):
        self.log = log
        self.n = 0

    def create(self, ev):
        self.n += 1
        self.log(f"  [dry-run] CREATE  {ev.calendar}: {ev.summary!r} {ev.start:%Y-%m-%d %H:%M}"
                 f"{' all-day' if ev.all_day else ''}{' yearly' if ev.yearly else ''}  alert={ev.alert_minutes} show_as={ev.show_as}")
        return f"DRYRUN-{self.n}"

    def update(self, ev): self.log(f"  [dry-run] UPDATE  {ev.summary!r} ({ev.uid})")
    def delete(self, ev): self.log(f"  [dry-run] DELETE  {ev.summary!r} ({ev.uid})")
    def find(self, ev, exclude=frozenset()): return None
    def list_attachments(self, uid): return []
    def add_attachment(self, uid, name, data): self.log(f"  [dry-run] ATTACH  {name!r} ({len(data)} bytes) to {uid}"); return "DRYRUN-ATT"
    def remove_attachment(self, uid, att_id): self.log(f"  [dry-run] DETACH  {att_id} from {uid}")
    def set_attendees(self, uid, emails): self.log(f"  [dry-run] INVITE  {emails} to {uid}")
    def sync_attendees(self, uid, wanted, managed): self.log(f"  [dry-run] GUESTS  {wanted} on {uid}"); return [], []


class FakeBackend(CalendarBackend):
    """In-memory calendar for tests."""
    name = "fake"

    def __init__(self):
        self.events: dict = {}
        self.ops: list = []
        self.files: dict = {}
        self.fail_next = 0
        self.n = 0

    def _maybe_fail(self):
        if self.fail_next:
            self.fail_next -= 1
            raise BackendError("simulated failure")

    def create(self, ev):
        self._maybe_fail()
        self.n += 1
        uid = f"FAKE-{self.n}"
        self.events[uid] = ev
        self.ops.append(("create", ev.summary))
        return uid

    def update(self, ev):
        self._maybe_fail()
        self.events[ev.uid] = ev
        self.ops.append(("update", ev.summary))

    def delete(self, ev):
        self._maybe_fail()
        self.events.pop(ev.uid, None)
        self.ops.append(("delete", ev.summary))

    def find(self, ev, exclude=frozenset()):
        for uid, e in self.events.items():
            if uid not in exclude and e.summary == ev.summary and e.start.date() == ev.start.date():
                return uid
        return None


def _fake_list(self, uid):
    return [{"id": i, "name": n} for i, n in self.files.get(uid, {}).items()]


def _fake_add(self, uid, name, data):
    self._maybe_fail()
    self.n += 1
    self.files.setdefault(uid, {})[f"ATT-{self.n}"] = name
    self.ops.append(("attach", name))
    return f"ATT-{self.n}"


def _fake_remove(self, uid, att_id):
    name = self.files.get(uid, {}).pop(att_id, None)
    self.ops.append(("detach", name))


def _fake_invite(self, uid, emails):
    self._maybe_fail()
    self.events[uid].attendees = list(emails)
    self.ops.append(("invite", tuple(emails)))


FakeBackend.list_attachments, FakeBackend.add_attachment = _fake_list, _fake_add
FakeBackend.remove_attachment, FakeBackend.set_attendees = _fake_remove, _fake_invite


def _fake_sync_attendees(self, uid, wanted, managed):
    have = list(self.events[uid].attendees or [])
    added = sorted(set(wanted) - set(have)); removed = sorted((set(have) & set(managed)) - set(wanted))
    self.events[uid].attendees = [a for a in have if a not in removed] + added
    return added, removed


FakeBackend.sync_attendees = _fake_sync_attendees


def get_backend(name: str, **kw) -> CalendarBackend:
    if name == "outlook":
        return OutlookGraphBackend(**kw)
    raise BackendError(f"Unknown calendar_backend {name!r}: only \"outlook\" exists (Apple Calendar was removed 20 Dec 2026)")
