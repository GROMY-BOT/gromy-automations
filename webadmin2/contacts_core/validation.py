"""Field validation and normalisation. Matching in the live bot is EXACT on the lower-cased
identity string (no trimming, no number normalisation), so everything is normalised on the way in."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .errors import ValidationError

STATUSES = ("whitelist", "greylist", "blacklist")
ROLES = ("adult", "child")
SYSTEM_TAGS = ("admin", "adult2", "child1")
DETAIL_LEVELS = ("full", "summary", "highlight")
KNOWN_SOURCES = ("admin_work_cal", "admin_personal_cal", "adult2_cal", "school", "spond", "child1_personal_cal", "fe_msg_only")

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
_TAG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def normalize_phone(raw: str) -> Optional[str]:
    s = re.sub(r"[\s\-().]", "", (raw or "").strip())
    if s.startswith("00"):
        s = "+" + s[2:]
    if re.fullmatch(r"0\d{9,10}", s):
        s = "+44" + s[1:]
    return s if _E164.match(s) else None


def normalize_email(raw: str) -> Optional[str]:
    s = (raw or "").strip().lower()
    return s if _EMAIL.match(s) else None


def normalize_identity(raw: Any) -> Tuple[Optional[str], Optional[str]]:
    """Returns (kind, value) with kind in {'phone','email'} or (None, None) if invalid."""
    if not isinstance(raw, str):
        return None, None
    if "@" in raw:
        v = normalize_email(raw)
        return ("email", v) if v else (None, None)
    v = normalize_phone(raw)
    return ("phone", v) if v else (None, None)


def identity_kind(value: str) -> str:
    return "email" if "@" in value else "phone"


def clean_identities(raw: Any, errors: Dict[str, List[str]]) -> Optional[List[str]]:
    if not isinstance(raw, list):
        errors.setdefault("identities", []).append("must be a list")
        return None
    out: List[str] = []
    for item in raw:
        kind, val = normalize_identity(item)
        if not val:
            errors.setdefault("identities", []).append("'%s' is not a valid phone (+country code) or email" % (item,))
            continue
        if val.lower() in [o.lower() for o in out]:
            continue
        out.append(val)
    if not out and "identities" not in errors:
        errors.setdefault("identities", []).append("a contact needs at least one phone number or email")
    return out


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def clean_str(v: Any, field: str, lo: int, hi: int, errors) -> Optional[str]:
    if not isinstance(v, str):
        errors.setdefault(field, []).append("must be text")
        return None
    s = v.strip()
    if not (lo <= len(s) <= hi):
        errors.setdefault(field, []).append("must be %d to %d characters" % (lo, hi))
        return None
    return s


def clean_enum(v: Any, field: str, allowed, errors):
    if v not in allowed:
        errors.setdefault(field, []).append("must be one of: %s" % ", ".join(allowed))
        return None
    return v


def clean_level(v: Any, errors):
    if not _int(v) or not (1 <= v <= 4):
        errors.setdefault("max_bot_level", []).append("is required and must be a whole number from 1 to 4")
        return None
    return v


def clean_opt_int(v: Any, field: str, lo: int, hi: int, errors):
    if v is None:
        return None
    if not _int(v) or not (lo <= v <= hi):
        errors.setdefault(field, []).append("must be empty or a whole number from %d to %d" % (lo, hi))
        return None
    return v


def clean_opt_num(v: Any, field: str, lo: float, hi: float, errors):
    if v is None:
        return None
    if not _num(v) or not (lo <= v <= hi):
        errors.setdefault(field, []).append("must be empty or a number from %s to %s" % (lo, hi))
        return None
    return v


def clean_tags(v: Any, errors) -> Optional[List[str]]:
    if not isinstance(v, list):
        errors.setdefault("tags", []).append("must be a list")
        return None
    out: List[str] = []
    for t in v:
        if not isinstance(t, str):
            errors.setdefault("tags", []).append("tags must be text")
            continue
        s = t.strip().lower()
        if not _TAG.match(s):
            errors.setdefault("tags", []).append("'%s' is not a valid tag (lower-case letters, digits, - or _)" % t)
            continue
        if s not in out:
            out.append(s)
    return out


def clean_str_list(v: Any, field: str, errors, maxlen: int = 64) -> Optional[List[str]]:
    if not isinstance(v, list):
        errors.setdefault(field, []).append("must be a list")
        return None
    out: List[str] = []
    for x in v:
        if not isinstance(x, str) or not x.strip() or len(x.strip()) > maxlen:
            errors.setdefault(field, []).append("entries must be non-empty text (max %d characters)" % maxlen)
            continue
        s = x.strip()
        if s not in out:
            out.append(s)
    return out


def clean_scope(v: Any, errors) -> Optional[List[dict]]:
    if not isinstance(v, list):
        errors.setdefault("data_scope", []).append("must be a list")
        return None
    out: List[dict] = []
    seen = set()
    for e in v:
        if not isinstance(e, dict):
            errors.setdefault("data_scope", []).append("each entry must be an object")
            continue
        src = e.get("source")
        det = e.get("detail", "full")
        if not isinstance(src, str) or not src.strip():
            errors.setdefault("data_scope", []).append("each entry needs a source")
            continue
        src = src.strip()
        if det not in DETAIL_LEVELS:
            errors.setdefault("data_scope", []).append("detail for '%s' must be one of %s" % (src, ", ".join(DETAIL_LEVELS)))
            continue
        if src in seen:
            errors.setdefault("data_scope", []).append("source '%s' is listed twice" % src)
            continue
        seen.add(src)
        entry = {"source": src, "detail": det}
        lab = e.get("label")
        if lab not in (None, ""):
            if not isinstance(lab, str) or len(lab.strip()) > 40:
                errors.setdefault("data_scope", []).append("label for '%s' must be text up to 40 characters" % src)
                continue
            entry["label"] = lab.strip()
        out.append(entry)
    return out


def clean_int_list(v: Any, field: str, errors) -> Optional[List[int]]:
    if not isinstance(v, list) or not all(_int(x) for x in v):
        errors.setdefault(field, []).append("must be a list of whole numbers")
        return None
    out: List[int] = []
    for x in v:
        if x not in out:
            out.append(x)
    return out


def clean_pin(v: Any, errors) -> Optional[str]:
    if not isinstance(v, str) or not re.fullmatch(r"\d{4,8}", v):
        errors.setdefault("pin", []).append("must be 4 to 8 digits")
        return None
    return v


ALLOWED_EMOJI = [
    '\U0001f468\U0001f3fc', '\U0001f469\U0001f3fb', '\U0001f474\U0001f3fc', '\U0001f475\U0001f3fc',
    '\U0001f468\U0001f3fd', '\U0001f469\U0001f3fd', '\U0001f468\U0001f3ff', '\U0001f469\U0001f3ff',
    '\U0001f467\U0001f3fc', '\U0001f466\U0001f3fc', '\U0001f467\U0001f3fd', '\U0001f466\U0001f3fd',
    '\U0001f9d1', '\U0001f464', '\U0001f60a', '\u2b50', '\U0001f3e0',
]


def clean_emoji(v: Any, errors) -> Optional[str]:
    if v is None or v == '':
        return None
    if not isinstance(v, str) or v.strip() not in ALLOWED_EMOJI:
        errors.setdefault('emoji', []).append('must be one of the allowed emoji or left blank')
        return None
    return v.strip()


def clean_fe_enabled(v: Any, errors) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return bool(v)
    if isinstance(v, str):
        if v.lower() == 'true':
            return True
        if v.lower() == 'false':
            return False
    errors.setdefault('fe_enabled', []).append('must be true or false')
    return False


def clean_fe_key(v: Any, errors) -> Optional[str]:
    """fe_key is generated by the store on first enable and is read-only after that."""
    if v is None:
        return None
    if not isinstance(v, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', v):
        errors.setdefault('fe_key', []).append('must be a lowercase identifier')
        return None
    return v


def raise_if(errors) -> None:
    if errors:
        raise ValidationError(errors)
