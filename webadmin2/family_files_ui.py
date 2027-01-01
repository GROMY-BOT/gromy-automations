#!/usr/bin/env python3
"""
MYAPP-SVR v2 - Family Files console page and API
webadmin2/family_files_ui.py

"""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path

from fastapi import File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from shared import family_activity as activity
from shared import family_files as ff
from shared import family_review as review
from shared import ff_keywords
from shared import family_sources as src
from shared import fe_attachments as fa

INLINE = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif"}


BACKGROUND_EVERY = 600
_bg = None


def background_once() -> None:
    """Purge, look for new files, read them, and send the reminder if one is due."""
    ff.purge()
    src.scan_later()
    listing = ff.items()
    ff.index_later(listing)
    review.remind({i["key"] for i in listing})


def _background() -> None:
    time.sleep(60)
    while True:
        try:
            background_once()
        except Exception:
            logging.getLogger("family_files").exception("Family Files background run failed")
        time.sleep(BACKGROUND_EVERY)


def register(app, *, check, is_admin):
    global _bg
    if _bg is None:
        _bg = threading.Thread(target=_background, daemon=True)
        _bg.start()

    def guard(request: Request):
        user = check(request, "files")
        if user is None:
            return JSONResponse({"ok": False, "error": "Please log in again."}, 401)
        if user == "forbidden" or not is_admin(user):
            return JSONResponse({"ok": False, "error": "You do not have access to that."}, 403)
        return None

    def bad(msg, code=400):
        return JSONResponse({"ok": False, "error": str(msg)}, code)

    def about(it, kinds):
        """Who a file is about: a family name in its title or filename; for ID papers, else whoever it names."""
        def words(t):
            return set(re.findall(r"[a-z]+", t.lower()))
        def family(w):
            return [ff.fe.NAME_OF[p] for p in ff.PEOPLE if ff.fe.NAME_OF[p].lower() in w]
        found = family(words(" ".join([it["title"], it["name"], it["file"], *it["nicknames"]])))
        if found or not set(kinds) & {"Passport", "Driving licence"}:
            return found, False
        rest = re.sub(r"\.\w+$", "", it["name"])
        rest = re.sub(r"(?i)(?<![a-z])(uk|sa|passports?|driving|licen[cs]e|scan)(?![a-z])|[\d_\-.()]+", " ", rest)
        rest = " ".join(rest.split()).strip(" &")
        if rest:
            return [rest], True
        return family(words(ff.text_of(it["key"]) or "")), False

    def short_name(it, kinds):
        title = it["title"]
        if "Passport" in kinds and title == ff._title_from(it["name"]):
            m = re.match(r"(\d{4})(?!\d).*?(?<![A-Za-z])(UK|SA)(?![A-Za-z]).*passport", it["name"], re.I)
            if m:
                return f"{m.group(2).upper()} passport \u00b7 {m.group(1)}"
        return re.sub(r"\s*\(([A-Z0-9]{2} ?\d{1,4})\)$", " \u00b7 \\1", title)

    def view(it, detail=False):
        out = {k: v for k, v in it.items() if k not in ("path",)}
        if it["source"] == "folder" and not detail:
            out.update(read=True, loaded=False, keywords=[], details=[], kinds=ff.card(it)["kinds"])
        else:
            out.update(ff.card(it), loaded=True, read=ff.text_of(it["key"]) is not None)
        out["typed"] = it.get("kinds") is not None
        names, other = about(it, out["kinds"])
        out.update(about=names, other=other, label=short_name(it, out["kinds"]))
        return out

    @app.get("/api/ff/list")
    def ff_list(request: Request):
        err = guard(request)
        if err: return err
        ff.purge()
        src.scan_later()
        items = ff.items()
        ff.index_later(items)
        waiting = review.pending()
        return {"ok": True, "people": {p: ff.fe.NAME_OF[p] for p in ff.PEOPLE}, "items": [view(i) for i in items],
                "review": sum(i["key"] in waiting for i in items),
                "types": list(dict.fromkeys([*ff_keywords.KINDS, *sorted(k for i in items for k in i.get("kinds") or [])]))}

    @app.get("/api/ff/search")
    def ff_search(request: Request, q: str = "", person: str = "admin"):
        err = guard(request)
        if err: return err
        return {"ok": True, "keys": ff.search(q, person, manage=person == ff.OWNER)}

    @app.post("/api/ff/upload")
    def ff_upload(request: Request, file: UploadFile = File(...)):
        err = guard(request)
        if err: return err
        try:
            key = ff.add_upload(file.filename or "", iter(lambda: file.file.read(1024 * 1024), b""))
        except (ff.FilesError, fa.AttachmentError) as ex:
            return bad(ex)
        it = ff.get(key)
        activity.log("Uploaded", it["title"], it["file"], "Admin")
        ff.index_later([it])
        return {"ok": True, "key": key}

    @app.post("/api/ff/save")
    async def ff_save(request: Request):
        err = guard(request)
        if err: return err
        body = await request.json()
        try:
            key = str(body.get("key") or "")
            ff.save(key, body)
            review.reviewed([key])
            if body.get("keep") is True:
                key = ff.keep(key)
            elif body.get("keep") is False:
                key = ff.unkeep(key)
        except (ff.FilesError, fa.AttachmentError) as ex:
            return bad(ex)
        return {"ok": True, "key": key}

    @app.post("/api/ff/delete")
    async def ff_delete(request: Request):
        err = guard(request)
        if err: return err
        body = await request.json()
        try:
            ff.remove(str(body.get("key") or ""))
        except ff.FilesError as ex:
            return bad(ex)
        return {"ok": True}

    @app.get("/api/ff/review")
    def ff_review(request: Request):
        err = guard(request)
        if err: return err
        waiting = review.pending()
        listing = [i for i in ff.items() if i["key"] in waiting]
        return {"ok": True, "total": len(listing),
                "items": [dict(view(i, detail=True), hours=waiting[i["key"]]) for i in listing[:200]]}

    @app.post("/api/ff/reviewed")
    async def ff_reviewed(request: Request):
        err = guard(request)
        if err: return err
        body = await request.json()
        review.reviewed(list(review.pending()) if body.get("all") else [str(k) for k in body.get("keys") or []])
        return {"ok": True}

    @app.get("/api/ff/item")
    def ff_item(request: Request, key: str):
        err = guard(request)
        if err: return err
        try:
            return {"ok": True, "item": view(ff.get(key), detail=True)}
        except ff.FilesError as ex:
            return bad(ex, 404)

    @app.get("/api/ff/sources")
    def ff_sources(request: Request):
        err = guard(request)
        if err: return err
        src.scan_later()
        own = [i["source"] for i in ff.items()]
        return {"ok": True, "people": {p: ff.fe.NAME_OF[p] for p in ff.PEOPLE}, "sources": src.overview(),
                "events": own.count("event"), "uploads": own.count("upload") + own.count("kept")}

    @app.get("/api/ff/browse")
    def ff_browse(request: Request, kind: str, path: str = ""):
        err = guard(request)
        if err: return err
        try:
            return {"ok": True, "folders": src.browse(kind, path)}
        except src.SourceError as ex:
            return bad(ex)

    @app.post("/api/ff/source")
    async def ff_source(request: Request):
        err = guard(request)
        if err: return err
        b = await request.json()
        sid, do = str(b.get("id") or ""), b.get("do")
        try:
            if do == "add":
                sid = src.add(str(b.get("type")), str(b.get("path")), b.get("access"), b.get("subfolders", True),
                              b.get("docs", True), b.get("images", True))
                src.scan_later(sid)
            elif do == "update":
                src.update(sid, b)
                if not b.get("paused"):
                    src.scan_later(sid)
            elif do == "scan":
                src.scan_later(sid)
            elif do == "remove":
                src.remove(sid)
            else:
                return bad("Unknown action.")
        except src.SourceError as ex:
            return bad(ex)
        return {"ok": True, "id": sid}

    @app.get("/api/ff/activity")
    def ff_activity(request: Request):
        err = guard(request)
        if err: return err
        return {"ok": True, "rows": activity.recent()}

    @app.get("/api/ff/file")
    def ff_file(request: Request, key: str):
        err = guard(request)
        if err: return err
        try:
            it = ff.get(key)
        except ff.FilesError as ex:
            return bad(ex, 404)
        p = Path(it["path"])
        if not p.is_file():
            return bad("The file is missing or its drive is offline.", 404)
        if it["source"] == "folder" and not src.safe_path(it["sid"], it["path"]):
            return bad("That file is no longer inside an added folder.", 404)
        kind = INLINE.get(p.suffix.lower())
        return FileResponse(p, media_type=kind or "application/octet-stream", filename=it["file"],
                            content_disposition_type="inline" if kind else "attachment",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


CONTENT = """
<style>
.ff-sub-tabs{display:flex;gap:1.5rem;border-bottom:1px solid var(--cb);margin-bottom:1rem}
.ff-sub-tabs button{background:none;border:0;border-bottom:3px solid transparent;padding:.4rem 0;font:inherit;font-size:.85rem;color:var(--t2);cursor:pointer}
.ff-sub-tabs button.on{font-weight:600;color:var(--text);border-bottom-color:var(--acc)}
.ff-header{background:linear-gradient(135deg,rgba(34,89,107,.92),rgba(18,52,72,.88));border:1px solid rgba(94,200,224,.28);border-radius:14px;padding:.35rem 1rem .8rem;margin-bottom:.9rem;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);box-shadow:0 6px 24px rgba(0,0,0,.35)}
.ff-header .ff-sub-tabs{border-bottom:none;margin-bottom:0}
.ff-header .ff-sub-tabs button{color:rgba(255,255,255,.72);padding:.6rem 0}
.ff-header .ff-sub-tabs button.on{color:#fff}
.ff-header .ff-bar{margin:.3rem 0 0;padding-top:.7rem;border-top:1px solid rgba(255,255,255,.14)}
.ff-header .ff-bar[hidden]{display:none}
.ff-header .ff-box{background:rgba(0,0,0,.28);border-color:rgba(255,255,255,.2)}
.ff-view[hidden]{display:none}
.ff-split{display:flex;gap:1rem;align-items:flex-start;flex-wrap:wrap}
.ff-split>.ff-main{flex:999 1 520px;min-width:0;overflow-x:auto}
.ff-split>.ff-aside{flex:1 1 370px;max-width:390px}
.ff-split>.ff-aside[hidden]{display:none}
.ff-tree{max-height:260px;overflow:auto}
.ff-tree button{display:block;width:100%;text-align:left;background:none;border:0;border-radius:6px;color:var(--text);font:inherit;font-size:.82rem;padding:.2rem .4rem;cursor:pointer}
.ff-tree button.sel{background:var(--head,rgb(35,90,103))}
.ff-warn{color:#f3c56b}
.ff-bar{display:flex;gap:.6rem;flex-wrap:wrap;margin-bottom:1rem;align-items:stretch}
.ff-box{background:var(--card-bg2);border:1px solid var(--cb);border-radius:8px;color:var(--text);font:inherit;font-size:.82rem;padding:.55rem .7rem;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px)}
.ff-box::placeholder{color:var(--t2)}
select.ff-box option{background:#111318}
#ff-q{flex:1 1 240px}
.ff-btn{padding:.55rem 1rem;font-size:.82rem}
#ff-wrap{display:flex;gap:1rem;align-items:flex-start;flex-wrap:wrap}
#ff-list{flex:999 1 520px;min-width:0;overflow-x:auto}
#ff-side{flex:1 1 370px;max-width:390px}
#ff-list .tbl th,.ff-tbl th{background:var(--head,rgb(35,90,103))}
.ff-tbl td{padding:.7rem .875rem}
#ff-rrows tr[tabindex]{cursor:pointer}
#ff-rrows tr.sel td{box-shadow:inset 0 0 0 99px rgba(255,255,255,.09)}
#ff-side[hidden]{display:none}
#ff-list tr.ff-r{cursor:pointer}
#ff-list .tbl td{padding:.42rem .6rem;vertical-align:middle}
#ff-list .tbl tr.ff-r.sel td{box-shadow:inset 0 0 0 99px rgba(255,255,255,.09)}
#ff-list .tbl tr.ff-g td{background:var(--head,rgb(35,90,103));padding:0}
.ff-g button{display:flex;gap:.55rem;align-items:center;width:100%;background:none;border:0;color:var(--text);font:inherit;font-weight:600;font-size:.85rem;padding:.55rem .9rem;cursor:pointer}
.ff-cnt{background:rgba(0,0,0,.28);border-radius:20px;padding:0 .55rem;font-size:.72rem}
#ff-list .tbl td.ff-n{width:100%;max-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-left:2.2rem}
.ff-who,.ff-note,.ff-circles{white-space:nowrap;font-size:.76rem;color:var(--t2)}
.ff-note{color:#f3c56b}
.ff-i{display:inline-flex;width:1.35rem;height:1.35rem;margin-left:.22rem;border-radius:50%;align-items:center;justify-content:center;background:var(--head,rgb(35,90,103));color:var(--text);font-size:.66rem;font-weight:700}
.ff-i.no{background:transparent;border:1px dashed var(--cb);color:var(--t2);opacity:.55}
#ff-about{flex:1 1 100%;display:flex;gap:.45rem;flex-wrap:wrap;align-items:center}
#ff-about button{background:none;border:1px solid rgba(255,255,255,.2);border-radius:20px;padding:.2rem .8rem;color:var(--text);font:inherit;font-size:.76rem;cursor:pointer}
#ff-about button.on{background:var(--acc);border-color:var(--acc);color:#071215;font-weight:600}
@media(max-width:700px){.ff-who{display:none}}
.ff-sub{font-size:.72rem;color:var(--t2);margin-top:.15rem;overflow-wrap:anywhere}
.ff-chip{display:inline-block;padding:.15rem .6rem;border-radius:20px;background:var(--card-bg2);border:1px solid var(--cb);font-size:.72rem;margin:0 .25rem .25rem 0;color:var(--text)}
.ff-l{font-size:.66rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--t2);margin:1rem 0 .35rem}
.ff-title{width:100%;background:transparent;border:1px solid transparent;border-radius:6px;color:var(--text);font:inherit;font-size:1.05rem;font-weight:700;padding:.1rem 0}
.ff-title:hover,.ff-title:focus{border-color:var(--cb)}
.ff-full{width:100%;display:block}
.ff-box.ff-row{display:flex;padding:.55rem .7rem}
.ff-link{background:none;border:0;padding:0;color:var(--acc);font:inherit;font-size:.8rem;cursor:pointer;text-decoration:none}
.ff-row{display:flex;justify-content:space-between;gap:.5rem;padding:.25rem 0;font-size:.82rem}
.ff-ck{display:flex;gap:.5rem;align-items:flex-start;font-size:.82rem;padding:.15rem 0}
.ff-acts{display:flex;gap:.5rem;flex-wrap:wrap;margin-top:1rem}
</style>
<div class="ff-header">
<div class="ff-sub-tabs"><button type="button" id="ff-t-lib" class="on">Library</button><button type="button" id="ff-t-rev">Review</button><button type="button" id="ff-t-srcv">Sources</button><button type="button" id="ff-t-act">Activity</button></div>
<div class="ff-bar" id="ff-b-lib">
  <input id="ff-q" class="ff-box" placeholder="Search titles, nicknames, notes and file text" aria-label="Search">
  <select id="ff-src" class="ff-box" aria-label="Source"><option value="">Source: All</option><option value="event">Event</option><option value="kept">Kept from event</option><option value="upload">Manual upload</option><option value="folder">Folder</option></select>
  <select id="ff-person" class="ff-box" aria-label="View as"></select>
  <button id="ff-up" class="btn btn-p ff-btn">Upload file</button>
  <input id="ff-file" type="file" hidden accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.csv,.jpg,.jpeg,.png,.gif,.heic">
  <div id="ff-about" role="group" aria-label="About"></div>
</div>
<div class="ff-bar" id="ff-b-rev" hidden style="justify-content:space-between;align-items:center"><span class="ff-sub">New files stay here for 48 hours. Nothing needs doing.</span><button id="ff-rall" class="btn btn-g ff-btn">Clear all</button></div>
<div class="ff-bar" id="ff-b-srcv" hidden style="justify-content:space-between">
    <select id="ff-sview" class="ff-box" aria-label="View"></select>
    <button id="ff-sadd" class="btn btn-p ff-btn">Add source</button>
  </div>
</div>
<div id="ff-v-lib" class="ff-view">
<div id="ff-wrap">
  <div id="ff-list" class="card"><table class="tbl"><tbody id="ff-rows"></tbody></table></div>
  <div id="ff-side" class="card"><div class="card-b" id="ff-detail">Select a file to see its details.</div></div>
</div>
</div>
<div id="ff-v-rev" class="ff-view" hidden>
    <div class="ff-split" id="ff-rwrap"><div class="card ff-main"><table class="tbl ff-tbl"><thead><tr><th>File</th><th>What was found</th><th>Leaves in</th><th>Actions</th></tr></thead><tbody id="ff-rrows"></tbody></table></div></div>
</div>
<div id="ff-v-srcv" class="ff-view" hidden>
    <div class="ff-split">
    <div class="card ff-main"><table class="tbl ff-tbl"><thead><tr><th>Source</th><th>Access</th><th>Status</th><th>Actions</th></tr></thead><tbody id="ff-srows"></tbody></table></div>
    <div class="card ff-aside" id="ff-sside" hidden><div class="card-b" id="ff-sform"></div></div>
  </div>
</div>
<div id="ff-v-act" class="ff-view" hidden>
  <div class="card" style="overflow-x:auto"><table class="tbl ff-tbl"><thead><tr><th>When</th><th>Who</th><th>What</th><th>File or folder</th></tr></thead><tbody id="ff-arows"></tbody></table></div>
</div>
"""

SCRIPT = """<script>
(function(){
var S={types:[],items:[],people:{},sel:null,keys:null,dirty:false,about:'',more:{},open:{},reveal:null};
var $=function(i){return document.getElementById(i)};
function el(tag,attrs){var e=document.createElement(tag);for(var k in attrs||{}){if(k==='text')e.textContent=attrs[k];else if(k in e&&k!=='list')e[k]=attrs[k];else e.setAttribute(k,attrs[k])}for(var i=2;i<arguments.length;i++){var c=arguments[i];if(c!=null)e.append(c)}return e}
function link(t,fn){return el('button',{type:'button',className:'ff-link',text:t,onclick:fn})}
var SRC={event:'Event',kept:'Kept from event',upload:'Manual upload',folder:'Folder'};
function day(d){return d?new Date(d+'T12:00:00').toLocaleDateString('en-GB',{day:'numeric',month:'short',year:'numeric'}):''}
var GROUPS=[['Passports',['Passport']],['Travel',['Flight','Hotel','Train','Car hire']],['Theatre and tickets',['Theatre','Tickets']],['Bookings',['Booking']],['Insurance',['Insurance']],['Licence and vehicle',['Driving licence','MOT','Vehicle']],['Money',['Invoice','Bank','Utility bill','Council tax','Tax','Payslip']],['Home',['Property','Warranty']],['School',['School']],['Medical',['Medical']],['Other',[]]];
function groupOf(i){var k=i.kinds||[],first=!i.typed&&k.indexOf('Passport')>=0?'Passport':k[0],g=GROUPS.filter(function(x){return x[1].indexOf(first)>=0})[0];return g?g[0]:first||'Other'}
function groupNames(list){var names=GROUPS.map(function(g){return g[0]}).slice(0,-1);list.map(groupOf).sort().forEach(function(n){if(n!=='Other'&&names.indexOf(n)<0)names.push(n)});return names.concat('Other')}
function note(i){if(i.missing)return 'File missing';if(i.offline)return 'Offline';if(i.cloud)return 'In the cloud only';if(!i.until)return '';
  return i.source==='event'?'Deletes after '+(groupOf(i)==='Travel'?'trip':'event'):'Deletes '+day(i.until)}
function order(a,b){return (a.when||'').localeCompare(b.when||'')||(a.about[0]||'~').localeCompare(b.about[0]||'~')||b.label.localeCompare(a.label,'en',{numeric:true})}
function chips(){var w=$('ff-about');w.textContent='';w.append(el('span',{className:'ff-l',style:'margin:0 .2rem 0 0',text:'About'}));
  [''].concat(Object.keys(S.people).map(function(k){return S.people[k]}),'Others').forEach(function(n){
    w.append(el('button',{type:'button',className:S.about===n?'on':'','aria-pressed':String(S.about===n),text:n||'Everyone',onclick:function(){S.about=n;chips();rows()}}))})}
function load(keepForm){return fetch('/api/ff/list').then(function(r){return r.json()}).then(function(d){
  if(!d.ok){toast(d.error,false);return}
  S.items=d.items;S.people=d.people;S.types=d.types||[];$('ff-t-rev').textContent=d.review?'Review ('+d.review+')':'Review';
  chips();var p=$('ff-person');if(!p.options.length){for(var k in d.people)p.append(el('option',{value:k,text:'View as: '+(k==='admin'?'Me (all files)':d.people[k])}))}
  if(!S.items.some(function(i){return i.key===S.sel}))S.sel=null;
  rows();if(!(keepForm&&S.dirty))detail();if(!$('ff-v-rev').hidden)loadReview()})}
function rows(){var b=$('ff-rows');b.textContent='';var src=$('ff-src').value,who=$('ff-person').value;
  var list=S.items.filter(function(i){return(!src||i.source===src)&&(who==='admin'||i.access.indexOf(who)>=0)&&(!S.about||(S.about==='Others'?i.other:i.about.indexOf(S.about)>=0))&&(!S.keys||S.keys.indexOf(i.key)>=0)});
  function full(t){return el('td',{colSpan:4},t)}
  groupNames(list).forEach(function(name){var mine=list.filter(function(i){return groupOf(i)===name}).sort(order);if(!mine.length)return;
    if(mine.some(function(i){return i.key===S.reveal})){S.open[name]=true;S.reveal=null}
    var open=!!S.keys||!!S.open[name];
    var head=el('button',{type:'button','aria-expanded':String(open),onclick:function(){S.open[name]=!open;rows()}},
      el('span',{text:open?'\u25be':'\u25b8'}),el('span',{text:name}),el('span',{className:'ff-cnt',text:mine.length}));
    b.append(el('tr',{className:'ff-g'},full(head)));
    if(!open)return;
    var all=S.more[name]||mine.findIndex(function(i){return i.key===S.sel})>=8,shown=mine.slice(0,all?300:8);
    shown.forEach(function(i){
      var circles=el('td',{className:'ff-circles'});Object.keys(S.people).forEach(function(k){var has=i.access.indexOf(k)>=0,t=S.people[k]+(has?' has access':' has no access');
        circles.append(el('span',{className:'ff-i'+(has?'':' no'),title:t,'aria-label':t,text:S.people[k][0]}))});
      var tr=el('tr',{tabIndex:0,'data-k':i.key,className:'ff-r'+(i.key===S.sel?' sel':'')},
        el('td',{className:'ff-n',title:i.file,text:i.label}),el('td',{className:'ff-who',text:i.about.join(', ')}),
        el('td',{className:'ff-note',title:i.until?'Deleted on '+day(i.until):'',text:note(i)}),circles);
      tr.onclick=function(){pick(i.key)};tr.onkeydown=function(e){if(e.key==='Enter')pick(i.key)};b.append(tr)});
    if(mine.length>shown.length)b.append(el('tr',{},full(all?el('span',{className:'ff-sub',text:'Showing 300 of '+mine.length+'. Search to narrow the list.'}):link('Show '+(mine.length-shown.length)+' more',function(){S.more[name]=true;rows()}))))});
  if(!list.length)b.append(el('tr',{},full(el('span',{text:S.items.length?'No files match.':'No files yet. Upload one, or attach one to an entry in Family Events.'}))))}
function pick(k){if(S.dirty&&k!==S.sel&&!confirm('Discard your unsaved changes?'))return;S.sel=k;S.dirty=false;rows();detail()}
function detail(){var box=$('ff-detail'),i=S.items.filter(function(x){return x.key===S.sel})[0];box.textContent='';S.dirty=false;
  if(!i){box.textContent='Select a file to see its details.';return}
  if(!i.loaded){box.textContent='Loading\u2026';fetch('/api/ff/item?key='+encodeURIComponent(i.key)).then(function(r){return r.json()}).then(function(d){if(d.ok){Object.assign(i,d.item);if(S.sel===i.key)detail()}else box.textContent=d.error});return}
  function dirty(){S.dirty=true}
  function label(t){box.append(el('div',{className:'ff-l',text:t}))}
  var title=el('input',{className:'ff-title',value:i.label||i.title,maxLength:120,'aria-label':'Title'});
  box.append(title,el('div',{className:'ff-sub'},i.file+' \\u00b7 '+SRC[i.source]+' \\u00b7 ',el('a',{className:'ff-link',href:'/api/ff/file?key='+encodeURIComponent(i.key),target:'_blank',rel:'noopener',text:'Preview'})));
  if(i.until)box.append(el('div',{className:'ff-sub ff-note',text:'Deleted on '+day(i.until)}));
  if(i.event){label('From the invite');box.append(el('div',{className:'ff-box ff-full'},el('div',{text:i.event}),el('div',{text:[day(i.when),i.time,i.location].filter(Boolean).join(', ')})))}
  if(i.source==='folder'){label('From the folder');box.append(el('div',{className:'ff-box ff-full'},el('div',{text:i.folder}),el('div',{className:'ff-sub',text:i.rel}),el('div',{className:'ff-sub',text:'Left where it is. Never changed or deleted.'})))}
  label('Nicknames');var nicks=i.nicknames.slice(),nw=el('div');box.append(nw);
  function drawNicks(){nw.textContent='';nicks.forEach(function(n,x){nw.append(el('button',{type:'button',className:'ff-chip',text:n+' \\u00d7','aria-label':'Remove nickname '+n,onclick:function(){nicks.splice(x,1);dirty();drawNicks()}}))});
    nw.append(link('+ Add',function(){var f=el('input',{className:'ff-box ff-full',placeholder:'Nickname, then Enter','aria-label':'New nickname',maxLength:40});
      function add(){var v=f.value.trim();if(v&&nicks.indexOf(v)<0){nicks.push(v);dirty()}drawNicks()}
      f.onkeydown=function(e){if(e.key==='Enter'){e.preventDefault();add()}};f.onblur=add;nw.append(f);f.focus()}))}
  drawNicks();
  label('Your notes');var notes=el('textarea',{className:'ff-box ff-full',rows:3,value:i.notes,maxLength:1000,placeholder:'Add context','aria-label':'Notes'});box.append(notes);
  label('Access');var acc=i.access.slice(),aw=el('div');box.append(aw);
  function drawAccess(){aw.textContent='';acc.forEach(function(k){aw.append(el('div',{className:'ff-row'},el('span',{text:S.people[k]+(i.base.indexOf(k)>=0?' \\u00b7 invited':k==='admin'?' \\u00b7 owner':' \\u00b7 added')}),
      link('Remove',function(){acc.splice(acc.indexOf(k),1);dirty();drawAccess()})))});
    var rest=Object.keys(S.people).filter(function(k){return acc.indexOf(k)<0});
    if(rest.length)aw.append(link('+ Add person',function(){this.remove();rest.forEach(function(k){aw.append(el('button',{type:'button',className:'ff-chip',text:'+ '+S.people[k],onclick:function(){acc.push(k);dirty();drawAccess()}}))})}))}
  aw.append(el('div',{className:'ff-box ff-full ff-row'},el('span',{text:acc.map(function(k){return S.people[k]}).join(' \\u00b7 ')}),link('Change',drawAccess)));
  var keep=null,exp=null;
  if(i.source==='event'||i.source==='kept'){label('Keeping');keep=el('input',{type:'checkbox',checked:i.keep});box.append(el('label',{className:'ff-ck'},keep,'Keep in library'))}
  if(i.source==='upload'||i.source==='kept'){label('Delete after (optional)');exp=el('input',{type:'date',className:'ff-box ff-full',value:i.expires||'','aria-label':'Expiry date'});box.append(exp)}
  function reset(field){return link('Reset to automatic',function(){var b={key:i.key};b[field]=null;api('/api/ff/save',b).then(function(d){if(!d.ok){toast(d.error,false);return}S.dirty=false;load()})})}
  label('Type');var kinds=i.kinds.slice(),kd=el('div'),kindsChanged=false;box.append(kd);
  function setKind(v){v=v.trim();if(!v)return;var known=S.types.filter(function(t){return t.toLowerCase()===v.toLowerCase()})[0];v=known||v;
    if(kinds.indexOf(v)<0){kinds.push(v);kindsChanged=true;dirty()}drawKinds()}
  function drawKinds(){kd.textContent='';kinds.forEach(function(k,x){kd.append(el('button',{type:'button',className:'ff-chip',text:k+' \\u00d7','aria-label':'Remove type '+k,onclick:function(){kinds.splice(x,1);kindsChanged=true;dirty();drawKinds()}}))});
    var pickT=el('select',{className:'ff-box ff-full','aria-label':'Add type'},el('option',{value:'',text:kinds.length?'Add another type\\u2026':'Choose a type\\u2026'}));
    S.types.filter(function(t){return kinds.indexOf(t)<0}).forEach(function(t){pickT.append(el('option',{value:t,text:t}))});
    pickT.append(el('option',{value:'+',text:'New type\\u2026'}));
    pickT.onchange=function(){if(pickT.value!=='+'){setKind(pickT.value);return}
      var f=el('input',{className:'ff-box ff-full',placeholder:'New type, then Enter','aria-label':'New type',maxLength:30});
      f.onkeydown=function(e){if(e.key==='Enter'){e.preventDefault();setKind(f.value)}};f.onblur=function(){if(f.parentNode){f.value.trim()?setKind(f.value):drawKinds()}};kd.replaceChild(f,pickT);f.focus()};
    kd.append(pickT)}
  drawKinds();
  if(i.edited.indexOf('kinds')>=0)box.append(reset('kinds'));
  label('Details');
  if(i.cloud)box.append(el('div',{className:'ff-sub',text:'This file is in the cloud only, so it is found by name. It is not downloaded just to read it.'}));
  else if(!i.read)box.append(el('div',{className:'ff-sub',text:'Still reading the file. It will appear shortly.'}));
  var det=el('textarea',{className:'ff-box ff-full',rows:Math.min(9,Math.max(3,i.details.length+1)),value:i.details.join('\\n'),placeholder:'One detail per line','aria-label':'Details'});box.append(det);
  if(i.edited.indexOf('details')>=0)box.append(reset('details'));
  label('Keywords');var keys=i.keywords.slice(),kw=el('div'),kwChanged=false;box.append(kw);
  function drawKeys(){kw.textContent='';keys.forEach(function(n,x){kw.append(el('button',{type:'button',className:'ff-chip',text:n+' \u00d7','aria-label':'Remove keyword '+n,onclick:function(){keys.splice(x,1);kwChanged=true;dirty();drawKeys()}}))});
    kw.append(link('+ Add',function(){var f=el('input',{className:'ff-box ff-full',placeholder:'Keyword, then Enter','aria-label':'New keyword',maxLength:60});
      function add(){var v=f.value.trim();if(v&&keys.indexOf(v)<0){keys.push(v);kwChanged=true;dirty()}drawKeys()}
      f.onkeydown=function(e){if(e.key==='Enter'){e.preventDefault();add()}};f.onblur=add;kw.append(f);f.focus()}))}
  drawKeys();
  if(i.edited.indexOf('keywords')>=0)box.append(reset('keywords'));
  if(i.refs.length){label('References (stay on this Mac)');var rf=el('div',{className:'ff-box ff-full'});i.refs.forEach(function(r){rf.append(el('div',{className:'ff-sub',text:r}))});box.append(rf)}
  function send(){if(!acc.length){toast('Add at least one person. Nothing was saved.',false);return}
    var body={key:i.key,nicknames:nicks,notes:notes.value,access:acc};if(title.value!==(i.label||i.title))body.title=title.value;
    var lines=det.value.split('\\n').map(function(x){return x.trim()}).filter(Boolean);
    if(lines.join('\\n')!==i.details.join('\\n'))body.details=lines;
    if(kwChanged)body.keywords=keys;
    if(kindsChanged)body.kinds=kinds;
    if(keep&&keep.checked!==i.keep)body.keep=keep.checked;if(exp)body.expires=exp.value;
    api('/api/ff/save',body).then(function(d){if(!d.ok){toast(d.error,false);return}S.dirty=false;S.sel=d.key;toast('Saved');load()})}
  var row=el('div',{className:'ff-acts'},el('button',{className:'btn btn-p ff-btn',text:'Save',onclick:function(){send()}}));
  if(i.source==='upload'||i.source==='kept')row.append(el('button',{className:'btn btn-g ff-btn',text:'Delete',onclick:function(){
    if(!confirm('Delete "'+i.title+'" from Family Files? This cannot be undone.'))return;
    api('/api/ff/delete',{key:i.key}).then(function(d){if(!d.ok){toast(d.error,false);return}S.sel=null;S.dirty=false;load()})}}));
  box.append(row);box.oninput=dirty}
var t;function find(){clearTimeout(t);t=setTimeout(function(){var q=$('ff-q').value.trim(),who=$('ff-person').value;
  if(!q){S.keys=null;rows();return}
  fetch('/api/ff/search?q='+encodeURIComponent(q)+'&person='+who).then(function(r){return r.json()}).then(function(d){S.keys=d.keys||[];rows()})},250)}
$('ff-q').oninput=find;$('ff-src').onchange=rows;$('ff-person').onchange=function(){find();rows()};
$('ff-up').onclick=function(){$('ff-file').click()};
$('ff-file').onchange=function(){var f=this.files[0];this.value='';if(!f)return;
  if(f.size>=20*1024*1024){toast('Files must be under 20 MB, so it was not added.',false);return}
  var fd=new FormData();fd.append('file',f);
  fetch('/api/ff/upload',{method:'POST',body:fd}).then(function(r){return r.json()}).then(function(d){
    if(!d.ok){toast(d.error,false);return}S.sel=S.reveal=d.key;S.dirty=false;toast('Uploaded');load()})};

var V={src:null,form:null};
function show(v){['lib','rev','srcv','act'].forEach(function(n){$('ff-v-'+n).hidden=n!==v;$('ff-t-'+n).className=n===v?'on':'';var bar=$('ff-b-'+n);if(bar)bar.hidden=n!==v});
  if(v==='lib')load(true);var side=$('ff-side');$(v==='rev'?'ff-rwrap':'ff-wrap').append(side);side.hidden=false;if(v==='rev'){side.hidden=true;S.dirty=false;loadReview()}if(v==='srcv')loadSources();if(v==='act')loadActivity()}
$('ff-t-lib').onclick=function(){show('lib')};$('ff-t-rev').onclick=function(){show('rev')};
function mark(body){return api('/api/ff/reviewed',body).then(function(d){if(!d.ok)toast(d.error,false)})}
function count(n){$('ff-t-rev').textContent=n?'Review ('+n+')':'Review'}
function loadReview(){fetch('/api/ff/review').then(function(r){return r.json()}).then(function(d){if(!d.ok){toast(d.error,false);return}var b=$('ff-rrows');b.textContent='';count(d.total);
  d.items.forEach(function(i){var tr=el('tr',{tabIndex:0,'data-k':i.key,className:!$('ff-side').hidden&&i.key===S.sel?'sel':''},el('td',{},el('b',{text:i.label||i.title}),el('div',{className:'ff-sub',text:i.file})),
    el('td',{},el('div',{},...i.kinds.map(function(k){return el('span',{className:'ff-chip',text:k})})),...i.details.slice(0,4).map(function(x){return el('div',{className:'ff-sub',text:x})})),
    el('td',{text:i.hours+' h'}),
    el('td',{},link('Done',function(){mark({keys:[i.key]}).then(loadReview)})));
    tr.onclick=function(e){if(e.target.tagName!=='BUTTON')quick(i.key)};tr.onkeydown=function(e){if(e.key==='Enter'&&e.target===tr)quick(i.key)};b.append(tr)});
  if(!d.items.length)b.append(el('tr',{},el('td',{colSpan:4,text:'Nothing new.'})))})}
function quick(k){if(S.dirty&&k!==S.sel&&!confirm('Discard your unsaved changes?'))return;S.sel=k;S.dirty=false;
  var go=function(){$('ff-side').hidden=false;detail();$('ff-rrows').querySelectorAll('tr').forEach(function(r){r.className=r.getAttribute('data-k')===k?'sel':''})};
  if(S.items.some(function(x){return x.key===k}))go();else load().then(go)}
$('ff-rall').onclick=function(){mark({all:true}).then(loadReview)};$('ff-t-srcv').onclick=function(){show('srcv')};$('ff-t-act').onclick=function(){show('act')};
function loadActivity(){fetch('/api/ff/activity').then(function(r){return r.json()}).then(function(d){var b=$('ff-arows');b.textContent='';
  (d.rows||[]).forEach(function(a){b.append(el('tr',{},el('td',{text:new Date(a.at).toLocaleString('en-GB',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'})}),el('td',{text:a.who}),
    el('td',{},el('b',{text:a.action}),el('div',{className:'ff-sub',text:a.detail})),el('td',{text:a.item})))});
  if(!(d.rows||[]).length)b.append(el('tr',{},el('td',{colSpan:4,text:'Nothing recorded yet. Changes made from now on appear here.'})))})}
function post(body){return api('/api/ff/source',body).then(function(d){if(!d.ok)toast(d.error,false);else loadSources();return d})}
function loadSources(){return fetch('/api/ff/sources').then(function(r){return r.json()}).then(function(d){if(!d.ok){toast(d.error,false);return}V.src=d;S.people=d.people;
  var p=$('ff-sview');if(!p.options.length){p.append(el('option',{value:'',text:'View: All people'}));for(var k in d.people)p.append(el('option',{value:k,text:'View: '+d.people[k]}))}sourceRows()})}
function chipsOf(a){var td=el('td');a.forEach(function(k){td.append(el('span',{className:'ff-chip',text:V.src.people[k]}))});return td}
function sourceRows(){var b=$('ff-srows'),who=$('ff-sview').value;b.textContent='';
  [['Event attachments','Built in \u00b7 follows each invite',V.src.events],['Manual uploads','Built in',V.src.uploads]].forEach(function(r){
    b.append(el('tr',{},el('td',{},el('b',{text:r[0]}),el('div',{className:'ff-sub',text:r[1]})),el('td',{text:'Per file'}),el('td',{text:r[2]+(r[2]===1?' file':' files')}),el('td',{text:'Built in'})))});
  V.src.sources.filter(function(s){return!who||s.access.indexOf(who)>=0}).forEach(function(s){
    var state=el('td',{},el('div',{className:s.offline?'ff-warn':'',text:s.paused?'Paused':s.offline?s.offline:s.scanned?s.count+(s.count===1?' file':' files'):'Scanning\u2026'}),
      el('div',{className:'ff-sub',text:s.offline?'Index kept':s.full?'Limit of 5000 reached':s.scanned?'Scanned '+s.scanned.slice(11,16):''}));
    var name=el('td',{},el('b',{text:s.label}),el('div',{className:'ff-sub',text:s.rel.split('/').join(' / ')+(s.subfolders?' \u00b7 with subfolders':'')}),s.nested?el('div',{className:'ff-sub',text:'Overrides the folder above'}):null);
    if(s.nested)name.style.paddingLeft=(1+s.nested*1.5)+'rem';
    var acts=el('td',{},link('Edit',function(){form(s)}),' \u00b7 ',link(s.paused?'Resume':'Pause',function(){post({do:'update',id:s.id,paused:!s.paused})}),' \u00b7 ',
      link(s.offline?'Retry':'Scan now',function(){post({do:'scan',id:s.id}).then(function(){toast('Scanning')})}));
    b.append(el('tr',{},name,chipsOf(s.access),state,acts))})}
$('ff-sview').onchange=sourceRows;
function form(s){var box=$('ff-sform');box.textContent='';$('ff-sside').hidden=false;V.form=s||true;
  function label(t){box.append(el('div',{className:'ff-l',text:t}))}
  function tick(text,on){var c=el('input',{type:'checkbox',checked:on});box.append(el('label',{className:'ff-ck'},c,text));return c}
  function close(){$('ff-sside').hidden=true;V.form=null}
  box.append(el('b',{text:s?s.label:'Add source'}));
  var kind='nas',picked='';
  if(!s){label('Type');var tb=el('div',{className:'ff-acts'});box.append(tb);label('Choose a folder');var tree=el('div',{className:'ff-box ff-full ff-tree'});box.append(tree);
    var types={nas:'NAS',mac:'Mac folder'};
    function folders(path,into,depth){fetch('/api/ff/browse?kind='+kind+'&path='+encodeURIComponent(path)).then(function(r){return r.json()}).then(function(d){
      if(!d.ok){toast(d.error,false);return}
      if(!d.folders.length&&!depth)into.append(el('div',{className:'ff-sub',text:'Nothing is connected here.'}));
      d.folders.forEach(function(n){var full=path?path+'/'+n:n,kids=el('div'),btn=el('button',{type:'button',text:n});btn.style.paddingLeft=(.4+depth)+'rem';
        btn.onclick=function(){tree.querySelectorAll('.sel').forEach(function(x){x.classList.remove('sel')});btn.classList.add('sel');picked=full;
          if(kids.childNodes.length)kids.textContent='';else folders(full,kids,depth+1)};
        into.append(btn,kids)})})}
    function types_(){tb.textContent='';Object.keys(types).forEach(function(k){tb.append(el('button',{type:'button',className:'btn '+(k===kind?'btn-p':'btn-g'),text:types[k],onclick:function(){kind=k;picked='';types_()}}))});tree.textContent='';folders('',tree,0)}
    types_()}
  else box.append(el('div',{className:'ff-sub',text:s.rel}));
  var sub=tick('Include subfolders',s?s.subfolders:true);
  label('Who can access');var who={};Object.keys(V.src.people).forEach(function(k){who[k]=tick(V.src.people[k],s?s.access.indexOf(k)>=0:k==='admin');});
  label('Index');var docs=tick('Documents (PDF, Word, Excel, text)',s?s.docs:true),imgs=tick('Images and scans',s?s.images:true);box.append(el('div',{className:'ff-sub',text:'Video is always skipped. Nothing in the folder is changed or deleted.'}));
  var go=el('button',{className:'btn btn-p ff-btn',text:s?'Save':'Add source',onclick:function(){
    if(!Object.keys(who).some(function(k){return who[k].checked})){toast('Tick at least one person. Nothing was saved.',false);return}
    var body={do:s?'update':'add',access:Object.keys(who).filter(function(k){return who[k].checked}),subfolders:sub.checked,docs:docs.checked,images:imgs.checked};
    if(s)body.id=s.id;else{if(!picked){toast('Choose a folder first.',false);return}body.type=kind;body.path=picked}
    post(body).then(function(d){if(d.ok){close();toast(s?'Saved':'Source added')}})}});
  var row=el('div',{className:'ff-acts'},go,el('button',{className:'btn btn-g ff-btn',text:'Cancel',onclick:close}));
  if(s)row.append(el('button',{className:'btn btn-g ff-btn',text:'Remove source',onclick:function(){
    if(!confirm('Remove "'+s.label+'" from Family Files? The folder and its files are not touched.'+(s.nested?' Its files will then follow the access of the folder above.':'')))return;
    post({do:'remove',id:s.id}).then(function(d){if(d.ok)close()})}}));
  box.append(row)}
$('ff-sadd').onclick=function(){form(null)};
load();setInterval(function(){
  if(!$('ff-v-lib').hidden&&S.items.some(function(i){return!i.read&&!i.missing}))load(true);
  if(!$('ff-v-srcv').hidden&&V.src&&V.src.sources.some(function(s){return!s.scanned&&!s.paused}))loadSources()},5000);
})();
</script>"""
