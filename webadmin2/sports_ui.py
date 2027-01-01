"""
MYAPP-SVR v2 — Sports console page
webadmin2/sports_ui.py

"""

SKELETON = """
<div class="sp-header">
  <div class="tabs" id="sp-tabs">
    <div class="tab active" data-tab="f1">🏎️ F1 Season</div>
    <div class="tab" data-tab="subs">🔔 Subscribers</div>
    <div class="tab" data-tab="broadcasts">📢 Broadcasts</div>
    <div class="tab" data-tab="morning">☀️ Morning Report</div>
    <div class="tab" data-tab="log">📋 Dispatch Log</div>
  </div>
</div>
<div id="sp-body"><div class="card"><div class="card-b" style="color:var(--t2)">Loading...</div></div></div>
"""

SCRIPT = r"""
<style>
.sp-header{background:linear-gradient(135deg,rgba(34,89,107,.92),rgba(18,52,72,.88));border:1px solid rgba(94,200,224,.28);border-radius:14px;padding:.35rem 1rem 0;margin-bottom:.9rem;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);box-shadow:0 6px 24px rgba(0,0,0,.35)}
.sp-header .tabs{border-bottom:none;margin-bottom:0}
.sp-header .tab{color:rgba(255,255,255,.72)}
.sp-header .tab:hover,.sp-header .tab.active{color:#fff}
.sp-tbl{width:100%;border-collapse:collapse;font-size:.8rem}
.sp-tbl th{background:rgb(35,90,103);color:#fff;font-weight:600;font-size:.72rem;text-transform:uppercase;letter-spacing:.04em;padding:.55rem .7rem;text-align:left}
.sp-tbl td{padding:.55rem .7rem;border-bottom:1px solid var(--cb);vertical-align:middle}
.sp-tbl tr:hover td{background:rgba(255,255,255,.03)}
.sp-bdg{display:inline-block;padding:.18rem .55rem;border-radius:20px;font-size:.68rem;font-weight:600;white-space:nowrap}
.sp-upcoming{background:rgba(74,124,247,.18);color:#9db8fa}
.sp-weekend{background:rgba(245,158,11,.18);color:#fbbf24}
.sp-result{background:rgba(52,211,153,.18);color:#6ee7b7}
.sp-completed{background:rgba(156,163,175,.18);color:#d1d5db}
.sp-chip{display:inline-flex;align-items:center;gap:.3rem;padding:.22rem .65rem;border-radius:20px;font-size:.75rem;font-weight:500;margin:.2rem;cursor:pointer;border:none;transition:opacity .15s}
.sp-chip.subscribed{background:rgba(52,211,153,.25);color:#6ee7b7;border:1px solid rgba(52,211,153,.4)}
.sp-chip.eligible{background:rgba(255,255,255,.08);color:var(--t2);border:1px solid var(--cb)}
.sp-chip.ineligible{background:transparent;color:var(--t3);border:1px dashed var(--cb);cursor:default;opacity:.5}
.sp-chip.subscribed:hover{opacity:.75}
.sp-chip.eligible:hover{background:rgba(74,124,247,.2);color:#9db8fa}
.sp-card{background:var(--card-bg);border:1px solid var(--cb);border-radius:12px;padding:1rem 1.1rem;margin-bottom:.75rem;backdrop-filter:blur(16px)}
.sp-card h4{margin:0 0 .3rem;font-size:.88rem;font-weight:600}
.sp-card .sp-desc{font-size:.75rem;color:var(--t2);margin-bottom:.6rem}
.sp-card .sp-meta{font-size:.7rem;color:var(--t3);margin-bottom:.5rem}
.sp-card .sp-code{font-family:monospace;font-size:.72rem;color:var(--acc);margin-top:.4rem}
.sp-inline{display:flex;gap:.4rem;align-items:center;flex-wrap:wrap}
.sp-in{background:rgba(255,255,255,.06);border:1px solid var(--cb);border-radius:8px;color:var(--text);font-size:.78rem;padding:.35rem .55rem;outline:none;min-width:140px}
.sp-in:focus{border-color:var(--acc)}
.sp-section-h{font-size:.8rem;font-weight:600;color:var(--t2);text-transform:uppercase;letter-spacing:.05em;margin:.6rem 0 .3rem}
.sp-mode{display:inline-flex;gap:.4rem;align-items:center;font-size:.78rem;color:var(--t2)}
.sp-mode select{background:rgba(255,255,255,.06);border:1px solid var(--cb);border-radius:6px;color:var(--text);font-size:.75rem;padding:.25rem .5rem;outline:none}
</style>
<script>
var D=null, spTab='f1';

function spInit(){
  api('/api/sports/bootstrap',{}).then(function(r){
    if(!r||!r.ok){$('#sp-body').innerHTML='<div class="card"><div class="card-b" style="color:var(--err)">'+esc(r&&r.error||'Could not load')+'</div></div>';return}
    D=r;
    document.querySelectorAll('#sp-tabs .tab').forEach(function(el){
      el.onclick=function(){spTab=el.getAttribute('data-tab');
        document.querySelectorAll('#sp-tabs .tab').forEach(function(x){x.classList.toggle('active',x===el)});
        spRender();};
    });
    spRender();
  });
}

function spRender(){
  if(!D) return;
  if(spTab==='f1')              $('#sp-body').innerHTML=renderF1();
  else if(spTab==='subs')        $('#sp-body').innerHTML=renderSubs();
  else if(spTab==='broadcasts')  $('#sp-body').innerHTML=renderBroadcasts();
  else if(spTab==='morning')     $('#sp-body').innerHTML=renderMorningReport();
  else if(spTab==='log')         $('#sp-body').innerHTML=renderDispatchLog();
  bindAll();
}

/* ── helpers ─────────────────────────────────────────────── */
function esc(s){return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
function $(sel){return document.querySelector(sel)}
function $$(sel){return document.querySelectorAll(sel)}
function statusBdg(s){
  var cls={upcoming:'sp-upcoming',race_weekend:'sp-weekend',completed:'sp-result',pushed:'sp-pushed'}[s]||'sp-completed';
  return '<span class="sp-bdg '+cls+'">'+esc(s)+'</span>';
}
function broadcastCell(obj,key,field){
  var val=(obj.broadcast&&obj.broadcast[field])||'';
  return esc(val||'Sky Sports F1');
}

function toggleRaceDetail(round){
  var el=document.getElementById('rd-'+round);
  if(!el) return;
  el.style.display=el.style.display==='table-row'?'none':'table-row';
}

/* ── F1 schedule tab ─────────────────────────────────────── */
function renderF1(){
  var h='<div class="card"><div class="card-b">';
  var f1=D.f1||{};
  var schedule=(f1.schedule||[]).filter(function(r){return r.status!=='completed'||new Date(r.race_date)>new Date(Date.now()-7*86400000)});
  if(!schedule.length){h+='<p style="color:var(--t2);font-size:.82rem">No F1 data yet. The collector will populate this once it has run.</p></div></div>';return h;}
  h+='<div style="overflow-x:auto"><table class="sp-tbl">';
  h+='<thead><tr><th>Rnd</th><th>Race</th><th>Race date</th><th>Race BST</th><th>Channel</th><th>Status</th>';
  h+='</tr></thead><tbody>';
  schedule.forEach(function(r){
    var key='f1_'+r.round;
    var raceSess=r.sessions&&r.sessions.race||{};
    var raceTime=raceSess.time_bst||'';
    h+='<tr>';
    h+='<td style="color:var(--t3)">'+r.round+'</td>';
    var hasEpg=(r.epg_sessions&&r.epg_sessions.length>0);
    var isCompleted=(r.status==='completed');
    var rndRes=(D.f1.results||{})[String(r.round)]||{};
    var raceTop3=((rndRes.sessions||{})['Race']||{}).entries||[];
    var sprintTop3=((rndRes.sessions||{})['Sprint']||{}).entries||[];
    var hasPodium=isCompleted&&raceTop3.length>0;
    var hasDetail=hasPodium||hasEpg;
    var epgArrow=hasDetail?' <span style="font-size:.6rem;color:var(--t3)">&#9660;</span>':'';
    var epgClick=hasDetail?' onclick="toggleRaceDetail('+r.round+')"':'';
    h+='<td style="font-weight:600'+(hasDetail?';cursor:pointer':'')+'"'+epgClick+'>'+esc(r.name)+epgArrow+'</td>';
    h+='<td>'+esc(r.race_date||'')+'</td>';
    h+='<td>'+esc(raceTime)+'</td>';
    h+='<td>'+broadcastCell(r,key,'channel_primary')+'</td>';
    h+='<td>'+statusBdg(r.status)+'</td>';
    h+='</tr>';
    if(hasDetail){
      var nCols=6;
      h+='<tr id="rd-'+r.round+'" style="display:none"><td colspan="'+nCols+'" style="padding:0">';
      h+='<div style="padding:.5rem .75rem .6rem;background:var(--bg);border-top:1px solid var(--cb)">';
      if(hasPodium){
        function podSection(entries,label){
          var medals=["🥇","🥈","🥉"];
          var ph='<div style="margin-bottom:.5rem">';
          ph+='<div style="font-size:.7rem;font-weight:600;color:var(--t3);text-transform:uppercase;margin-bottom:.25rem">'+label+'</div>';
          ph+='<div style="display:flex;flex-wrap:wrap;gap:.35rem">';
          entries.slice(0,3).forEach(function(e,i){
            var col=e.team_colour?"#"+e.team_colour:"var(--t2)";
            ph+='<div style="font-size:.75rem;background:var(--card);border:1px solid var(--cb);border-left:3px solid '+col+';border-radius:4px;padding:.3rem .6rem;min-width:150px">';
            ph+='<div style="font-weight:600;color:var(--t1)">'+medals[i]+' '+esc(e.name)+'</div>';
            ph+='<div style="color:var(--t2);font-size:.7rem">'+esc(e.team)+'</div>';
            if(e.gap)ph+='<div style="color:var(--t3);font-size:.66rem">'+esc(e.gap)+'</div>';
            ph+='</div>';
          });
          ph+='</div></div>';
          return ph;
        }
        if(sprintTop3.length>0)h+=podSection(sprintTop3,"Sprint");
        h+=podSection(raceTop3,"Race");
      } else {
        h+='<div style="display:flex;flex-wrap:wrap;gap:.35rem">';
        (r.epg_sessions||[]).forEach(function(s){
          var sd=s.date?new Date(s.date+'T00:00:00'):null;
          var dayStr=sd?sd.toLocaleDateString('en-GB',{weekday:'short',day:'numeric',month:'short'}):'' ;
          h+='<div style="font-size:.75rem;background:var(--card);border:1px solid var(--cb);border-radius:4px;padding:.3rem .6rem;min-width:120px">';
          h+='<div style="font-weight:600;color:var(--t1)">'+esc(s.label)+'</div>';
          if(dayStr)h+='<div style="color:var(--t3);font-size:.66rem">'+dayStr+'</div>';
          h+='<div style="color:var(--t2)">'+esc(s.start_bst)+'–'+esc(s.end_bst)+' BST</div>';
          h+='<div style="color:var(--t3);font-size:.66rem">'+s.duration_min+'m</div>';
          h+='</div>';
        });
        h+='</div>';
      }
      h+='</div></td></tr>';
    }
  });
  h+='</tbody></table></div>';
  // Standings
  var st=f1.standings;
  if(st&&st.drivers&&st.drivers.length){
    h+='<div style="margin-top:1rem"><div class="sp-section-h">Current Standings</div>';
    h+='<div style="font-size:.8rem;color:var(--t2)">';
    st.drivers.slice(0,5).forEach(function(d,i){h+=(i+1)+'. '+esc(d.driver)+' ('+esc(d.team)+') — '+d.points+' pts<br>';});
    h+='</div></div>';
  }
  h+='</div></div>';
  return h;
}


/* ── Broadcasts tab ─────────────────────────────────────── */
function renderBroadcasts(){
  fetch('/broadcasts?fragment=1')
    .then(function(r){return r.text();})
    .then(function(h){$('#sp-body').innerHTML=h;})
    .catch(function(){$('#sp-body').innerHTML='<p style="color:var(--red);font-size:.82rem">Failed to load Broadcasts</p>';});
  return '<p style="font-size:.82rem;color:var(--t2)">Loading…</p>';
}

/* ── Morning Report tab ─────────────────────────────────── */
function renderMorningReport(){
  fetch('/morning-report?fragment=1')
    .then(function(r){return r.text();})
    .then(function(h){$('#sp-body').innerHTML=h;})
    .catch(function(){$('#sp-body').innerHTML='<p style="color:var(--red);font-size:.82rem">Failed to load Morning Report</p>';});
  return '<p style="font-size:.82rem;color:var(--t2)">Loading…</p>';
}

/* ── Dispatch log tab ───────────────────────────────── */

function renderDispatchLog(){
  var items=D.dispatch_log||[];
  var mrLast=D.morning_report_last||'';
  if(!items.length && !mrLast)
    return '<div class="card"><div class="card-b" style="color:var(--t2)">No dispatches in the last 7 days.</div></div>';
  var h='';
  // Morning report row (last send within 7-day window)
  if(mrLast){
    h+='<div class="card" style="margin-bottom:.45rem"><div class="card-b">';
    h+='<div style="display:flex;align-items:center;gap:.6rem;flex-wrap:wrap">';
    h+='<span style="font-weight:600;font-size:.85rem">☀️ Morning Report</span>';
    h+='<span style="font-size:.68rem;background:rgba(74,124,247,.18);color:#9db8fa;padding:.18rem .55rem;border-radius:20px">email</span>';
    h+='</div>';
    h+='<div style="font-size:.72rem;color:var(--t2);margin-top:.3rem">'+esc(mrLast.replace('T',' ').slice(0,16))+' · email · 1 recipient</div>';
    h+='</div></div>';
  }
  // Sports dispatches (subscriptions + broadcasts via sports ledger)
  if(items.length){
    h+='<div style="font-size:.72rem;color:var(--t3);margin-bottom:.5rem">'+items.length+' sports dispatch'+(items.length===1?'':'es')+' · last 7 days</div>';
    items.forEach(function(item){
      h+='<div class="card" style="margin-bottom:.45rem"><div class="card-b">';
      h+='<div style="font-weight:600;font-size:.85rem">'+esc(String(item.key||'').replace(/_/g,' '))+'</div>';
      h+='<div style="font-size:.72rem;color:var(--t2);margin-top:.25rem">'+esc(item.sent_at||'')+' · '+esc(item.mode)+' · '+esc(String(item.recipients))+' recipient(s) · fmt '+esc(String(item.format_id))+'</div>';
      if(item.message_preview) h+='<div style="font-size:.72rem;color:var(--t3);white-space:pre-wrap;margin-top:.3rem">'+esc(item.message_preview)+'…</div>';
      h+='</div></div>';
    });
  }
  return h;
}

/* ── Subscribers tab ─────────────────────────────────────── */
var subFilter='active', subExpanded={};

function renderSubs(){
  var h='';
  var subs=D.subscriptions||[];

  // ── Dispatcher mode (Admin only) ──────────────────────────
  if(D.me.is_admin){
    var mode=D.dispatch_mode||'dry-run';
    var modeColour={'dry-run':'color:#fbbf24','live':'color:#6ee7b7','off':'color:var(--t3)'}[mode]||'';
    var modeHint={'dry-run':'Triggers evaluating — nothing sent','live':'Live — messages sending','off':'All messages suppressed'}[mode]||'';
    h+='<div class="card" style="margin-bottom:.9rem"><div class="card-b" style="display:flex;align-items:center;gap:1rem;flex-wrap:wrap">';
    h+='<span style="font-weight:600;font-size:.82rem">Dispatcher</span>';
    h+='<select id="sp-mode-sel" onchange="saveMode(this.value)" style="background:rgba(255,255,255,.06);border:1px solid var(--cb);border-radius:6px;color:var(--text);font-size:.78rem;padding:.28rem .55rem;outline:none">';
    ['dry-run','live','off'].forEach(function(m){h+='<option value="'+m+'"'+(mode===m?' selected':'')+'>'+m+'</option>';});
    h+='</select>';
    h+='<span style="font-size:.75rem;'+modeColour+'">'+esc(modeHint)+'</span>';
    h+='</div></div>';
  }

  // ── Filter bar ────────────────────────────────────────────
  h+='<div style="display:flex;align-items:center;gap:.6rem;margin-bottom:.9rem">';
  h+='<select onchange="subFilter=this.value;spRender()" style="background:rgba(255,255,255,.06);border:1px solid var(--cb);border-radius:8px;color:var(--text);font-size:.8rem;padding:.35rem .65rem;outline:none">';
  [{v:'active',l:'Active'},{v:'inactive',l:'Inactive'},{v:'all',l:'All subscriptions'}].forEach(function(o){
    h+='<option value="'+o.v+'"'+(subFilter===o.v?' selected':'')+'>'+o.l+'</option>';
  });
  h+='</select>';
  var total=subs.length, shown=subs.filter(function(s){return subFilter==='all'||((subFilter==='active')===s.active);}).length;
  h+='<span style="font-size:.75rem;color:var(--t3)">'+shown+' of '+total+'</span>';
  h+='</div>';

  // ── Subscription list ──────────────────────────────────────
  var sports=['f1'];
  var sportLabels={'f1':'🏎️ F1'};
  sports.forEach(function(sport){
    var sportSubs=subs.filter(function(s){
      if(s.sport!==sport) return false;
      if(subFilter==='active') return s.active;
      if(subFilter==='inactive') return !s.active;
      return true;
    });
    if(!sportSubs.length) return;
    h+='<div style="font-size:.72rem;font-weight:700;color:var(--t2);text-transform:uppercase;letter-spacing:.07em;margin:.8rem 0 .4rem;padding-bottom:.3rem;border-bottom:1px solid var(--cb)">'+esc(sportLabels[sport]||sport)+'</div>';
    sportSubs.forEach(function(sub){
      var open=!!subExpanded[sub.id];
      var subCount=(sub.contacts||[]).filter(function(c){return c.subscribed;}).length;
      var eligCount=(sub.contacts||[]).filter(function(c){return c.eligible;}).length;
      // ── Row ──
      h+='<div style="border:1px solid var(--cb);border-radius:10px;margin-bottom:.45rem;overflow:hidden">';
      // Collapsed header — always visible
      h+='<div onclick="subExpanded[\''+sub.id+'\']=!subExpanded[\''+sub.id+'\'];spRender()" style="display:flex;align-items:center;gap:.7rem;padding:.65rem .85rem;cursor:pointer;background:var(--card)">';
      h+='<span style="font-size:.75rem;color:var(--t3)">'+( open?'▲':'▼')+'</span>';
      h+='<div style="flex:1;min-width:0">';
      h+='<div style="font-weight:600;font-size:.85rem">'+esc(sub.name)+'</div>';
      if(!open) h+='<div style="font-size:.72rem;color:var(--t2);margin-top:.1rem">'+esc(sub.description)+'</div>';
      h+='</div>';
      // Badges
      if(!sub.active) h+='<span style="font-size:.68rem;padding:.15rem .45rem;border-radius:20px;background:rgba(156,163,175,.15);color:var(--t3)">inactive</span>';
      h+='<span style="font-size:.72rem;color:var(--t2);white-space:nowrap">'+subCount+' / '+eligCount+' subscribed</span>';
      if(sub.next_event) h+='<span style="font-size:.7rem;color:var(--t3);white-space:nowrap;max-width:180px;overflow:hidden;text-overflow:ellipsis">'+esc(sub.next_event)+'</span>';
      h+='<span style="font-family:monospace;font-size:.7rem;color:var(--acc);white-space:nowrap">s'+sub.subscribe_code+'</span>';
      h+='</div>';
      // ── Expanded detail ──
      if(open){
        h+='<div style="padding:.75rem .85rem;border-top:1px solid rgba(94,200,224,.28);background:linear-gradient(135deg,rgba(34,89,107,.92),rgba(18,52,72,.88))">';
        h+='<div style="font-size:.78rem;color:rgba(255,255,255,.88);margin-bottom:.6rem">'+esc(sub.description)+'</div>';
        // Meta row
        h+='<div style="display:flex;gap:1.2rem;flex-wrap:wrap;font-size:.72rem;color:rgba(255,255,255,.62);margin-bottom:.7rem">';
        if(sub.next_event) h+='<span>⏳ Next: '+esc(sub.next_event)+'</span>';
        if(sub.last_sent)  h+='<span>✓ Last sent: '+esc(sub.last_sent)+'</span>';
        h+='<span style="font-family:monospace;color:var(--acc)">s'+sub.subscribe_code+' &nbsp;/&nbsp; u'+sub.unsubscribe_code+'</span>';
        h+='</div>';
        // Contact chips
        h+='<div style="display:flex;flex-wrap:wrap;gap:.3rem">';
        (sub.contacts||[]).forEach(function(c){
          var myTurn=D.me.is_admin||(D.me.identity&&c.identity===D.me.identity);
          if(!c.eligible){
            h+='<span class="sp-chip ineligible" title="Not eligible">'+esc(c.name)+'</span>';
          } else if(c.subscribed){
            if(myTurn)
              h+='<button class="sp-chip subscribed" title="Subscribed — click to remove" onclick="event.stopPropagation();toggleChip(\''+esc(sub.id)+'\',\''+esc(c.identity)+'\','+sub.subscribe_code+',false)">'+esc(c.name)+' ✓</button>';
            else
              h+='<span class="sp-chip subscribed">'+esc(c.name)+' ✓</span>';
          } else {
            if(myTurn)
              h+='<button class="sp-chip eligible" title="Click to subscribe" onclick="event.stopPropagation();toggleChip(\''+esc(sub.id)+'\',\''+esc(c.identity)+'\','+sub.subscribe_code+',true)">'+esc(c.name)+'</button>';
            else
              h+='<span class="sp-chip eligible">'+esc(c.name)+'</span>';
          }
        });
        h+='</div>';
        h+='</div>';
      }
      h+='</div>';
    });
  });
  return h||'<div class="card"><div class="card-b" style="color:var(--t2)">No subscriptions defined.</div></div>';
}


/* ── Actions ─────────────────────────────────────────────── */
function bindAll(){
}


function toggleChip(subId,identity,code,subscribe){
  api('/api/sports/subscription/toggle',{sub_id:subId,identity:identity,code:code,subscribe:subscribe}).then(function(r){
    toast(r.ok?(subscribe?'Subscribed':'Unsubscribed'):'Error: '+(r.error||'?'),r.ok);
    if(r.ok){api('/api/sports/bootstrap',{}).then(function(r2){if(r2&&r2.ok){D=r2;spRender();}});}
  });
}

function saveMode(mode){
  api('/api/sports/settings',{dispatch_mode:mode}).then(function(r){
    toast(r.ok?'Mode set to '+mode:'Error',r.ok);
    if(r.ok) D.dispatch_mode=mode;
  });
}


spInit();
</script>
"""


