#!/usr/bin/env python3
"""
webadmin2/putio_ui.py
MYAPP-SVR v2 — put.io config UI and API

"""

import glob
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE          = Path(__file__).parent.parent
CONFIG_PATH   = BASE / "shared" / "putio.json"
STATE_PATH    = BASE / "state"  / "putio_state.json"
STAGING_BASE  = Path.home() / "Automations-staging" / "putio"
PUTIO_API     = "https://api.put.io/v2"

_RETRY_ATTEMPTS   = 3
_RETRY_DELAY_S    = 5
_TRANSIENT_ERRNOS = {50, 51, 54, 60, 64, 65}


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s))


def _get_token() -> str:
    try:
        sys.path.insert(0, str(BASE))
        from shared.credentials import get as _cred_get
        return _cred_get("putio", "token") or ""
    except Exception:
        return ""


def _read_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:
        return {"jobs": []}


def _read_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {"jobs": {}, "meta": {}}


def _atomic_write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _putio_api_get(path: str, token: str) -> dict:
    url = f"{PUTIO_API}{path}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())
        except urllib.error.URLError as exc:
            _transient = isinstance(exc.reason, OSError) and exc.reason.errno in _TRANSIENT_ERRNOS
            if _transient and attempt < _RETRY_ATTEMPTS - 1:
                import logging as _lg
                _lg.getLogger("putio_ui").warning(
                    "put.io API attempt %d/%d failed (%s) — retrying in %ds",
                    attempt + 1, _RETRY_ATTEMPTS, exc.reason, _RETRY_DELAY_S)
                time.sleep(_RETRY_DELAY_S)
            else:
                raise
        except Exception:
            raise
    raise ConnectionError("_putio_api_get: all retry attempts exhausted")


def _staging_subdir(name: str) -> Path:
    return STAGING_BASE / _safe(name)


def _ensure_staging_subdir(name: str) -> None:
    _staging_subdir(name).mkdir(parents=True, exist_ok=True)


def _remove_staging_subdir_if_empty(name: str) -> bool:
    d = _staging_subdir(name)
    if not d.exists():
        return False
    try:
        if not list(d.iterdir()):
            d.rmdir()
            return True
    except Exception:
        pass
    return False



