"""Contacts Console v2, LIVE mode: plugs into webadmin2 the way family_events.py does.

    import contacts_console
    contacts_console.register(app, check=_check, user_access=_user_access, base=_base, is_admin=_is_admin)

Rules this module keeps (each one is tested in tests/test_live.py):
  * Everything is built on a router and attached to the app only when ALL of it is built, so a failure while
    loading can never leave half a console behind. webadmin2 wraps the import in try/except and keeps the old
    /contacts page if anything goes wrong here.
  * The full console is Admin only: the webadmin2 session must belong to the account that `is_admin` accepts
    (the username admin@example.com), not just the role. Anyone else with access to the page gets the names-only
    summary, from a separate endpoint that never sends the hidden fields.
  * Writes go through the contacts store (sidecar lock, fresh re-read, hash conflict check, unique temp file,
    mode 0600, fsync, os.replace). The only files this module may write are LiveConfig.WRITABLE.
  * The old page's POST /api/contacts/save-all is answered with 410: it saves by row number, has no protection
    for the admin and rewrites the whole file without a lock.
  * Nothing is sent. Goodbyes are logged to state/contacts_outbox.jsonl.
"""
from __future__ import annotations

import functools
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (str(HERE),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from contacts_core import __version__, embed
from contacts_core.config import LiveConfig
from contacts_core.errors import Conflict, ShadowError
from contacts_core.jsonio import read_jsonl
from contacts_core.service import ConsoleService

PAGE = "contacts"
API = "/api/cc"
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "myapp-contacts"
_CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; frame-ancestors %s")
_HEADERS_FULL = {"Cache-Control": "no-store", "Content-Security-Policy": _CSP % "'none'",
                 "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff"}


def _page_path() -> Path:
    for rel in ("contacts_console_static/index.html", "static/index.html"):
        p = HERE / rel
        if p.exists():
            return p
    raise FileNotFoundError("contacts console page not found next to contacts_console.py")


def register(app, *, check, user_access, base=None, is_admin, live_base=None):
    cfg = LiveConfig(live_base)
    svc = ConsoleService(cfg)
    page_file = _page_path()
    router = APIRouter()

    def _actor(u) -> str:
        return str(u.get("display") or u.get("username") or u.get("role") or "console")

    def who(request: Request):
        u = check(request, PAGE, "view")
        if u is None:
            raise HTTPException(401, "not logged in")
        if u == "forbidden":
            raise HTTPException(403, "you do not have access to this page")
        return u

    def admin(request: Request):
        u = who(request)
        if not is_admin(u):
            raise HTTPException(403, "this page is for the admin only")
        return u

    def guarded(fn):
        """Same JSON error shape as the shadow app; also enforces the CSRF header on every write."""
        @functools.wraps(fn)
        async def wrapper(*a, **kw):
            request = kw.get("request") or next((x for x in a if isinstance(x, Request)), None)
            try:
                if request is not None and request.method not in ("GET", "HEAD", "OPTIONS") \
                        and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
                    return JSONResponse({"code": "csrf", "error": "missing X-Requested-With header"}, status_code=403)
                res = await fn(*a, **kw)
            except HTTPException as exc:
                return JSONResponse({"code": "http", "error": exc.detail}, status_code=exc.status_code)
            except ShadowError as exc:
                bodyj = {"code": exc.code, "error": str(exc)}
                if hasattr(exc, "errors"):
                    bodyj["errors"] = exc.errors
                if isinstance(exc, Conflict):
                    bodyj["current_digest"] = exc.current_digest
                return JSONResponse(bodyj, status_code=exc.status)
            if isinstance(res, (dict, list)):
                return JSONResponse(res, headers={"Cache-Control": "no-store"})
            return res
        return wrapper

    async def body(request: Request) -> dict:
        try:
            d = await request.json()
        except Exception:
            raise HTTPException(400, "body must be JSON")
        if not isinstance(d, dict):
            raise HTTPException(400, "body must be a JSON object")
        return d

    def _config(embedded: bool) -> str:
        return json.dumps({"mode": "live", "api": API + "/", "csrf": CSRF_VALUE, "back": "/dashboard",
                           "version": __version__, "framed": False, "embedded": bool(embedded)})

    @router.get("/contacts", response_class=HTMLResponse)
    async def contacts_page(request: Request):
        """The console, drawn inside webadmin2's own page frame (sidebar, header, background, Settings colours)."""
        u = check(request, PAGE, "view")
        if u is None:
            return RedirectResponse("/login")
        if u == "forbidden":
            return HTMLResponse("<h3>Access denied</h3>", 403)
        page_html = page_file.read_text(encoding="utf-8")
        if base is None:
            html = page_html.replace("/*CC_CONFIG*/", "window.__CC__=" + _config(False) + ";", 1).replace("/*CC_THEME*/", "", 1)
            return HTMLResponse(html, headers=_HEADERS_FULL)
        content, scripts = embed.build(page_html, _config(True))
        html = base("Contacts", PAGE, content, u, scripts)
        html = html.replace('<meta http-equiv="refresh" content="900">', "", 1)
        html = html.replace(" &middot; auto-refresh every 15 min", "", 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @router.post("/api/contacts/save-all")
    async def retired_save_all(request: Request):
        return JSONResponse({"ok": False, "error": "The old Contacts page has been replaced. Reload /contacts."}, status_code=410)

    @router.get(API + "/me")
    @guarded
    async def me(request: Request):
        u = who(request)
        full = bool(is_admin(u))
        role = "admin" if full else (u.get("role") if u.get("role") in ("adult2", "child1") else "child1")
        return {"user": _actor(u), "role": role, "live": True}

    @router.get(API + "/summary")
    @guarded
    async def summary(request: Request):
        who(request)
        return {"contacts": svc.summary()}

    def _get(path, fn):
        @router.get(API + path)
        @guarded
        async def _h(request: Request):
            admin(request)
            return fn()
        return _h

    _get("/status", lambda: svc.status())
    _get("/contacts", lambda: svc.list_contacts())
    _get("/catalogue", lambda: svc.catalogue_view())
    _get("/matrix", lambda: svc.matrix())
    _get("/subscriptions/masters", lambda: svc.masters())
    _get("/unknown-senders", lambda: {"senders": svc.unknown_senders()})
    _get("/sub-requests", lambda: {"requests": svc.refused_requests()})
    _get("/deleted", lambda: {"deleted": svc.deleted()})
    _get("/audit", lambda: {"entries": svc.audit.list(300)})
    _get("/outbox", lambda: {"entries": list(reversed(read_jsonl(cfg.outbox_path, 100)))})
    _get("/welcome", lambda: svc.welcome())

    @router.get(API + "/contacts/{contact_id}")
    @guarded
    async def contact(request: Request, contact_id: str):
        admin(request)
        return svc.contact_detail(contact_id)

    @router.get(API + "/deleted/{contact_id}")
    @guarded
    async def deleted_one(request: Request, contact_id: str):
        admin(request)
        return svc.deleted_detail(contact_id)

    @router.get(API + "/contacts/{contact_id}/delete-plan")
    @guarded
    async def delete_plan(request: Request, contact_id: str):
        admin(request)
        return svc.delete_plan(contact_id)

    @router.put(API + "/welcome")
    @guarded
    async def save_welcome(request: Request):
        u = admin(request)
        d = await body(request)
        return svc.save_welcome(d.get("welcome"), d.get("goodbye"), _actor(u), d.get("send_enabled"))

    @router.post(API + "/preview")
    @guarded
    async def preview(request: Request):
        admin(request)
        d = await body(request)
        return svc.preview(d.get("contact_id"), d.get("draft") or {}, d.get("allowed_keys"))

    @router.post(API + "/check")
    @guarded
    async def check_who(request: Request):
        admin(request)
        d = await body(request)
        return svc.check_who(d.get("contact_id"), d.get("identities"), d.get("full_name"))

    @router.post(API + "/contacts")
    @guarded
    async def create(request: Request):
        u = admin(request)
        d = await body(request)
        return svc.create(d.get("draft") or {}, d.get("allowed_keys"), d.get("base_digest"), _actor(u), d.get("send_welcome", True) is not False)

    @router.put(API + "/contacts/{contact_id}")
    @guarded
    async def update(request: Request, contact_id: str):
        u = admin(request)
        d = await body(request)
        return svc.update(contact_id, d.get("draft") or {}, d.get("allowed_keys"), d.get("base_digest"), _actor(u))

    @router.post(API + "/contacts/{contact_id}/delete")
    @guarded
    async def delete(request: Request, contact_id: str):
        u = admin(request)
        d = await body(request)
        return svc.delete(contact_id, d.get("confirm"), d.get("base_digest"), _actor(u), str(d.get("reason") or ""), d.get("send_goodbye", True) is not False)

    @router.post(API + "/contacts/{contact_id}/pin")
    @guarded
    async def set_pin(request: Request, contact_id: str):
        u = admin(request)
        d = await body(request)
        svc.set_pin(contact_id, d.get("pin"), d.get("base_digest"), _actor(u))
        return {"ok": True}

    @router.post(API + "/contacts/{contact_id}/pin/clear")
    @guarded
    async def clear_pin(request: Request, contact_id: str):
        u = admin(request)
        d = await body(request)
        svc.clear_pin(contact_id, d.get("base_digest"), _actor(u))
        return {"ok": True}

    @router.post(API + "/contacts/{contact_id}/apply-floor")
    @guarded
    async def apply_floor(request: Request, contact_id: str):
        u = admin(request)
        d = await body(request)
        return svc.apply_floor(contact_id, d.get("base_digest"), _actor(u))

    app.include_router(router)
    return {"version": __version__, "page": "/contacts", "api": API}
