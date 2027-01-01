#!/usr/bin/env python3
"""
webadmin2/file_mover.py
MYAPP-SVR v2 — File Mover console page and API

"""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

BASE         = Path(__file__).parent.parent
CONFIG_PATH  = BASE / "shared" / "file_mover.json"
STATE_PATH   = BASE / "state"  / "file_mover_state.json"
MOVER_SCRIPT = str(BASE / "collectors" / "file_mover.py")
HISTORY_CAP  = 300

ALLOWED_BROWSE_ROOTS = [
    "/Users/myapp",
    "/Users/myapp/Downloads",
    "/Users/myapp/Desktop",
    "/Users/myapp/Documents",
    "/Users/myapp/Movies",
    "/Users/myapp/Music",
    "/Users/myapp/Pictures",
    "/Volumes",
]

DEFAULT_CONFIG = {
    "pairs":           [],
    "min_age_seconds": 60,
    "skip_patterns":   [".DS_Store", "*.tmp", "*.part", ".localized"],
    "on_name_clash":   "rename",
}



def _read_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:
        return dict(DEFAULT_CONFIG)


def _read_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {"meta": {}, "pairs": {}, "history": []}


def _atomic_write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _path_allowed(path: str) -> bool:
    if ".." in path:
        return False
    real = os.path.realpath(path)
    return any(real == r or real.startswith(r + "/") for r in ALLOWED_BROWSE_ROOTS)


def _fmt_size(b) -> str:
    b = b or 0
    if b >= 1_048_576: return f"{b/1_048_576:.1f} MB"
    if b >= 1024:      return f"{b/1024:.0f} KB"
    return f"{b} B"


def _mode_radios(pair_idx: int, selected: str) -> str:
    """Render Move/Copy/Sync radio buttons for a pair."""
    radios = ""
    for val, label in (("move", "Move"), ("copy", "Copy"), ("sync", "Sync")):
        chk = "checked" if selected == val else ""
        radios += (
            f'<label style="display:flex;align-items:center;gap:.25rem;font-size:.8rem;'
            f'color:var(--t2);cursor:pointer;white-space:nowrap">'
            f'<input type="radio" class="fm-mode" name="fm-mode-{pair_idx}" '
            f'value="{val}" {chk}> {label}</label>'
        )
    return radios




