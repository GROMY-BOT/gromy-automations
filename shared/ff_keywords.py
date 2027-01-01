#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Files type, keywords and details
shared/ff_keywords.py

"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date

RULES_VERSION = 2
HEAD = 3000

KINDS = {
    "Flight": (3, [(r"\bflight", 2), (r"boarding pass", 3), (r"e-?ticket|electronic ticket", 2), (r"airways|airlines?\b", 2),
                   (r"departure", 1), (r"passenger", 1)], ["flight", "air ticket", "travel"]),
    "Theatre": (3, [(r"theatre", 2), (r"musical", 2), (r"\bstalls\b|dress circle", 2), (r"\bshow\b", 1)], ["theatre", "show", "tickets"]),
    "Tickets": (2, [(r"\btickets?\b", 2), (r"admit one", 2), (r"full price|concession", 2), (r"\bstalls\b", 2)], ["tickets"]),
    "Booking": (2, [(r"\bbooking", 2), (r"reservation", 2), (r"order (number|#|\d)", 1), (r"confirmation", 1)], ["booking", "reservation"]),
    "Hotel": (3, [(r"\bhotel\b", 2), (r"check[- ]?in", 1), (r"check[- ]?out", 2), (r"\bnights?\b", 1)], ["hotel", "stay"]),
    "Train": (3, [(r"\brailway?\b|trainline|national rail", 3), (r"off-peak|anytime (single|return)", 2)], ["train", "rail"]),
    "Car hire": (3, [(r"car hire|car rental|rental agreement", 3)], ["car hire"]),
    "Passport": (3, [(r"\bP<[A-Z]{3}", 4), (r"\bpassport\b", 2), (r"nationality", 1), (r"date of expiry", 1)], ["passport", "travel document", "ID"]),
    "Driving licence": (3, [(r"driving licen[cs]e", 3), (r"\bDVLA\b", 1)], ["driving licence", "driver", "ID"]),
    "Insurance": (3, [(r"insurance", 2), (r"\binsurer\b|underwrit", 1), (r"\bpolicy (number|no\b|schedule)", 2), (r"\bpremium\b", 1)], ["insurance", "policy", "cover"]),
    "MOT": (3, [(r"\bMOT\b.{0,30}(certificate|test)|(certificate|test).{0,30}\bMOT\b", 3)], ["MOT", "car"]),
    "Vehicle": (3, [(r"\bV5C\b|vehicle registration", 3), (r"log ?book", 2), (r"vehicle", 1)], ["vehicle", "car"]),
    "Warranty": (3, [(r"warranty|guarantee", 3)], ["warranty", "guarantee"]),
    "Invoice": (2, [(r"\binvoice\b", 2), (r"\breceipt\b", 2), (r"amount due|total paid", 2)], ["invoice", "receipt"]),
    "Bank": (3, [(r"bank statement|account statement", 3), (r"sort code", 2)], ["bank", "statement"]),
    "Utility bill": (3, [(r"\b(electricity|gas|water|broadband)\b", 2), (r"\bbill\b|tariff", 1)], ["bill", "utility"]),
    "Council tax": (3, [(r"council tax", 3)], ["council tax", "bill"]),
    "Tax": (3, [(r"\bHMRC\b", 2), (r"\bP60\b|\bP45\b|self assessment|tax return", 3)], ["tax", "HMRC"]),
    "Payslip": (3, [(r"pay ?slip", 3), (r"net pay", 2), (r"tax code", 1)], ["payslip", "salary"]),
    "Property": (3, [(r"tenancy agreement|mortgage (offer|statement)|title deed|conveyanc", 3)], ["house", "property"]),
    "School": (3, [(r"\bschool\b", 2), (r"\bterm\b|pupil|parents", 1)], ["school"]),
    "Medical": (3, [(r"\bNHS\b", 2), (r"prescription|vaccination", 3), (r"\bclinic\b|hospital", 1)], ["medical", "health"]),
}
AIRLINES = ["Qatar Airways", "British Airways", "Emirates", "Etihad", "Virgin Atlantic", "easyJet", "Ryanair", "Lufthansa",
            "Air France", "KLM", "Kenya Airways", "Turkish Airlines", "Wizz Air", "Jet2", "TAP"]
CODES = "QR|BA|EK|EY|VS|U2|FR|LH|AF|KL|KQ|TK|W6|LS|TP|IB|LX|MK|4Z"
CITIES = ["London", "Doha", "Dubai", "Abu Dhabi", "Paris", "Amsterdam", "Frankfurt",
          "Madrid", "Barcelona", "Lisbon", "Faro", "Porto", "Rome", "Milan", "Venice", "Geneva", "Zurich", "Vienna", "Athens",
          "Istanbul", "Nice", "Malaga", "Alicante", "Palma", "Tenerife", "Dublin", "Edinburgh", "Manchester", "New York",
          "Orlando", "Miami", "Los Angeles", "Singapore", "Bangkok", "Hong Kong", "Sydney", "Mauritius", "Nairobi"]
