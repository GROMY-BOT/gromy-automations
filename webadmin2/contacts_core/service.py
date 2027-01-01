"""Application logic behind the console API (no HTTP in here, so it is unit-testable)."""
from __future__ import annotations

import copy
import datetime as dt
import logging
import time
from typing import Any, Dict, List, Optional

from . import catalogue as C
from . import cascade as CA
from . import outbound as OB
from . import effective as E
from . import live_reader as LRD
from . import live_rules as LR
from . import subs as SUB
from . import welcome as W
from .archive import Archive
from .audit import Audit
from .config import Config
from .diffing import diff_contacts
from .errors import ValidationError, NotFound
from .glossary import as_dict as glossary_dict
from .jsonio import read_json, sha256_bytes, read_bytes
from .live_reader import mask_identity
from .store import ContactsStore, WRITABLE, public

FORBIDDEN_IN_DRAFT = ("denied_commands", "catalogue_seen")

log = logging.getLogger("contacts_shadow.service")


class ConsoleService:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._cat = None
        self._cat_t = 0.0
        self._elig = None
        self._elig_t = 0.0
        self.archive = Archive(cfg.archive_path)
        self.audit = Audit(cfg.audit_path)

    def catalogue(self) -> dict:
        if self._cat is None or time.time() - self._cat_t > 5:
            self._cat = C.load(self.cfg)
            self._cat_t = time.time()
        return self._cat

    def eligibility(self) -> SUB.Eligibility:
        if self._elig is None or time.time() - self._elig_t > 30:
            rows = SUB.parse_registry(LRD.registry(self.cfg))
            self._elig = SUB.Eligibility(rows, "live registry (parsed, read-only)") if rows else SUB.Eligibility()
            self._elig_t = time.time()
        return self._elig

    @property
    def store(self) -> ContactsStore:
        return ContactsStore(self.cfg.contacts_path, self.archive, self.audit, self.eligibility(),
                             backup_dir=getattr(self.cfg, "backup_dir", None), backup_keep=getattr(self.cfg, "backup_keep", 300))

    def _patch(self, contact_id: Optional[str], draft: dict, allowed_keys: Optional[List[str]]) -> dict:
        if not isinstance(draft, dict):
            raise ValidationError({"draft": ["must be an object"]})
        bad = [k for k in FORBIDDEN_IN_DRAFT if k in draft]
        if bad:
            raise ValidationError({k: ["is computed by the server from the permission selection (allowed_keys)"] for k in bad})
        patch = dict(draft)
        cat = self.catalogue()
        old = None
        if contact_id:
            old, _d = self.store.get_raw(contact_id)
        if allowed_keys is not None:
            if not isinstance(allowed_keys, list) or not all(isinstance(k, str) for k in allowed_keys):
                raise ValidationError({"allowed_keys": ["must be a list of command keys"]})
            if old is not None and set(allowed_keys) == set(C.allowed_gate_keys(old, cat)):
                pass
            else:
                denied, seen = C.apply_permissions(old, allowed_keys, cat, bool(old and old.get("protected")))
                patch["denied_commands"] = denied
                patch["catalogue_seen"] = seen
        elif old is None:
            raise ValidationError({"allowed_keys": ["choose what the new contact may do (only the essentials are always on)"]})
        return patch

    def list_contacts(self) -> dict:
        data, digest = self.store.read()
        cat = self.catalogue()
        rows = []
        for c in data["contacts"]:
            pv = public(c)
            perms = C.permissions_view(c, cat)
            pv["_derived"] = {"exposures": len(perms["exposures"]), "needs_review": len(perms["needs_review"]),
                              "joined_count": len(c.get("subscriptions", []))}
            rows.append(pv)
        return {"digest": digest, "contacts": rows}

    def contact_detail(self, contact_id: str) -> dict:
        raw, digest = self.store.get_raw(contact_id)
        cat = self.catalogue()
        eff = E.effective(raw, cat, self.eligibility(), LRD.formats(self.cfg), LRD.usage(self.cfg))
        return {"contact": public(raw), "digest": digest, "permissions": C.permissions_view(raw, cat), "effective": eff}

    def summary(self) -> List[dict]:
        data, _ = self.store.read()
        return [{"name": c.get("friendly_name", "?"), "label": "Family" if "family" in [str(t).lower() for t in c.get("tags", [])] else "Friend"}
                for c in data["contacts"]]

    def preview(self, contact_id: Optional[str], draft: dict, allowed_keys: Optional[List[str]]) -> dict:
        cat = self.catalogue()
        patch = self._patch(contact_id, draft, allowed_keys)
        old, new, pruned, digest = self.store.propose(contact_id, patch)
        return {"changes": diff_contacts(old, new), "warnings": E.warnings_for(old, new, cat),
                "behaviour": E.behaviour_delta(old, new, cat), "help_menu": LR.help_lines(new, cat["sections"]),
                "pruned_subscriptions": pruned, "digest": digest, "is_new": old is None,
                "next_id": self.store.next_id(self.store.read()[0]["contacts"]) if old is None else None}

    def check_who(self, contact_id: Optional[str], identities: Any, full_name: Any) -> dict:
        self.store.check_who(contact_id, identities, full_name)
        return {"ok": True}

    clock = staticmethod(dt.datetime.now)

    def sending_info(self) -> dict:
        t = W.load(self.cfg)
        can = bool(getattr(self.cfg, "live", False))
        return {"can_send": can, "enabled": bool(can and t["send_enabled"]), "quiet_hours": "%02d:00 to %02d:00" % (OB.QUIET_START_HOUR, OB.QUIET_END_HOUR)}

    def _send(self, kind: str, contact: dict, actor: str, want: bool) -> dict:
        """Queue the welcome or goodbye if asked for AND sending is switched on; always log what happened and why.
        The contact change has already been made: a failure here never undoes it."""
        texts = W.load(self.cfg)
        ident = (contact.get("identities") or [""])[0]
        text = W.render(texts[kind], contact.get("friendly_name", ""))
        res = {"kind": kind, "queued": False, "to": mask_identity(ident), "text": text, "reason": "", "mode": "", "send_after": None, "queue_id": None}
        if not getattr(self.cfg, "live", False):
            res["reason"] = "shadow: nothing is ever sent"
            res["mode"] = "dry-run (shadow: nothing sent)"
            CA.log_outbox(self.cfg, contact, kind, actor, res["mode"])
            return res
        if not want:
            res["reason"] = "not requested for this one"
        elif not texts["send_enabled"]:
            res["reason"] = "sending is switched off (Welcome wording tab)"
        elif not ident:
            res["reason"] = "the contact has no phone or email"
        else:
            try:
                entry = OB.make_entry(ident, text, self.clock())
                OB.queue_append([entry])
                res.update(queued=True, send_after=entry["send_after"], queue_id=entry["id"])
            except Exception as exc:
                res["reason"] = "could not be queued: %s" % exc
                log.error("could not queue the %s: %s", kind, exc)
        if res["queued"]:
            res["mode"] = "queued for sending (send after %s)" % res["send_after"]
            CA.log_outbox(self.cfg, contact, kind, actor, res["mode"], queue_id=res["queue_id"])
            self.audit.record(actor, kind + "_queued", contact.get("contact_id"), contact.get("friendly_name"),
                              [{"field": kind, "kind": "value", "summary": "%s queued for sending after %s" % (kind, res["send_after"])}])
        else:
            res["mode"] = "NOT sent: " + res["reason"]
            CA.log_outbox(self.cfg, contact, kind, actor, res["mode"])
        return res

    def create(self, draft: dict, allowed_keys: List[str], base_digest: Optional[str], actor: str, send_welcome: bool = True) -> dict:
        self._need_digest(base_digest)
        patch = self._patch(None, draft, allowed_keys)
        out = self.store.create(patch, actor, base_digest)
        out["welcome"] = self._send("welcome", out["contact"], actor, send_welcome)
        return out

    def update(self, contact_id: str, draft: dict, allowed_keys: Optional[List[str]], base_digest: Optional[str], actor: str) -> dict:
        self._need_digest(base_digest)
        patch = self._patch(contact_id, draft, allowed_keys)
        return self.store.update(contact_id, patch, actor, base_digest)

    def delete(self, contact_id: str, confirm: Any, base_digest: Optional[str], actor: str, reason: str = "", send_goodbye: bool = True) -> dict:
        self._need_digest(base_digest)
        raw, _ = self.store.get_raw(contact_id)
        r = self.store.delete(contact_id, actor, confirm, base_digest, reason)
        plan = CA.plan(raw)
        goodbye = self._send("goodbye", raw, actor, send_goodbye)
        plan[-1]["applied"] = bool(goodbye["queued"])
        if not goodbye["queued"]:
            plan[-1]["note"] = goodbye["reason"]
        return {"archived": {"contact_id": contact_id, "name": raw.get("friendly_name"), "deleted_at": r["archived"]["deleted_at"]},
                "digest": r["digest"], "cascade": plan, "goodbye": goodbye}

    def delete_plan(self, contact_id: str) -> dict:
        raw, digest = self.store.get_raw(contact_id)
        texts = W.load(self.cfg)
        return {"name": raw.get("friendly_name"), "protected": bool(raw.get("protected")), "digest": digest,
                "joined": raw.get("subscriptions", []), "cascade": CA.plan(raw), "sending": self.sending_info(),
                "goodbye_text": W.render(texts["goodbye"], raw.get("friendly_name", "")),
                "goodbye_to": mask_identity((raw.get("identities") or [""])[0])}

    def set_pin(self, contact_id: str, pin: str, base_digest: Optional[str], actor: str) -> dict:
        self._need_digest(base_digest)
        return self.store.set_pin(contact_id, pin, actor, base_digest)

    def clear_pin(self, contact_id: str, base_digest: Optional[str], actor: str) -> dict:
        self._need_digest(base_digest)
        return self.store.clear_pin(contact_id, actor, base_digest)

    def apply_floor(self, contact_id: str, base_digest: Optional[str], actor: str) -> dict:
        """Shadow-only convenience: deny every Admin-only command for a non-protected contact."""
        self._need_digest(base_digest)
        raw, _ = self.store.get_raw(contact_id)
        cat = self.catalogue()
        perms = C.permissions_view(raw, cat)
        keep = [k for k in perms["suggested_allowed_keys"] if k not in C.floor_keys(cat)]
        patch = self._patch(contact_id, {}, keep)
        return self.store.update(contact_id, patch, actor, base_digest)

    @staticmethod
    def _need_digest(d):
        if not d or not isinstance(d, str):
            raise ValidationError({"base_digest": ["is required: send the digest you loaded so a changed file is detected"]})

    def matrix(self) -> dict:
        data, _ = self.store.read()
        return E.matrix(data, self.catalogue())

    def catalogue_view(self) -> dict:
        cat = self.catalogue()
        return {"features": C.feature_view(cat), "floor": sorted(C.floor_keys(cat)), "source": cat["source"],
                "version": cat["version"], "warnings": cat["warnings"], "rules_drift": cat["rules_drift"],
                "new_keys": cat["new_keys_vs_snapshot"], "missing_keys": cat["missing_keys_vs_snapshot"],
                "flags": cat["flags"], "fingerprints": cat["fingerprints"], "pin_commands": cat["pin_commands"],
                "regex_routes": cat["regex_routes"], "constants": cat["constants"]}

    def masters(self) -> dict:
        el = self.eligibility()
        return {"masters": el.masters(), "keys": [{"key": k, "label": SUB.GROUP_LABELS.get(k, k)} for k in el.keys()],
                "source": el.source, "glossary": glossary_dict(),
                "formats_file_readable": LRD.formats(self.cfg) is not None}

    def unknown_senders(self) -> List[dict]:
        data, _ = self.store.read()
        known = [i for c in data["contacts"] for i in c.get("identities", [])]
        live = read_json(self.cfg.live_contacts, {}) or {}
        known += [i for c in live.get("contacts", []) for i in c.get("identities", [])]
        return LRD.unknown_senders(self.cfg, known)

    def refused_requests(self) -> List[dict]:
        data, _ = self.store.read()
        names = {i.lower(): c.get("friendly_name") for c in data["contacts"] for i in c.get("identities", [])}
        return LRD.refused_requests(self.cfg, names)

    def deleted(self) -> List[dict]:
        return [{"contact_id": e.get("contact_id"), "friendly_name": e.get("friendly_name"), "status": e.get("status"),
                 "deleted_at": e.get("deleted_at"), "deleted_by": e.get("deleted_by")} for e in self.archive.list()]

    def deleted_detail(self, contact_id: str) -> dict:
        e = self.archive.get(contact_id)
        e.pop("pin", None)
        return e

    def status(self) -> dict:
        cat = self.catalogue()
        is_live = bool(getattr(self.cfg, "live", False))
        meta = {} if (is_live or not self.cfg.meta_path) else (read_json(self.cfg.meta_path, {}) or {})
        live_digest = LRD.file_digest(self.cfg.live_contacts)
        try:
            shadow_digest = self.store.digest()
        except OSError:
            shadow_digest = None
        return {"mode": "LIVE" if is_live else "SHADOW", "shadow_digest": (shadow_digest or "")[:12], "live_digest": (live_digest or "")[:12],
                "live_file_found": live_digest is not None,
                "live_changed_since_seed": bool(meta.get("live_digest_at_seed") and live_digest and live_digest != meta["live_digest_at_seed"]),
                "seeded_at": meta.get("seeded_at"), "id_date": meta.get("id_date"),
                "catalogue": {"source": cat["source"], "version": cat["version"], "keys": len(cat["gate_keys"]),
                              "warnings": cat["warnings"], "rules_drift": cat["rules_drift"], "new_keys": cat["new_keys_vs_snapshot"],
                              "missing_keys": cat["missing_keys_vs_snapshot"], "flags": cat["flags"]},
                "subscription_masters": self.eligibility().source,
                "formats_file_readable": LRD.formats(self.cfg) is not None,
                "outbox_entries": len(__import__("contacts_core.jsonio", fromlist=["read_jsonl"]).read_jsonl(self.cfg.outbox_path, 1000))}

    def welcome(self) -> dict:
        t = W.load(self.cfg)
        return {"welcome": t["welcome"], "goodbye": t["goodbye"], "send_enabled": t["send_enabled"], "sending": self.sending_info(),
                "preview": {"welcome": W.render(t["welcome"], "Tess"), "goodbye": W.render(t["goodbye"], "Tess")},
                "note": "The console uses this wording for the welcome it queues when you create a contact and the goodbye when you delete one (only while sending is ON). The bot's own first-message welcome (greylist contacts, fixed text) ignores it until cutover patch C4, so until then a new greylist contact can get both."}

    def save_welcome(self, welcome: str, goodbye: str, actor: str, send_enabled=None) -> dict:
        before = W.load(self.cfg)
        if send_enabled is not None and not getattr(self.cfg, "live", False):
            raise ValidationError({"send_enabled": ["sending cannot be switched on in the shadow"]})
        after = W.save(self.cfg, welcome, goodbye, send_enabled)
        if before["welcome"] != after["welcome"] or before["goodbye"] != after["goodbye"]:
            self.audit.record(actor, "welcome_text", None, None, [{"field": "welcome", "kind": "value", "summary": "welcome/goodbye wording edited"}])
        if before["send_enabled"] != after["send_enabled"]:
            self.audit.record(actor, "sending_switch", None, None, [{"field": "send_enabled", "kind": "value",
                              "summary": "sending of welcome and goodbye messages switched %s" % ("ON" if after["send_enabled"] else "OFF")}])
        return self.welcome()
