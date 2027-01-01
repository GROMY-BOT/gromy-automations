#!/usr/bin/env python3
"""
MYAPP-SVR v2 — Messaging tab
webadmin2/messaging.py

"""

import json
import uuid
from datetime import datetime, timedelta, time
from pathlib import Path
from typing import Optional

import shared.queue_sqlite as queue_sqlite

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse

BASE     = Path(__file__).parent.parent
STATE    = BASE / "state"
SHARED   = BASE / "shared"

SCHEDULED_PATH = STATE / "messaging_scheduled.json"
CONTACTS_PATH  = SHARED / "contacts.json"
REGISTRY_PATH  = SHARED / "subscription_registry.json"

WHO_EMOJI   = {"admin": "👨🏼", "adult2": "👩🏻", "child1": "👧🏼"}
QUIET_START = time(7, 0)
QUIET_END   = time(22, 0)



def _load_json(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save_json(path: Path, data):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    tmp.replace(path)


def _load_contacts() -> list:
    return _load_json(CONTACTS_PATH, {"contacts": []}).get("contacts", [])


def _contact_name(c: dict) -> str:
    return c.get("friendly_name") or c.get("full_name") or "Unknown"


def _contact_identity(c: dict) -> str:
    ids = c.get("identities", [])
    return ids[0] if ids else ""


def _get_family(contacts: list) -> list:
    return [c for c in contacts
            if "family" in c.get("tags", []) and c.get("status") == "whitelist"]


def _get_greylist(contacts: list) -> list:
    return [c for c in contacts if c.get("status") == "greylist"]


def _get_subscription_lists() -> list:
    reg = _load_json(REGISTRY_PATH, {"subscriptions": []})
    seen: set = set()
    out = []
    for s in reg.get("subscriptions", []):
        sport = s.get("sport", "")
        if sport and sport not in seen and s.get("active", True):
            seen.add(sport)
            out.append({"id": sport, "name": sport.replace("_", " ").title()})
    return out


def _eligible_for_sport(contacts: list, sport: str) -> list:
    return [c for c in contacts if sport in c.get("subscription_eligible", [])]


def _load_scheduled() -> dict:
    d = _load_json(SCHEDULED_PATH, {"messages": []})
    d.setdefault("messages", [])
    return d


def _save_scheduled(data: dict):
    _save_json(SCHEDULED_PATH, data)


def _sync_sent_status(sched: dict) -> bool:
    """Check message_queue.db and mark any delivered entries as sent."""
    changed = False
    for m in sched.get("messages", []):
        if m.get("status") == "pending":
            queue_id = m.get("queue_id")
            if not queue_id:
                continue
            qs = queue_sqlite.get_status(queue_id)
            if qs in ("sent", "failed"):
                m["status"] = qs
                changed = True
    return changed


def _append_to_queue(entry: dict):
    try:
        queue_sqlite.enqueue([entry])
    except Exception:
        pass


def _cancel_queue_entry(queue_id: str):
    if not queue_id:
        return
    try:
        queue_sqlite.cancel(queue_id)
    except Exception:
        pass



SOURCE_LABELS = {
    "messaging:admin":   "💬 Admin",
    "messaging:adult2":    "💬 Adult2",
    "messaging:child1": "💬 Child1",
    "broadcast":         "📢 Broadcast",
    "f1_broadcast_runner": "🏎️ F1",
    "event_reminders":   "🗓️ Reminders",
    "contacts_console":  "👤 Contacts",
    "ssid_timer":        "📶 SSID timer",
    "youtube_timer":     "▶️ YouTube timer",
}

def _source_label(source: str) -> str:
    if not source:
        return "—"
    if source in SOURCE_LABELS:
        return SOURCE_LABELS[source]
    if source.startswith("messaging:"):
        return "💬 " + source[10:].capitalize()
    return source

def _read_queue_pending(contacts: list) -> list:
    """Return all pending entries from message_queue.db, with resolved recipient names."""
    name_map = {}
    for c in contacts:
        ident = _contact_identity(c)
        if ident:
            name_map[ident] = _contact_name(c)
    out = []
    for m in queue_sqlite.pending_entries():
        recip = m.get("recipient", "")
        out.append({
            "queue_id":        m.get("id"),
            "source":          m.get("source", ""),
            "source_label":    _source_label(m.get("source", "")),
            "recipient":       recip,
            "recipient_label": name_map.get(recip, recip),
            "message":         m.get("message", ""),
            "send_after":      m.get("send_after", ""),
            "is_messaging":    (m.get("source", "")).startswith("messaging:"),
        })
    out.sort(key=lambda x: x["send_after"])
    return out


def _read_queue_sent(contacts: list) -> list:
    """Return last 30 sent entries from message_queue.db."""
    name_map = {_contact_identity(c): _contact_name(c) for c in contacts if _contact_identity(c)}
    out = []
    for m in queue_sqlite.sent_entries(30):
        recip = m.get("recipient", "")
        out.append({
            "queue_id":        m.get("id"),
            "source":          m.get("source", ""),
            "source_label":    _source_label(m.get("source", "")),
            "recipient":       recip,
            "recipient_label": name_map.get(recip, recip),
            "message":         m.get("message", ""),
            "sent_at":         m.get("sent_at", m.get("send_after", "")),
        })
    return out


def _read_queue_failed(contacts: list) -> list:
    """Return last 30 failed entries from message_queue.db."""
    name_map = {_contact_identity(c): _contact_name(c) for c in contacts if _contact_identity(c)}
    out = []
    for m in queue_sqlite.failed_entries(30):
        recip = m.get("recipient", "")
        out.append({
            "queue_id":        m.get("id"),
            "source":          m.get("source", ""),
            "source_label":    _source_label(m.get("source", "")),
            "recipient":       recip,
            "recipient_label": name_map.get(recip, recip),
            "message":         m.get("message", ""),
            "queued_at":       m.get("queued_at", ""),
        })
    return out

def _owner_key(user: dict) -> str:
    role = (user.get("role") or "").lower()
    if role == "child1":
        return "child1"
    if role in ("admin", "adult2", "child1"):
        return role
    local = (user.get("username") or "").split("@")[0].lower()
    if local == "child1":
        return "child1"
    return local


def _validate_scheduled_for(dt_str: str) -> Optional[str]:
    try:
        dt = datetime.fromisoformat(dt_str)
    except (ValueError, TypeError):
        return "Invalid date/time."
    if dt < datetime.now() + timedelta(minutes=4):
        return "Scheduled time must be at least 5 minutes in the future."
    t = dt.time()
    if not (QUIET_START <= t < QUIET_END):
        return "Scheduled time must be between 07:00 and 22:00."
    return None


def _make_queue_entry(recipient: str, message: str, scheduled_for: str, owner: str) -> dict:
    return {
        "id":               str(uuid.uuid4()),
        "recipient":        recipient,
        "message":          message,
        "priority":         1,
        "source":           f"messaging:{owner}",
        "queued_at":        datetime.now().isoformat(timespec="seconds"),
        "send_after":       scheduled_for,
        "status":           "pending",
        "announcement_key": None,
    }



def register(app, check, user_access, base):

    @app.get("/messaging", response_class=HTMLResponse)
    async def messaging_page(request: Request):
        user = check(request, "messaging")
        if isinstance(user, HTMLResponse):
            return user
        return HTMLResponse(base("Messaging", "/messaging", _page_html(), user))

    @app.post("/api/messaging/bootstrap")
    async def messaging_bootstrap(request: Request):
        user = check(request, "messaging", min_lvl="view")
        if isinstance(user, HTMLResponse):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=403)

        contacts = _load_contacts()
        owner    = _owner_key(user)

        family_out = []
        for c in _get_family(contacts):
            tags = c.get("tags", [])
            key  = next((t for t in tags if t in WHO_EMOJI), None)
            if key and _contact_identity(c):
                family_out.append({
                    "key":      key,
                    "name":     _contact_name(c),
                    "emoji":    c.get("emoji") or WHO_EMOJI.get(key, ""),
                    "identity": _contact_identity(c),
                })

        family_all_ids = [
            _contact_identity(c) for c in _get_family(contacts)
            if _contact_identity(c)
        ]

        greylist_out    = []
        subscriptions   = []
        if owner == "admin":
            greylist_out = [
                {"key": _contact_identity(c), "name": _contact_name(c)}
                for c in _get_greylist(contacts) if _contact_identity(c)
            ]
            subscriptions = _get_subscription_lists()

        sched = _load_scheduled()
        if _sync_sent_status(sched):
            _save_scheduled(sched)
        msgs  = sched.get("messages", [])
        if owner != "admin":
            msgs = [m for m in msgs if m.get("owner") == owner]

        return JSONResponse({
            "ok": True,
            "me": {
                "key":      owner,
                "name":     user.get("friendly_name", ""),
                "emoji":    WHO_EMOJI.get(owner, ""),
                "is_admin": owner == "admin",
                "username": user.get("username", ""),
            },
            "recipients": {
                "family":             family_out,
                "family_all_ids":     family_all_ids,
                "greylist":           greylist_out,
                "subscriptions":      subscriptions,
            },
            "scheduled": msgs,
            "queue_pending": _read_queue_pending(contacts),
            "queue_sent":    _read_queue_sent(contacts),
            "queue_failed":  _read_queue_failed(contacts),
        })

    @app.post("/api/messaging/send")
    async def messaging_send(request: Request):
        user = check(request, "messaging", min_lvl="limited")
        if isinstance(user, HTMLResponse):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=403)

        body           = await request.json()
        owner          = _owner_key(user)
        recipients_in  = body.get("recipients", [])
        message        = (body.get("message") or "").strip()
        scheduled_for  = body.get("scheduled_for", "")
        send_now       = body.get("send_now", False)

        if not message:
            return JSONResponse({"ok": False, "error": "Message cannot be blank."})
        if not recipients_in:
            return JSONResponse({"ok": False, "error": "Choose at least one recipient."})
        if owner != "admin":
            for r in recipients_in:
                if r.get("type") not in ("family", "family_all"):
                    return JSONResponse({"ok": False, "error": "You can only send to family."})

        if send_now:
            scheduled_for = datetime.now().isoformat(timespec="seconds")
        else:
            err = _validate_scheduled_for(scheduled_for)
            if err:
                return JSONResponse({"ok": False, "error": err})

        contacts = _load_contacts()
        id_label_pairs = []
        for rec in recipients_in:
            rtype = rec.get("type", "")
            rkey  = rec.get("key", "")
            if rtype == "family_all":
                for c in _get_family(contacts):
                    if _contact_identity(c):
                        id_label_pairs.append((_contact_identity(c), _contact_name(c)))
            elif rtype == "family":
                match = next((c for c in _get_family(contacts) if rkey in c.get("tags", [])), None)
                if match and _contact_identity(match):
                    id_label_pairs.append((_contact_identity(match), _contact_name(match)))
            elif rtype == "greylist" and owner == "admin":
                match = next((c for c in _get_greylist(contacts) if rkey in c.get("identities", [])), None)
                if match:
                    id_label_pairs.append((rkey, _contact_name(match)))
            elif rtype == "subscription" and owner == "admin":
                for c in _eligible_for_sport(contacts, rkey):
                    if _contact_identity(c):
                        id_label_pairs.append((_contact_identity(c), _contact_name(c)))
        seen = set()
        deduped = [(i, l) for i, l in id_label_pairs if not (i in seen or seen.add(i))]
        if not deduped:
            return JSONResponse({"ok": False, "error": "No valid recipients found."})

        sched = _load_scheduled()
        now   = datetime.now().isoformat(timespec="seconds")

        for identity, label in deduped:
            entry = _make_queue_entry(identity, message, scheduled_for, owner)
            sched["messages"].append({
                "id":              str(uuid.uuid4()),
                "queue_id":        entry["id"],
                "owner":           owner,
                "owner_emoji":     WHO_EMOJI.get(owner, ""),
                "recipient":       identity,
                "recipient_label": label,
                "message":         message,
                "scheduled_for":   scheduled_for,
                "status":          "pending",
                "created_at":      now,
            })
            _append_to_queue(entry)

        _save_scheduled(sched)
        return JSONResponse({"ok": True, "queued": len(deduped)})

    @app.post("/api/messaging/cancel")
    async def messaging_cancel(request: Request):
        user = check(request, "messaging", min_lvl="limited")
        if isinstance(user, HTMLResponse):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=403)

        body  = await request.json()
        mid   = body.get("id")
        owner = _owner_key(user)
        sched = _load_scheduled()

        msg = next((m for m in sched["messages"] if m["id"] == mid), None)
        if not msg:
            return JSONResponse({"ok": False, "error": "Message not found."})
        if owner != "admin" and msg.get("owner") != owner:
            return JSONResponse({"ok": False, "error": "Not your message."})
        if msg.get("status") != "pending":
            return JSONResponse({"ok": False, "error": "Already sent or cancelled."})

        msg["status"] = "cancelled"
        _cancel_queue_entry(msg.get("queue_id", ""))
        _save_scheduled(sched)
        return JSONResponse({"ok": True})

    @app.post("/api/messaging/cancel_queue")
    async def messaging_cancel_queue(request: Request):
        user = check(request, "messaging", min_lvl="limited")
        if isinstance(user, HTMLResponse):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=403)
        if _owner_key(user) != "admin":
            return JSONResponse({"ok": False, "error": "Admin only."}, status_code=403)
        body     = await request.json()
        queue_id = body.get("queue_id")
        if not queue_id:
            return JSONResponse({"ok": False, "error": "No queue_id."})
        _cancel_queue_entry(queue_id)
        sched = _load_scheduled()
        for m in sched.get("messages", []):
            if m.get("queue_id") == queue_id and m.get("status") == "pending":
                m["status"] = "cancelled"
                _save_scheduled(sched)
                break
        return JSONResponse({"ok": True})

    @app.post("/api/messaging/edit")
    async def messaging_edit(request: Request):
        user = check(request, "messaging", min_lvl="limited")
        if isinstance(user, HTMLResponse):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=403)

        body        = await request.json()
        mid         = body.get("id")
        new_message = (body.get("message") or "").strip()
        new_sched   = body.get("scheduled_for", "")
        owner       = _owner_key(user)
        sched       = _load_scheduled()

        msg = next((m for m in sched["messages"] if m["id"] == mid), None)
        if not msg:
            return JSONResponse({"ok": False, "error": "Message not found."})
        if owner != "admin" and msg.get("owner") != owner:
            return JSONResponse({"ok": False, "error": "Not your message."})
        if msg.get("status") != "pending":
            return JSONResponse({"ok": False, "error": "Already sent or cancelled."})
        if not new_message:
            return JSONResponse({"ok": False, "error": "Message cannot be blank."})

        err = _validate_scheduled_for(new_sched)
        if err:
            return JSONResponse({"ok": False, "error": err})

        _cancel_queue_entry(msg.get("queue_id", ""))
        new_entry = _make_queue_entry(msg["recipient"], new_message, new_sched, owner)
        _append_to_queue(new_entry)

        msg["message"]       = new_message
        msg["scheduled_for"] = new_sched
        msg["queue_id"]      = new_entry["id"]
        msg["updated_at"]    = datetime.now().isoformat(timespec="seconds")

        _save_scheduled(sched)
        return JSONResponse({"ok": True})