def register(app, _base, _check, _user_access, _load_contacts, _save_contacts, _is_admin):
    """
    Register the /sports routes and API endpoints with the FastAPI app.
    Called from app.py after importing this module.
    """
    import os, sys
    from pathlib import Path
    from fastapi import Request
    from fastapi.responses import HTMLResponse, JSONResponse

    BASE = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(BASE))
    import shared.sports_store as ss


    @app.get("/sports", response_class=HTMLResponse)
    async def sports_page(request: Request):
        user = _check(request, "sports")
        if not user:         return HTMLResponse("", 302, headers={"Location": "/login"})
        if user == "forbidden": return HTMLResponse("<h3>Access denied</h3>", 403)
        content = SKELETON
        scripts = SCRIPT
        return HTMLResponse(_base("Subscriptions", "sports", content, user, scripts))

    @app.get("/subscriptions", response_class=HTMLResponse)
    async def subscriptions_redirect(request: Request):
        return HTMLResponse("", 302, headers={"Location": "/sports"})


    @app.post("/api/sports/bootstrap")
    async def api_sports_bootstrap(request: Request):
        user = _check(request, "sports")
        if not user or user == "forbidden":
            return JSONResponse({"ok": False, "error": "Access denied"}, 403)

        reg       = ss.load_registry()
        f1_state  = ss.load_f1()
        f1_results = ss.load_f1_results()
        contacts  = ss.load_contacts()
        is_admin  = _is_admin(user)
        user_identity = None
        if isinstance(user, dict):
            user_identity = ss.primary_identity(user) or user.get("username", "")

        subs_out = []
        for sub_def in reg.get("subscriptions", []):
            chips = ss.contact_chips(sub_def, contacts)
            sent_items = ss.recent_sent(90)
            fids = sub_def.get("format_ids", {}).values()
            last_sent_item = next(
                (v for k, v in sent_items if any(k.startswith(pf) for pf in
                 (["f1_weekend_", "f1_qual_", "f1_result_", "f1_standings_"]
                  if sub_def.get("sport") == "f1" else []))), None)
            last_sent = last_sent_item.get("sent_at", "")[:16] if last_sent_item else ""
            next_event = ""
            if sub_def.get("sport") == "f1":
                from datetime import date as _date
                today = _date.today()
                upcoming = [r for r in f1_state.get("season_schedule", [])
                            if r.get("status") != "completed"
                            and r.get("race_date", "") >= today.isoformat()]
                if upcoming:
                    r = upcoming[0]
                    next_event = f"{r['name']} — {r['race_date']}"
            subs_out.append({
                "id":             sub_def["id"],
                "sport":          sub_def.get("sport", ""),
                "name":           sub_def["name"],
                "description":    sub_def.get("description", ""),
                "subscribe_code": sub_def.get("subscribe_code"),
                "unsubscribe_code": sub_def.get("unsubscribe_code"),
                "active":         sub_def.get("active", True),
                "next_event":     next_event,
                "last_sent":      last_sent,
                "contacts":       chips,
            })

        dispatch_log = [{"key": k, **v} for k, v in ss.recent_sent(7)]

        import json as _json
        from datetime import datetime as _dt, timedelta as _td
        _mr_path = BASE / "state" / "morning_report_state.json"
        try:
            _mr = _json.loads(_mr_path.read_text())
            _mr_sent = _mr.get("last_sent_at", "")
            _cutoff  = (_dt.now() - _td(days=7)).isoformat(timespec="seconds")
            morning_report_last = _mr_sent if _mr_sent and _mr_sent >= _cutoff else ""
        except Exception:
            morning_report_last = ""

        return JSONResponse({
            "ok": True,
            "f1": {
                "season":    f1_state.get("meta", {}).get("season"),
                "schedule":  f1_state.get("season_schedule", []),
                "standings": f1_state.get("standings"),
                "news":      f1_state.get("recent_news", [])[:5],
                "last_result": f1_state.get("last_result"),
                "results":     f1_results.get("rounds", {}),
            },
            "subscriptions":  subs_out,
            "dispatch_mode":  reg.get("settings", {}).get("dispatch_mode", "dry-run"),
            "dispatch_log":   dispatch_log,
            "morning_report_last": morning_report_last,
            "me": {
                "level":    _user_access(user, "sports"),
                "is_admin": is_admin,
                "identity": user_identity,
            },
        })


    @app.post("/api/sports/subscription/toggle")
    async def api_sports_sub_toggle(request: Request):
        user = _check(request, "sports", "limited")
        if not user or user == "forbidden":
            return JSONResponse({"ok": False, "error": "Access denied"}, 403)
        data     = await request.json()
        identity = data.get("identity", "")
        code     = data.get("code")
        subscribe = bool(data.get("subscribe", False))
        if not identity or code is None:
            return JSONResponse({"ok": False, "error": "identity and code required"})
        if not _is_admin(user) and isinstance(user, dict):
            my_ident = ss.primary_identity(user) or user.get("username", "")
            if identity != my_ident:
                return JSONResponse({"ok": False, "error": "Access denied"}, 403)
        found = ss.toggle_subscription(identity, int(code), subscribe)
        if not found:
            return JSONResponse({"ok": False, "error": "Contact not found"})
        return JSONResponse({"ok": True})


    @app.post("/api/sports/settings")
    async def api_sports_settings(request: Request):
        user = _check(request, "sports", "full")
        if not user or user == "forbidden" or not _is_admin(user):
            return JSONResponse({"ok": False, "error": "Admin only"}, 403)
        data = await request.json()
        mode = data.get("dispatch_mode")
        if mode not in ("dry-run", "live", "off"):
            return JSONResponse({"ok": False, "error": "Invalid mode"})
        reg = ss.load_registry()
        reg.setdefault("settings", {})["dispatch_mode"] = mode
        ss.save_registry(reg)
        return JSONResponse({"ok": True})
