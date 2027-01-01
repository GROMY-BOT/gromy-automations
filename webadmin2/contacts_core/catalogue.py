"""The command catalogue behind the pick list.

Built from the LIVE code by parsing it with `ast` (never importing or running it), with the 3 Oct 2026
snapshot as the fallback. Also fingerprints the live functions the console reproduces, so a change in the
live code is noticed."""
from __future__ import annotations

import ast
import hashlib
import textwrap
from typing import Any, Dict, List, Optional, Set, Tuple

from . import snapshot as S
from .errors import ValidationError
from .features import FEATURES, UNCLASSIFIED
from .jsonio import read_bytes


def _parse(path) -> Tuple[Optional[ast.AST], Optional[str]]:
    try:
        return ast.parse(read_bytes(path).decode("utf-8-sig")), None
    except FileNotFoundError:
        return None, "file not found"
    except (OSError, SyntaxError, ValueError) as exc:
        return None, "unreadable: %s" % exc


def _targets(node) -> List[str]:
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]
    if isinstance(node, ast.Assign):
        return [t.id for t in node.targets if isinstance(t, ast.Name)]
    return []


def _find_assign(tree: ast.AST, name: str):
    for node in ast.walk(tree):
        if name in _targets(node) and getattr(node, "value", None) is not None:
            return node.value
    return None


def _dict_str_keys(node) -> Optional[List[str]]:
    if isinstance(node, ast.Dict):
        return [k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
    return None


def _literal(node):
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None


def _handler_keys(tree) -> Tuple[Optional[List[str]], List[str]]:
    base = _find_assign(tree, "_HANDLER_MAP")
    keys = _dict_str_keys(base) if base is not None else None
    extra: List[str] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "update"
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "_HANDLER_MAP" and node.args):
            extra += _dict_str_keys(node.args[0]) or []
    return keys, extra


def _fn_fingerprint(fn: ast.AST) -> str:
    fn = ast.parse(ast.unparse(fn)).body[0]
    fn.returns = None
    for a in fn.args.args + fn.args.kwonlyargs:
        a.annotation = None
    if fn.args.vararg:
        fn.args.vararg.annotation = None
    if fn.args.kwarg:
        fn.args.kwarg.annotation = None
    if (fn.body and isinstance(fn.body[0], ast.Expr) and isinstance(getattr(fn.body[0], "value", None), ast.Constant)
            and isinstance(fn.body[0].value.value, str)):
        fn.body = fn.body[1:] or [ast.Pass()]
    for n in ast.walk(fn):
        if isinstance(n, ast.AnnAssign):
            n.annotation = ast.Constant(value=None)
    return hashlib.sha256(ast.dump(fn).encode("utf-8")).hexdigest()[:16]


def _find_fn(tree, name: str, cls: Optional[str] = None):
    scope = tree
    if cls:
        scope = next((n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == cls), None)
        if scope is None:
            return None
    for n in ast.walk(scope):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return n
    return None


def _fingerprints(trees: Dict[str, Optional[ast.AST]]) -> List[dict]:
    out = []
    for group, funcs in S.REFERENCE.items():
        tree = trees.get(group)
        for fname, src in funcs.items():
            ref_fn = ast.parse(textwrap.dedent(src)).body[0]
            ref_fp = _fn_fingerprint(ref_fn)
            cls, _, name = fname.rpartition(".")
            row = {"group": group, "function": fname, "reference": ref_fp}
            if tree is None:
                row.update(status="live file not readable", live=None)
            else:
                live_fn = _find_fn(tree, name, cls or None)
                if live_fn is None:
                    row.update(status="missing in live code", live=None)
                else:
                    lf = _fn_fingerprint(live_fn)
                    row.update(live=lf, status="match" if lf == ref_fp else "DIFFERS")
            out.append(row)
    return out


