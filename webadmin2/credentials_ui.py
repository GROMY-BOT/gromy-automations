
"""
webadmin2/credentials_ui.py — Credentials tab under Admin

Registered from app.py:
    _creds_ui.register(app, check=_check, user_access=_user_access,
                       base=_base, is_admin=_is_admin)

Routes:
    GET  /admin/credentials              page (Admin only)
    GET  /api/credentials/list           all entries masked, JSON
    PUT  /api/credentials/update         {service, key, value}
    POST /api/credentials/photos_upload  {content: <parsed JSON>}
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

_SHARED = Path(__file__).resolve().parent.parent / "shared"


def _creds():
    import importlib.util, sys
    key = "shared.credentials"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, _SHARED / "credentials.py")
        mod  = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]



REGISTRY = [
    ("putio",              "put.io",                  [
        ("token",             "Token",                       "token"),
    ]),
    ("darwin",             "Darwin / Trains",          [
        ("api_key",           "API Key",                     "api_key"),
        ("api_secret",        "API Secret",                  "password"),
    ]),
    ("meraki",             "Meraki",                  [
        ("api_key",           "API Key",                     "api_key"),
    ]),
    ("gemini",             "Gemini (Google AI)",       [
        ("api_key",           "API Key",                     "api_key"),
        ("model",             "Model",                       "text"),
        ("project",           "Project ID",                  "text"),
    ]),
    ("plex",               "Plex",                    [
        ("token",             "Token",                       "token"),
    ]),
    ("firefly",            "Firefly / SOCS",           [
        ("socs_password",     "Password",                    "password"),
    ]),
    ("spond",              "Spond",                   [
        ("password",          "Password",                    "password"),
    ]),
    ("adult2_cal",           "Adult2 Calendar",            [
        ("ical_url",          "iCal URL",                    "url"),
    ]),
    ("admin_personal_cal", "Admin Personal Calendar",  [
        ("ical_url",          "iCal URL",                    "url"),
    ]),
    ("admin_work_cal",     "Admin Work Calendar",      [
        ("ical_url",          "iCal URL",                    "url"),
    ]),
    ("google_photos",      "Google Photos",            [
        ("credentials_path",  "OAuth Credentials File",      "file_upload"),
        ("token_path",        "Token File (auto-managed)",   "filepath_ro"),
    ]),
]



def _mask(value, field_type):
    if not value or value == "REPLACE_ME":
        return "— not set —"
    if field_type == "password":
        return "•" * 8
    if field_type in ("token", "api_key"):
        return ("****" + value[-4:]) if len(value) > 4 else "****"
    if field_type == "url":
        return (value[:22] + "…****" + value[-4:]) if len(value) > 28 else ("****" + value[-4:])
    return value


def _file_status(path_str):
    if not path_str:
        return {"present": False, "modified": None}
    base = _SHARED.parent
    p = (base / path_str) if not Path(path_str).is_absolute() else Path(path_str)
    if p.exists():
        mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
        return {"present": True, "modified": mtime.strftime("%d %b %Y %H:%M")}
    return {"present": False, "modified": None}


def _fmt_ts(iso):
    if not iso:
        return "—"
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.strftime("%d %b %Y %H:%M")
    except Exception:
        return iso[:16]


def _esc(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")



def _build_rows_html():
    c     = _creds()
    store = c.all_services()
    rows  = []

    for svc_key, svc_label, fields in REGISTRY:
        svc_data = store.get(svc_key, {})
        rows.append(
            f'<tr style="background:var(--card-bg2)">'
            f'<td colspan="4" style="padding:.45rem 1rem;color:var(--acc);'
            f'font-size:.75rem;font-weight:700;letter-spacing:.06em;'
            f'text-transform:uppercase;border-top:1px solid rgba(255,255,255,.06)">'
            f'{_esc(svc_label)}</td></tr>'
        )

        for field_key, field_label, field_type in fields:
            raw  = svc_data.get(field_key)
            upd  = _fmt_ts(c.get_updated(svc_key, field_key))
            is_set = bool(raw and raw != "REPLACE_ME")

            if field_type == "filepath_ro":
                fs = _file_status(raw)
                chip = (
                    f'<span style="background:rgba(74,222,128,.15);color:#4ade80;'
                    f'border:1px solid rgba(74,222,128,.25);padding:.1rem .45rem;'
                    f'border-radius:99px;font-size:.72rem">✓ {_esc(fs["modified"])}</span>'
                    if fs["present"] else
                    f'<span style="background:rgba(248,113,113,.12);color:#f87171;'
                    f'border:1px solid rgba(248,113,113,.2);padding:.1rem .45rem;'
                    f'border-radius:99px;font-size:.72rem">✗ not found</span>'
                )
                val_html = (
                    f'<span style="font-family:monospace;font-size:.82rem;'
                    f'color:var(--t2)">{_esc(raw or "")}</span> {chip}'
                )
                act_html = (
                    '<span style="background:rgba(255,255,255,.06);color:var(--t3);'
                    'border:1px solid rgba(255,255,255,.1);padding:.15rem .5rem;'
                    'border-radius:99px;font-size:.72rem;white-space:nowrap">auto-managed</span>'
                )

            elif field_type == "file_upload":
                fs = _file_status(raw)
                chip = (
                    f'<span style="background:rgba(74,222,128,.15);color:#4ade80;'
                    f'border:1px solid rgba(74,222,128,.25);padding:.1rem .45rem;'
                    f'border-radius:99px;font-size:.72rem">✓ {_esc(fs["modified"])}</span>'
                    if fs["present"] else
                    f'<span style="background:rgba(248,113,113,.12);color:#f87171;'
                    f'border:1px solid rgba(248,113,113,.2);padding:.1rem .45rem;'
                    f'border-radius:99px;font-size:.72rem">✗ not found</span>'
                )
                val_html = chip
                act_html = (
                    '<button onclick="openUpload()" '
                    'style="background:rgba(255,255,255,.08);border:1px solid '
                    'rgba(255,255,255,.15);color:var(--t2);border-radius:6px;'
                    'padding:.3rem .8rem;cursor:pointer;font-size:.8rem;white-space:nowrap">Upload new</button>'
                )

            else:
                masked = _mask(raw, field_type)
                color  = "var(--t3)" if not is_set else "var(--text)"
                style  = f'font-family:monospace;font-size:.85rem;color:{color}'
                if not is_set:
                    style += ";font-style:italic;font-family:inherit"
                val_html = (
                    f'<span id="cv-{svc_key}-{field_key}" style="{style}">'
                    f'{_esc(masked)}</span>'
                )
                d = json.dumps({"s": svc_key, "k": field_key,
                                "t": field_type, "lbl": field_label,
                                "slbl": svc_label, "masked": masked})
                act_html = (
                    f'<button onclick=\'openEdit({d})\' '
                    f'style="background:rgba(255,255,255,.08);border:1px solid '
                    f'rgba(255,255,255,.15);color:var(--t2);border-radius:6px;'
                    f'padding:.3rem .8rem;cursor:pointer;font-size:.8rem;white-space:nowrap">Edit</button>'
                )

            rows.append(
                f'<tr>'
                f'<td style="padding:.55rem 1rem;color:var(--t2);font-size:.85rem">'
                f'{_esc(field_label)}</td>'
                f'<td style="padding:.55rem 1rem">{val_html}</td>'
                f'<td style="padding:.55rem 1rem;color:var(--t3);font-size:.78rem;'
                f'white-space:nowrap" id="cu-{svc_key}-{field_key}">{_esc(upd)}</td>'
                f'<td style="padding:.55rem 1rem;text-align:right">{act_html}</td>'
                f'</tr>'
            )

    return "\n".join(rows)



def _credentials_page(base, user):
    rows_html = _build_rows_html()

    content = f"""