PLACES = ["Heathrow", "Gatwick", "Stansted", "Luton"]
ORGS = ["Aviva", "Admiral", "Direct Line", "AXA", "Bupa", "Vitality", "Hastings", "Churchill", "Legal & General", "Zurich Insurance",
        "Bosch", "Samsung", "Apple", "Dyson", "Miele", "Vaillant", "Worcester Bosch", "LG", "Sony", "BMW", "Audi", "Mercedes",
        "Volkswagen", "Land Rover", "Toyota", "British Gas", "Octopus Energy", "City Water", "Virgin Media", "Sky", "Localshire"]
PEOPLE = {"Admin": r"\badmin family|\bfamily admin", "Adult2": r"\badult2\b", "Child1": r"\bchild1\b"}
STOP = set("the and for you your with this that from are our not have has will may can all any please date page total "
           "number name address mr mrs ms dear sir madam ltd limited plc www http com uk of to in on at is it be or as "
           "by an we if no yes terms conditions information details reference ref".split())

_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
DATE = rf"\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s?{_MON},?\s?\d{{4}}|\d{{1,2}}[/.]\d{{1,2}}[/.]\d{{4}})\b"
TIME = r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b"
MONEY = r"£\s?\d[\d,]*(?:\.\d\d)?"


def _nice(d: str) -> str:
    return re.sub(rf"(?<=\d)\s?(?={_MON})|(?<=[a-z]),?\s?(?=\d{{4}})", " ", d)


def _uniq(v) -> list:
    out, seen = [], set()
    for x in v:
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


def _has(name: str, text: str) -> bool:
    """Whole-word match that also copes with PDFs that lose the space ('QATARAIRWAYS')."""
    pat = r"\s*".join(re.escape(w) for w in name.split())
    return bool(re.search(rf"(?<![A-Za-z]){pat}(?![A-Za-z])", text, re.I))


def kinds_of(text: str, filename: str = "") -> list:
    head = filename.replace("_", " ").replace("-", " ") + "\n" + text[:HEAD]
    found = []
    for kind, (need, rules, _) in KINDS.items():
        score = sum(w for p, w in rules if re.search(p, head, 0 if p.startswith(r"\bP<") or "MOT" in p else re.I))
        if re.search(rf"\b{kind}\b", filename.replace("_", " ").replace("-", " "), re.I):
            score += 3
        if score >= need:
            found.append((score, kind))
    out = [k for _, k in sorted(found, key=lambda f: -f[0])]
    if "Flight" in out:
        out = [k for k in out if k not in ("Tickets", "Invoice")]
    return out[:4]


def _flights(lines: list) -> list:
    """One entry per flight: number, route, date, time, seat."""
    seg = []
    for n, line in enumerate(lines):
        m = re.search(rf"\b({CODES})\s?(\d{{1,4}})\b.*?({TIME})", line)
        if m:
            where = sorted((x.start(), c) for c in CITIES for x in re.finditer(rf"\b{c}\b", line, re.I))
            seg.append((n, m.group(1) + m.group(2), [c for _, c in where], m.group(3)))
    out = []
    for i, (n, num, route, at) in enumerate(seg):
        block = "\n".join(lines[n:seg[i + 1][0] if i + 1 < len(seg) else n + 14])
        date = re.search(DATE, block)
        seat = re.search(r"\bSeat\s*:?\s*(\d{1,2}[A-K])\b", block, re.I)
        parts = [num, " to ".join(route[:2]) if len(route) > 1 else "", _nice(date.group(0)) if date else "", at,
                 "seat " + seat.group(1) if seat else ""]
        out.append("Flight: " + ", ".join(p for p in parts if p))
    return _uniq(out)


def mrz_expiry(lines: list) -> list:
    """Expiry dates from passport machine-readable lines. Only accepted if the check digit agrees."""
    out = []
    for line in lines:
        s = re.sub(r"\s", "", line).upper()
        for m in re.finditer(r"[A-Z<]{3}\d{6}\d[MFX<](\d{6})(\d)", s):
            d = m.group(1)
            if sum(int(c) * (7, 3, 1)[n % 3] for n, c in enumerate(d)) % 10 != int(m.group(2)):
                continue
            try:
                when = date(2000 + int(d[:2]), int(d[2:4]), int(d[4:]))
            except ValueError:
                continue
            out.append(f"Expires: {when.day} {when:%b %Y}")
    return _uniq(out)


def _dated(lines: list, words: str, label: str) -> list:
    for n, line in enumerate(lines):
        if re.search(words, line, re.I):
            m = re.search(DATE, line) or re.search(DATE, "\n".join(lines[n + 1:n + 3]))
            if m:
                return [f"{label}: {_nice(m.group(0))}"]
    return []