def load(cfg=None, orchestrator=None, system_handler=None, broadcast_base=None) -> dict:
    """Parse the live code if possible. Never raises."""
    o_path = orchestrator or (cfg.live_orchestrator if cfg else None)
    s_path = system_handler or (cfg.live_system_handler if cfg else None)
    b_path = broadcast_base or (cfg.live_broadcast_base if cfg else None)
    warnings: List[str] = []
    ot, oerr = _parse(o_path) if o_path else (None, "no path")
    st, serr = _parse(s_path) if s_path else (None, "no path")
    bt, berr = _parse(b_path) if b_path else (None, "no path")

    cat: Dict[str, Any] = {
        "handler_keys": list(S.HANDLER_KEYS), "service_keys": list(S.SERVICE_KEYS),
        "keyword_map": [list(x) for x in S.KEYWORD_MAP], "regex_routes": list(S.REGEX_ROUTES),
        "sections": [[t, [list(i) for i in items]] for t, items in S.SECTIONS],
        "admin_section": [list(i) for i in S.ADMIN_SECTION],
        "pin_commands": list(S.PIN_COMMANDS), "constants": dict(S.CONSTANTS),
        "broadcast_builders": list(S.BROADCAST_BUILDERS),
        "source": "snapshot of %s" % S.SNAPSHOT_DATE,
        "flags": {"record_reply_definitions": 2, "per_minute_caps_ineffective": True}, "warnings": warnings,
        "parsed": {"orchestrator": False, "system_handler": False},
    }
    if ot is not None:
        keys, extra = _handler_keys(ot)
        if keys:
            svc = [k for k in extra if k.startswith("service_")]
            cat["handler_keys"] = [k for k in keys]
            cat["service_keys"] = [k for k in extra]
            cat["parsed"]["orchestrator"] = True
            kw = _find_assign(ot, "_KEYWORD_MAP")
            kwv = _literal(kw) if kw is not None else None
            if isinstance(kwv, list) and kwv:
                cat["keyword_map"] = [list(x) for x in kwv]
            else:
                warnings.append("could not read the keyword map from the live code; using the snapshot")
            pc = _find_assign(ot, "_PIN_COMMANDS")
            pcv = _literal(pc) if pc is not None else None
            if isinstance(pcv, (set, list, tuple)):
                cat["pin_commands"] = sorted(pcv)
            bb = _find_assign(ot, "_BROADCAST_BUILDERS")
            bbk = _dict_str_keys(bb) if bb is not None else None
            if bbk:
                cat["broadcast_builders"] = bbk
            for cname in cat["constants"]:
                node = _find_assign(ot, cname)
                v = _literal(node) if node is not None else None
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    cat["constants"][cname] = v
            recs = [n for n in ast.walk(ot) if isinstance(n, ast.FunctionDef) and n.name == "_record_reply"]
            cat["flags"] = {"record_reply_definitions": len(recs)}
            if len(recs) > 1:
                cat["flags"]["per_minute_caps_ineffective"] = True
        else:
            warnings.append("could not find _HANDLER_MAP in the live orchestrator; using the snapshot")
    else:
        warnings.append("live orchestrator not readable (%s); using the snapshot" % oerr)
    if st is not None:
        sec = _find_assign(st, "_SECTIONS")
        secv = _literal(sec) if sec is not None else None
        if isinstance(secv, list) and secv:
            cat["sections"] = [[t, [list(i) for i in items]] for t, items in secv]
            cat["parsed"]["system_handler"] = True
        adm = _find_assign(st, "_ADMIN_SECTION")
        admv = _literal(adm) if adm is not None else None
        if isinstance(admv, list):
            cat["admin_section"] = [list(i) for i in admv]
        if not cat["parsed"]["system_handler"]:
            warnings.append("could not read _SECTIONS from the live system handler; using the snapshot")
    else:
        warnings.append("live system handler not readable (%s); using the snapshot" % serr)
    if cat["parsed"]["orchestrator"] and cat["parsed"]["system_handler"]:
        cat["source"] = "live code (parsed, read-only)"
    elif cat["parsed"]["orchestrator"] or cat["parsed"]["system_handler"]:
        cat["source"] = "live code (partly) + snapshot"

    cat["fingerprints"] = _fingerprints({"orchestrator": ot, "system_handler": st, "broadcast_base": bt})
    drift = [f for f in cat["fingerprints"] if f["status"] != "match"]
    cat["rules_drift"] = [{"function": f["function"], "status": f["status"]} for f in drift]
    snap = set(S.HANDLER_KEYS) | set(S.SERVICE_KEYS)
    live = set(cat["handler_keys"]) | set(cat["service_keys"])
    cat["new_keys_vs_snapshot"] = sorted(live - snap)
    cat["missing_keys_vs_snapshot"] = sorted(snap - live)
    cat["gate_keys"] = sorted(live)
    help_gates = {g for _t, items in cat["sections"] for it in items if len(it) > 2 for g in it[2]}
    cat["flags"]["help_menu_has_gate_keys"] = any(len(it) > 2 for _t, items in cat["sections"] for it in items)
    unknown_help = sorted(help_gates - live)
    cat["help_gate_unknown"] = unknown_help
    if unknown_help:
        warnings.append("The help menu names command keys that do not exist in the live gate: %s. Those lines would show for everyone not denied." % ", ".join(unknown_help))
    menu: Set[str] = set()
    for _t, items in cat["sections"]:
        menu |= {i[1] for i in items if i[1]}
    menu |= {i[1] for i in cat["admin_section"] if i[1]}
    for f in FEATURES:
        menu |= set(f["menu"])
    cat["menu_keys"] = sorted(menu)
    cat["version"] = hashlib.sha256(",".join(cat["gate_keys"]).encode()).hexdigest()[:10]
    return cat


