#!/usr/bin/env python3
"""
webadmin2/system.py — System tab: emergency Kill All / Restart All

Registered from app.py:
    import system as _system
    _system.register(app, check=_check, user_access=_user_access, base=_base, is_admin=_is_admin)

Routes:
    GET  /system                      — System tab page (Admin only)
    POST /api/system/emergency_stop   — launchctl unload in stop order
    POST /api/system/emergency_restart — launchctl load in reverse order

Excluded always: com.myapp.v2.webadmin2, com.myapp.v2.backup.daily, com.myapp.v2.backup.weekly
Silently skipped if not loaded: com.myapp.v2.broadcast.f1 (smart plist, absent between weekends)
"""

import asyncio
import subprocess
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse


_PLIST_DIR = Path("/Users/myapp/Library/LaunchAgents")
_PROJECT_ROOT    = Path(__file__).resolve().parent.parent
_BACKUP_SCRIPT   = _PROJECT_ROOT / "watchdog" / "backup_scripts.py"
_HOMEBREW_PYTHON = "/opt/homebrew/bin/python3"

_STOP_ORDER = [
    "com.myapp.v2.queuedrain",
    "com.myapp.v2.imessagebot",
    "com.myapp.v2.eventreminders",
    "com.myapp.v2.morningreport",
    "com.myapp.v2.broadcast.morning",
    "com.myapp.v2.broadcast.weekly",
    "com.myapp.v2.broadcast.f1",
    "com.myapp.v2.sportsdispatcher",
    "com.myapp.v2.calendarwriter",
    "com.myapp.v2.collector.f1",
    "com.myapp.v2.collector.familyevents.sync",
    "com.myapp.v2.collector.grantpersonalcal",
    "com.myapp.v2.collector.grantworkcal",
    "com.myapp.v2.collector.nas.evening",
    "com.myapp.v2.collector.nas.hourly",
    "com.myapp.v2.collector.photos",
    "com.myapp.v2.collector.adult2cal",
    "com.myapp.v2.collector.rugby",
    "com.myapp.v2.collector.school",
    "com.myapp.v2.collector.tesco",
    "com.myapp.v2.collector.train.listen",
    "com.myapp.v2.collector.train.midnight",
    "com.myapp.v2.collector.train",
    "com.myapp.v2.putiocollector",
    "com.myapp.v2.spondcollector",
    "com.myapp.v2.watchdog",
    "com.myapp.v2.logaggregator",
    "com.myapp.v2.requestanalytics",
]

_RESTART_ORDER = list(reversed(_STOP_ORDER))


def _run_launchctl(action: str, label: str) -> dict:
    """Run launchctl load/unload for one plist.
    Non-zero return code = plist not currently loaded — silently skipped, not an error.
    """
    plist = str(_PLIST_DIR / f"{label}.plist")
    try:
        result = subprocess.run(
            ["launchctl", action, plist],
            capture_output=True,
            text=True,
            timeout=10,
        )
        ok = result.returncode == 0
        return {
            "label": label,
            "ok": ok,
            "skipped": not ok,
            "error": result.stderr.strip() if (not ok and result.stderr.strip()) else "",
        }
    except Exception as ex:
        return {"label": label, "ok": False, "skipped": False, "error": str(ex)[:80]}


def _do_stop() -> list:
    return [_run_launchctl("unload", label) for label in _STOP_ORDER]


def _do_restart() -> list:
    return [_run_launchctl("load", label) for label in _RESTART_ORDER]