<style>
#cr-modal-bg {{
  position:fixed;inset:0;background:rgba(0,0,0,.65);z-index:200;
  display:flex;align-items:center;justify-content:center;
}}
.cr-modal {{
  background:var(--card-bg);border:1px solid rgba(255,255,255,.1);
  border-radius:10px;padding:1.75rem;width:min(480px,90vw);
  box-shadow:0 24px 48px rgba(0,0,0,.5);
}}
.cr-modal h3 {{margin:0 0 .3rem;color:var(--text);font-size:1.05rem;}}
.cr-modal p  {{margin:0 0 1rem;color:var(--t2);font-size:.82rem;}}
.cr-modal label {{display:block;color:var(--t2);font-size:.8rem;margin-bottom:.4rem;}}
.cr-modal input[type=text],.cr-modal input[type=password] {{
  width:100%;box-sizing:border-box;background:rgba(255,255,255,.06);
  border:1px solid rgba(255,255,255,.15);border-radius:6px;
  padding:.6rem .75rem;color:var(--text);font-size:.9rem;
}}
.cr-modal input:focus {{outline:none;border-color:var(--acc);}}
.cr-modal input[type=file] {{color:var(--t2);font-size:.85rem;width:100%;}}
.cr-err {{margin:.6rem 0 0;color:#f87171;font-size:.82rem;}}
.cr-btns {{display:flex;gap:.75rem;justify-content:flex-end;margin-top:1.25rem;}}
.cr-btn-c {{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.15);
  color:var(--t2);border-radius:6px;padding:.5rem 1rem;cursor:pointer;font-size:.88rem;}}
.cr-btn-s {{background:var(--acc);border:none;color:#fff;border-radius:6px;
  padding:.5rem 1.2rem;cursor:pointer;font-size:.88rem;font-weight:600;}}
.cr-btn-s:disabled {{opacity:.4;cursor:default;}}
.cr-pw {{position:relative;}}
.cr-pw input {{padding-right:2.5rem;}}
.cr-pw-eye {{position:absolute;right:.65rem;top:50%;transform:translateY(-50%);
  cursor:pointer;color:var(--t3);user-select:none;font-size:.85rem;}}
</style>

<div class="card"><div class="card-b">
  <p style="color:var(--t2);font-size:.82rem;margin:0 0 1rem">
    Stored in <code>shared/credentials.json</code> (mode 600).
    All secret values are masked. Each save is backed up automatically.
  </p>
  <table class="tbl" style="max-width:100%;width:100%">
    <thead><tr>
      <th style="min-width:150px">Field</th>
      <th>Value</th>
      <th style="min-width:160px;white-space:nowrap">Last Updated</th>
      <th style="min-width:140px"></th>
    </tr></thead>
    <tbody>{rows_html}</tbody>
  </table>
</div></div>

<!-- Modal -->
<div id="cr-modal-bg" style="display:none" onclick="if(event.target===this)closeModal()">
  <div class="cr-modal">
    <h3 id="cr-m-title"></h3>
    <p  id="cr-m-hint"></p>
    <div id="cr-text-sec">
      <label>New value</label>
      <div class="cr-pw">
        <input id="cr-m-inp" autocomplete="off" autocorrect="off" spellcheck="false"/>
        <span id="cr-pw-eye" class="cr-pw-eye" onclick="togglePw()">👁</span>
      </div>
    </div>
    <div id="cr-file-sec" style="display:none">
      <label>Select credentials JSON file</label>
      <input id="cr-m-file" type="file" accept=".json,application/json"/>
    </div>
    <div id="cr-m-err" class="cr-err" style="display:none"></div>
    <div class="cr-btns">
      <button class="cr-btn-c" onclick="closeModal()">Cancel</button>
      <button class="cr-btn-s" id="cr-save-btn" onclick="saveModal()">Save</button>
    </div>
  </div>
</div>

<script>
var _cur = null;

function openEdit(r) {{
  _cur = r;
  var isPw = r.t === 'password';
  document.getElementById('cr-m-title').textContent = r.slbl + ' \u203a ' + r.lbl;
  document.getElementById('cr-m-hint').textContent  =
    r.masked && r.masked !== '\u2014 not set \u2014'
      ? 'Current: ' + r.masked : 'Not yet set.';
  var inp = document.getElementById('cr-m-inp');
  inp.type        = isPw ? 'password' : 'text';
  inp.value       = '';
  inp.placeholder = isPw ? 'Enter new password' : 'Enter new value';
  document.getElementById('cr-m-err').style.display  = 'none';
  document.getElementById('cr-text-sec').style.display = '';
  document.getElementById('cr-file-sec').style.display = 'none';
  document.getElementById('cr-modal-bg').style.display = 'flex';
  setTimeout(function(){{ inp.focus(); }}, 80);
}}

function openUpload() {{
  _cur = {{t:'file_upload'}};
  document.getElementById('cr-m-title').textContent = 'Google Photos \u203a OAuth Credentials File';
  document.getElementById('cr-m-hint').textContent  =
    'Upload the credentials.json downloaded from Google Cloud Console (Desktop app type).';
  document.getElementById('cr-m-err').style.display  = 'none';
  document.getElementById('cr-text-sec').style.display = 'none';
  document.getElementById('cr-file-sec').style.display = '';
  document.getElementById('cr-m-file').value = '';
  document.getElementById('cr-modal-bg').style.display = 'flex';
}}

function closeModal() {{
  document.getElementById('cr-modal-bg').style.display = 'none';
  _cur = null;
}}

function togglePw() {{
  var inp = document.getElementById('cr-m-inp');
  inp.type = inp.type === 'password' ? 'text' : 'password';
  document.getElementById('cr-pw-eye').textContent = inp.type === 'password' ? '👁' : '🙈';
}}

async function saveModal() {{
  if (!_cur) return;
  var btn = document.getElementById('cr-save-btn');
  var err = document.getElementById('cr-m-err');
  err.style.display = 'none';
  btn.disabled = true;
  try {{
    if (_cur.t === 'file_upload') {{
      await doUpload();
    }} else {{
      var val = document.getElementById('cr-m-inp').value.trim();
      if (!val) {{ showErr('Value cannot be empty.'); return; }}
      await doUpdate(_cur.s, _cur.k, val, _cur.t);
    }}
    closeModal();
    location.reload();
  }} finally {{
    btn.disabled = false;
  }}
}}

async function doUpdate(svc, key, val, type) {{
  var r = await fetch('/api/credentials/update', {{
    method:'PUT',
    headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{service:svc, key:key, value:val}})
  }});
  if (!r.ok) {{ var d=await r.json().catch(function(){{return{{}}}}); showErr(d.error||'Save failed.'); throw new Error(); }}
}}