def feature_view(cat: dict) -> List[dict]:
    live = set(cat["gate_keys"])
    listed: Set[str] = set()
    out = []
    phrases: Dict[str, List[str]] = {}
    for p, k, _params, _m in cat["keyword_map"]:
        phrases.setdefault(k, []).append(p)
    for f in FEATURES:
        keys = []
        for k in f["gate"]:
            listed.add(k)
            keys.append({"key": k, "in_live": k in live, "phrases": phrases.get(k, [])[:6]})
        out.append({"id": f["id"], "label": f["label"], "kind": f["kind"], "desc": f["desc"],
                    "keys": keys, "menu": list(f["menu"])})
    unk = sorted(live - listed)
    if unk:
        u = dict(UNCLASSIFIED)
        out.append({"id": u["id"], "label": u["label"], "kind": u["kind"], "desc": u["desc"],
                    "keys": [{"key": k, "in_live": True, "phrases": phrases.get(k, [])[:6]} for k in unk], "menu": []})
    return out


def locked_keys(cat: dict) -> Set[str]:
    return {k for f in FEATURES if f["kind"] == "locked" for k in f["gate"]}


def floor_keys(cat: dict) -> Set[str]:
    live = set(cat["gate_keys"])
    return {k for f in FEATURES if f["kind"] == "floor" for k in f["gate"] if k in live}


def _menu_owner_gates(cat: dict) -> Dict[str, Set[str]]:
    owners: Dict[str, Set[str]] = {}
    for f in FEATURES:
        for m in f["menu"]:
            owners.setdefault(m, set()).update(f["gate"])
    return owners


def allowed_gate_keys(contact: dict, cat: dict) -> List[str]:
    """What the live gate lets this contact run: every gate key not in denied_commands (allowed_commands is
    not written by this console; an existing one is reported separately)."""
    denied = set(contact.get("denied_commands", []))
    return [k for k in cat["gate_keys"] if k not in denied]


def preserved_entries(contact: dict, cat: dict) -> List[str]:
    known = set(cat["gate_keys"]) | set(cat["menu_keys"])
    return [d for d in contact.get("denied_commands", []) if d not in known]


def compute_denied(allowed: List[str], cat: dict, preserved: List[str]) -> List[str]:
    """denied_commands = (gate keys not allowed) + (menu keys not allowed) + preserved unknown entries."""
    allowed_set = set(allowed) | locked_keys(cat)
    gate = set(cat["gate_keys"])
    denied = {k for k in gate if k not in allowed_set}
    owners = _menu_owner_gates(cat)
    for m in cat["menu_keys"]:
        if m in gate:
            continue
        if not (owners.get(m, set()) & allowed_set):
            denied.add(m)
    denied |= set(preserved)
    return sorted(denied)


def apply_permissions(old: Optional[dict], allowed: List[str], cat: dict, protected: bool) -> Tuple[List[str], List[str]]:
    """Server-side enforcement of the Admin-only floor. Returns (denied_commands, catalogue_seen)."""
    allowed = [k for k in dict.fromkeys(allowed)]
    unknown = [k for k in allowed if k not in cat["gate_keys"]]
    if unknown:
        raise ValidationError({"permissions": ["unknown command(s): %s" % ", ".join(unknown)]})
    if protected:
        return [], sorted(cat["gate_keys"])
    bad = sorted(set(allowed) & floor_keys(cat))
    if bad:
        raise ValidationError({"permissions": ["Admin-only command(s) cannot be allowed for anyone else: %s" % ", ".join(bad)]})
    denied = compute_denied(allowed, cat, preserved_entries(old or {}, cat))
    return denied, sorted(cat["gate_keys"])


def permissions_view(contact: dict, cat: dict) -> dict:
    allowed = allowed_gate_keys(contact, cat)
    fl = floor_keys(cat)
    exposures = [] if contact.get("protected") else sorted(set(allowed) & fl)
    seen = set(contact.get("catalogue_seen", []) or [])
    review = [] if contact.get("protected") else sorted(set(cat["gate_keys"]) - seen)
    return {"allowed_keys": allowed, "suggested_allowed_keys": [k for k in allowed if k not in set(review)],
            "exposures": exposures, "needs_review": review,
            "preserved": preserved_entries(contact, cat),
            "has_allowed_commands_field": bool(contact.get("allowed_commands"))}