def _system_page(base, user) -> str:
    content = """
<div class="card"><div class="card-b">
  <p style="font-size:.82rem;color:var(--t2);margin-bottom:.75rem;line-height:1.6">
    Emergency controls for all MYAPP services.<br>
    <strong style="color:var(--text)">webadmin2 and backup scripts are never affected.</strong>
    broadcast.f1 is skipped automatically when there is no race weekend.
  </p>
  <div style="display:flex;gap:1rem;flex-wrap:wrap;margin-bottom:1.25rem">
    <button id="btn-kill"
      style="background:rgba(239,68,68,.15);color:#ef4444;border:1px solid rgba(239,68,68,.4);
             font-size:1rem;font-weight:700;padding:.85rem 2.25rem;border-radius:10px;
             cursor:pointer;transition:all .15s;min-width:180px"
      onmouseover="this.style.background='rgba(239,68,68,.25)'"
      onmouseout="this.style.background='rgba(239,68,68,.15)'"
      onclick="confirmKill()">
      🛑 Kill All
    </button>
    <button id="btn-restart"
      style="background:rgba(34,197,94,.15);color:#22c55e;border:1px solid rgba(34,197,94,.4);
             font-size:1rem;font-weight:700;padding:.85rem 2.25rem;border-radius:10px;
             cursor:pointer;transition:all .15s;min-width:180px"
      onmouseover="this.style.background='rgba(34,197,94,.25)'"
      onmouseout="this.style.background='rgba(34,197,94,.15)'"
      onclick="doRestart()">
      ✅ Restart All
    </button>
  </div>
  <div id="sys-out"></div>
</div></div>

<div class="card" style="margin-top:1rem"><div class="card-b">
  <p style="font-size:.82rem;color:var(--t2);margin-bottom:.75rem;line-height:1.6">
    Force-run the daily NAS backup now.<br>
    Use after a timeout failure when the volume is confirmed mounted.
  </p>
  <div style="display:flex;gap:1rem;flex-wrap:wrap;margin-bottom:1.25rem">
    <button id="btn-backup"
      style="background:rgba(234,179,8,.15);color:#eab308;border:1px solid rgba(234,179,8,.4);
             font-size:1rem;font-weight:700;padding:.85rem 2.25rem;border-radius:10px;
             cursor:pointer;transition:all .15s;min-width:220px"
      onmouseover="this.style.background='rgba(234,179,8,.25)'"
      onmouseout="this.style.background='rgba(234,179,8,.15)'"
      onclick="doBackup()">
      🗄️ Force Run Backup
    </button>
  </div>
  <div id="backup-out"></div>
</div></div>

<!-- Kill confirm modal -->
<div id="kill-modal"
     style="display:none;position:fixed;inset:0;background:rgba(0,0,0,.78);
            z-index:9000;align-items:center;justify-content:center">
  <div style="background:#1a1c22;border:1px solid rgba(239,68,68,.45);border-radius:14px;
              padding:2rem;max-width:420px;width:90%;
              box-shadow:0 24px 64px rgba(0,0,0,.65)">
    <div style="font-size:1.6rem;margin-bottom:.5rem">🛑</div>
    <div style="font-size:1.05rem;font-weight:700;color:#ef4444;margin-bottom:.75rem">
      Kill All Services?
    </div>
    <p style="font-size:.82rem;color:#9ca3af;margin-bottom:1.5rem;line-height:1.65">
      This will unload every service except webadmin2 and backups.<br>
      <strong style="color:#e2e4e9">No messages will be sent or queued.
      No data will be collected.</strong><br>
      Use <em>Restart All</em> to bring everything back.
    </p>
    <div style="display:flex;gap:.75rem;justify-content:flex-end">
      <button onclick="closeModal()"
        style="background:transparent;color:#9ca3af;border:1px solid rgba(255,255,255,.1);
               border-radius:7px;padding:.45rem 1rem;font-size:.82rem;cursor:pointer">
        Cancel
      </button>
      <button onclick="doKill()"
        style="background:rgba(239,68,68,.2);color:#ef4444;
               border:1px solid rgba(239,68,68,.45);border-radius:7px;
               padding:.45rem 1.25rem;font-size:.82rem;font-weight:700;cursor:pointer">
        Yes, Kill All
      </button>
    </div>
  </div>
</div>
"""

    scripts = """<script>
function confirmKill(){
  document.getElementById('kill-modal').style.display='flex';
}
function closeModal(){
  document.getElementById('kill-modal').style.display='none';
}
async function doKill(){
  closeModal();
  var btn=document.getElementById('btn-kill');
  btn.disabled=true; btn.textContent='Killing...'; btn.style.opacity='.6';
  document.getElementById('sys-out').innerHTML='<div style="font-size:.8rem;color:#9ca3af">Stopping services\u2026</div>';
  try{
    var r=await api('/api/system/emergency_stop',{});
    renderResults(r.results,'Kill');
  }catch(e){
    document.getElementById('sys-out').innerHTML='<div style="color:#f87171;font-size:.8rem">Request failed: '+e+'</div>';
  }
  btn.disabled=false; btn.textContent='🛑 Kill All'; btn.style.opacity='1';
}
async function doRestart(){
  var btn=document.getElementById('btn-restart');
  btn.disabled=true; btn.textContent='Restarting...'; btn.style.opacity='.6';
  document.getElementById('sys-out').innerHTML='<div style="font-size:.8rem;color:#9ca3af">Restarting services\u2026</div>';
  try{
    var r=await api('/api/system/emergency_restart',{});
    renderResults(r.results,'Restart');
  }catch(e){
    document.getElementById('sys-out').innerHTML='<div style="color:#f87171;font-size:.8rem">Request failed: '+e+'</div>';
  }
  btn.disabled=false; btn.textContent='\u2705 Restart All'; btn.style.opacity='1';
}
function renderResults(results,action){
  if(!results||!results.length){
    document.getElementById('sys-out').innerHTML='<div style="color:#f87171;font-size:.8rem">No results returned.</div>';
    return;
  }
  var done=results.filter(function(r){return r.ok}).length;
  var skipped=results.filter(function(r){return r.skipped}).length;
  var failed=results.filter(function(r){return !r.ok&&!r.skipped}).length;
  var html='<div style="font-size:.8rem;font-weight:700;margin-bottom:.6rem;color:#e2e4e9">'
    +action+' complete \u2014 '+done+' done, '+skipped+' skipped, '+failed+' failed</div>';
  html+='<div style="display:flex;flex-direction:column;gap:.18rem">';
  results.forEach(function(r){
    var col=r.ok?'#4ade80':r.skipped?'#6b7280':'#f87171';
    var icon=r.ok?'\u2713':r.skipped?'\u2013':'\u2717';
    var label=r.label.replace('com.myapp.v2.','');
    html+='<div style="display:flex;align-items:center;gap:.5rem;font-size:.75rem;color:'+col+'">'
      +'<span style="width:.9rem;text-align:center;flex-shrink:0">'+icon+'</span>'
      +'<span>'+label+'</span>'
      +(r.error?'<span style="color:#f87171;font-size:.68rem;margin-left:.25rem">'+r.error+'</span>':'')
      +'</div>';
  });
  html+='</div>';
  document.getElementById('sys-out').innerHTML=html;
}
async function doBackup(){
  var btn=document.getElementById('btn-backup');
  var out=document.getElementById('backup-out');
  btn.disabled=true; btn.textContent='Starting...'; btn.style.opacity='.6';
  out.innerHTML='<div style="font-size:.8rem;color:#9ca3af">Spawning backup…</div>';
  try{
    var r=await api('/api/system/backup_force_run',{});
    if(r.ok){
      out.innerHTML='<div style="color:#4ade80;font-size:.8rem">✓ '+r.message+'</div>';
    } else {
      out.innerHTML='<div style="color:#f87171;font-size:.8rem">✗ '+(r.error||'Unknown error')+'</div>';
    }
  }catch(e){
    out.innerHTML='<div style="color:#f87171;font-size:.8rem">Request failed: '+e+'</div>';
  }
  btn.disabled=false; btn.textContent='🗄️ Force Run Backup'; btn.style.opacity='1';
}
document.getElementById('kill-modal').addEventListener('click',function(e){
  if(e.target===this) closeModal();
});
</script>"""
    return base("System", "system", content, user, scripts)