def _page_html() -> str:
    return r"""
<style>
.mg{padding:1rem}
.mg-recips{margin-bottom:.9rem}
.mg-line{display:flex;align-items:flex-start;gap:.35rem;margin-bottom:.5rem}
.mg-labels{display:flex;flex:1;flex-wrap:wrap;align-items:center;gap:.35rem}
.mg-ico{width:1.8rem;text-align:center;flex-shrink:0;font-size:1.1rem;cursor:default}
.mg-lbl{display:inline-flex;align-items:center;gap:.3rem;cursor:pointer;padding:.2rem .55rem;border-radius:6px;font-size:.82rem;transition:background .1s;border:1px solid transparent}
.mg-lbl:hover{background:rgba(255,255,255,.06)}
.mg-lbl input[type=radio]{cursor:pointer;accent-color:var(--acc)}
.mg-lbl.sel{background:rgba(74,124,247,.15);border-color:rgba(74,124,247,.3);color:var(--acc)}
.mg-ta{width:100%;min-height:90px;resize:vertical;background:rgba(255,255,255,.06);border:1px solid var(--cb);border-radius:8px;color:var(--text);font-size:.85rem;padding:.55rem .75rem;outline:none;font-family:inherit;line-height:1.5;box-sizing:border-box;margin-top:.6rem}
.mg-ta:focus{border-color:var(--acc)}
.mg-dtrow{display:flex;gap:.5rem;align-items:center;flex-wrap:wrap;margin:.75rem 0}
.mg-dtrow label{font-size:.8rem;color:var(--t2)}
.mg-err{color:#f87171;font-size:.8rem;margin:.4rem 0;display:none;padding:.3rem .5rem;background:rgba(239,68,68,.1);border-radius:6px}
.mg-list{margin-top:1.5rem}
.mg-row{background:var(--card);border:1px solid var(--cb);border-radius:10px;padding:.8rem 1rem;margin-bottom:.6rem;display:flex;gap:.8rem;align-items:flex-start}
.mg-row.cancelled{opacity:.4}
.mg-row.sent{opacity:.65}
.mg-rmeta{flex:1;min-width:0}
.mg-rtop{display:flex;align-items:center;gap:.45rem;margin-bottom:.25rem;flex-wrap:wrap}
.mg-rbody{font-size:.82rem;color:var(--t2);white-space:pre-wrap;word-break:break-word;margin:.25rem 0}
.mg-rtime{font-size:.73rem;color:var(--t3)}
.mg-racts{display:flex;flex-direction:column;gap:.3rem;flex-shrink:0}
</style>

<div class="mg" id="mg-app">Loading…</div>

<script>
(function(){
const $  = id => document.getElementById(id);
const qs = sel => document.querySelector(sel);
const esc = s => String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
let D = null, editId = null;

async function api(url, body){
  const r = await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
  return r.json();
}

function toast(msg,ok=true){
  let t=$('mg-toast');
  if(!t){t=document.createElement('div');t.id='mg-toast';
    t.style.cssText='position:fixed;bottom:1.5rem;right:1.5rem;padding:.6rem 1rem;border-radius:8px;font-size:.85rem;z-index:9999;transition:opacity .3s;pointer-events:none';
    document.body.appendChild(t)}
  t.style.background=ok?'rgba(34,197,94,.18)':'rgba(239,68,68,.18)';
  t.style.border='1px solid '+(ok?'rgba(34,197,94,.4)':'rgba(239,68,68,.4)');
  t.style.color=ok?'#4ade80':'#f87171';
  t.textContent=msg; t.style.opacity='1';
  clearTimeout(t._t); t._t=setTimeout(()=>t.style.opacity='0',3000);
}

function fmtDt(s){
  if(!s) return '';
  const d=new Date(s);
  return d.toLocaleDateString('en-GB',{weekday:'short',day:'numeric',month:'short'})+' '+
         d.toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit'});
}

function minDateVal(){
  const n=new Date(Date.now()+5*60000);
  const m=Math.ceil(n.getMinutes()/5)*5;
  if(m>=60){n.setHours(n.getHours()+1);n.setMinutes(0)}else n.setMinutes(m);
  n.setSeconds(0,0);
  if(n.getHours()<7){n.setHours(7);n.setMinutes(0)}
  if(n.getHours()>=22){n.setDate(n.getDate()+1);n.setHours(7);n.setMinutes(0)}
  return n;
}

function render(){
  if(!D){$('mg-app').textContent='Failed to load.';return}
  const me=D.me, rec=D.recipients;
  let h='<div class="mg">';

  // ── Compose ──
  // ── Build tab data + tabsHtml before card so we can embed in card-h ──
  const msgs=D.scheduled||[];
  const pending=(D.queue_pending||[]);
  const sent=(D.queue_sent||[]);
  const cancelled=msgs.filter(m=>m.status==='cancelled').sort((a,b)=>new Date(b.scheduled_for)-new Date(a.scheduled_for)).slice(0,10);
  const failed=(D.queue_failed||[]);
  const tabKey='mg-tab';
  const curTab=window[tabKey]||'compose';
  const tabData={pending,sent,cancelled,failed};
  const tabRows=tabData[curTab]||[];
  let tabsHtml='<button class="tab mg-tab-btn'+(curTab==='compose'?' active':'')+'" data-tab="compose">'+(editId?'✏️ Edit Message':'💬 New Message')+'</button>';
  ['pending','sent','cancelled','failed'].forEach(t=>{
    const cnt=tabData[t].length;
    const cls=curTab===t?' active':'';
    tabsHtml+='<button class="tab mg-tab-btn'+cls+'" data-tab="'+t+'">'+t.charAt(0).toUpperCase()+t.slice(1)+(cnt?' ('+cnt+')':'')+'</button>';
  });
  h+='<div class="card">';
  h+='<div class="card-h" style="padding:.35rem .75rem;align-items:flex-end;justify-content:flex-start;gap:.25rem">'+tabsHtml+'</div>';
  if(curTab==='compose'){
  h+='<div class="card-b">';
  h+='<div class="mg-recips">';

  // Family line
  h+='<div class="mg-line"><span class="mg-ico" title="Family">👪</span><div class="mg-labels">';
  h+='<label class="mg-lbl"><input type="checkbox" class="mg-rec" value="family_all:"> All family</label>';
  rec.family.forEach(f=>{
    h+='<label class="mg-lbl"><input type="checkbox" class="mg-rec" value="family:'+esc(f.key)+'">'+esc(f.emoji)+' '+esc(f.name)+'</label>';
  });
  h+='</div></div>';

  // Greylist line (Admin only)
  if(me.is_admin && rec.greylist && rec.greylist.length){
    h+='<div class="mg-line"><span class="mg-ico" title="Contacts">☑️</span><div class="mg-labels">';
    rec.greylist.forEach(g=>{
      h+='<label class="mg-lbl"><input type="checkbox" class="mg-rec" value="greylist:'+esc(g.key)+'">'+esc(g.name)+'</label>';
    });
    h+='</div></div>';
  }

  // Subscription line (Admin only)
  if(me.is_admin && rec.subscriptions && rec.subscriptions.length){
    h+='<div class="mg-line"><span class="mg-ico" title="Subscription lists">📋</span><div class="mg-labels">';
    rec.subscriptions.forEach(s=>{
      h+='<label class="mg-lbl"><input type="checkbox" class="mg-rec" value="subscription:'+esc(s.id)+'">'+esc(s.name)+'</label>';
    });
    h+='</div></div>';
  }

  h+='</div>';

  h+='<textarea class="mg-ta" id="mg-text" placeholder="Type your message here… (multi-line supported)"></textarea>';

  // Date + time — separate inputs
  const nd=minDateVal();
  const minDate=nd.toISOString().slice(0,10);
  const minTime=nd.toTimeString().slice(0,5);
  if(!editId){
    h+='<div class="mg-dtrow"><label>Send at</label>';
    h+='<input type="date" id="mg-date" class="fc" style="padding:.7rem .75rem;font-size:.9rem;width:11rem" min="'+minDate+'" value="'+minDate+'">';
    h+='<input type="time" id="mg-time" class="fc" style="padding:.7rem .75rem;font-size:.9rem;width:9rem" min="07:00" max="21:55" step="300" value="'+minTime+'">';
    h+='</div>';
  } else {
    h+='<div class="mg-dtrow"><label>New time</label>';
    h+='<input type="date" id="mg-date" class="fc" style="padding:.7rem .75rem;font-size:.9rem;width:11rem" min="'+minDate+'" value="'+minDate+'">';
    h+='<input type="time" id="mg-time" class="fc" style="padding:.7rem .75rem;font-size:.9rem;width:9rem" min="07:00" max="21:55" step="300" value="'+minTime+'">';
    h+='</div>';
  }

  h+='<div class="mg-err" id="mg-err"></div>';
  h+='<div style="display:flex;gap:.5rem;align-items:center;flex-wrap:wrap;margin-top:.5rem">';
  if(!editId) h+='<button class="btn btn-g" style="padding:.65rem 1.4rem;font-size:.9rem" onclick="sendMsg(true)">Send now</button>';
  h+='<button class="btn btn-p" style="padding:.65rem 1.4rem;font-size:.9rem" onclick="sendMsg(false)">'+(editId?'Update':'Schedule')+'</button>';
  if(editId) h+='<button class="btn btn-g" style="padding:.65rem 1.4rem;font-size:.9rem" onclick="cancelEdit()">Discard</button>';
  h+='</div>';
  h+='</div>'; // .card-b (compose)
  } else {
  h+='<div class="card-b">';

  if(!tabRows.length) h+='<div style="color:var(--t3);font-size:.85rem">Nothing here.</div>';
  else{
    const ownerCol=me.is_admin?'<th>By</th>':'';
    const tbody=tabRows.map(m=>{
      const ip=curTab==='pending';
      const ownerCell=me.is_admin?`<td style="white-space:nowrap">${esc(m.owner_emoji||'')} ${esc((m.owner||'').charAt(0).toUpperCase()+(m.owner||'').slice(1))}</td>`:'';
      const isMsg=m.is_messaging;
      const acts=ip
        ?(isMsg
          ?`<td style="white-space:nowrap"><button class="btn btn-g btn-sm" onclick="startEdit('${esc(m.id)}')">Edit</button> <button class="btn btn-d btn-sm" onclick="doCancelQueue('${esc(m.queue_id)}')">Cancel</button></td>`
          :`<td style="white-space:nowrap"><button class="btn btn-d btn-sm" onclick="doCancelQueue('${esc(m.queue_id)}')">Cancel</button></td>`)
        :`<td></td>`;
      const delBtn=me.is_admin&&ip?`<td><button class="btn btn-d btn-sm" style="padding:0 .4rem" onclick="doCancelQueue('${esc(m.queue_id)}')">✕</button></td>`:'<td></td>';
      const srcCell=`<td style="white-space:nowrap;font-size:.78rem;color:var(--t2)">${esc(m.source_label||'')}</td>`;
      const ts=curTab==='sent'?m.sent_at:(curTab==='failed'?m.queued_at:m.send_after);
      return `<tr>${ip?delBtn:''}${ownerCell}<td style="white-space:nowrap">📅 ${fmtDt(ts)}</td><td style="white-space:nowrap;font-weight:500">${esc(m.recipient_label)}</td>${srcCell}<td style="color:var(--t2)">${esc(m.message).replace(/\n/g,' · ')}</td>${ip?acts:''}</tr>`;
    }).join('');
    h+=`<div class="tbl-resp"><table class="tbl"><colgroup>${curTab==='pending'?'<col style="width:1.8rem">':''}${me.is_admin?'<col style="width:5rem">':''}<col style="width:8rem"><col style="width:6rem"><col style="width:8rem"><col>${curTab==='pending'?'<col style="width:7rem">':''}</colgroup><thead><tr>${curTab==='pending'?'<th></th>':''}${ownerCol}<th>Send at</th><th>To</th><th>Source</th><th>Message</th>${curTab==='pending'?'<th></th>':'' }</tr></thead><tbody>${tbody}</tbody></table></div>`;
  }
  h+='</div>'; // .card-b (list)
  }
  h+='</div>'; // .card
  $('mg-app').innerHTML=h;

  document.querySelectorAll('.mg-rec').forEach(r=>{
    r.addEventListener('change',()=>{
      r.closest('.mg-lbl').classList.toggle('sel',r.checked);
      const allCb=document.querySelector('.mg-rec[value="family_all:"]');
      const famCbs=[...document.querySelectorAll('.mg-rec[value^="family:"]')];
      if(r.value==='family_all:'){
        famCbs.forEach(c=>{c.checked=r.checked;c.closest('.mg-lbl').classList.toggle('sel',r.checked);});
      } else if(famCbs.length&&allCb){
        const allChecked=famCbs.every(c=>c.checked);
        allCb.checked=allChecked;
        allCb.closest('.mg-lbl').classList.toggle('sel',allChecked);
      }
    });
  });

  if(editId){
    const m=(D.scheduled||[]).find(x=>x.id===editId);
    if(m){
      const ta=$('mg-text'); if(ta) ta.value=m.message;
      if(m.scheduled_for){
        const d=$('mg-date'), t=$('mg-time');
        if(d) d.value=m.scheduled_for.slice(0,10);
        if(t) t.value=m.scheduled_for.slice(11,16);
      }
    }
  }
}

async function load(){
  const r=await api('/api/messaging/bootstrap');
  if(!r.ok){$('mg-app').innerHTML='<div style="color:#f87171;padding:1rem">Error: '+esc(r.error||'Failed')+'</div>';return}
  D=r; render();
}

function showErr(msg){
  const el=$('mg-err'); if(!el) return;
  el.textContent=msg; el.style.display='block';
  clearTimeout(el._t); el._t=setTimeout(()=>{el.style.display='none'},5000);
}

async function sendMsg(sendNow){
  const checked=[...document.querySelectorAll('.mg-rec:checked')];
  if(!checked.length){showErr('Choose at least one recipient.');return}
  const recipients=checked.map(c=>{const p=c.value.split(':');return{type:p[0],key:p.slice(1).join(':')};});
  const msg=($('mg-text')||{}).value||'';
  if(!msg.trim()){showErr('Enter a message.');return}

  let body, url;
  if(editId){
    url='/api/messaging/edit';
    const d=$('mg-date'), t=$('mg-time');
    if(!d||!t){showErr('Choose a send time.');return}
    body={id:editId,message:msg,scheduled_for:d.value+'T'+t.value};
  } else if(sendNow){
    url='/api/messaging/send';
    body={recipients,message:msg,send_now:true};
  } else {
    url='/api/messaging/send';
    const d=$('mg-date'), t=$('mg-time');
    if(!d||!t){showErr('Choose a send time.');return}
    body={recipients,message:msg,scheduled_for:d.value+'T'+t.value};
  }

  const r=await api(url,body);
  if(!r.ok){showErr(r.error||'Failed');return}
  const wasEdit=!!editId;
  editId=null;
  toast(wasEdit?'Updated \u2713':sendNow?'Sent \u2713':'Scheduled \u2713');
  await load();
}

async function doCancelQueue(qid){
  if(!confirm('Cancel this message?')) return;
  const r=await api('/api/messaging/cancel_queue',{queue_id:qid});
  if(!r.ok){toast(r.error||'Failed',false);return}
  toast('Cancelled');
  await load();
}
async function doCancel(id){
  if(!confirm('Cancel this scheduled message?')) return;
  const r=await api('/api/messaging/cancel',{id});
  if(!r.ok){toast(r.error||'Failed',false);return}
  toast('Cancelled');
  await load();
}

function startEdit(id){
  editId=id; window['mg-tab']='compose'; render();
  const ta=$('mg-text'); if(ta){ta.focus();ta.setSelectionRange(ta.value.length,ta.value.length)}
}

function cancelEdit(){editId=null;render()}

function switchTab(t){window['mg-tab']=t;if(t==='compose'){render();}else{load();}}
document.addEventListener('click',function(ev){
  const b=ev.target.closest('.mg-tab-btn');
  if(b&&b.dataset.tab) switchTab(b.dataset.tab);
});

load();
window.sendMsg=sendMsg;
window.doCancel=doCancel;
window.doCancelQueue=doCancelQueue;
window.startEdit=startEdit;
window.cancelEdit=cancelEdit;
window.switchTab=switchTab;
})();
</script>
"""