def build_mover_content(is_admin: bool) -> str:
    """Return inner HTML for the File Mover config tab (no _base wrapper)."""
    cfg         = _read_config()
    state       = _read_state()
    pairs       = cfg.get("pairs", [])
    pair_states = state.get("pairs", {})

    pairs_html = ""
    for i, pair in enumerate(pairs):
        ps      = pair_states.get(f"pair_{i}", {})
        last    = (ps.get("last_run") or "")[:16].replace("T", " ") or "—"
        moved   = ps.get("moved",   0)
        skipped = ps.get("skipped", 0)
        failed  = ps.get("failed",  0)
        enabled = pair.get("enabled", True)
        mode    = pair.get("mode", "move")
        op      = "1" if enabled else ".45"
        chk     = "checked" if enabled else ""
        ferr    = f'<div style="color:#f87171;font-size:.78rem;margin-top:.2rem">{ps["error"]}</div>' if ps.get("error") else ""
        fc      = "#f87171" if failed > 0 else "inherit"

        pairs_html += f"""
    <div class="fm-pair card" data-i="{i}" style="opacity:{op};margin-bottom:.75rem">
      <div class="card-h">
        <span class="fm-label">Pair {i+1}</span>
        <div style="display:flex;gap:.5rem;align-items:center">
          <label style="display:flex;align-items:center;gap:.3rem;font-size:.82rem;color:var(--t2);cursor:pointer"><input type="checkbox" class="fm-enabled" data-i="{i}" {chk}> Enabled</label>
          <button class="btn btn-d btn-sm fm-remove" data-i="{i}">&minus;</button>
        </div>
      </div>
      <div class="card-b">
        <div style="display:flex;gap:.75rem;align-items:flex-end;flex-wrap:wrap">
          <div style="flex:1;min-width:180px">
            <label style="font-size:.78rem;color:var(--t2);display:block;margin-bottom:.3rem">From</label>
            <div style="display:flex;gap:.35rem;align-items:center">
              <input class="fc fm-from" data-i="{i}" value="{pair.get('from','')}" style="flex:1;min-width:0" placeholder="/path/to/source">
              <button class="btn btn-g btn-sm fm-browse" data-i="{i}" data-field="from">Browse</button>
            </div>
          </div>
          <div style="flex:1;min-width:180px">
            <label style="font-size:.78rem;color:var(--t2);display:block;margin-bottom:.3rem">To</label>
            <div style="display:flex;gap:.35rem;align-items:center;flex-wrap:wrap">
              <input class="fc fm-to" data-i="{i}" value="{pair.get('to','')}" style="flex:1;min-width:0" placeholder="/path/to/destination">
              <button class="btn btn-g btn-sm fm-browse" data-i="{i}" data-field="to">Browse</button>
              {_mode_radios(i, mode)}
            </div>
          </div>
        </div>
        <div style="font-size:.74rem;color:var(--t3);margin-top:.6rem">
          Last run: {last} &nbsp;&middot;&nbsp; Moved: {moved} &nbsp;&middot;&nbsp; Skipped: {skipped} &nbsp;&middot;&nbsp; Failed: <span style="color:{fc}">{failed}</span>
          {ferr}
        </div>
      </div>
    </div>"""

    empty_msg = '' if pairs_html else '<p style="color:var(--t3);font-size:.9rem">No pairs configured. Click + Add Pair to get started.</p>'

    content = f"""
    <div class="card" style="margin-bottom:1rem">
      <div class="card-h">
        <span>📁 File Mover</span>
        <div style="display:flex;gap:.5rem">
          <button class="btn btn-g btn-sm" id="fm-add">+ Add Pair</button>
          <button class="btn btn-p btn-sm" id="fm-save">Save</button>
        </div>
      </div>
      <div class="card-b">
        <div id="fm-err" style="color:#f87171;font-size:.85rem;margin-bottom:.4rem;display:none"></div>
        <div id="fm-ok"  style="color:#4ade80;font-size:.85rem;margin-bottom:.4rem;display:none"></div>
        <div id="fm-pairs">{pairs_html}{empty_msg}</div>
      </div>
    </div>
    <script>
    (function(){{
      let pairCount = {len(pairs)};

      async function apicall(method, url, data) {{
        const r = await fetch(url, {{
          method, credentials: 'include',
          headers: data ? {{'Content-Type':'application/json'}} : {{}},
          body:    data ? JSON.stringify(data) : undefined
        }});
        return r.json();
      }}

      function modeRadiosHtml(i, selected) {{
        selected = selected || 'move';
        return ['move','copy','sync'].map(v => {{
          const lbl = v.charAt(0).toUpperCase() + v.slice(1);
          const chk = v === selected ? 'checked' : '';
          return `<label style="display:flex;align-items:center;gap:.25rem;font-size:.8rem;color:var(--t2);cursor:pointer;white-space:nowrap"><input type="radio" class="fm-mode" name="fm-mode-${{i}}" value="${{v}}" ${{chk}}> ${{lbl}}</label>`;
        }}).join('');
      }}

      function pairHtml(i) {{
        return `<div class="fm-pair card" data-i="${{i}}" style="margin-bottom:.75rem">
      <div class="card-h">
        <span class="fm-label">Pair ${{i+1}}</span>
        <div style="display:flex;gap:.5rem;align-items:center">
          <label style="display:flex;align-items:center;gap:.3rem;font-size:.82rem;color:var(--t2);cursor:pointer"><input type="checkbox" class="fm-enabled" data-i="${{i}}" checked> Enabled</label>
          <button class="btn btn-d btn-sm fm-remove" data-i="${{i}}">&minus;</button>
        </div>
      </div>
      <div class="card-b">
        <div style="display:flex;gap:.75rem;align-items:flex-end;flex-wrap:wrap">
          <div style="flex:1;min-width:180px">
            <label style="font-size:.78rem;color:var(--t2);display:block;margin-bottom:.3rem">From</label>
            <div style="display:flex;gap:.35rem;align-items:center">
              <input class="fc fm-from" data-i="${{i}}" value="" style="flex:1;min-width:0" placeholder="/path/to/source">
              <button class="btn btn-g btn-sm fm-browse" data-i="${{i}}" data-field="from">Browse</button>
            </div>
          </div>
          <div style="flex:1;min-width:180px">
            <label style="font-size:.78rem;color:var(--t2);display:block;margin-bottom:.3rem">To</label>
            <div style="display:flex;gap:.35rem;align-items:center;flex-wrap:wrap">
              <input class="fc fm-to" data-i="${{i}}" value="" style="flex:1;min-width:0" placeholder="/path/to/destination">
              <button class="btn btn-g btn-sm fm-browse" data-i="${{i}}" data-field="to">Browse</button>
              ${{modeRadiosHtml(i, 'move')}}
            </div>
          </div>
        </div>
        <div style="font-size:.74rem;color:var(--t3);margin-top:.6rem">New pair — not yet saved</div>
      </div>
    </div>`;
      }}

      function rebind() {{
        document.querySelectorAll('.fm-enabled').forEach(cb => {{
          cb.onchange = () => cb.closest('.fm-pair').style.opacity = cb.checked ? '1' : '.45';
        }});
        document.querySelectorAll('.fm-remove').forEach(btn => {{
          btn.onclick = () => {{
    btn.closest('.fm-pair').remove();
    document.querySelectorAll('.fm-pair').forEach((card, idx) => {{
      card.dataset.i = idx;
      const lbl = card.querySelector('.fm-label');
      if (lbl) lbl.textContent = `Pair ${{idx+1}}`;
      card.querySelectorAll('[data-i]').forEach(el => el.dataset.i = idx);
      // Re-namespace radio button names so groups stay correct after renumber
      card.querySelectorAll('.fm-mode').forEach(r => r.name = `fm-mode-${{idx}}`);
    }});
    pairCount = document.querySelectorAll('.fm-pair').length;
    if (!pairCount) document.getElementById('fm-pairs').innerHTML =
      '<p style="color:var(--t3);font-size:.9rem">No pairs configured. Click + Add Pair to get started.</p>';
          }};
        }});
        document.querySelectorAll('.fm-browse').forEach(btn => {{
          btn.onclick = () => openBrowser(parseInt(btn.dataset.i), btn.dataset.field);
        }});
      }}

      document.getElementById('fm-add').onclick = () => {{
        const container = document.getElementById('fm-pairs');
        const placeholder = container.querySelector('p');
        if (placeholder) placeholder.remove();
        const div = document.createElement('div');
        div.innerHTML = pairHtml(pairCount);
        container.appendChild(div.firstElementChild);
        pairCount++;
        rebind();
      }};

      document.getElementById('fm-save').onclick = async () => {{
        const pairs = [];
        document.querySelectorAll('.fm-pair').forEach(card => {{
          const modeEl = card.querySelector('.fm-mode:checked');
          pairs.push({{
    from:    card.querySelector('.fm-from').value.trim(),
    to:      card.querySelector('.fm-to').value.trim(),
    enabled: card.querySelector('.fm-enabled').checked,
    mode:    modeEl ? modeEl.value : 'move',
          }});
        }});
        const errEl = document.getElementById('fm-err');
        const okEl  = document.getElementById('fm-ok');
        errEl.style.display = okEl.style.display = 'none';
        const r = await apicall('POST', '/api/fm/config', {{pairs}});
        if (r.ok) {{ okEl.textContent = 'Saved.'; okEl.style.display = ''; }}
        else {{ errEl.textContent = r.error || 'Save failed.'; errEl.style.display = ''; }}
      }};

      
      // ── Folder browser ──────────────────────────────────────────────────────────
      function openBrowser(pairIdx, field) {{
        const inputEl = document.querySelector(`.fm-${{field}}[data-i="${{pairIdx}}"]`);
        let curPath   = (inputEl ? inputEl.value.trim() : '') || '/Users/myapp';

        if (document.getElementById('fm-bm')) document.getElementById('fm-bm').remove();
        const modal = document.createElement('div');
        modal.id = 'fm-bm';
        modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:9200;display:flex;align-items:center;justify-content:center';
        modal.innerHTML = `<div style="background:#1b2d3a;border:2px solid rgba(94,200,224,.4);border-radius:16px;padding:1.5rem 2rem;width:min(540px,96vw);max-height:75vh;display:flex;flex-direction:column;box-shadow:0 12px 48px rgba(0,0,0,.6)">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem">
    <h4 style="margin:0;color:var(--t1)">Browse folders</h4>
    <button class="btn btn-g btn-sm" id="fm-br-x">✕</button>
          </div>
          <div style="display:flex;gap:.4rem;margin-bottom:.4rem"><button class="btn btn-g btn-sm" id="fm-br-local">&#128449; Mac mini</button><button class="btn btn-g btn-sm" id="fm-br-nas">&#128450; NAS</button></div>
          <div id="fm-br-path" style="font-size:.78rem;color:var(--t2);margin-bottom:.4rem;word-break:break-all"></div>
          <div id="fm-br-list" style="flex:1;overflow-y:auto;min-height:180px;max-height:320px;border:1px solid rgba(94,200,224,.2);border-radius:8px;padding:.4rem"></div>
          <div style="display:flex;gap:.5rem;margin-top:.7rem">
    <button class="btn btn-g btn-sm" id="fm-br-up">← Up</button>
    <button class="btn btn-p btn-sm" id="fm-br-sel">Select ✓</button>
          </div>
        </div>`;
        document.body.appendChild(modal);

        document.getElementById('fm-br-x').onclick   = () => modal.remove();
        document.getElementById('fm-br-local').onclick = () => loadDir('/Users/myapp');
        document.getElementById('fm-br-nas').onclick   = () => loadDir('/Volumes');
        modal.onclick = e => {{ if (e.target === modal) modal.remove(); }};
        document.getElementById('fm-br-sel').onclick = () => {{
          if (inputEl) inputEl.value = curPath;
          modal.remove();
        }};
        document.getElementById('fm-br-up').onclick = () => {{
          const parent = curPath.split('/').slice(0, -1).join('/') || '/';
          if (parent !== curPath) loadDir(parent);
        }};

        async function loadDir(path) {{
          curPath = path;
          document.getElementById('fm-br-path').textContent = path;
          const listEl = document.getElementById('fm-br-list');
          listEl.innerHTML = '<span style="color:var(--t3);font-size:.85rem">Loading…</span>';
          const r = await apicall('GET', '/api/fm/browse?path=' + encodeURIComponent(path));
          if (!r.ok) {{ listEl.innerHTML = `<span style="color:#f87171;font-size:.85rem">${{r.error || 'Error'}}</span>`; return; }}
          if (!r.dirs || !r.dirs.length) {{ listEl.innerHTML = '<span style="color:var(--t3);font-size:.85rem">No subdirectories</span>'; return; }}
          listEl.innerHTML = r.dirs.map(d =>
    `<div class="fm-dir" style="padding:.42rem .5rem;cursor:pointer;border-radius:6px;font-size:.87rem;color:var(--t1)" data-path="${{d.path}}">&#128193; ${{d.name}}</div>`
          ).join('');
          listEl.querySelectorAll('.fm-dir').forEach(el => {{
    el.onmouseover = () => el.style.background = 'rgba(94,200,224,.12)';
    el.onmouseout  = () => el.style.background = '';
    el.onclick     = () => loadDir(el.dataset.path);
          }});
        }}

        loadDir(curPath);
      }}

      rebind();
    }})();
    </script>"""

    return content


