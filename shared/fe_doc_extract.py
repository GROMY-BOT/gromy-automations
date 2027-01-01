#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Document extractor for ++AI Multi entry
shared/fe_doc_extract.py

"""

import csv
import io
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

MAX_CHARS       = 20_000
XLSX_MAX_ROWS   = 500
ICS_HORIZON_MONTHS = 18
ICS_MAX_EVENTS  = 500

ACCEPTED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".csv", ".txt", ".ics"}


def detect_type(data: bytes, filename: str) -> str:
    """
    Detect file type from magic bytes and/or extension.
    Returns one of: "pdf", "docx", "xlsx", "csv", "txt", "ics".
    Raises ValueError with a user-friendly message for unsupported types.
    """
    ext = Path(filename).suffix.lower() if filename else ""

    if data[:4] == b"%PDF":
        return "pdf"

    if data[:4] == b"PK\x03\x04":
        if ext == ".docx":
            return "docx"
        if ext == ".xlsx":
            return "xlsx"
        raise ValueError(
            f"ZIP-based file with extension '{ext}'. "
            "Please upload a .docx or .xlsx file."
        )

    if data[:50].strip().startswith(b"BEGIN:VCALENDAR"):
        return "ics"

    if ext == ".csv":
        return "csv"
    if ext == ".txt":
        return "txt"
    if ext == ".ics":
        return "ics"

    if ext and ext not in ACCEPTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported file type \u2018{ext}\u2019. "
            "Accepted: PDF \u00b7 Word (.docx) \u00b7 Excel (.xlsx) \u00b7 CSV \u00b7 TXT \u00b7 ICS"
        )

    raise ValueError(
        "Could not identify the file type. "
        "Accepted: PDF \u00b7 Word (.docx) \u00b7 Excel (.xlsx) \u00b7 CSV \u00b7 TXT \u00b7 ICS"
    )



def _extract_pdf(data: bytes) -> str:
    import pdfplumber
    pages = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            t = page.extract_text()
            if t:
                pages.append(t.strip())
    return "\n\n".join(pages)


def _extract_docx(data: bytes) -> str:
    import docx
    doc = docx.Document(io.BytesIO(data))
    return "\n".join(p.text for p in doc.paragraphs if p.text.strip())


def _extract_xlsx(data: bytes) -> str:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = []
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if i >= XLSX_MAX_ROWS:
            rows.append(f"[truncated at {XLSX_MAX_ROWS} rows]")
            break
        cells = [str(c).strip() if c is not None else "" for c in row]
        if any(c for c in cells):
            rows.append(" | ".join(cells))
    return f"Sheet: {ws.title}\n" + "\n".join(rows)


def _extract_csv(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows = []
    for i, row in enumerate(reader):
        if i >= XLSX_MAX_ROWS:
            rows.append(f"[truncated at {XLSX_MAX_ROWS} rows]")
            break
        if any(c.strip() for c in row):
            rows.append(" | ".join(row))
    return "\n".join(rows)


def _extract_txt(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")



def _dt_to_date_and_allday(dt_val):
    """Return (date_obj, is_allday) from an icalendar date/datetime value."""
    if isinstance(dt_val, datetime):
        return dt_val.date(), False
    if isinstance(dt_val, date):
        return dt_val, True
    return None, True


def _ical_event_to_entry(component, start: date, is_allday: bool) -> dict:
    """Convert one expanded VEVENT occurrence to a Family Events entry dict."""
    summary  = str(component.get("SUMMARY",  "") or "").strip() or "Untitled"
    location = str(component.get("LOCATION", "") or "").strip() or None
    description = str(component.get("DESCRIPTION", "") or "").strip() or None

    dtend = component.get("DTEND")
    end_date = start
    start_time_str = None
    end_time_str   = None

    if is_allday:
        if dtend:
            end_val = dtend.dt
            if isinstance(end_val, date):
                adjusted = end_val - timedelta(days=1)
                end_date = adjusted if adjusted >= start else start
    else:
        dtstart = component.get("DTSTART")
        if dtstart and isinstance(dtstart.dt, datetime):
            start_time_str = dtstart.dt.strftime("%H:%M")
        if dtend:
            end_val = dtend.dt
            if isinstance(end_val, datetime):
                end_date      = end_val.date()
                end_time_str  = end_val.strftime("%H:%M")
            elif isinstance(end_val, date):
                end_date = end_val

    return {
        "title":          summary,
        "start_date":     start.isoformat(),
        "end_date":       end_date.isoformat(),
        "start_time":     start_time_str,
        "end_time":       end_time_str,
        "all_day":        is_allday,
        "repeats_yearly": False,
        "location":       location,
        "notes":          description,
        "who":            ["admin", "adult2", "child1"],
        "type":           "Other",
        "send_to":        "Both",
        "show_as":        "Busy",
        "cal_alert":      60,
        "msg_reminders":  [],
        "quiet":          "hold",
        "msg_text":       "",
        "source":         "ics",
        "timezone":       None,
        "section":        "other",
    }



def extract_ics(data: bytes):
    """
    Parse an ICS file and expand recurrences up to 18 months from today.
    Returns (entries: list[dict], exceptions: list[dict]).
    entries follow the Family Events entry schema.
    exceptions have: snippet, reason, partial.
    """
    from icalendar import Calendar
    from dateutil.rrule import rrulestr

    today  = date.today()
    cutoff = today + timedelta(days=ICS_HORIZON_MONTHS * 30)

    try:
        cal = Calendar.from_ical(data)
    except Exception as ex:
        raise ValueError(f"Could not parse ICS file: {ex}") from ex

    entries         = []
    exceptions_list = []
    total           = 0

    for component in cal.walk("VEVENT"):
        if total >= ICS_MAX_EVENTS:
            break

        summary = str(component.get("SUMMARY", "") or "").strip()

        try:
            dtstart = component.get("DTSTART")
            if dtstart is None:
                raise ValueError("No start date (DTSTART missing)")

            start_val = dtstart.dt
            start_date, is_allday = _dt_to_date_and_allday(start_val)
            if start_date is None:
                raise ValueError("Could not parse start date")

            rrule = component.get("RRULE")

            if rrule:
                dtstart_str = dtstart.to_ical().decode()
                rrule_str   = rrule.to_ical().decode()
                full_rule   = f"DTSTART:{dtstart_str}\nRRULE:{rrule_str}"
                try:
                    rule = rrulestr(full_rule, ignoretz=True, forceset=True)
                    window_start = datetime.combine(today,  datetime.min.time())
                    window_end   = datetime.combine(cutoff, datetime.min.time())
                    occurrences  = list(rule.between(window_start, window_end, inc=True))
                except Exception as ex:
                    log.warning("RRULE expansion failed for '%s': %s — using original date", summary, ex)
                    occurrences = []
                    if today <= start_date <= cutoff:
                        occurrences = [datetime.combine(start_date, datetime.min.time())]

                for occ in occurrences:
                    if total >= ICS_MAX_EVENTS:
                        break
                    occ_date = occ.date() if isinstance(occ, datetime) else occ
                    entries.append(_ical_event_to_entry(component, occ_date, is_allday))
                    total += 1
            else:
                if today <= start_date <= cutoff:
                    entries.append(_ical_event_to_entry(component, start_date, is_allday))
                    total += 1

        except Exception as ex:
            exceptions_list.append({
                "snippet": (summary or "(no title)")[:120],
                "reason":  str(ex),
                "partial": {"title": summary} if summary else {},
            })

    entries.sort(key=lambda e: (e.get("start_date", ""), e.get("start_time", "") or ""))

    return entries, exceptions_list



def extract_text(data: bytes, filename: str, extra_text: str = ""):
    """
    Extract plain text from a document file and return (text, truncated).
    extra_text, if provided, is appended as "Additional context: ..." after extraction.
    Raises ValueError for unsupported types or extraction errors.
    ICS files must use extract_ics() instead.
    """
    file_type = detect_type(data, filename)
    if file_type == "ics":
        raise ValueError("ICS files must be processed with extract_ics().")

    try:
        if file_type == "pdf":
            text = _extract_pdf(data)
        elif file_type == "docx":
            text = _extract_docx(data)
        elif file_type == "xlsx":
            text = _extract_xlsx(data)
        elif file_type == "csv":
            text = _extract_csv(data)
        elif file_type == "txt":
            text = _extract_txt(data)
        else:
            raise ValueError(f"Unsupported type: {file_type}")
    except ValueError:
        raise
    except Exception as ex:
        raise ValueError(f"Could not read {file_type.upper()} file: {ex}") from ex

    if not text.strip():
        raise ValueError("The document appears to be empty or contains no readable text.")

    truncated = len(text) > MAX_CHARS
    if truncated:
        text = text[:MAX_CHARS]

    if extra_text:
        text = text + "\n\nAdditional context: " + extra_text

    if truncated:
        text += (
            "\n\n[Note: document was truncated to 20,000 characters — "
            "there may be further events in the original that are not shown above]"
        )

    return text, truncated
