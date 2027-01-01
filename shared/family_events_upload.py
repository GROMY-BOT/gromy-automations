#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Events Excel engine
shared/family_events_upload.py

"""
from __future__ import annotations

import io
import re
from datetime import date, datetime, time, timedelta
from typing import Optional

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from shared import family_events_store as fe

UNIVERSAL = ["title", "type", "action", "sd", "ed", "st", "et", "allday", "rec", "loc", "who", "notes",
             "cal", "show", "rem", "msg"]
CAL_KEYS = {"ed", "et", "cal", "show"}
MSG_KEYS = {"rem", "msg"}
COLS = {
    "all": UNIVERSAL,
    "tv": UNIVERSAL,
    "personal": ["title", "type", "sd", "st", "ed", "et", "allday", "loc", "rem", "notes", "msg"],
    "personal_admin": ["title", "type", "sd", "st", "ed", "et", "allday", "loc", "to", "rem", "notes", "msg"],
}
DAY_ALERTS = [1440, 2880, 4320, 5760, 10080, 20160]


def cols_for(section: str, owner: Optional[str] = None) -> list:
    if section == "personal" and owner == "admin":
        return COLS["personal_admin"]
    return COLS[section]


HEAD = {"title": "Title", "type": "Type", "action": "Send to", "sd": "Date", "ed": "End date", "st": "Start time",
        "et": "End time", "allday": "All day", "rec": "Repeats yearly", "loc": "Location", "who": "Who",
        "notes": "Notes", "cal": "Calendar alert", "show": "Show as", "rem": "Message reminders",
        "msg": "Message text", "to": "Send to (names)"}


def head_for(section: str, key: str) -> str:
    return HEAD[key]


ALIAS = {
    "title": "title", "event title": "title", "name": "title", "event": "title",
    "type": "type", "event type": "type",
    "date": "sd", "start date": "sd", "date dd mm": "sd", "date dd mm ": "sd", "start": "sd",
    "start time": "st", "time": "st", "end date": "ed", "end time": "et",
    "all day": "allday", "all day yes no": "allday",
    "repeats yearly": "rec", "repeats yearly yes no": "rec", "yearly": "rec",
    "location": "loc", "place": "loc", "venue": "loc",
    "notes": "notes", "description notes": "notes", "description": "notes",
    "who": "who", "attendees": "who", "who gets it": "who",
    "action": "action", "action cal msg or both": "action", "send to": "action",
    "calendar alert": "cal", "alert": "cal",
    "show as": "show", "reminders": "rem", "reminder": "rem", "message reminders": "rem",
    "message text": "msg", "message text optional": "msg", "message": "msg", "imessage": "msg",
    "imessage text": "msg", "send to names": "to", "recipients": "to", "to": "to",
    "calendar": "lcal", "1st msg": "lm0", "2nd msg": "lm1", "3rd msg": "lm2",
}

EXAMPLES = {
    "title": "EXAMPLE - delete this row", "type": "Party", "action": "Both", "sd": "17/10/2026", "ed": "",
    "st": "14:00", "et": "16:00", "allday": "No", "rec": "No", "loc": "Village hall", "who": "Admin + Adult2",
    "notes": "Bring a card", "cal": "1 hour before", "show": "Busy",
    "rem": "1 day before; 09:00 on the day", "msg": "",
}
EXAMPLE_ROWS = [
    {},
    {"title": "EXAMPLE - yearly, delete this row", "type": "Birthday", "action": "Both", "sd": "14/10", "ed": "",
     "st": "", "et": "", "allday": "", "rec": "", "loc": "", "who": "Admin + Adult2 + Child1", "notes": "",
     "cal": "1 day before", "show": "", "rem": "1 day before", "msg": ""},
]

HELP = [
    ("One template", "Use this one file for everything. The Type column decides which list each entry goes in. "
                     "Header colours: teal = used by every entry, blue = Calendar entries (Send to Cal or Both), "
                     "green = Message entries (Send to Msg or Both)."),
    ("Title", "Required. What the entry is called."),
    ("Type", "Pick from the drop-down. Leave it blank for Other. A type that is not on the list is set to Other."),
    ("Send to", "Cal (calendar only), Msg (messages only) or Both. Blank means Msg. Cal ignores the green columns; "
                "Msg ignores the blue ones."),
    ("Date", "Required. For example 17/10/2026 or 2026-10-17. For Birthday, Anniversary, Renewal and Subscription use "
             "DD/MM (for example 14/10): they repeat every year, all day."),
    ("End date", "Blue. Only if the entry runs over days. Blank means the same day."),
    ("Start time / End time", "24-hour time such as 14:00. Leave both empty for an all-day entry. A Cal or Both entry "
                              "with a start time and no end time ends 1 hour later. A Msg entry ends when it starts."),
    ("All day / Repeats yearly", "Yes or No. The four yearly types are always all day and yearly."),
    ("Location / Notes", "Optional."),
    ("Who", "Admin, Adult2, Child1, or combinations such as Admin + Adult2. At least one person is required."),
    ("Send to (names)", "Admin's own tab only: the people who get the message, family or grey list, for example "
                        "Admin + Guest4. Blank means just Admin."),
    ("Calendar alert", "Blue. One alert, from the drop-down. All-day entries can use 1 to 4 days or 1 or 2 weeks before. "
                       "Blank means the usual alert for that type."),
    ("Show as", "Blue. Free, Busy or Out of Office. Blank: all-day and yearly entries are Free, timed entries Busy."),
    ("Message reminders", "Green. Up to 3, as plain phrases separated by semicolons, for example "
                          "'1 day before; 30 minutes before; 09:00 on the day'. On an all-day or yearly entry use days or "
                          "weeks before (1 to 4 days, 1 or 2 weeks): they are sent at 12:00. Blank means the usual "
                          "reminder for that type."),
    ("Message text", "Green. Optional. Blank: the message is built from the entry. Typed text is sent exactly as typed. "
                     "You may use {title}, {time}, {date}, {place} and {when}."),
    ("Example rows", "Rows starting EXAMPLE are skipped when you upload."),
]


FILL_COMMON, FILL_CAL, FILL_MSG = "235A67", "2F5F9E", "3F7D4E"
MAX_ROWS = 2000


def alert_choices() -> list:
    return ["No alert"] + ["At the start" if m == 0 else fe.alert_label(m) for m in fe.OUTLOOK_ALERTS]


def _validation(kind: str, formula: str, prompt: str, strict: bool):
    dv = DataValidation(type="list", formula1=formula, allow_blank=True)
    dv.errorStyle = "stop" if strict else "warning"
    dv.showErrorMessage = True
    dv.errorTitle = kind
    dv.error = "Please pick one from the list."
    dv.showInputMessage = True
    dv.promptTitle = kind
    dv.prompt = prompt
    return dv


def build_template(section: str, owner: Optional[str] = None) -> bytes:
    cols = cols_for(section, owner)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Template"
    for i, k in enumerate(cols, 1):
        c = ws.cell(row=1, column=i, value=head_for(section, k))
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=FILL_CAL if k in CAL_KEYS else (FILL_MSG if k in MSG_KEYS else FILL_COMMON))
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = 34 if k in ("rem", "msg", "notes") else (32 if k == "title" else 18)
    examples = [dict(EXAMPLES)] if section not in ("all", "tv") else [{**EXAMPLES, **x} for x in EXAMPLE_ROWS]
    if section == "personal":
        examples[0].update({"who": "", "to": "Admin + Guest4", "rem": "1 day before; 09:00 on the day"})
    for r, ex in enumerate(examples, 2):
        for i, k in enumerate(cols, 1):
            ws.cell(row=r, column=i, value=ex.get(k, "")).font = Font(italic=True, color="888888")
    ws.freeze_panes = "A2"
    lists = wb.create_sheet("Lists")
    for r, t in enumerate(fe.ALL_TYPES, 1):
        lists.cell(row=r, column=1, value=t)
    for r, t in enumerate(alert_choices(), 1):
        lists.cell(row=r, column=2, value=t)
    lists.sheet_state = "hidden"
    rng = lambda k: f"{get_column_letter(cols.index(k) + 1)}2:{get_column_letter(cols.index(k) + 1)}{MAX_ROWS + 1}"
    specs = {
        "type": ("Type", f"Lists!$A$1:$A${len(fe.ALL_TYPES)}", "Pick a type. Blank means Other.", False),
        "action": ("Send to", '"Cal,Msg,Both"', "Cal = calendar only, Msg = messages only, Both. Blank means Msg.", True),
        "allday": ("All day", '"Yes,No"', "Yes or No.", False),
        "rec": ("Repeats yearly", '"Yes,No"', "Yes or No.", False),
        "show": ("Show as", '"Free,Busy,Out of Office"', "Free, Busy or Out of Office.", False),
        "cal": ("Calendar alert", f"Lists!$B$1:$B${len(alert_choices())}", "One alert. Blank means the usual alert for the type.", False),
    }
    for k, (kind, formula, prompt, strict) in specs.items():
        if k in cols:
            dv = _validation(kind, formula, prompt, strict)
            dv.add(rng(k))
            ws.add_data_validation(dv)
    h = wb.create_sheet("How to fill in", 1)
    h.column_dimensions["A"].width = 24
    h.column_dimensions["B"].width = 110
    for r, (a, b) in enumerate(HELP, 1):
        h.cell(row=r, column=1, value=a).font = Font(bold=True)
        h.cell(row=r, column=2, value=b).alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _norm_head(s) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def parse_date(v, yearly_hint: bool = False, today: Optional[date] = None) -> Optional[date]:
    today = today or date.today()
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try: return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError: return None
    m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})$", s)
    if m:
        y = int(m[3]) + (2000 if int(m[3]) < 100 else 0)
        try: return date(y, int(m[2]), int(m[1]))
        except ValueError: return None
    m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})$", s)
    if m:
        return _next_occurrence(int(m[1]), int(m[2]), today)
    m = re.match(r"^(\d{1,2})[ \-]([A-Za-z]{3})[a-z]*(?:[ \-](\d{2,4}))?$", s)
    if m and m[2].lower() in MONTHS:
        if m[3]:
            y = int(m[3]) + (2000 if int(m[3]) < 100 else 0)
            try: return date(y, MONTHS[m[2].lower()], int(m[1]))
            except ValueError: return None
        return _next_occurrence(int(m[1]), MONTHS[m[2].lower()], today)
    return None


def _next_occurrence(day: int, month: int, today: date) -> Optional[date]:
    for y in (today.year, today.year + 1, today.year + 2, today.year + 4):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if d >= today - timedelta(days=1):
            return d
    return None


def parse_time(v) -> Optional[str]:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.strftime("%H:%M")
    if isinstance(v, time):
        return v.strftime("%H:%M")
    s = str(v).strip().lower()
    m = re.match(r"^(\d{1,2})[:.](\d{2})(?::\d{2})?\s*(am|pm)?$", s)
    if m:
        h, mi = int(m[1]), int(m[2])
        if m[3] == "pm" and h < 12: h += 12
        if m[3] == "am" and h == 12: h = 0
        return f"{h:02d}:{mi:02d}" if h < 24 and mi < 60 else None
    m = re.match(r"^(\d{1,2})\s*(am|pm)$", s)
    if m:
        h = int(m[1]) % 12 + (12 if m[2] == "pm" else 0)
        return f"{h:02d}:00"
    if isinstance(v, (int, float)) and 0 <= float(v) < 1:
        mins = round(float(v) * 1440)
        return f"{mins // 60:02d}:{mins % 60:02d}"
    return None


def parse_who(v) -> tuple:
    """-> (list of who keys, unknown names)."""
    s = str(v or "").strip()
    if not s:
        return [], []
    if s.lower() in ("everyone", "all", "family"):
        return list(fe.WHO_KEYS), []
    out, bad = [], []
    for part in re.split(r"[+,&/]|\band\b", s, flags=re.I):
        p = part.strip().lower()
        if not p:
            continue
        if p in ("admin",): out.append("admin")
        elif p in ("adult2",): out.append("adult2")
        elif p in ("child1", "child1", "kiddo"): out.append("child1")
        else: bad.append(part.strip())
    return list(dict.fromkeys(out)), bad


UNIT_WORDS = {"min": "minute", "mins": "minute", "minute": "minute", "minutes": "minute",
              "hr": "hour", "hrs": "hour", "hour": "hour", "hours": "hour",
              "day": "day", "days": "day", "week": "week", "weeks": "week", "wk": "week", "wks": "week"}

LEGACY_CLOCK = {"7am": ("same", "07:00"), "9am": ("same", "09:00"), "12pm": ("same", "12:00")}


def parse_reminder_text(text, prior_day_clock: str = "12:00") -> tuple:
    """'cal: 1 hour before; 1 day before; 09:00 on the day' -> (cal_minutes|None, [msg reminders], warnings)."""
    warns: list = []
    cal: Optional[int] = None
    msgs: list = []
    if text is None or str(text).strip() == "" or str(text).strip().lower() == "none":
        return cal, msgs, warns
    for raw in re.split(r"[;\n]", str(text)):
        part = raw.strip()
        if not part or part.lower() == "none":
            continue
        is_cal = False
        m = re.match(r"^(cal(?:endar)?)\s*:\s*(.*)$", part, re.I)
        if m:
            is_cal, part = True, m[2].strip()
        low = part.lower().strip()
        r = None
        if low in ("prior day", "day before", "the day before"):
            r = fe.cc("prior", prior_day_clock)
        elif low in LEGACY_CLOCK:
            r = fe.cc(*LEGACY_CLOCK[low])
        else:
            m = re.match(r"^(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s+(?:on the day|same day|today)$", low)
            m2 = re.match(r"^(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s+(?:the day before|day before|the evening before|before)$", low)
            m3 = re.match(r"^(?:on the day|the day before|day before)\s+at\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)$", low)
            if m or m2 or m3:
                tt = parse_time((m or m2 or m3)[1].replace(" ", ""))
                if tt:
                    same = bool(m) or (m3 is not None and low.startswith("on the day"))
                    r = fe.cc("same" if same else "prior", tt)
            if r is None:
                m = re.match(r"^(\d+(?:\.\d+)?)\s*([a-z]+)(?:\s+before)?$", low)
                if m and m[2] in UNIT_WORDS:
                    n = float(m[1]); u = UNIT_WORDS[m[2]]
                    if u == "hour" and n != int(n):
                        n, u = int(round(n * 60)), "minute"
                    r = fe.cm(int(n), u)
                elif low in ("at the start", "at start", "at the time", "at time"):
                    r = fe.cm(0, "minute")
        if r is None:
            warns.append(f"Could not read the reminder '{raw.strip()}'.")
            continue
        if is_cal:
            if r["k"] != "b":
                warns.append(f"A calendar alert must be a time before the start, so '{raw.strip()}' was dropped.")
                continue
            mins = fe.reminder_minutes(r)
            if cal is not None:
                warns.append("Only one calendar alert is allowed, so a second one was dropped.")
                continue
            snapped = fe.snap_alert(mins)
            if snapped != mins:
                warns.append(f"Calendar alert '{raw.strip()}' moved to {fe.alert_label(snapped)}, the nearest the calendar offers.")
            cal = snapped
        else:
            msgs.append(r)
    return cal, msgs, warns


def _yes(v) -> bool:
    return str(v or "").strip().lower() in ("y", "yes", "true", "1", "x")




def read_rows(file_bytes: bytes) -> tuple:
    """-> (header_row_number, {col_index: key}, unknown_headers, [(row_number, [cells])])"""
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    ws = wb.worksheets[0]
    rows = []
    for r in ws.iter_rows(values_only=True):
        rows.append(r)
        if len(rows) > 2000:
            raise ValueError("That sheet has more than 2,000 rows. Please split it into smaller files.")
    best, best_n, best_map, best_unknown = None, 0, {}, []
    for i, row in enumerate(rows[:6]):
        mp, unk = {}, []
        for j, v in enumerate(row):
            if v in (None, ""):
                continue
            k = ALIAS.get(_norm_head(v))
            if k and k not in mp.values():
                mp[j] = k
            else:
                unk.append(str(v))
        if len(mp) > best_n and "title" in mp.values():
            best, best_n, best_map, best_unknown = i, len(mp), mp, unk
    if best is None:
        raise ValueError("Could not find a header row with a Title column in the first six rows.")
    data = [(i + 1, list(r)) for i, r in enumerate(rows[best + 1:], start=best + 1)
            if any(c not in (None, "") for c in r)]
    return best + 1, best_map, best_unknown, data


def _day_based(r: dict, warns: list, raw_text: str = ""):
    """An all-day (or yearly) entry sends message reminders N days before, at 12:00.  Returns the reminder or None."""
    if r["k"] == "c" and r["day"] == "prior" and r["t"] == "12:00":
        return r
    if r["k"] == "d":
        return r
    if r["k"] == "b" and r["u"] in ("day", "week") and (r["n"], r["u"]) in ((1, "day"), (2, "day"), (3, "day"), (4, "day"), (1, "week"), (2, "week")):
        return fe.cc("prior", "12:00") if (r["n"], r["u"]) == (1, "day") else fe.cd(r["n"], r["u"])
    warns.append(f"'{fe.reminder_text(r)}' does not fit an all-day entry (use 1 to 4 days or 1 or 2 weeks before), so it was dropped.")
    return None


def build_row(cells: list, mp: dict, section: str, owner: Optional[str], cfg: dict,
              today: Optional[date] = None) -> dict:
    """Turn one spreadsheet row into an entry-shaped dict plus problems."""
    g = {k: (cells[j] if j < len(cells) else None) for j, k in mp.items()}
    errs, warns = [], []
    personal = section == "personal"
    title = re.sub(r"\s+'$", "", re.sub(r"\s+", " ", str(g.get("title") or "")).strip())

    type_ = str(g.get("type") or "").strip()
    if type_ and type_ not in fe.ALL_TYPES:
        match = next((t for t in fe.ALL_TYPES if t.lower() == type_.lower()), None)
        if match:
            type_ = match
        else:
            warns.append(f"'{type_}' is not one of the types, so it was set to Other.")
            type_ = "Other"
    if not type_:
        type_ = "Other"
    yearly_type = type_ in fe.YEARLY_TYPES
    yearly = _yes(g.get("rec")) or yearly_type
    sec = section if section in ("tv", "personal") else fe.section_for(type_)

    sd = parse_date(g.get("sd"), yearly, today)
    if g.get("sd") not in (None, "") and not sd:
        errs.append(f"Could not read the date '{g.get('sd')}'.")
    ed = parse_date(g.get("ed"), False, today)
    st, et = parse_time(g.get("st")), parse_time(g.get("et"))
    if g.get("st") not in (None, "") and not st:
        errs.append(f"Could not read the start time '{g.get('st')}'.")
    if g.get("et") not in (None, "") and not et:
        errs.append(f"Could not read the end time '{g.get('et')}'.")
    all_day = _yes(g.get("allday")) if "allday" in g else not (st or et)
    if not st and not et:
        all_day = True
    if yearly_type:
        all_day = True

    if personal:
        who = [owner] if owner else []
    else:
        who, bad = parse_who(g.get("who"))
        if bad:
            warns.append(f"Ignored unknown names: {', '.join(bad)}.")
        if not who and "who" not in mp.values():
            who = list(fe.WHO_KEYS)

    d = fe.SECTION_DEFAULTS[sec]
    if yearly_type:
        d = {"send_to": "Msg", "cal": 1440, "msg": [fe.cc("prior", "12:00")]}
    act_raw = str(g.get("action") or "").strip()
    act = act_raw.lower()
    send_to = {"cal": "Cal", "calendar": "Cal", "msg": "Msg", "message": "Msg", "messages": "Msg", "both": "Both"}.get(act)
    if send_to is None:
        send_to = "Msg"
        if act_raw:
            warns.append(f"Send to '{act_raw}' was not understood (use Cal, Msg or Both), so Messages was used.")
    if personal:
        send_to = "Msg"
    show = str(g.get("show") or "").strip()
    show = next((s for s in fe.SHOW_AS if s.lower() == show.lower()), "")

    prior = cfg["settings"].get("prior_day_clock", "12:00")
    cal, msgs, rw = parse_reminder_text(g.get("rem"), prior)
    warns += rw
    rem_text = str(g.get("rem") or "").strip()
    rem_given = rem_text != "" and rem_text.lower() != "none"
    cal_given = rem_given and cal is not None
    ctext = str(g.get("cal") or "").strip()
    if ctext:
        if ctext.lower() in ("none", "no alert", "no"):
            cal, cal_given = None, True
        else:
            c2, _, w2 = parse_reminder_text("cal: " + ctext, prior)
            warns += w2
            if c2 is not None:
                cal, cal_given = c2, True
    if any(k in ("lcal", "lm0", "lm1", "lm2") for k in mp.values()):
        lc, lm = g.get("lcal"), [g.get("lm0"), g.get("lm1"), g.get("lm2")]
        if lc not in (None, "") and str(lc).lower() != "none":
            c2, _, w2 = parse_reminder_text("cal: " + str(lc)); cal = c2 if c2 is not None else cal; warns += w2
        if lm[0] not in (None, "") and str(lm[0]).lower() != "none":
            _, m2, w2 = parse_reminder_text("; ".join(str(x) for x in lm if x not in (None, "") and str(x).lower() != "none"), prior)
            msgs += m2; warns += w2
        cal_given = rem_given = True
    if personal:
        cal = None
    if not cal_given:
        cal = d["cal"]
    if not rem_given:
        msgs = fe.copy.deepcopy(d["msg"])

    if send_to == "Msg":
        if cal_given and cal is not None and not personal:
            warns.append("The calendar alert was ignored because Send to is Msg.")
        cal = None
    if send_to == "Cal":
        if rem_given and msgs:
            warns.append("The message reminders were ignored because Send to is Cal.")
        msgs = []
    msg_text = "" if send_to == "Cal" else str(g.get("msg") or "").strip()

    if all_day and not personal:
        if send_to != "Cal":
            kept = [x for x in (_day_based(r, warns) for r in msgs) if x is not None]
            if msgs and not kept:
                kept = [fe.cc("prior", "12:00")]
                warns.append("No usable reminder was left, so 1 day before at 12:00 was used.")
            msgs = kept
        if cal is not None and cal not in DAY_ALERTS:
            snapped = min(DAY_ALERTS, key=lambda m: (abs(m - cal), m))
            warns.append(f"An all-day entry can only have a calendar alert of 1 to 4 days or 1 or 2 weeks before, so {fe.alert_label(cal)} was changed to {fe.alert_label(snapped)}.")
            cal = snapped
    cap = cfg["settings"]["max_msg_reminders"]
    if len(msgs) > cap:
        warns.append(f"Only the first {cap} message reminders were kept.")
        msgs = msgs[:cap]

    if send_to != "Msg" and not all_day and st and not et and sd:
        end = datetime.combine(sd, time(int(st[:2]), int(st[3:]))) + timedelta(hours=1)
        et = end.strftime("%H:%M")
        if end.date() > (ed or sd):
            ed = end.date()
        warns.append("No end time was given, so it ends 1 hour after it starts.")

    entry = {
        "section": sec, "owner": owner if personal else None, "title": title,
        "type": type_, "start_date": sd.isoformat() if sd else "", "start_time": st or "",
        "end_date": (ed or sd).isoformat() if (ed or sd) else "", "end_time": et or "",
        "all_day": all_day, "repeats_yearly": yearly, "location": str(g.get("loc") or "").strip(),
        "notes": str(g.get("notes") or "").strip(), "who": who,
        "send_to": send_to, "show_as": show, "cal_alert": cal, "msg_reminders": msgs,
        "quiet": "hold",
        "msg_text": msg_text, "source": "excel upload",
    }
    if personal and owner == "admin":
        raw_to = str(g.get("to") or "").strip()
        names = [n.strip() for n in re.split(r"[+,&/;]|\band\b", raw_to, flags=re.I) if n.strip()] if raw_to else ["Admin"]
        entry["to"] = names
    return {"entry": entry, "errors": errs, "warnings": warns}




def preview_upload(section: str, file_bytes: bytes, actor: str, owner: Optional[str] = None) -> dict:
    cfg = fe.load_config()
    hdr, mp, unknown, data = read_rows(file_bytes)
    rows = []
    seen_in_file = set()
    for rownum, cells in data:
        first = cells[[j for j, k in mp.items() if k == "title"][0]] if any(k == "title" for k in mp.values()) else ""
        if str(first or "").strip().upper().startswith("EXAMPLE"):
            continue
        b = build_row(cells, mp, section, owner, cfg)
        e, errs, warns = fe.clean_entry(b["entry"], cfg)
        problems = list(b["errors"]) + [x for x in errs if x not in b["errors"]]
        status = "attention" if problems else "ready"
        dup = None
        if not problems:
            dup = fe.find_duplicate(cfg, e)
            k = fe.dedupe_key(e)
            if dup:
                status = "exists"
            elif k in seen_in_file:
                status = "exists"
                problems.append("This row appears twice in the file.")
            seen_in_file.add(k)
        rows.append({
            "row": rownum, "status": status, "entry": e, "problems": problems,
            "warnings": list(dict.fromkeys(b["warnings"] + warns)),
            "existing_id": dup["id"] if dup else None,
            "existing_title": dup["title"] if dup else None,
            "on_duplicate": "skip" if status == "exists" else None,
            "accept": status == "ready",
        })
    return {"section": section, "header_row": hdr, "ignored_columns": unknown, "rows": rows,
            "counts": {s: sum(1 for r in rows if r["status"] == s) for s in ("ready", "exists", "attention")}}


def commit_upload(section: str, rows: list, actor: str, owner: Optional[str] = None) -> dict:
    """rows: the (possibly edited) preview rows the user accepted.  Re-validates everything."""
    added = updated = skipped = 0
    failed = []
    for r in rows:
        if not r.get("accept"):
            skipped += 1
            continue
        sec = r["entry"].get("section", "other") if section == "all" else section
        raw = {**r["entry"], "section": sec, "source": "excel upload"}
        if section == "personal":
            raw["owner"] = owner
        try:
            if r.get("status") == "exists" or r.get("existing_id"):
                mode = r.get("on_duplicate") or "skip"
                if mode == "skip":
                    skipped += 1
                    continue
                if mode == "update" and r.get("existing_id"):
                    fe.update_entry(r["existing_id"], raw, actor)
                    updated += 1
                    continue
            fe.add_entry(raw, actor)
            added += 1
        except fe.StoreError as ex:
            failed.append({"row": r.get("row"), "errors": ex.errors})
    return {"added": added, "updated": updated, "skipped": skipped, "failed": failed}
