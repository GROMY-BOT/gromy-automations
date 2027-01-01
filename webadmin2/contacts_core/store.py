"""ContactsStore: the single gate between the console and contacts.json (shadow copy).

Write path (spec section 7):
  validate -> take the sidecar lock `<file>.lock` -> re-read fresh -> compare the content hash (409 if the
  file changed since the client loaded it) -> apply a patch to that fresh read -> write a uniquely named temp
  file in the same folder with mode 0600 -> fsync -> os.replace -> release -> append to the change log.

Nothing here signals the live bot: the live orchestrator re-reads the file on its own within 60 seconds.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import validation as V
from .archive import Archive
from .audit import Audit
from .diffing import diff_contacts
from .errors import BackupFailed, Conflict, Forbidden, NotFound, ShadowError, ValidationError
from .jsonio import atomic_write_json, file_lock, read_bytes, sha256_bytes
from .subs import Eligibility

log = logging.getLogger("contacts_shadow.store")

CANON_ORDER = [
    "contact_id", "created", "protected", "identities", "full_name", "friendly_name", "status", "role",
    "max_bot_level", "pin", "rate_limit_per_min", "rate_limit_secs", "token_cap_month", "print_cap_week",
    "tags", "denied_commands", "data_scope", "subscription_eligible", "subscriptions",
    "broadcast_subscriptions", "catalogue_seen", "fe_enabled", "fe_key", "emoji",
]
READ_ONLY = ("contact_id", "created", "protected", "broadcast_subscriptions")
WRITABLE = ("full_name", "friendly_name", "status", "role", "max_bot_level", "rate_limit_per_min", "rate_limit_secs",
            "token_cap_month", "print_cap_week", "tags", "identities", "denied_commands", "data_scope",
            "subscription_eligible", "subscriptions", "catalogue_seen", "pin", "clear_pin",
            "fe_enabled", "emoji")
ESSENTIAL_KEYS = ("help", "subscribe", "unsubscribe")
REQUIRED_ON_CREATE = ("full_name", "friendly_name", "status", "role", "max_bot_level", "identities")
ID_RE = re.compile(r"^(\d{8})-(\d{4})$")


def canonical(c: dict) -> dict:
    out = {k: c[k] for k in CANON_ORDER if k in c}
    for k, v in c.items():
        if k not in out:
            out[k] = v
    return out


def public(c: dict) -> dict:
    """What leaves the store towards the browser: the PIN value never does."""
    out = copy.deepcopy(c)
    out["pin_set"] = bool(out.pop("pin", None))
    return out


class ContactsStore:
    def __init__(self, path, archive: Archive, audit: Audit, eligibility: Optional[Eligibility] = None,
                 backup_dir=None, backup_keep: int = 300):
        self.path = Path(path)
        self.backup_dir = Path(backup_dir) if backup_dir else None
        self.backup_keep = int(backup_keep)
        self.archive = archive
        self.audit = audit
        self.elig = eligibility or Eligibility()

    def read(self) -> Tuple[dict, str]:
        raw = read_bytes(self.path)
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError as exc:
            raise ShadowError("contacts file is not valid JSON: %s" % exc)
        if not isinstance(data, dict) or not isinstance(data.get("contacts"), list):
            raise ShadowError("contacts file must be an object with a 'contacts' list")
        return data, sha256_bytes(raw)

    def digest(self) -> str:
        return sha256_bytes(read_bytes(self.path))

    def list_public(self) -> Tuple[List[dict], str]:
        data, d = self.read()
        return [public(c) for c in data["contacts"]], d

    def get_raw(self, contact_id: str) -> Tuple[dict, str]:
        data, d = self.read()
        for c in data["contacts"]:
            if c.get("contact_id") == contact_id:
                return copy.deepcopy(c), d
        raise NotFound("No contact %s" % contact_id)

    def get_public(self, contact_id: str) -> Tuple[dict, str]:
        c, d = self.get_raw(contact_id)
        return public(c), d

    def _mutate(self, fn: Callable[[dict], Tuple[Any, bool]], base_digest: Optional[str]) -> Tuple[Any, str]:
        with file_lock(self.path):
            data, digest = self.read()
            if base_digest is not None and base_digest != digest:
                raise Conflict(current_digest=digest)
            had_protected = any(c.get("protected") for c in data["contacts"])
            result, changed = fn(data)
            if not changed:
                return result, digest
            self._validate_all(data, had_protected)
            self._backup_before_write(digest)
            new_digest = atomic_write_json(self.path, data)
        return result, new_digest

    def _backup_before_write(self, digest: str) -> None:
        """A dated, mode-0600 copy of the file as it is NOW, taken under the lock before it is replaced. Keeps the newest
        `backup_keep`. The file name carries the first 8 characters of the content hash, so the same content is never saved twice in a row."""
        if not self.backup_dir:
            return
        try:
            d = self.backup_dir
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(str(d), 0o700)
            existing = sorted(p.name for p in d.glob("contacts.json.*") if not p.name.endswith(".tmp"))
            if existing and existing[-1].endswith("." + digest[:8]):
                return
            raw = read_bytes(self.path)
            if sha256_bytes(raw) != digest:
                raise OSError("the file changed while the backup was being taken")
            name = "contacts.json.%s.%s" % (dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f"), digest[:8])
            dst, tmp = d / name, d / (name + ".tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(tmp), str(dst))
            if sha256_bytes(read_bytes(dst)) != digest:
                raise OSError("the backup does not match the file")
            old = sorted(p for p in d.glob("contacts.json.*") if not p.name.endswith(".tmp"))
            for p in old[:-self.backup_keep] if self.backup_keep > 0 else []:
                try:
                    p.unlink()
                except OSError:
                    pass
        except OSError as exc:
            raise BackupFailed("Could not take a backup of contacts.json before saving, so nothing was changed: %s" % exc)

    def _validate_all(self, data: dict, had_protected: bool) -> None:
        errors: Dict[str, List[str]] = {}
        seen_ident: Dict[str, str] = {}
        seen_name: Dict[str, str] = {}
        seen_id: Dict[str, str] = {}
        seen_fekey: Dict[str, str] = {}
        for c in data["contacts"]:
            nm = c.get("friendly_name") or c.get("full_name") or "?"
            if not c.get("identities"):
                errors.setdefault("identities", []).append("%s has no phone or email" % nm)
            for i in c.get("identities", []):
                k = str(i).lower()
                if k in seen_ident and seen_ident[k] != nm:
                    errors.setdefault("identities", []).append("an identity is shared by %s and %s" % (seen_ident[k], nm))
                seen_ident[k] = nm
            fn_ = str(c.get("full_name", "")).strip().lower()
            if fn_ in seen_name:
                errors.setdefault("full_name", []).append("'%s' is used by two contacts" % c.get("full_name"))
            seen_name[fn_] = nm
            cid = c.get("contact_id")
            if cid:
                if cid in seen_id:
                    errors.setdefault("contact_id", []).append("duplicate contact id %s" % cid)
                seen_id[cid] = nm
            for k in ESSENTIAL_KEYS:
                if k in c.get("denied_commands", []):
                    errors.setdefault("denied_commands", []).append("'%s' cannot be denied: %s must always be able to get help and unsubscribe" % (k, nm))
            if c.get("protected") and c.get("denied_commands"):
                errors.setdefault("denied_commands", []).append("the protected admin cannot have any denied commands")
            if c.get("fe_enabled") and not any("@" in str(i) for i in c.get("identities", [])):
                errors.setdefault("identities", []).append(
                    "%s has Family Events enabled but no email address — add an email in step 1" % nm)
            fk = c.get("fe_key")
            if fk:
                if fk in seen_fekey:
                    errors.setdefault("fe_key", []).append("fe_key '%s' is used by two contacts" % fk)
                seen_fekey[fk] = nm
        if had_protected and not any(c.get("protected") for c in data["contacts"]):
            errors.setdefault("protected", []).append("the protected admin contact cannot be removed")
        V.raise_if(errors)

    def next_id(self, contacts: List[dict], today: Optional[dt.date] = None) -> str:
        today = today or dt.date.today()
        best = self.archive.max_suffix()
        for c in contacts:
            m = ID_RE.match(str(c.get("contact_id", "")))
            if m:
                best = max(best, int(m.group(2)))
        n = best + 1
        if n > 9999:
            raise ValidationError({"contact_id": ["the four-digit ID counter is exhausted"]})
        return "%s-%04d" % (today.strftime("%Y%m%d"), n)

    def _clean(self, patch: dict, old: Optional[dict], errors: Dict[str, List[str]]) -> dict:
        out: Dict[str, Any] = {}
        for k in patch:
            if k in V_READ_ONLY:
                errors.setdefault(k, []).append("is read-only")
            elif k not in WRITABLE:
                errors.setdefault(k, []).append("is not a known field")
        for k in WRITABLE:
            if k not in patch:
                continue
            v = patch[k]
            if k == "full_name":
                r = V.clean_str(v, k, 1, 80, errors)
            elif k == "friendly_name":
                r = V.clean_str(v, k, 1, 40, errors)
            elif k == "status":
                r = V.clean_enum(v, k, V.STATUSES, errors)
            elif k == "role":
                r = V.clean_enum(v, k, V.ROLES, errors)
            elif k == "max_bot_level":
                r = V.clean_level(v, errors)
            elif k == "rate_limit_per_min":
                r = V.clean_opt_int(v, k, 1, 1000, errors)
            elif k == "rate_limit_secs":
                r = V.clean_opt_num(v, k, 0, 3600, errors)
            elif k == "token_cap_month":
                r = V.clean_opt_int(v, k, 0, 999000000, errors)
            elif k == "print_cap_week":
                r = V.clean_opt_int(v, k, 0, 100000, errors)
            elif k == "tags":
                r = V.clean_tags(v, errors)
            elif k == "identities":
                r = V.clean_identities(v, errors)
            elif k == "denied_commands":
                r = V.clean_str_list(v, k, errors)
            elif k == "data_scope":
                r = V.clean_scope(v, errors)
            elif k == "subscription_eligible":
                r = V.clean_str_list(v, k, errors)
                if r is not None:
                    bad = [x for x in r if x not in self.elig.keys()]
                    if bad:
                        errors.setdefault(k, []).append("unknown subscription list(s): %s" % ", ".join(bad))
            elif k == "subscriptions":
                r = V.clean_int_list(v, k, errors)
                if r is not None and old is not None and not set(r) <= set(old.get("subscriptions", [])):
                    errors.setdefault(k, []).append("joined subscriptions can only be removed here; the contact joins by texting s{code}")
                if r is not None and old is None and r:
                    errors.setdefault(k, []).append("a new contact has not joined anything yet")
            elif k == "catalogue_seen":
                r = V.clean_str_list(v, k, errors, maxlen=64)
            elif k == "pin":
                r = V.clean_pin(v, errors) if v not in (None, "") else None
            elif k == "clear_pin":
                r = bool(v)
            elif k == "fe_enabled":
                r = V.clean_fe_enabled(v, errors)
            elif k == "emoji":
                r = V.clean_emoji(v, errors)
            else:
                r = v
            out[k] = r
        return out

    def _build(self, patch: dict, old: Optional[dict]) -> dict:
        errors: Dict[str, List[str]] = {}
        cleaned = self._clean(patch, old, errors)
        if old is None:
            for k in REQUIRED_ON_CREATE:
                if k not in patch:
                    errors.setdefault(k, []).append("is required")
        if "tags" in cleaned and cleaned["tags"] is not None:
            new_sys = {t for t in cleaned["tags"] if t in V.SYSTEM_TAGS}
            old_sys = {t for t in (old or {}).get("tags", []) if t in V.SYSTEM_TAGS}
            if new_sys != old_sys:
                errors.setdefault("tags", []).append(
                    "system tags (%s) are locked: they select the rate class, the PIN flow and announcement routing" % ", ".join(V.SYSTEM_TAGS))
        V.raise_if(errors)

        if old is None:
            new: Dict[str, Any] = {
                "identities": [], "full_name": "", "friendly_name": "", "status": "greylist", "role": "adult",
                "max_bot_level": 1, "pin": None, "token_cap_month": 0, "print_cap_week": 0, "tags": [],
                "denied_commands": ["remind", "reminders"], "data_scope": [], "subscription_eligible": [], "subscriptions": [],
                "broadcast_subscriptions": [], "catalogue_seen": [], "protected": False,
                "fe_enabled": False, "fe_key": None, "emoji": None,
            }
        else:
            new = copy.deepcopy(old)
        for k, v in cleaned.items():
            if k == "clear_pin":
                if v:
                    new["pin"] = None
            elif k in ("rate_limit_per_min", "rate_limit_secs") and v is None:
                new.pop(k, None)
            else:
                new[k] = v
        if "pin" in cleaned and cleaned["pin"] is None and not cleaned.get("clear_pin"):
            new["pin"] = (old or {}).get("pin")

        if new.get("fe_enabled") and not new.get("fe_key"):
            import re as _re
            base = _re.sub(r"[^a-z0-9]+", "_", (new.get("friendly_name") or "contact").lower()).strip("_")[:20] or "contact"
            new["fe_key"] = base

        pruned: List[int] = []
        if "subscription_eligible" in cleaned or "subscriptions" in cleaned:
            keep, pruned = self.elig.prune_joined(new.get("subscriptions", []), new.get("subscription_eligible", []))
            new["subscriptions"] = keep
        new["_pruned"] = pruned
        return new

    def _check_protected(self, old: dict, new: dict) -> None:
        if not old.get("protected"):
            return
        errors: Dict[str, List[str]] = {}
        if new.get("status") != "whitelist":
            errors.setdefault("status", []).append("the protected admin must stay whitelist")
        if new.get("denied_commands"):
            errors.setdefault("denied_commands", []).append("the protected admin cannot have denied commands")
        V.raise_if(errors)

    def _check_unique(self, new: dict, others: List[dict]) -> None:
        errors: Dict[str, List[str]] = {}
        taken = {str(i).lower(): c.get("friendly_name") for c in others for i in c.get("identities", [])}
        for i in new.get("identities", []):
            if str(i).lower() in taken:
                errors.setdefault("identities", []).append("%s is already used by %s" % (i, taken[str(i).lower()]))
        names = {str(c.get("full_name", "")).strip().lower() for c in others}
        if str(new.get("full_name", "")).strip().lower() in names:
            errors.setdefault("full_name", []).append("'%s' is already used by another contact" % new.get("full_name"))
        V.raise_if(errors)

    def propose(self, contact_id: Optional[str], patch: dict):
        """Validate a change WITHOUT writing it. Returns (old, new, pruned, digest); new has no _pruned key."""
        data, digest = self.read()
        old = None
        if contact_id:
            old = next((c for c in data["contacts"] if c.get("contact_id") == contact_id), None)
            if old is None:
                raise NotFound("No contact %s" % contact_id)
        new = self._build(patch, old)
        pruned = new.pop("_pruned", [])
        others = [c for c in data["contacts"] if c is not old]
        self._check_unique(new, others)
        if old is not None:
            self._check_protected(old, new)
        return copy.deepcopy(old) if old else None, canonical(new), pruned, digest

    def check_who(self, contact_id: Optional[str], identities: Any, full_name: Any) -> None:
        """Step-1 check for the wizard: are the phone/email values valid and unused by another contact, and is the
        full name unused? Independent of every other field, so a half-filled form still gets an answer."""
        data, _ = self.read()
        errors: Dict[str, List[str]] = {}
        ids = V.clean_identities(identities, errors) or []
        others = [c for c in data["contacts"] if c.get("contact_id") != contact_id]
        taken = {str(i).lower(): c.get("friendly_name") or c.get("full_name") for c in others for i in c.get("identities", [])}
        for i in ids:
            if str(i).lower() in taken:
                errors.setdefault("identities", []).append("%s is already used by %s" % (i, taken[str(i).lower()]))
        if full_name is not None:
            nm = V.clean_str(full_name, "full_name", 1, 80, errors)
            if nm and nm.lower() in {str(c.get("full_name", "")).strip().lower() for c in others}:
                errors.setdefault("full_name", []).append("'%s' is already used by another contact" % nm)
        V.raise_if(errors)

    def create(self, payload: dict, actor: str, base_digest: Optional[str] = None, today: Optional[dt.date] = None) -> dict:
        today = today or dt.date.today()

        def fn(data):
            new = self._build(payload, None)
            new.pop("_pruned", None)
            new["contact_id"] = self.next_id(data["contacts"], today)
            new["created"] = today.isoformat()
            new["protected"] = False
            new = canonical(new)
            data["contacts"].append(new)
            return new, True

        result, digest = self._mutate(fn, base_digest)
        self.audit.record(actor, "create", result["contact_id"], result.get("friendly_name"), diff_contacts(None, result))
        return {"contact": public(result), "digest": digest}

    def update(self, contact_id: str, patch: dict, actor: str, base_digest: Optional[str] = None) -> dict:
        info: Dict[str, Any] = {}

        def fn(data):
            idx = next((i for i, c in enumerate(data["contacts"]) if c.get("contact_id") == contact_id), None)
            if idx is None:
                raise NotFound("No contact %s" % contact_id)
            old = data["contacts"][idx]
            new = self._build(patch, old)
            info["pruned"] = new.pop("_pruned", [])
            self._check_protected(old, new)
            new = canonical(new)
            info["changes"] = diff_contacts(old, new)
            info["old"] = copy.deepcopy(old)
            if new == old:
                return new, False
            data["contacts"][idx] = new
            return new, True

        result, digest = self._mutate(fn, base_digest)
        if info["changes"]:
            self.audit.record(actor, "update", contact_id, result.get("friendly_name"), info["changes"],
                              note=("auto-removed joined: %s" % info["pruned"]) if info.get("pruned") else "")
        return {"contact": public(result), "digest": digest, "changes": info["changes"], "pruned": info.get("pruned", [])}

    def delete(self, contact_id: str, actor: str, confirm: Any, base_digest: Optional[str] = None, reason: str = "") -> dict:
        if confirm is not True:
            raise ValidationError({"confirm": ["deleting a contact must be confirmed"]})
        state: Dict[str, Any] = {}

        def fn(data):
            c = next((x for x in data["contacts"] if x.get("contact_id") == contact_id), None)
            if c is None:
                raise NotFound("No contact %s" % contact_id)
            if c.get("protected"):
                raise Forbidden("%s is the protected admin and can never be deleted" % c.get("friendly_name"))
            entry = public(c)
            entry["pin_was_set"] = entry.pop("pin_set")
            entry["deleted_at"] = dt.datetime.now().isoformat(timespec="seconds")
            entry["deleted_by"] = actor
            entry["last_state_digest"] = sha256_bytes(json.dumps(c, sort_keys=True).encode("utf-8"))
            if reason:
                entry["reason"] = reason
            self.archive.append(entry)
            state["entry"] = entry
            data["contacts"] = [x for x in data["contacts"] if x is not c]
            return entry, True

        try:
            entry, digest = self._mutate(fn, base_digest)
        except BaseException:
            if state.get("entry"):
                try:
                    self.archive.remove(state["entry"]["contact_id"])
                except Exception as exc:
                    log.error("could not roll back the archive entry: %s", exc)
            raise
        self.audit.record(actor, "delete", contact_id, entry.get("friendly_name"), diff_contacts(entry, None))
        return {"archived": entry, "digest": digest}

    def set_pin(self, contact_id: str, pin: str, actor: str, base_digest: Optional[str] = None) -> dict:
        """SEC-009 (v0.6.0): hash the PIN with scrypt before storing."""
        import hashlib, secrets
        salt  = secrets.token_bytes(16)
        h     = hashlib.scrypt(pin.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
        hashed = f"scrypt:{salt.hex()}:{h.hex()}"
        return self.update(contact_id, {"pin": hashed}, actor, base_digest)

    def clear_pin(self, contact_id: str, actor: str, base_digest: Optional[str] = None) -> dict:
        return self.update(contact_id, {"clear_pin": True}, actor, base_digest)


V_READ_ONLY = READ_ONLY