def build_moves_content() -> str:
    """Return inner HTML for the File Moves history tab (no _base wrapper)."""
    state   = _read_state()
    history = (state.get("history") or [])[:HISTORY_CAP]
    rows    = ""
    SUCCESS = {"moved", "copied", "synced"}
    for h in history:
        ts   = (h.get("moved_at") or "")[:16].replace("T", " ")
        name = h.get("filename", "—")
        frm  = h.get("from", "—")
        to   = h.get("to",   "—")
        sz   = _fmt_size(h.get("size_bytes", 0))
        st   = h.get("status", "—")
        sc   = "#4ade80" if st in SUCCESS else ("#f87171" if st == "failed" else "var(--t3)")
        rows += (
            f'<tr>'
            f'<td style="font-size:.78rem;color:var(--t2);white-space:nowrap;padding:.5rem .6rem">{ts}</td>'
            f'<td style="font-size:.82rem;padding:.5rem .6rem;max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="{name}">{name}</td>'
            f'<td style="font-size:.74rem;color:var(--t3);padding:.5rem .6rem;max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="{frm}">{frm}</td>'
            f'<td style="font-size:.74rem;color:var(--t3);padding:.5rem .6rem;max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="{to}">{to}</td>'
            f'<td style="font-size:.74rem;color:var(--t3);padding:.5rem .6rem;white-space:nowrap">{sz}</td>'
            f'<td style="font-size:.74rem;color:{sc};padding:.5rem .6rem;white-space:nowrap">{st}</td>'
            f'</tr>'
        )
    if not rows:
        rows = '<tr><td colspan="6" style="padding:.75rem;color:var(--t3);font-size:.85rem">No moves recorded yet</td></tr>'

    content = f"""<div class="card">
      <div class="card-h">File Moves <span style="font-size:.72rem;color:var(--t2)">last {HISTORY_CAP} entries</span></div>
      <div class="tbl-resp">
        <table class="tbl">
          <thead><tr><th>Time</th><th>File</th><th>From</th><th>To</th><th>Size</th><th>Status</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>"""

    return content