def build_putio_jobs_content(is_admin: bool) -> str:
    if not is_admin:
        return '<div class="card"><div class="card-b"><p style="color:var(--t2)">Job configuration is restricted to admin.</p></div></div>'

    cfg   = _read_config()
    state = _read_state()
    jobs  = cfg.get("jobs", [])

    jobs_html = ""
    for i, job in enumerate(jobs):
        js      = state.get("jobs", {}).get(str(job.get("folder_id", "")), {})
        last    = (js.get("last_run") or "")[:16].replace("T", " ") or "—"
        hist    = js.get("history", [])
        done    = sum(1 for h in hist if h.get("verified"))
        enabled = job.get("enabled", True)
        op      = "1" if enabled else ".45"
        chk     = "checked" if enabled else ""
        staging_exists = _staging_subdir(job.get("name", "")).exists()
        staging_note   = "" if staging_exists else \
            ' &nbsp;<span style="color:#f87171;font-size:.72rem">⚠ no staging dir</span>'

        jobs_html += f"""
<div class="pio-job card" data-i="{i}" style="opacity:{op};margin-bottom:.7rem">
  <div class="card-h" style="display:flex;justify-content:space-between;align-items:center">
    <span class="pio-label">Job {i+1}</span>
    <div style="display:flex;align-items:center;gap:.6rem">
      <label style="display:flex;align-items:center;gap:.3rem;font-size:.82rem;color:var(--t2);cursor:pointer">
        <input type="checkbox" class="pio-enabled" data-i="{i}" {chk}> Enabled
      </label>
      <button class="btn btn-g btn-sm pio-remove" data-i="{i}" style="color:#f87171">&minus;</button>
    </div>
  </div>
  <div class="card-b">
  <div style="display:flex;gap:.5rem;align-items:center;flex-wrap:nowrap">
    <div style="flex:1.4;min-width:0">
      <label style="font-size:.72rem;color:var(--t2);display:block;margin-bottom:.15rem">Name</label>
      <input class="fc pio-name" data-i="{i}" value="{job.get('name','')}" placeholder="Job name" style="width:100%;box-sizing:border-box">
    </div>
    <div style="flex:1;min-width:0">
      <label style="font-size:.72rem;color:var(--t2);display:block;margin-bottom:.15rem">put.io folder</label>
      <div style="display:flex;gap:.3rem">
        <input class="fc pio-folder-id" data-i="{i}" value="{job.get('folder_id','')}" placeholder="ID" style="flex:1;min-width:0">
        <button class="btn btn-g btn-sm pio-browse-putio" data-i="{i}">Browse</button>
      </div>
    </div>
    <div style="flex:1.8;min-width:0">
      <label style="font-size:.72rem;color:var(--t2);display:block;margin-bottom:.15rem">Local destination</label>
      <div style="display:flex;gap:.3rem">
        <input class="fc pio-dest" data-i="{i}" value="{job.get('dest','')}" placeholder="/Volumes/..." style="flex:1;min-width:0">
        <button class="btn btn-g btn-sm pio-browse-local" data-i="{i}">Browse</button>
      </div>
    </div>
  </div>
  <div style="font-size:.72rem;color:var(--t3);margin-top:.35rem">
    Last run: {last} &nbsp;&middot;&nbsp; Verified: {done}{staging_note}
  </div>
  </div>
</div>"""

    empty_msg = "" if jobs_html else \
        '<p style="color:var(--t3);font-size:.9rem;margin:.5rem 0">No jobs configured. Click + Add Job to get started.</p>'

    return f"""
<div class="card">
  <div class="card-h" style="display:flex;justify-content:space-between;align-items:center">
    <span>Download Jobs</span>
    <div style="display:flex;gap:.5rem">
      <button class="btn btn-g btn-sm" id="pio-add">+ Add Job</button>
      <button class="btn btn-p btn-sm" id="pio-save">Save</button>
    </div>
  </div>
  <div class="card-b">
  <div id="pio-err" style="color:#f87171;font-size:.82rem;margin-bottom:.4rem;display:none"></div>
  <div id="pio-ok"  style="color:#4ade80;font-size:.82rem;margin-bottom:.4rem;display:none"></div>
  <div id="pio-jobs">{jobs_html}{empty_msg}</div>
  </div>
</div>

<script>
(function(){{
  let jobCount = document.querySelectorAll('.pio-job').length;

  async function apicall(method, url, data) {{
    const r = await fetch(url, {{
      method, credentials: 'include',
      headers: data ? {{'Content-Type':'application/json'}} : {{}},
      body:    data ? JSON.stringify(data) : undefined
    }});
    return r.json();
  }}

  function jobHtml(i) {{
    return `<div class="pio-job card" data-i="${{i}}" style="margin-bottom:.7rem">
  <div class="card-h" style="display:flex;justify-content:space-between;align-items:center">
    <span class="pio-label">Job ${{i+1}}</span>
    <div style="display:flex;align-items:center;gap:.6rem">
      <label style="display:flex;align-items:center;gap:.3rem;font-size:.82rem;color:var(--t2);cursor:pointer">
        <input type="checkbox" class="pio-enabled" data-i="${{i}}" checked> Enabled
      </label>
      <button class="btn btn-g btn-sm pio-remove" data-i="${{i}}" style="color:#f87171">&minus;</button>
    </div>
  </div>
  <div class="card-b">
  <div style="display:flex;gap:.5rem;align-items:center;flex-wrap:nowrap">
    <div style="flex:1.4;min-width:0">
      <label style="font-size:.72rem;color:var(--t2);display:block;margin-bottom:.15rem">Name</label>
      <input class="fc pio-name" data-i="${{i}}" value="" placeholder="Job name" style="width:100%;box-sizing:border-box">
    </div>
    <div style="flex:1;min-width:0">
      <label style="font-size:.72rem;color:var(--t2);display:block;margin-bottom:.15rem">put.io folder</label>
      <div style="display:flex;gap:.3rem">
        <input class="fc pio-folder-id" data-i="${{i}}" value="" placeholder="ID" style="flex:1;min-width:0">
        <button class="btn btn-g btn-sm pio-browse-putio" data-i="${{i}}">Browse</button>
      </div>
    </div>
    <div style="flex:1.8;min-width:0">
      <label style="font-size:.72rem;color:var(--t2);display:block;margin-bottom:.15rem">Local destination</label>
      <div style="display:flex;gap:.3rem">
        <input class="fc pio-dest" data-i="${{i}}" value="" placeholder="/Volumes/..." style="flex:1;min-width:0">
        <button class="btn btn-g btn-sm pio-browse-local" data-i="${{i}}">Browse</button>
      </div>
    </div>
  </div>
  <div style="font-size:.72rem;color:var(--t3);margin-top:.35rem">New job — not yet saved</div>
  </div>
</div>`;
  }}

  function rebind() {{
    document.querySelectorAll('.pio-enabled').forEach(cb => {{
      cb.onchange = () => cb.closest('.pio-job').style.opacity = cb.checked ? '1' : '.45';
    }});
    document.querySelectorAll('.pio-remove').forEach(btn => {{
      btn.onclick = () => {{
        btn.closest('.pio-job').remove();
        document.querySelectorAll('.pio-job').forEach((card, idx) => {{
          card.dataset.i = idx;
          const lbl = card.querySelector('.pio-label');
          if (lbl) lbl.textContent = `Job ${{idx+1}}`;
          card.querySelectorAll('[data-i]').forEach(el => el.dataset.i = idx);
        }});
        jobCount = document.querySelectorAll('.pio-job').length;
        if (!jobCount) document.getElementById('pio-jobs').innerHTML =
          '<p style="color:var(--t3);font-size:.9rem;margin:.5rem 0">No jobs configured. Click + Add Job to get started.</p>';
      }};
    }});
    document.querySelectorAll('.pio-browse-putio').forEach(btn => {{
      btn.onclick = () => openPutioBrowser(parseInt(btn.dataset.i));
    }});
    document.querySelectorAll('.pio-browse-local').forEach(btn => {{
      btn.onclick = () => openLocalBrowser(parseInt(btn.dataset.i));
    }});
  }}

  const addBtn = document.getElementById('pio-add');
  if (addBtn) addBtn.onclick = () => {{
    const container = document.getElementById('pio-jobs');
    const placeholder = container.querySelector('p');
    if (placeholder) placeholder.remove();
    const div = document.createElement('div');
    div.innerHTML = jobHtml(jobCount);
    container.appendChild(div.firstElementChild);
    jobCount++;
    rebind();
  }};

  const saveBtn = document.getElementById('pio-save');
  if (saveBtn) saveBtn.onclick = async () => {{
    const jobs = [];
    document.querySelectorAll('.pio-job').forEach(card => {{
      jobs.push({{
        name:      (card.querySelector('.pio-name').value || '').trim(),
        folder_id: parseInt(card.querySelector('.pio-folder-id').value) || 0,
        dest:      (card.querySelector('.pio-dest').value || '').trim(),
        enabled:   card.querySelector('.pio-enabled').checked,
      }});
    }});
    const errEl = document.getElementById('pio-err');
    const okEl  = document.getElementById('pio-ok');
    errEl.style.display = okEl.style.display = 'none';
    const r = await apicall('POST', '/api/putio/config', {{jobs}});
    if (r.ok) {{ okEl.textContent = r.staging && r.staging.length ? 'Saved. ' + r.staging.join(' · ') : 'Saved.'; okEl.style.display = ''; }}
    else {{ errEl.textContent = r.error || 'Save failed.'; errEl.style.display = ''; }}
  }};

  // ── put.io folder picker ───────────────────────────────────────────────────
  function openPutioBrowser(jobIdx) {{
    const idEl  = document.querySelector(`.pio-folder-id[data-i="${{jobIdx}}"]`);
    let curId   = 0;
    let curName = 'Root';
    const stack = [];

    if (document.getElementById('pio-pm')) document.getElementById('pio-pm').remove();
    const modal = document.createElement('div');
    modal.id = 'pio-pm';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:9200;display:flex;align-items:center;justify-content:center';
    modal.innerHTML = `<div style="background:var(--card-bg);border:1px solid var(--cb);border-radius:12px;padding:1.5rem 2rem;width:min(540px,96vw);max-height:75vh;display:flex;flex-direction:column;box-shadow:0 12px 48px rgba(0,0,0,.6)">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.5rem">
        <h4 style="margin:0;color:var(--t1)">Browse put.io</h4>
        <button class="btn btn-g btn-sm" id="pio-pm-x">✕</button>
      </div>
      <div id="pio-pm-path" style="font-size:.76rem;color:var(--t2);margin-bottom:.4rem;min-height:1.1rem"></div>
      <div id="pio-pm-list" style="flex:1;overflow-y:auto;min-height:180px;max-height:320px;border:1px solid var(--cb);border-radius:8px;padding:.4rem"></div>
      <div style="display:flex;gap:.5rem;margin-top:.7rem">
        <button class="btn btn-g btn-sm" id="pio-pm-up">← Up</button>
        <button class="btn btn-p btn-sm" id="pio-pm-sel">Select this folder ✓</button>
      </div>
    </div>`;
    document.body.appendChild(modal);

    document.getElementById('pio-pm-x').onclick  = () => modal.remove();
    modal.onclick = e => {{ if (e.target === modal) modal.remove(); }};
    document.getElementById('pio-pm-sel').onclick = () => {{
      if (idEl) idEl.value = curId === 0 ? '' : String(curId);
      modal.remove();
    }};
    document.getElementById('pio-pm-up').onclick = () => {{
      if (stack.length > 0) {{ const prev = stack.pop(); curId = prev.id; curName = prev.name; loadFolder(curId, curName, false); }}
    }};

    async function loadFolder(id, name, pushStack) {{
      if (pushStack) stack.push({{id: curId, name: curName}});
      curId = id; curName = name;
      document.getElementById('pio-pm-path').textContent =
        stack.map(s => s.name).concat([name]).join(' › ');
      const listEl = document.getElementById('pio-pm-list');
      listEl.innerHTML = '<span style="color:var(--t3);font-size:.85rem">Loading…</span>';
      const r = await apicall('GET', '/api/putio/browse?parent_id=' + id);
      if (!r.ok) {{ listEl.innerHTML = `<span style="color:#f87171;font-size:.85rem">${{r.error||'Error'}}</span>`; return; }}
      if (!r.folders || !r.folders.length) {{ listEl.innerHTML = '<span style="color:var(--t3);font-size:.85rem">No subfolders here</span>'; return; }}
      listEl.innerHTML = r.folders.map(f =>
        `<div class="pio-dir" style="padding:.4rem .5rem;cursor:pointer;border-radius:6px;font-size:.86rem;color:var(--t1)" data-id="${{f.id}}" data-name="${{f.name}}">&#128193; ${{f.name}}</div>`
      ).join('');
      listEl.querySelectorAll('.pio-dir').forEach(el => {{
        el.onmouseover = () => el.style.background = 'rgba(255,255,255,.08)';
        el.onmouseout  = () => el.style.background = '';
        el.onclick     = () => loadFolder(parseInt(el.dataset.id), el.dataset.name, true);
      }});
    }}
    loadFolder(0, 'Root', false);
  }}

  // ── Local folder picker ────────────────────────────────────────────────────
  function openLocalBrowser(jobIdx) {{
    const inputEl = document.querySelector(`.pio-dest[data-i="${{jobIdx}}"]`);
    let curPath   = (inputEl ? inputEl.value.trim() : '') || '/Volumes';

    if (document.getElementById('pio-lm')) document.getElementById('pio-lm').remove();
    const modal = document.createElement('div');
    modal.id = 'pio-lm';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:9200;display:flex;align-items:center;justify-content:center';
    modal.innerHTML = `<div style="background:var(--card-bg);border:1px solid var(--cb);border-radius:12px;padding:1.5rem 2rem;width:min(540px,96vw);max-height:75vh;display:flex;flex-direction:column;box-shadow:0 12px 48px rgba(0,0,0,.6)">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.5rem">
        <h4 style="margin:0;color:var(--t1)">Browse folders</h4>
        <button class="btn btn-g btn-sm" id="pio-lm-x">✕</button>
      </div>
      <div style="display:flex;gap:.4rem;margin-bottom:.4rem">
        <button class="btn btn-g btn-sm" id="pio-lm-mac">&#128449; Mac mini</button>
        <button class="btn btn-g btn-sm" id="pio-lm-nas">&#128450; NAS</button>
      </div>
      <div id="pio-lm-path" style="font-size:.76rem;color:var(--t2);margin-bottom:.4rem;word-break:break-all;min-height:1.1rem"></div>
      <div id="pio-lm-list" style="flex:1;overflow-y:auto;min-height:180px;max-height:320px;border:1px solid var(--cb);border-radius:8px;padding:.4rem"></div>
      <div style="display:flex;gap:.5rem;margin-top:.7rem">
        <button class="btn btn-g btn-sm" id="pio-lm-up">← Up</button>
        <button class="btn btn-p btn-sm" id="pio-lm-sel">Select this folder ✓</button>
      </div>
    </div>`;
    document.body.appendChild(modal);

    document.getElementById('pio-lm-x').onclick  = () => modal.remove();
    modal.onclick = e => {{ if (e.target === modal) modal.remove(); }};
    document.getElementById('pio-lm-mac').onclick = () => loadDir('/Users/myapp');
    document.getElementById('pio-lm-nas').onclick = () => loadDir('/Volumes');
    document.getElementById('pio-lm-sel').onclick = () => {{ if (inputEl) inputEl.value = curPath; modal.remove(); }};
    document.getElementById('pio-lm-up').onclick  = () => {{
      const parent = curPath.split('/').slice(0, -1).join('/') || '/';
      if (parent !== curPath) loadDir(parent);
    }};

    async function loadDir(path) {{
      curPath = path;
      document.getElementById('pio-lm-path').textContent = path;
      const listEl = document.getElementById('pio-lm-list');
      listEl.innerHTML = '<span style="color:var(--t3);font-size:.85rem">Loading…</span>';
      const r = await apicall('GET', '/api/fm/browse?path=' + encodeURIComponent(path));
      if (!r.ok) {{ listEl.innerHTML = `<span style="color:#f87171;font-size:.85rem">${{r.error||'Error'}}</span>`; return; }}
      if (!r.dirs || !r.dirs.length) {{ listEl.innerHTML = '<span style="color:var(--t3);font-size:.85rem">No subdirectories</span>'; return; }}
      listEl.innerHTML = r.dirs.map(d =>
        `<div class="pio-ldir" style="padding:.4rem .5rem;cursor:pointer;border-radius:6px;font-size:.86rem;color:var(--t1)" data-path="${{d.path}}">&#128193; ${{d.name}}</div>`
      ).join('');
      listEl.querySelectorAll('.pio-ldir').forEach(el => {{
        el.onmouseover = () => el.style.background = 'rgba(255,255,255,.08)';
        el.onmouseout  = () => el.style.background = '';
        el.onclick     = () => loadDir(el.dataset.path);
      }});
    }}
    loadDir(curPath);
  }}

  rebind();
}})();
</script>"""