def register(app, check, user_access, base, is_admin):

    @app.get("/system", response_class=HTMLResponse)
    async def system_page(request: Request):
        user = check(request, "system")
        if not user:
            return RedirectResponse("/login")
        if user == "forbidden":
            return HTMLResponse("<h3>Access denied</h3>", 403)
        if not is_admin(user):
            return HTMLResponse("<h3>Access denied</h3>", 403)
        return HTMLResponse(_system_page(base, user))

    @app.post("/api/system/emergency_stop")
    async def api_emergency_stop(request: Request):
        user = check(request, "system")
        if not is_admin(user):
            return JSONResponse({"ok": False, "error": "Access denied"}, 403)
        results = await asyncio.get_running_loop().run_in_executor(None, _do_stop)
        return JSONResponse({"ok": True, "results": results})

    @app.post("/api/system/emergency_restart")
    async def api_emergency_restart(request: Request):
        user = check(request, "system")
        if not is_admin(user):
            return JSONResponse({"ok": False, "error": "Access denied"}, 403)
        results = await asyncio.get_running_loop().run_in_executor(None, _do_restart)
        return JSONResponse({"ok": True, "results": results})

    @app.post("/api/system/backup_force_run")
    async def api_backup_force_run(request: Request):
        user = check(request, "system")
        if not is_admin(user):
            return JSONResponse({"ok": False, "error": "Access denied"}, 403)
        try:
            subprocess.Popen(
                [_HOMEBREW_PYTHON, str(_BACKUP_SCRIPT), "--mode", "daily"],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return JSONResponse({"ok": True, "message": "Backup started — check logs/errors.log for result."})
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)[:120]}, 500)