async function doUpload() {{
  var file = document.getElementById('cr-m-file').files[0];
  if (!file) {{ showErr('Please choose a file.'); throw new Error(); }}
  var text = await file.text();
  var parsed;
  try {{ parsed = JSON.parse(text); }} catch(e) {{ showErr('File is not valid JSON.'); throw new Error(); }}
  if (!parsed.installed && !parsed.web) {{
    showErr('File does not look like a Google OAuth credentials JSON.');
    throw new Error();
  }}
  var r = await fetch('/api/credentials/photos_upload', {{
    method:'POST',
    headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{content:parsed}})
  }});
  if (!r.ok) {{ var d=await r.json().catch(function(){{return{{}}}}); showErr(d.error||'Upload failed.'); throw new Error(); }}
}}

function showErr(msg) {{
  var el = document.getElementById('cr-m-err');
  el.textContent = msg;
  el.style.display = '';
}}

document.addEventListener('keydown', function(e) {{
  if (e.key==='Escape') closeModal();
  if (e.key==='Enter' && document.getElementById('cr-modal-bg').style.display==='flex') saveModal();
}});
</script>
"""
    return base("Credentials", "credentials", content, user)



def register(app, check, user_access, base, is_admin):

    @app.get("/admin/credentials", response_class=HTMLResponse)
    async def credentials_page(request: Request):
        user = check(request, "credentials")
        if not user:
            return RedirectResponse("/login")
        if user == "forbidden":
            return HTMLResponse("<h3>Access denied</h3>", status_code=403)
        if not is_admin(user):
            return HTMLResponse("<h3>Access denied</h3>", status_code=403)
        return HTMLResponse(_credentials_page(base, user))

    @app.put("/api/credentials/update")
    async def credentials_update(request: Request):
        user = check(request, "credentials")
        if not is_admin(user):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        try:
            body    = await request.json()
            service = str(body.get("service", "")).strip()
            key     = str(body.get("key",     "")).strip()
            value   = str(body.get("value",   "")).strip()
        except Exception:
            return JSONResponse({"error": "Invalid body"}, status_code=400)

        valid = any(
            s == service and any(fk == key for fk, _, _ in fields)
            for s, _, fields in REGISTRY
        )
        if not valid:
            return JSONResponse({"error": f"Unknown: {service}.{key}"}, status_code=400)
        if not value:
            return JSONResponse({"error": "Value cannot be empty"}, status_code=400)

        c  = _creds()
        ok = c.set(service, key, value, updated_by=f"console:{user}")
        if not ok:
            return JSONResponse({"error": "Write failed"}, status_code=500)
        return JSONResponse({"ok": True})

    @app.post("/api/credentials/photos_upload")
    async def photos_upload(request: Request):
        user = check(request, "credentials")
        if not is_admin(user):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        try:
            body    = await request.json()
            content = body.get("content")
            if not isinstance(content, dict):
                return JSONResponse({"error": "Invalid payload"}, status_code=400)
            if "installed" not in content and "web" not in content:
                return JSONResponse({"error": "Not a Google OAuth credentials file"}, status_code=400)
        except Exception:
            return JSONResponse({"error": "Invalid body"}, status_code=400)

        c        = _creds()
        path_str = c.get("google_photos", "credentials_path") or "shared/google_photos_credentials.json"
        base_dir = _SHARED.parent
        target   = (base_dir / path_str) if not Path(path_str).is_absolute() else Path(path_str)

        try:
            if target.exists():
                import shutil
                from datetime import datetime as _dt
                bk_dir = base_dir.parent / "Automations-sandbox" / "backups"
                if bk_dir.exists():
                    ts = _dt.now().strftime("%Y%m%d_%H%M%S")
                    bk = bk_dir / f"google_photos_credentials_pre_upload_{ts}.json"
                    shutil.copy2(target, bk)
                    bk.chmod(0o600)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(content, indent=2), encoding="utf-8")
            target.chmod(0o600)
            return JSONResponse({"ok": True})
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=500)