def build_putio_log_content() -> str:
    log_dir   = BASE / "logs" / "collector"
    downloads = []
    all_logs  = sorted(glob.glob(str(log_dir / "putio_collector.log*")), reverse=True)
    for lp in all_logs:
        try:
            with open(lp) as f:
                for line in f:
                    m = re.search(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}).*\]\s+(.+?):\s+.*verified', line)
                    if m:
                        downloads.append((m.group(1), m.group(2).strip()))
        except Exception:
            pass
    downloads = list(reversed(sorted(set(downloads))))[:30]
    rows = "".join(
        f'<tr><td style="font-size:.78rem;color:var(--t2);white-space:nowrap;padding:.55rem .75rem">{dt}</td>'
        f'<td style="font-size:.8rem;padding:.55rem .75rem">{fname}</td></tr>'
        for dt, fname in (downloads or [("—", "No downloads found in log")])
    )
    return (
        '<div class="card"><div class="card-h">Recent Downloads '
        '<span style="font-size:.72rem;color:var(--t2)">from put.io → NAS</span></div>'
        f'<div class="tbl-resp"><table class="tbl"><thead><tr><th>Date / Time</th><th>File</th></tr></thead>'
        f'<tbody>{rows}</tbody></table></div></div>'
        '<div class="card"><div class="card-b">'
        '<p style="font-size:.75rem;color:var(--t2)">Full log: '
        '<a href="/logs?log=putio" style="color:var(--acc)">Logs → put.io</a></p>'
        '</div></div>'
    )