def register(app, _base, _check, _is_admin):
    """Register File Mover routes with the FastAPI app."""
    from fastapi import Request
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse


    @app.get("/file-mover", response_class=HTMLResponse)
    async def file_mover_page(request: Request):
        user = _check(request, "file_mover")
        if not user: return RedirectResponse("/login")
        return RedirectResponse("/files?tab=filemover", status_code=302)


    @app.get("/file-moves", response_class=HTMLResponse)
    async def file_moves_page(request: Request):
        user = _check(request, "file_mover")
        if not user: return RedirectResponse("/login")
        return RedirectResponse("/files?tab=filemoves", status_code=302)


    @app.get("/api/fm/config")
    async def fm_config_get(request: Request):
        user = _check(request, "file_mover")
        if not user or user == "forbidden":
            return JSONResponse({"ok": False, "error": "Forbidden"}, status_code=403)
        return JSONResponse({"ok": True, **_read_config()})


    @app.post("/api/fm/config")
    async def fm_config_post(request: Request):
        user = _check(request, "file_mover")
        if not user or user == "forbidden":
            return JSONResponse({"ok": False, "error": "Forbidden"}, status_code=403)
        body      = await request.json()
        cfg       = _read_config()
        new_pairs = body.get("pairs", [])
        for p in new_pairs:
            frm  = (p.get("from") or "").strip()
            to   = (p.get("to")   or "").strip()
            mode = (p.get("mode") or "move").strip()
            if mode not in ("move", "copy", "sync"):
                return JSONResponse({"ok": False, "error": f"Invalid mode: {mode}"})
            if frm and to:
                if os.path.realpath(frm) == os.path.realpath(to):
                    return JSONResponse({"ok": False,
                                        "error": f"From and To cannot be the same path: {frm}"})
                if os.path.realpath(to).startswith(os.path.realpath(frm) + os.sep):
                    return JSONResponse({"ok": False,
                                        "error": f"Destination cannot be inside source: {to}"})
            p["mode"] = mode
        cfg["pairs"] = new_pairs
        _atomic_write(CONFIG_PATH, cfg)
        return JSONResponse({"ok": True})


    @app.get("/api/fm/browse")
    async def fm_browse(request: Request, path: str = "/Volumes"):
        user = _check(request, "file_mover")
        if not user or user == "forbidden":
            return JSONResponse({"ok": False, "error": "Forbidden"}, status_code=403)
        if not _path_allowed(path):
            return JSONResponse({"ok": False, "error": "Path not allowed"}, status_code=400)
        try:
            all_dirs = [{"name": e.name, "path": str(Path(path) / e.name)}
                        for e in os.scandir(path)
                        if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
            if os.path.realpath(path) == os.path.realpath("/Users/myapp"):
                all_dirs = [d for d in all_dirs if d["path"] in ALLOWED_BROWSE_ROOTS]
            dirs = sorted(all_dirs, key=lambda x: x["name"].lower())
            return JSONResponse({"ok": True, "dirs": dirs, "path": path})
        except PermissionError:
            return JSONResponse({"ok": False, "error": "Permission denied"}, status_code=403)
        except Exception as ex:
            return JSONResponse({"ok": False, "error": str(ex)}, status_code=500)


    @app.get("/api/fm/status")
    async def fm_status(request: Request):
        user = _check(request, "file_mover")
        if not user or user == "forbidden":
            return JSONResponse({"ok": False, "error": "Forbidden"}, status_code=403)
        return JSONResponse({"ok": True, **_read_state()})


    @app.post("/api/fm/run")
    async def fm_run(request: Request):
        user = _check(request, "file_mover")
        if not user or user == "forbidden":
            return JSONResponse({"ok": False, "error": "Forbidden"}, status_code=403)
        python = "/opt/homebrew/bin/python3"
        try:
            await asyncio.to_thread(
                subprocess.run,
                [python, MOVER_SCRIPT],
                cwd=str(BASE),
                timeout=120,
            )
            return JSONResponse({"ok": True})
        except subprocess.TimeoutExpired:
            return JSONResponse({"ok": False, "error": "Run timed out after 120s"})
        except Exception as ex:
            return JSONResponse({"ok": False, "error": str(ex)})