def analyse(text: str, filename: str = "") -> dict:
    text = text or ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    kinds = kinds_of(text, filename)
    coded = mrz_expiry(lines)
    if coded and "Passport" not in kinds:
        kinds = ["Passport"] + kinds[:3]
    words, details = [], []
    for k in kinds:
        words += KINDS[k][2]
    airlines = [a for a in AIRLINES if _has(a, text[:20000])]
    cities = [c for c in CITIES + PLACES if _has(c, text[:HEAD])]
    orgs = [o for o in ORGS if re.search(rf"\b{re.escape(o)}\b", text[:HEAD], re.I if len(o) > 3 else 0)]
    travel = any(k in kinds for k in ("Flight", "Hotel", "Train", "Car hire"))

    venue_at = next((n for n, ln in enumerate(lines[:60]) if len(ln) < 60 and re.search(
        r"\b(theatre|arena|stadium|concert hall|opera house|apollo|palladium)\b", ln, re.I)), None)
    venue = show = ""
    if venue_at is not None and any(k in kinds for k in ("Theatre", "Tickets")):
        venue = lines[venue_at]
        prev = lines[venue_at - 1] if venue_at else ""
        if 3 < len(prev) < 60 and not re.search(r"order|ticket|booking|\d{4}", prev, re.I):
            show = prev

    if "Flight" in kinds:
        flights = _flights(lines)
        details += flights
        words += [f.split(": ", 1)[1].split(",")[0] for f in flights] + airlines
        details += ["Airline: " + ", ".join(airlines)] if airlines else []
        cabin = re.search(r"Cabin\s*:\s*(Economy|Premium Economy|Business|First)", text, re.I)
        if cabin:
            details.append("Cabin: " + cabin.group(1).title())
            words.append(cabin.group(1).lower() + " class")
    if show:
        details.append("Show: " + show)
        words.append(show)
    if venue:
        details.append("Venue: " + venue)
        words.append(venue.split(",")[0])
    if any(k in kinds for k in ("Theatre", "Tickets")) and "Flight" not in kinds:
        when = re.search(rf"({DATE})[ ,]*(?:at )?({TIME})?", text)
        if when:
            details.append("Date: " + _nice(when.group(1)) + (" " + when.group(2) if when.group(2) else ""))
        seats = _uniq(re.findall(r"\b(?:Stalls|Circle|Dress Circle|Balcony|Block \w+|Row \w+)[ ,]+(?:Seat )?[A-Z]{0,2}\d{1,3}\b", text))
        if seats:
            details.append("Seats: " + ", ".join(seats[:8]))
        prices = re.findall(MONEY, text)
        if prices:
            details.append("Price: " + prices[0] + (" each" if prices.count(prices[0]) > 1 else ""))
    if coded:
        details += coded
    elif "Passport" in kinds or "Driving licence" in kinds:
        details += _dated(lines, r"date of expiry|expiry date|expires|valid until|\b4b\b", "Expires")
    if "Insurance" in kinds:
        sub = [s for s, p in (("car", r"motor|car insurance|vehicle"), ("home", r"home insurance|buildings|contents"),
                              ("travel", r"travel insurance"), ("pet", r"pet insurance"), ("life", r"life (insurance|assurance)"),
                              ("health", r"health insurance|private medical")) if re.search(p, text[:HEAD], re.I)]
        words += [s + " insurance" for s in sub]
        if sub:
            details.append("Cover: " + ", ".join(sub))
        if orgs:
            details.append("Insurer: " + orgs[0])
        details += _dated(lines, r"renewal|expir|end date|cover ends|valid (to|until)", "Renews or ends")
        prem = next((re.search(MONEY, ln) for ln in lines if re.search(r"premium", ln, re.I) and re.search(MONEY, ln)), None)
        if prem:
            details.append("Premium: " + prem.group(0))
    if "Warranty" in kinds or "MOT" in kinds:
        details += _dated(lines, r"expir|valid until|warranty (ends|until)", "Expires")
    if not details and kinds:
        d = re.search(DATE, text)
        details += ["Date: " + _nice(d.group(0))] if d else []
        total = next((re.search(MONEY, ln) for ln in lines if re.search(r"total|amount", ln, re.I) and re.search(MONEY, ln)), None)
        details += ["Total: " + total.group(0)] if total else []

    words += orgs + (cities if travel or venue else [])
    words += [p for p, pat in PEOPLE.items() if re.search(pat, text + " " + filename.replace("_", " "), re.I)]
    words += re.findall(r"\b20\d\d\b", " ".join(details))
    if not kinds:
        caps = Counter(w.title() for w in re.findall(r"\b[A-Z][A-Za-z]{2,19}\b", text[:8000]) if w.lower() not in STOP)
        words += [w for w, n in caps.most_common(8) if n > 1]
    words += [w for w in re.split(r"[^A-Za-z]+", filename.rsplit(".", 1)[0]) if len(w) > 2 and w.lower() not in STOP
              and not re.fullmatch(r"(FF|BK)|[a-f]+", w)]

    refs = [ln[:120] for ln in lines if re.search(r"\b(booking|reference|ref|order|policy|serial|account|passport|licence|ticket number)\b", ln, re.I)
            and re.search(r"\d{3}", ln)]
    return {"kinds": kinds, "keywords": _uniq(words)[:24], "details": _uniq(details)[:14], "refs": _uniq(refs)[:6]}