def register(app, _base, _check, _is_admin):
    from fastapi import Request
    from fastapi.responses import JSONResponse

    @app.get("/api/putio/config")
    async def putio_config_get(request: Request):
        user = _check(request, "files")
        if not user or user == "forbidden":
            return JSONResponse({"ok": False, "error": "Forbidden"}, status_code=403)
        return JSONResponse({"ok": True, **_read_config()})

    @app.post("/api/putio/config")
    async def putio_config_post(request: Request):
        user = _check(request, "files")
        if not user or user == "forbidden" or not _is_admin(user):
            return JSONResponse({"ok": False, "error": "Forbidden"}, status_code=403)

        body     = await request.json()
        new_jobs = body.get("jobs", [])

        names_seen = set()
        for j in new_jobs:
            name      = (j.get("name") or "").strip()
            folder_id = j.get("folder_id")
            dest      = (j.get("dest") or "").strip()
            if not name:
                return JSONResponse({"ok": False, "error": "Each job must have a name."})
            if not folder_id:
                return JSONResponse({"ok": False, "error": f"Job '{name}': no put.io folder selected."})
            if not dest:
                return JSONResponse({"ok": False, "error": f"Job '{name}': no local destination set."})
            if name in names_seen:
                return JSONResponse({"ok": False, "error": f"Duplicate job name: '{name}'."})
            names_seen.add(name)

        old_cfg   = _read_config()
        old_names = {j.get("name", "") for j in old_cfg.get("jobs", [])}
        new_names = {j.get("name", "").strip() for j in new_jobs}
        added     = new_names - old_names
        removed   = old_names - new_names

        jobs_out = [
            {"name": j["name"].strip(), "folder_id": int(j["folder_id"]),
             "dest": j["dest"].strip(), "enabled": bool(j.get("enabled", True))}
            for j in new_jobs
        ]
        _atomic_write(CONFIG_PATH, {"jobs": jobs_out})

        staging_msgs = []
        for name in added:
            try:
                _ensure_staging_subdir(name)
                staging_msgs.append(f"Created staging/{_safe(name)}")
            except Exception as ex:
                staging_msgs.append(f"Could not create staging/{_safe(name)}: {ex}")

        for name in removed:
            if _remove_staging_subdir_if_empty(name):
                staging_msgs.append(f"Removed empty staging/{_safe(name)}")
            elif _staging_subdir(name).exists():
                staging_msgs.append(f"Kept staging/{_safe(name)} (files still present)")

        return JSONResponse({"ok": True, "staging": staging_msgs})

    @app.get("/api/putio/browse")
    async def putio_browse(request: Request, parent_id: int = 0):
        user = _check(request, "files")
        if not user or user == "forbidden" or not _is_admin(user):
            return JSONResponse({"ok": False, "error": "Forbidden"}, status_code=403)
        token = _get_token()
        if not token:
            return JSONResponse({"ok": False, "error": "put.io token not configured."}, status_code=500)
        try:
            data    = _putio_api_get(f"/files/list?parent_id={parent_id}", token)
            folders = sorted(
                [{"id": f["id"], "name": f["name"]}
                 for f in data.get("files", []) if f.get("file_type") == "FOLDER"],
                key=lambda x: x["name"].lower()
            )
            return JSONResponse({"ok": True, "folders": folders, "parent_id": parent_id})
        except Exception as ex:
            return JSONResponse({"ok": False, "error": str(ex)}, status_code=500)
