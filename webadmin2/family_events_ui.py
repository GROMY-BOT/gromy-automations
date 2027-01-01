"""
MYAPP-SVR v2 - Family Events page (front end)
webadmin2/family_events_ui.py

"""

SKELETON = """
<div class="btn-row" id="fe-head" style="margin-bottom:.6rem"></div>
<div class="fe-header">
<div class="fe-toprow"><div class="tabs fe-tabs" id="fe-tabs"></div><div class="fe-actions" id="fe-actions"></div></div>
<div id="fe-bar" class="fe-bar"></div>
</div>
<div id="fe-body"><div class="card"><div class="card-b" style="color:var(--t2)">Loading...</div></div></div>
<div id="fe-modal" class="fe-modal" style="display:none"></div>
"""

SCRIPT = r"""
<style>
.fe-tabs{flex-wrap:wrap;gap:0}
.fe-tabs .tab{white-space:nowrap}
.fe-bar{display:flex;gap:.6rem;align-items:center;flex-wrap:wrap;margin-bottom:.8rem;font-size:.78rem;color:var(--t2)}
.fe-bar label{display:inline-flex;gap:.3rem;align-items:center;cursor:pointer}
.fe-header{background:linear-gradient(135deg,rgba(34,89,107,.92),rgba(18,52,72,.88));border:1px solid rgba(94,200,224,.28);border-radius:14px;padding:.35rem 1rem .8rem;margin-bottom:.9rem;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);box-shadow:0 6px 24px rgba(0,0,0,.35)}
.fe-header .tabs{border-bottom:none;margin-bottom:0}
.fe-header .tab{color:rgba(255,255,255,.72)}
.fe-header .tab:hover,.fe-header .tab.active{color:#fff}
.fe-header .fe-bar{margin:.3rem 0 0;padding-top:.7rem;border-top:1px solid rgba(255,255,255,.14);color:rgba(255,255,255,.8)}
.fe-header .fe-bar:empty{display:none}
.fe-header .fe-in{background:rgba(0,0,0,.28);border-color:rgba(255,255,255,.2)}
.fe-header .fe-bar{align-items:stretch}
.fe-header .fe-bar .fe-in{font-size:.95rem}
.fe-toprow{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap}
.fe-toprow .fe-tabs{flex:1 1 auto}
.fe-actions{display:flex;gap:.5rem;align-items:center}
.fe-dis{opacity:.4;cursor:not-allowed}
.fe-selbar{display:flex;gap:.6rem;align-items:center;margin-bottom:.6rem;font-size:.85rem}
.fe-list input[type=checkbox]{width:1rem;height:1rem;cursor:pointer}
.fe-actions{gap:.6rem}
.fe-actions .btn{font-size:.85rem;padding:.42rem .9rem;line-height:1.2}
.fe-in{background:rgba(255,255,255,.06);border:1px solid var(--cb);border-radius:8px;color:var(--text);font-size:.8rem;padding:.4rem .6rem;outline:none}
.fe-in:focus{border-color:var(--acc)}
.fe-d{font-weight:600;white-space:nowrap}
.fe-s{font-size:.72rem;color:var(--t2)}
.fe-t{font-weight:600}
.fe-x{display:table-row}
.fe-det{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.6rem 1.4rem;padding:.2rem 0}
.fe-det b{display:block;font-size:.65rem;text-transform:uppercase;letter-spacing:.06em;color:var(--t3);font-weight:600}
.fe-banner{margin:.4rem 0;padding:.5rem .7rem;border-radius:8px;font-size:.76rem;border:1px solid}
.fe-banner.warn{background:rgba(245,158,11,.1);border-color:rgba(245,158,11,.3);color:#fbbf24}
.fe-banner.info{background:rgba(74,124,247,.1);border-color:rgba(74,124,247,.3);color:#9db8fa}
.fe-cancelled td{opacity:.5}
.fe-modal{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:500;display:flex;justify-content:flex-end}
.fe-panel{width:min(1100px,100%);height:100%;overflow-y:auto;background:var(--bg2);border-left:1px solid var(--cb);padding:1.2rem 1.3rem 2rem}
.fe-panel.wide{width:min(1320px,96vw)}
.fe-top{display:grid;grid-template-columns:1fr;gap:1rem 1.6rem;align-items:start;margin-bottom:1rem;padding-bottom:.9rem;border-bottom:1px solid var(--cb)}
.fe-two{display:grid;grid-template-columns:1fr;gap:0 1.6rem;align-items:start}
@media(min-width:900px){.fe-panel .fe-grid{grid-template-columns:repeat(3,minmax(0,1fr))}.fe-top{grid-template-columns:minmax(0,1fr) minmax(0,2fr)}.fe-two{grid-template-columns:1fr 1fr}}
.fe-panel h3{font-size:1rem;margin-bottom:.9rem;display:flex;justify-content:space-between;align-items:center}
.fe-grid{display:grid;grid-template-columns:1fr 1fr;gap:.7rem .9rem}
.fe-grid .full{grid-column:1/-1}
.fe-sec{margin:1rem 0 .4rem;font-size:.68rem;text-transform:uppercase;letter-spacing:.08em;color:var(--t3);font-weight:700;border-top:1px solid var(--cb);padding-top:.8rem}
.fe-chk{display:inline-flex;gap:.35rem;align-items:center;margin-right:.9rem;font-size:.8rem;cursor:pointer}
.fe-rem{display:flex;gap:.4rem;align-items:center;margin-bottom:.4rem;flex-wrap:wrap}
.fe-rem .fe-in{padding:.3rem .45rem}
.fe-errs{background:rgba(239,68,68,.1);border:1px solid rgba(239,68,68,.3);color:#f87171;border-radius:8px;padding:.5rem .8rem;font-size:.78rem;margin:.6rem 0;display:none}
.fe-errs ul{margin-left:1rem}
.fe-warns{background:rgba(245,158,11,.08);border:1px solid rgba(245,158,11,.25);color:#fbbf24;border-radius:8px;padding:.5rem .8rem;font-size:.76rem;margin:.6rem 0;display:none}
.fe-prev{background:rgba(255,255,255,.04);border:1px solid var(--cb);border-radius:8px;padding:.6rem .8rem;margin-top:.5rem;font-size:.78rem;display:none}
.fe-prev pre{white-space:pre-wrap;font-family:inherit;margin:.15rem 0 .55rem;color:var(--text)}
.fe-hint{font-size:.7rem;color:var(--t3);margin-top:.2rem}
.fe-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:.9rem}
.fe-card{background:var(--card-bg);border:1px solid var(--cb);border-radius:12px;padding:1rem;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px)}
.fe-card h4{font-size:.9rem;margin-bottom:.3rem}
.fe-rv{background:var(--card-bg);border:1px solid var(--cb);border-radius:10px;margin-bottom:.45rem;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px)}
.fe-rv-h{display:flex;align-items:center;gap:.7rem;flex-wrap:wrap;padding:.6rem .8rem;cursor:pointer}
.fe-rv-when{font-size:.78rem;color:var(--t2);min-width:9.5rem}
.fe-rv-t{font-size:.88rem;font-weight:600;flex:1;min-width:12rem}
.fe-rv-b{display:flex;gap:.4rem;margin-left:auto}
.fe-rv-d{padding:.1rem .8rem .7rem 2.3rem}
.fe-rv-g{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:.7rem 1.4rem}
.fe-rv-g b{display:block;font-size:.65rem;text-transform:uppercase;letter-spacing:.06em;color:var(--t3);font-weight:600;margin-bottom:.1rem}
.fe-rv-g div{font-size:.82rem}
.fe-rv-w{grid-column:1/-1}
.fe-rv-bar{display:flex;align-items:center;gap:.7rem;flex-wrap:wrap;margin-bottom:.6rem}
.fe-names span{display:inline-block;margin:0 .3rem .25rem 0}
.fe-up td{vertical-align:top}
.fe-ok{color:#4ade80}.fe-bad{color:#f87171}.fe-mut{color:var(--t3)}
.fe-datef{display:flex;gap:.4rem;align-items:center}
.fe-datef .fc{flex:1;min-width:0}
.fe-hidden{position:absolute;opacity:0;width:1px;height:1px}
.fc.fe-badin{border-color:#f87171}
.fe-s1{margin-bottom:.4rem}
.fe-dd{position:relative}
.fe-dd-btn{display:flex;justify-content:space-between;align-items:center;text-align:left;cursor:pointer;width:100%}
.fe-dd-car{opacity:.7;margin-left:.6rem}
.fe-dd-list{position:absolute;left:0;right:0;top:100%;margin-top:3px;overflow-y:auto;background:var(--bg2);border:1px solid var(--acc);border-radius:8px;z-index:30;box-shadow:0 10px 28px rgba(0,0,0,.5)}
.fe-dd-opt{padding:.5rem .8rem;cursor:pointer;font-size:1rem}
.fe-dd-opt.hi{background:rgba(74,124,247,.28)}
.fe-dd-opt.sel{font-weight:700}
.fe-row2{display:grid;grid-template-columns:1fr 1fr;gap:.8rem 1.2rem;margin-bottom:.8rem;align-items:start}
.fe-row1{margin-bottom:.8rem}
.fe-panel{font-size:1.05rem}
.fe-panel .fl{font-size:.9rem;margin-bottom:.2rem}
.fe-panel .fc,.fe-panel .fe-in,.fe-panel select,.fe-panel textarea,.fe-panel input{font-size:1.05rem}
.fe-panel .btn{font-size:.95rem}
.fe-chk{font-size:1rem}
.fe-sec{font-size:.8rem}
.fe-hint,.fe-s{font-size:.85rem}
.fe-in{font-size:.95rem}
.fe-list td,.fe-list th{font-size:1rem}
.fe-t{font-size:1.05rem}
.fe-d{font-size:1rem}
.fe-actions .btn{font-size:.95rem}
.fe-bar{font-size:.9rem}
.fe-errs,.fe-warns,.fe-prev{font-size:.9rem}
.bdg{font-size:.78rem}
[data-tip]{position:relative;cursor:default}
[data-tip]::after{content:attr(data-tip);position:absolute;bottom:calc(100% + 4px);left:50%;transform:translateX(-50%);background:rgba(0,0,0,.85);color:#fff;font-size:.65rem;white-space:nowrap;padding:.2rem .45rem;border-radius:4px;pointer-events:none;opacity:0;transition:opacity .15s}
[data-tip]:hover::after{opacity:1}
@media(max-width:768px){.fe-row2{grid-template-columns:1fr}}
@media(max-width:768px){.fe-grid{grid-template-columns:1fr}.fe-panel{padding:1rem}.fe-list th:nth-child(3),.fe-list td:nth-child(3){display:none}}
.btn-ai1{background:#6e9fff;color:#fff;border:none;box-shadow:0 3px 0 #3b65c9}.btn-ai1:hover{background:#7eabff}.btn-ai1:active{transform:translateY(2px);box-shadow:0 1px 0 #3b65c9}.btn-ai2{background:#587ef8;color:#fff;border:none;box-shadow:0 3px 0 #3055c0}.btn-ai2:hover{background:#678bfa}.btn-ai2:active{transform:translateY(2px);box-shadow:0 1px 0 #3055c0}
</style>
<script>
(function(){
'use strict';
const $ = (s, el) => (el||document).querySelector(s);
const esc = s => String(s==null?'':s).replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const DOW=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'], MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const NAMES={admin:'Admin',adult2:'Adult2',child1:'Child1',family:'Family'};
const MSG_TOKENS=['{title}','{time}','{date}','{place}','{when}'];
function insertToken(ta,tok){
  if(!ta) return;
  const s=ta.selectionStart, e=ta.selectionEnd;
  ta.value=ta.value.slice(0,s)+tok+ta.value.slice(e);
  ta.selectionStart=ta.selectionEnd=s+tok.length;
  ta.focus(); ta.dispatchEvent(new Event('input'));
}
function tokenChips(taId){
  return '<div class="fe-tokens" data-ta="'+taId+'" style="display:flex;flex-wrap:wrap;gap:.25rem;margin-bottom:.3rem">'
    +MSG_TOKENS.map(t=>'<span class="bdg b-muted fe-tok" data-tok="'+t+'" style="cursor:pointer;user-select:none">'+t+'</span>').join('')+'</div>';
}
document.addEventListener('click',function(ev){
  const chip=ev.target.closest('.fe-tok');
  if(!chip) return;
  const wrap=chip.closest('.fe-tokens');
  if(!wrap) return;
  const taId=wrap.dataset.ta;
  const ta=$(taId)||document.querySelector('[data-tip-ta="'+taId+'"]');
  insertToken(ta, chip.dataset.tok);
});
const REFRESH_MS=5*60*1000;
let D=null, tab='all', view='upcoming', typeSel='all', q='', sel=new Set(), deleting=false;
const opened=new Set();
let F=null;   // form state
let U=null;   // upload state

async function call(method,url,body,form){
  const opt={method,headers:{}};
  if(form){opt.body=form}else if(body!==undefined){opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(body)}
  let r;
  try{r=await fetch(url,opt)}catch(e){return {ok:false,error:'Could not reach the server.'}}
  if(r.status===401){location.href='/login';return {ok:false,error:'Please log in again.'}}
  try{return await r.json()}catch(e){return {ok:false,error:'Unexpected reply from the server.'}}
}
function note(msg,ok){ if(typeof toast==='function') toast(msg,ok!==false); else alert(msg); }

function pd(s){const p=s.split('-').map(Number);return new Date(p[0],p[1]-1,p[2])}
function fd(s){ if(!s) return ''; const d=pd(s); const y=pd(D.today).getFullYear(); return DOW[d.getDay()]+' '+d.getDate()+' '+MON[d.getMonth()]+(d.getFullYear()!==y?' '+d.getFullYear():'') }
function alertLabel(m){ const a=D.vocab.alerts.find(x=>x.m===m); return a?a.label:(m==null?'No alert':m+' minutes before') }
function emoji(t){ return (D.vocab.emoji[t]||'📌') }
function meOwner(){ return D.me.owner }
function fullAccess(){ return D.me.is_admin || D.me.level==='full' }

// ─── load / render ───────────────────────────────────────────────────────────
async function load(keepTab){
  const r=await call('GET','/api/fe/bootstrap');
  if(!r.ok){ $('#fe-body').innerHTML='<div class="card"><div class="card-b fe-bad">'+esc(r.error||'Could not load')+'</div></div>'; return }
  D=r;
  if(!keepTab || !D.tabs.some(t=>t.id===tab)) tab='all';
  render();
}
function render(){ renderHead(); renderTabs(); renderBar(); renderBody() }

function renderHead(){
  let h='';
  if(D.me.level==='view' && !D.me.is_admin) h+='<span class="bdg b-muted">Read only</span>';
  else if(D.me.level==='limited' && !D.me.is_admin) h+='<span class="bdg b-info">You can add and change entries on your own tab</span>';
  $('#fe-head').innerHTML=h; $('#fe-head').style.display=h?'flex':'none';
}
function tabCount(id){
  const live=D.entries.filter(e=>!e.cancelled && !e.past);
  if(id==='all') return live.length;
  if(id.startsWith('p:')) return live.filter(e=>e.section==='personal'&&e.owner===id.slice(2)).length;
  if(D.vocab.sections.includes(id)) return live.filter(e=>e.section===id).length;
  return null;
}
function renderTabs(){
  $('#fe-tabs').innerHTML=D.tabs.filter(t=>!D.vocab.sections.includes(t.id)).map(t=>{
    let c=tabCount(t.id); let b='';
    if(t.badge) b=' <span class="bdg b-warn">'+t.badge+'</span>';
    else if(c!=null && c>0) b=' <span class="fe-mut" style="font-size:.68rem">'+c+'</span>';
    return '<div class="tab '+(t.id===tab?'active':'')+'" data-tab="'+esc(t.id)+'">'+esc(t.label)+b+'</div>';
  }).join('');
  document.querySelectorAll('#fe-tabs .tab').forEach(el=>el.onclick=()=>{tab=el.dataset.tab;q='';typeSel='all';render()});
}
function canCreateHere(){
  if(tab==='all') return fullAccess();
  if(tab.startsWith('p:')) return fullAccess() || (D.me.level==='limited' && D.me.owner===tab.slice(2));
  if(D.vocab.sections.includes(tab)) return fullAccess();
  return false;
}
// The Excel template / upload that goes with what is on screen: one for everything (the Type column decides),
// one for the TV list, and one for each personal tab.
function tabSection(){
  if(tab.startsWith('p:')) return 'personal';
  if(typeSel==='__tv') return 'tv';
  return 'all';
}
function tabOwner(){ return tab.startsWith('p:')?tab.slice(2):null }

function typeOptions(){
  const o=[['all','All types']].concat((D.vocab.types||[]).map(t=>[t,emoji(t)+' '+t]));
  if(!tab.startsWith('p:')) o.push(['__tv','📺 TV']);
  return o;
}
function renderBar(){
  const isList = (tab==='all' || tab.startsWith('p:') || D.vocab.sections.includes(tab));
  if(!isList){ $('#fe-bar').innerHTML=''; $('#fe-actions').innerHTML=''; return }
  let h='<input class="fe-in" id="fe-q" placeholder="Search" value="'+esc(q)+'" style="width:190px">';
  h+='<select class="fe-in" id="fe-view" style="width:auto">'+[['upcoming','Upcoming'],['past','Past'],['cancelled','Cancelled']].map(o=>'<option value="'+o[0]+'"'+(view===o[0]?' selected':'')+'>'+o[1]+'</option>').join('')+'</select>';
  h+='<select class="fe-in" id="fe-type" style="width:auto">'+typeOptions().map(o=>'<option value="'+esc(o[0])+'"'+(typeSel===o[0]?' selected':'')+'>'+esc(o[1])+'</option>').join('')+'</select>';
  h+='<span style="flex:1"></span>';
  const ts=tabSection(), can=canCreateHere();
  let a='';
  if(can){
    a+='<button class="btn btn-ai1 btn-sm" id="fe-ai">+AI</button>';
    a+='<button class="btn btn-ai2 btn-sm" id="fe-ai-multi">++AI Multi</button>';
    a+='<button class="btn btn-p btn-sm" id="fe-add">+ Add</button>';
  }
  $('#fe-actions').innerHTML=a;
  $('#fe-bar').innerHTML=h;
  $('#fe-q').oninput=e=>{q=e.target.value;renderBody(true)};
  $('#fe-view').onchange=e=>{view=e.target.value;renderBody()};
  $('#fe-type').onchange=e=>{typeSel=e.target.value;renderBar();renderBody()};
  if($('#fe-ai')) $('#fe-ai').onclick=()=>openAiModal();
  if($('#fe-add')) $('#fe-add').onclick=()=>openForm(null);
  if($('#fe-ai-multi')) $('#fe-ai-multi').onclick=()=>openAiMultiModal();
}


function openAiMultiModal(){
  if($('#fe-aim-modal')) return;
  const m=document.createElement('div');
  m.id='fe-aim-modal';
  m.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:9000;display:flex;align-items:center;justify-content:center';
  m.innerHTML='<div style="background:#1b2d3a;border:2px solid rgba(94,200,224,.4);border-radius:16px;padding:2.5rem 3rem;width:min(680px,96vw);max-height:80vh;overflow-y:auto;box-shadow:0 12px 48px rgba(0,0,0,.6)">'
    +'<h4 style="margin:0 0 .5rem;color:var(--t1)">++AI Multi Entry</h4>'
    +'<p style="font-size:.9rem;color:var(--t2);margin-bottom:.75rem">Paste text containing multiple events, or upload a document. AI will extract all events and queue them for review.</p>'
    +'<label style="font-size:.85rem;color:var(--t2);display:block;margin-bottom:.3rem">Paste text <span style="color:var(--t3)">(optional if uploading a document)</span></label>'
    +'<textarea id="fe-aim-txt" rows="8" style="width:100%;box-sizing:border-box;resize:vertical;background:#0d1c26;border:1px solid rgba(94,200,224,.28);border-radius:8px;padding:.5rem;color:#e2eef5;font-size:.9rem" placeholder="Paste booking confirmation, schedule, itinerary\u2026"></textarea>'
    +'<div style="margin-top:.9rem">'
    +'<label style="font-size:.85rem;color:var(--t2);display:block;margin-bottom:.3rem">Or upload a document</label>'
    +'<input type="file" id="fe-aim-file" accept=".pdf,.docx,.xlsx,.csv,.txt,.ics" style="font-size:.85rem;color:var(--t2)">'
    +'<div style="font-size:.78rem;color:var(--t3);margin-top:.25rem">Accepts: PDF \u00b7 Word \u00b7 Excel \u00b7 CSV \u00b7 TXT \u00b7 ICS</div>'
    +'<div id="fe-aim-ferr" style="color:#f87171;font-size:.82rem;margin-top:.25rem;display:none"></div>'
    +'</div>'
    +'<div id="fe-aim-err" style="color:#f87171;font-size:.85rem;margin:.5rem 0;display:none"></div>'
    +'<div style="display:flex;gap:.5rem;margin-top:.9rem;justify-content:flex-end">'
    +'<button class="btn btn-g btn-sm" id="fe-aim-cancel">Cancel</button>'
    +'<button class="btn btn-p btn-sm" id="fe-aim-ok" disabled>Parse \u2192</button>'
    +'</div></div>';
  document.body.appendChild(m);
  setTimeout(()=>$('#fe-aim-txt')&&$('#fe-aim-txt').focus(),50);
  $('#fe-aim-cancel').onclick=()=>m.remove();
  m.onclick=e=>{if(e.target===m)m.remove()};
  const MAX_FILE=10*1024*1024;
  const ACCEPTED=['.pdf','.docx','.xlsx','.csv','.txt','.ics'];
  function aimUpdate(){
    const hasText=($('#fe-aim-txt').value||'').trim().length>0;
    const hasFile=($('#fe-aim-file').files||[]).length>0;
    const hasErr=$('#fe-aim-ferr').style.display!=='none';
    $('#fe-aim-ok').disabled=(!hasText&&!hasFile)||hasErr;
  }
  $('#fe-aim-txt').oninput=aimUpdate;
  $('#fe-aim-file').onchange=()=>{
    const f=($('#fe-aim-file').files||[])[0];
    const errEl=$('#fe-aim-ferr');
    if(!f){errEl.style.display='none';aimUpdate();return;}
    const ext='.'+f.name.split('.').pop().toLowerCase();
    if(f.size>MAX_FILE){errEl.textContent='File too large (10 MB limit).';errEl.style.display='';aimUpdate();return;}
    if(!ACCEPTED.includes(ext)){errEl.textContent='Unsupported file type. Accepted: PDF \u00b7 Word \u00b7 Excel \u00b7 CSV \u00b7 TXT \u00b7 ICS';errEl.style.display='';aimUpdate();return;}
    errEl.style.display='none';aimUpdate();
  };
  $('#fe-aim-ok').onclick=async()=>{
    const txt=($('#fe-aim-txt').value||'').trim();
    const f=($('#fe-aim-file').files||[])[0];
    const errEl=$('#fe-aim-err');
    $('#fe-aim-ok').disabled=true;
    $('#fe-aim-ok').textContent='Parsing\u2026';
    errEl.style.display='none';
    const fd=new FormData();
    if(txt) fd.append('text',txt);
    if(f) fd.append('file',f);
    const r=await call('POST','/api/fe/ai_multi',undefined,fd);
    m.remove();
    if(!r.ok){note((r.error||'Parse failed.'),'err');return;}
    const queued=r.queued||0;
    const excs=r.exceptions||[];
    if(queued===0&&excs.length===0){
      note('Nothing was returned by the AI. Try again or use + Add.');
      return;
    }
    if(excs.length>0){
      showExceptionWindow(queued,excs);
    } else {
      note('\u2713 '+(queued===1?'1 entry':''+queued+' entries')+' queued for review.');
      tab='review';load(true);
    }
  };
}

function showExceptionWindow(queued,exceptions){
  if($('#fe-exc-modal')) $('#fe-exc-modal').remove();
  const m=document.createElement('div');
  m.id='fe-exc-modal';
  m.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:9100;display:flex;align-items:center;justify-content:center';
  let header='';
  if(queued>0) header+='<div style="color:#4ade80;margin-bottom:.4rem">\u2713 '+queued+' entr'+(queued===1?'y':'ies')+' added to review</div>';
  if(exceptions.length>0) header+='<div style="color:#f87171;margin-bottom:.75rem">\u26a0 '+exceptions.length+' item'+(exceptions.length===1?'':'s')+' could not be parsed</div>';
  if(queued===0&&exceptions.length>0) header='<div style="color:#f87171;margin-bottom:.75rem">\u26a0 Nothing could be parsed automatically</div>';
  let rows='';
  exceptions.forEach((ex,i)=>{
    const snip=esc((ex.snippet||'').substring(0,120));
    const reason=esc(ex.reason||'Could not parse');
    rows+='<div class="fe-exc-row" data-i="'+i+'" style="border:1px solid rgba(248,113,113,.3);border-radius:8px;padding:.7rem;margin:.4rem 0">';
    rows+='<div style="font-size:.85rem;color:#e2eef5;margin-bottom:.25rem">\u201c'+snip+(snip.length>=120?'\u2026':'')+'\u201d</div>';
    rows+='<div style="font-size:.8rem;color:#f87171;margin-bottom:.4rem">'+reason+'</div>';
    rows+='<div style="display:flex;gap:.4rem">';
    rows+='<button class="btn btn-g btn-sm fe-exc-add" data-i="'+i+'">Add manually</button>';
    rows+='<button class="btn btn-g btn-sm fe-exc-skip" data-i="'+i+'">Skip</button>';
    rows+='</div></div>';
  });
  m.innerHTML='<div style="background:#1b2d3a;border:2px solid rgba(248,113,113,.4);border-radius:16px;padding:2rem 2.5rem;width:min(580px,96vw);max-height:80vh;overflow-y:auto;box-shadow:0 12px 48px rgba(0,0,0,.6)">'
    +header+'<div id="fe-exc-rows">'+rows+'</div>'
    +'<div style="margin-top:1rem;display:flex;justify-content:flex-end">'
    +'<button class="btn btn-g btn-sm" id="fe-exc-close">Close</button>'
    +'</div></div>';
  document.body.appendChild(m);
  m._exceptions=exceptions;
  $('#fe-exc-close').onclick=()=>{
    m.remove();
    if(queued>0){tab='review';load(true);}
  };
  m.querySelectorAll('.fe-exc-skip').forEach(btn=>{
    btn.onclick=()=>btn.closest('.fe-exc-row').remove();
  });
  m.querySelectorAll('.fe-exc-add').forEach(btn=>{
    btn.onclick=()=>{
      const i=parseInt(btn.dataset.i);
      const ex=m._exceptions[i];
      const partial=Object.assign({},ex.partial||{});
      if(!partial.notes&&ex.snippet) partial.notes=ex.snippet;
      btn.closest('.fe-exc-row').remove();
      openForm(null,{entry:partial});
    };
  });
}

function openAiModal(){
  if($('#fe-ai-modal')) return;
  const m=document.createElement('div');
  m.id='fe-ai-modal';
  m.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:9000;display:flex;align-items:center;justify-content:center';
  m.innerHTML='<div style="background:#1b2d3a;border:2px solid rgba(94,200,224,.4);border-radius:16px;padding:2.5rem 3rem;width:min(680px,96vw);max-height:80vh;overflow-y:auto;box-shadow:0 12px 48px rgba(0,0,0,.6)">'
    +'<h4 style="margin:0 0 .5rem;color:var(--t1)">+AI Entry</h4>'
    +'<p style="font-size:.9rem;color:var(--t2);margin-bottom:.75rem">Paste any text describing an event — email, WhatsApp, invitation, anything. AI will parse and queue it for review.</p>'
    +'<div style="margin-bottom:.75rem"><div style="font-size:.8rem;color:var(--t2);margin-bottom:.35rem">Who is this for? <span style="color:var(--t3)">(leave unchecked to let AI decide)</span></div>'
    +'<div style="display:flex;gap:1rem"><label class="fe-chk"><input type="checkbox" id="fe-ai-who-admin"> 👨🏼 Admin</label>'
    +'<label class="fe-chk"><input type="checkbox" id="fe-ai-who-adult2"> 👩🏻 Adult2</label>'
    +'<label class="fe-chk"><input type="checkbox" id="fe-ai-who-child1"> 👧🏼 Child1</label></div></div>'
    +'<textarea id="fe-ai-txt" style="width:100%;height:140px;box-sizing:border-box;resize:vertical;background:#0d1c26;border:1px solid rgba(94,200,224,.28);border-radius:8px;padding:.5rem;color:#e2eef5;font-size:.9rem" placeholder="Paste event text here\u2026"></textarea>'
    +'<div id="fe-ai-err" style="color:#f87171;font-size:.85rem;margin:.4rem 0;display:none"></div>'
    +'<div style="display:flex;gap:.5rem;margin-top:.75rem;justify-content:flex-end">'
    +'<button class="btn btn-g btn-sm" id="fe-ai-cancel">Cancel</button>'
    +'<button class="btn btn-p btn-sm" id="fe-ai-ok">Parse &amp; Queue</button>'
    +'</div></div>';
  document.body.appendChild(m);
  setTimeout(()=>$('#fe-ai-txt')&&$('#fe-ai-txt').focus(),50);
  $('#fe-ai-cancel').onclick=()=>m.remove();
  m.onclick=e=>{if(e.target===m)m.remove()};
  $('#fe-ai-ok').onclick=async()=>{
    const txt=($('#fe-ai-txt').value||'').trim();
    const errEl=$('#fe-ai-err');
    if(!txt){errEl.textContent='Paste some text first.';errEl.style.display='';return;}
    $('#fe-ai-ok').disabled=true;
    $('#fe-ai-ok').textContent='Parsing\u2026';
    errEl.style.display='none';
    const who_hint=['admin','adult2','child1'].filter(k=>$('#fe-ai-who-'+k)&&$('#fe-ai-who-'+k).checked);
    const r=await call('POST','/api/fe/ai_entry',{text:txt,who_hint});
    if(!r.ok){errEl.textContent=r.error||'Something went wrong.';errEl.style.display='';$('#fe-ai-ok').disabled=false;$('#fe-ai-ok').textContent='Parse & Queue';return;}
    m.remove();
    note('Queued for review: '+r.title);
    load(true);
  };
}

function rowsForTab(){
  let es=D.entries.slice();
  if(view==='cancelled') es=es.filter(e=>e.cancelled); else es=es.filter(e=>!e.cancelled);
  if(tab.startsWith('p:')) es=es.filter(e=>e.section==='personal'&&e.owner===tab.slice(2));
  else if(tab!=='all') es=es.filter(e=>e.section===tab);
  if(typeSel==='__tv') es=es.filter(e=>e.section==='tv');
  else if(typeSel!=='all') es=es.filter(e=>e.type===typeSel);
  if(view==='past') es=es.filter(e=>e.past); else if(view==='upcoming') es=es.filter(e=>!e.past);
  if(q){const s=q.toLowerCase(); es=es.filter(e=>(e.title+' '+e.location+' '+e.notes).toLowerCase().includes(s))}
  es.sort((a,b)=>((a.next_date||a.start_date)+(a.start_time||'')).localeCompare((b.next_date||b.start_date)+(b.start_time||'')));
  if(view!=='upcoming') es.reverse();
  return es;
}
function whenHtml(e){
  const d=e.next_date||e.start_date;
  let s='<div class="fe-d">'+fd(d)+(e.repeats_yearly?' <span class="bdg b-muted">yearly</span>':'')+'</div>';
  let t;
  if(e.all_day) t=(e.end_date&&e.end_date>e.start_date&&!e.repeats_yearly)?'All day to '+fd(e.end_date):'All day';
  else { t=esc(e.start_time)+(e.end_time&&e.end_time!==e.start_time?' - '+esc(e.end_time):''); if(e.end_date&&e.end_date>e.start_date) t+=' (to '+fd(e.end_date)+')' }
  return s+'<div class="fe-s">'+t+'</div>';
}
function forHtml(e){
  if(e.section==='personal' && e.owner==='admin') return (e.to||[]).map(esc).join(', ');
  // Fixed 3-position grid — admin, adult2, child1 always in same slot
  const ORDER=['admin','adult2','child1','family'];
  const who=new Set(e.who||[]);
  return '<div style="display:flex;justify-content:center;gap:.1rem">'
    +ORDER.map(k=>who.has(k)
      ?'<span title="'+esc(NAMES[k])+'" style="display:inline-block;width:1.3rem;text-align:center">'+(WHO_EMOJI[k]||'')+'</span>'
      :'<span style="display:inline-block;width:1.3rem"></span>'
    ).join('')+'</div>';
}
function sendBadge(e){
  const m={Cal:['📅','Calendar'],Msg:['💬','Messages'],Both:['📅💬','Calendar and messages']}[e.send_to]||['',''];
  return '<span title="'+esc(m[1])+'" style="font-size:1.05rem">'+m[0]+'</span>';
}
function alertsHtml(e){
  const parts=[];
  if(e.cal_text && e.send_to!=='Msg') parts.push('🔔 '+esc(e.cal_text));
  if(e.msg_text_list.length && e.send_to!=='Cal') parts.push('✉ '+e.msg_text_list.map(esc).join('; '));
  return parts.length?'<div class="fe-s">'+parts.join('<br>')+'</div>':'<span class="fe-mut">none</span>';
}
function syncBadge(e){
  const s=e.sync.status;
  if(!s) return e.send_to==='Msg'?'<span class="bdg b-muted">Messages only</span>':'<span class="fe-mut">-</span>';
  const cls={Synced:'b-ok',Pending:'b-warn',Error:'b-err',Cancelled:'b-muted',Removed:'b-muted'}[s]||'b-muted';
  return '<span class="bdg '+cls+'" title="'+esc(e.sync.error||e.sync.last||'')+'">'+esc(s)+'</span>';
}
function typeBadge(e){
  // All icons on one row: slot1=📅, slot2=💬, slot3=sync status
  const hasCal=e.send_to!=='Msg', hasMsg=e.send_to!=='Cal';
  const slot=(v,t)=>'<span data-tip="'+t+'" style="display:inline-block;width:1.4rem;text-align:center;font-size:1rem">'+v+'</span>';
  const slotT=(v,t,cls)=>'<span class="bdg '+cls+'" data-tip="'+t+'" style="display:inline-block;min-width:1.4rem;text-align:center;padding:.1rem .25rem">'+v+'</span>';
  const cal=hasCal?slot('📅','Calendar'):'<span style="display:inline-block;width:1.4rem"></span>';
  const msg=hasMsg?slot('💬','Messages'):'<span style="display:inline-block;width:1.4rem"></span>';
  let sync='<span style="display:inline-block;width:1.4rem"></span>';
  if(hasCal){
    const s=e.sync.status;
    if(s==='Pending'||s==='Error') sync=slotT('⏳','Sync Pending','b-warn');
    else if(s==='Synced') sync=slotT('🔗','Synced','b-ok');
    else if(s==='Cancelled'||s==='Removed') sync=slotT('🔗',s,'b-muted');
  }
  return '<div style="display:flex;justify-content:center;align-items:center;flex-wrap:nowrap;gap:.1rem">'+cal+msg+sync+'</div>';
}
function badges(e){
  let b='';
  if(e.cancelled) b+=' <span class="bdg b-muted">Cancelled</span>';
  if(e.changed && e.changed.length) b+=' <span class="bdg b-info" title="Changed: '+esc(e.changed.join(', '))+'">Edited</span>';
  if(e.upstream) b+=' <span class="bdg b-warn">Source changed</span>';
  return b;
}
function renderBody(keepFocus){
  const el=$('#fe-body');
  if(tab==='review') return renderReview(el);
  if(tab==='subs') return renderSubs(el);
  if(tab==='status') return renderStatus(el);
  const es=rowsForTab();
  const bulk=canBulk(), cs=bulk?7:6;
  const visible=new Set(es.map(e=>e.id)); [...sel].forEach(id=>{ if(!visible.has(id)) sel.delete(id) });
  const selBar=(bulk && sel.size)?'<div class="fe-selbar"><b>'+sel.size+' selected</b> <button class="btn btn-d btn-sm" id="fe-bulk-del">Delete ('+sel.size+')</button> <button class="btn btn-g btn-sm" id="fe-bulk-clr">Clear</button></div>':'';
  let h=selBar+'<div class="card"><div class="tbl-resp"><table class="tbl fe-list"><thead><tr>'+(bulk?'<th style="width:1%"></th>':'')+'<th>When</th><th>Title</th><th style="width:6rem;text-align:center">Type</th><th>Alerts</th><th style="width:4rem;text-align:center">For</th><th style="width:1%"></th></tr></thead><tbody>';
  if(!es.length) h+='<tr><td colspan="'+cs+'" style="text-align:center;color:var(--t3);padding:1.5rem">Nothing here yet.'+(canCreateHere()?' Use + Add or Upload Excel.':'')+'</td></tr>';
  es.forEach(e=>{
    const typ=' <span class="bdg b-muted">'+esc(e.type)+'</span>';
    h+='<tr class="xrow '+(e.cancelled?'fe-cancelled':'')+'" data-id="'+esc(e.id)+'">'+(bulk?'<td><input type="checkbox" class="fe-sel" data-id="'+esc(e.id)+'"'+(sel.has(e.id)?' checked':'')+'></td>':'')+'<td>'+whenHtml(e)+'</td>'
     +'<td><span class="fe-t">'+emoji(e.type)+' '+esc(e.title)+'</span>'+typ+badges(e)+(e.location?'<div class="fe-s">📍 '+esc(e.location)+'</div>':'')+'</td>'
     +'<td style="text-align:center">'+typeBadge(e)+'</td><td>'+alertsHtml(e)+'</td><td>'+forHtml(e)+'</td>'
     +'<td style="white-space:nowrap">'+(e.editable&&!e.cancelled?'<button class="btn btn-g btn-sm" data-edit="'+esc(e.id)+'">Edit</button>':'')+'</td></tr>';
    h+='<tr class="xcontent '+(opened.has(e.id)?'open':'')+'" data-x="'+esc(e.id)+'"><td colspan="'+cs+'">'+detailHtml(e)+'</td></tr>';
  });
  h+='</tbody></table></div></div>';
  el.innerHTML=h;
  el.querySelectorAll('tr.xrow').forEach(tr=>tr.onclick=ev=>{
    if(ev.target.closest('button,a,input')) return;
    const id=tr.dataset.id; const x=el.querySelector('tr[data-x="'+CSS.escape(id)+'"]');
    if(opened.has(id)){opened.delete(id);x.classList.remove('open')}else{opened.add(id);x.classList.add('open')}
  });
  el.querySelectorAll('[data-edit]').forEach(b=>b.onclick=()=>openForm(D.entries.find(e=>e.id===b.dataset.edit)));
  el.querySelectorAll('[data-act]').forEach(b=>b.onclick=()=>doAct(b.dataset.act,b.dataset.id));
  el.querySelectorAll('.fe-sel').forEach(c=>c.onchange=()=>{ if(c.checked) sel.add(c.dataset.id); else sel.delete(c.dataset.id); renderBody() });
  if($('#fe-bulk-del')) $('#fe-bulk-del').onclick=()=>bulkDelete(es);
  if($('#fe-bulk-clr')) $('#fe-bulk-clr').onclick=()=>{ sel.clear(); renderBody() };
  if(keepFocus){const i=$('#fe-q'); if(i){i.focus();i.setSelectionRange(q.length,q.length)}}
}
function canBulk(){ return !!(D.me && D.me.is_admin) }
async function bulkDelete(shown){
  const ids=[...sel].filter(id=>shown.some(e=>e.id===id));
  if(!ids.length || deleting) return;
  const titles=ids.slice(0,12).map(id=>'  - '+((D.entries.find(e=>e.id===id)||{}).title||id));
  const more=ids.length>12?'\n  ...and '+(ids.length-12)+' more':'';
  if(!confirm('Are you sure you want to delete these '+ids.length+' entries?\n\n'+titles.join('\n')+more
    +'\n\nTheir Calendar items and message reminders are removed. Entries created automatically (school fixtures, bank holidays, Spond) are cancelled instead, or they would simply be created again. This can take up to a minute.')) return;
  deleting=true; note('Deleting - waiting for the calendar run...');
  const r=await call('POST','/api/fe/entries/delete',{ids});
  deleting=false;
  if(!r.ok) return note(r.error,false);
  sel.clear();
  const parts=[];
  if(r.deleted) parts.push(r.deleted+' deleted');
  if(r.cancelled_only) parts.push(r.cancelled_only+' cancelled (automatic entries)');
  if(r.waiting) parts.push(r.waiting+' cancelled but not yet removed from Calendar - delete them again after the next hourly run');
  note(parts.join(', ')||'Nothing to do');
  load(true);
}
function detailHtml(e){
  let h='';
  if(e.upstream) h+='<div class="fe-banner warn">The source has changed: <b>'+esc(e.upstream.join(', '))+'</b>. Your edits are kept until you choose. '
    +(e.editable?'<button class="btn btn-g btn-sm" data-act="revert" data-id="'+esc(e.id)+'">Use the new version</button> <button class="btn btn-g btn-sm" data-act="dismiss-upstream" data-id="'+esc(e.id)+'">Keep mine</button>':'')+'</div>';
  if(e.changed&&e.changed.length) h+='<div class="fe-banner info">Edited from the imported version: '+esc(e.changed.join(', '))+'. '
    +(e.editable?'<button class="btn btn-g btn-sm" data-act="revert" data-id="'+esc(e.id)+'">Revert to imported</button>':'')+'</div>';
  h+='<div class="fe-det">';
  h+='<div><b>Type</b>'+esc(e.type)+'</div>';
  h+='<div><b>Who</b>'+forHtml(e)+'</div>';
  if(e.send_to!=='Msg') h+='<div><b>Calendar</b>'+esc(e.show_as)+(e.cal_text?', alert '+esc(e.cal_text.toLowerCase()):', no alert')+'</div>';
  if(e.send_to!=='Cal') h+='<div><b>Message reminders</b>'+(e.msg_text_list.length?e.msg_text_list.map(esc).join('<br>'):'<span class="fe-mut">none</span>')+'<div class="fe-hint">Quiet hours: '+(e.quiet==='evening'?'send the evening before at 21:00':'wait until 07:00')+'</div></div>';
  if(e.location) h+='<div><b>Location</b>'+esc(e.location)+'</div>';
  if(e.notes) h+='<div><b>Notes</b>'+esc(e.notes)+'</div>';
  if(e.msg_text) h+='<div><b>Message text</b>'+esc(e.msg_text)+'</div>';
  if(e.sync.status) h+='<div><b>Calendar sync</b>'+esc(e.sync.status)+(e.sync.last?' ('+esc(e.sync.last)+')':'')+(e.sync.error?'<div class="fe-bad">'+esc(e.sync.error)+'</div>':'')+'</div>';
  h+='<div><b>Source</b>'+esc(e.source||'manual')+' <span class="fe-mut">'+esc(e.id)+'</span></div>';
  h+='</div>';
  if(e.editable){
    h+='<div class="btn-row" style="margin-top:.5rem">';
    if(e.cancelled) h+='<button class="btn btn-s btn-sm" data-act="restore" data-id="'+esc(e.id)+'">Restore</button> <button class="btn btn-d btn-sm" data-act="delete" data-id="'+esc(e.id)+'">Delete permanently</button>';
    else h+='<button class="btn btn-d btn-sm" data-act="cancel" data-id="'+esc(e.id)+'">Cancel this entry</button>';
    h+='</div>';
  }
  return h;
}
async function doAct(act,id){
  const e=D.entries.find(x=>x.id===id);
  if(act==='cancel' && !confirm('Cancel "'+e.title+'"?\n\nIt is removed from the calendar and no more reminders are sent. You can restore it later.')) return;
  if(act==='delete' && !confirm('Permanently delete "'+e.title+'"?\n\nThis cannot be undone. Only do this after the hourly calendar run (at 22 minutes past) has removed it from Calendar, or its Calendar entry may be left behind.')) return;
  if(act==='revert' && e.changed && e.changed.length && !confirm('Put "'+e.title+'" back to the imported version? Your edits will be lost.')) return;
  const r=await call('POST','/api/fe/entry/'+encodeURIComponent(id)+'/'+act);
  if(!r.ok) return note(r.error,false);
  note({cancel:'Cancelled',restore:'Restored',delete:'Deleted',revert:'Reverted','dismiss-upstream':'Kept your version'}[act]||'Done');
  load(true);
}

// ─── add / edit form (staged: who / send to / title / type, then Next reveals the rest) ──────────────────────────────
const p2=n=>String(n).padStart(2,'0');
const WHO_EMOJI={admin:'👨🏼',adult2:'👩🏻',child1:'👧🏼',family:'👪'};
const DAY_ALERTS=[1440,2880,4320,5760,10080,20160];

function mkIso(y,mo,d){ const dt=new Date(y,mo-1,d); if(dt.getFullYear()!==y||dt.getMonth()!==mo-1||dt.getDate()!==d) return null; return y+'-'+p2(mo)+'-'+p2(d) }
function isoToDmy(s){ const m=/^(\d{4})-(\d{2})-(\d{2})/.exec(s||''); return m?m[3]+'/'+m[2]+'/'+m[1]:'' }
function isoToDm(s){ return isoToDmy(s).slice(0,5) }
function dmyToIso(t){ const m=/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(String(t).trim()); return m?mkIso(+m[3],+m[2],+m[1]):null }
function dmToIso(t,year){ const m=/^(\d{1,2})\/(\d{1,2})$/.exec(String(t).trim()); return m?mkIso(year,+m[2],+m[1]):null }
function maskDate(v,withYear){
  const lens=withYear?[2,2,4]:[2,2], seg=[''];
  for(const c of String(v)){
    if(c==='/'){ if(seg[seg.length-1]!==''&&seg.length<lens.length) seg.push(''); continue }
    if(c<'0'||c>'9') continue;
    let i=seg.length-1;
    if(seg[i].length>=lens[i]){ if(seg.length<lens.length){ seg.push(''); i++ } else continue }
    seg[i]+=c;
  }
  return seg.join('/');
}
function maskTime(v){
  const str=String(v).replace(/[^0-9:]/g,'');
  if(!str.includes(':')){ const d=str.slice(0,4); if(d.length===3&&+d.slice(0,2)>23) return d[0]+':'+d.slice(1) }   // 930 -> 9:30
  const seg=[''];
  for(const c of str){
    if(c===':'){ if(seg[seg.length-1]!==''&&seg.length<2) seg.push(''); continue }
    let i=seg.length-1;
    if(seg[i].length>=2){ if(seg.length<2){ seg.push(''); i++ } else continue }
    seg[i]+=c;
  }
  return seg.join(':');
}
function parseTime(t){ const m=/^(\d{1,2}):(\d{2})$/.exec(String(t).trim()); if(!m) return null; const h=+m[1], mi=+m[2]; return (h<24&&mi<60)?p2(h)+':'+p2(mi):null }
function isoOf(d){ return d.getFullYear()+'-'+p2(d.getMonth()+1)+'-'+p2(d.getDate()) }
function hhmmOf(d){ return p2(d.getHours())+':'+p2(d.getMinutes()) }
function nextHour(){ const nd=new Date(); nd.setMinutes(0,0,0); nd.setHours(nd.getHours()+1); return nd }
function plusHour(iso,hhmm){ const m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(iso||''), t=/^(\d{2}):(\d{2})$/.exec(hhmm||''); if(!m||!t) return null; const d=new Date(+m[1],+m[2]-1,+m[3],+t[1],+t[2]+60); return {date:isoOf(d),time:hhmmOf(d)} }

function isYearly(e){ return (D.vocab.yearly_types||[]).includes(e.type) }
function allDayNow(e){ return !!e.all_day || isYearly(e) }
function defaultsFor(type,section){
  const isYearly=(D.vocab.yearly_types||[]).includes(type);
  const cal=isYearly?1440:(D.vocab.defaults[section]||D.vocab.defaults.other).cal;
  const td=D.vocab.type_defaults&&D.vocab.type_defaults[type];
  if(td) return {cal,msg:JSON.parse(JSON.stringify(td))};
  const d=D.vocab.defaults[section]||D.vocab.defaults.other;
  return {cal,msg:isYearly?[{k:'c',day:'prior',t:'12:00'}]:JSON.parse(JSON.stringify(d.msg))};
}

function newEntry(){
  const personal=tab.startsWith('p:'), owner=tabOwner();
  let type='Other', section='other';
  if(personal){ section='personal' }
  else if(typeSel==='__tv'){ section='tv'; type='Sport / Activity' }
  else { if(typeSel!=='all') type=typeSel; section=(D.vocab.type_section||{})[type]||'other' }
  const d=defaultsFor(type,section), y=(D.vocab.yearly_types||[]).includes(type);
  return {id:'',section:section,owner:owner,title:'',type:type,start_date:'',start_time:'',end_date:'',end_time:'',all_day:y,repeats_yearly:y,timezone:'Europe/London',end_timezone:'Europe/London',
    location:'',notes:'',who:personal?[owner]:[],to:(personal&&owner==='admin')?['Admin']:[],send_to:'Msg',show_as:'',
    cal_alert:d.cal,msg_reminders:d.msg,quiet:'hold',msg_text:''};
}
function openForm(entry,opts){
  opts=opts||{};
  const e=JSON.parse(JSON.stringify(entry||opts.entry||newEntry()));
  F={mode:entry?'edit':(opts.review?'review':'create'),id:entry?entry.id:null,reviewKey:opts.review||null,proposed:opts.proposed?JSON.parse(JSON.stringify(opts.proposed)):null,e:e,txt:{},bad:{},hold:{},endTouched:false,endTzTouched:(!!entry&&!!e.end_timezone&&e.end_timezone!==e.timezone),step:1};
  if(F.mode!=='create') F.step=2;
  if(!e.send_to) e.send_to='Msg';
  if(!e.attachments) e.attachments=[];
  F.uploading=0; F.attErr='';
  if(e.section==='personal') e.send_to='Msg';
  if(!e.timezone) e.timezone='Europe/London';        // blank = UK; a blank end zone means 'same as the start'
  if(!e.end_timezone) e.end_timezone=e.timezone;
  if(F.mode==='create'){
    const nd=nextHour();
    e.start_date=isoOf(allDayNow(e)?new Date():nd);
    if(!allDayNow(e)) e.start_time=hhmmOf(nd);
  } else {
    F.endTouched=!!e.end_time||(!!e.end_date&&e.end_date!==e.start_date);
  }
  F.year=/^(\d{4})/.test(e.start_date||'')?+e.start_date.slice(0,4):new Date().getFullYear();
  F.allPrev=allDayNow(e);
  if(F.mode==='create') followEnd(true);        // a new entry ends one hour after it starts; an existing one keeps its end
  drawForm();
}
function followEnd(force){
  const e=F.e; if(F.endTouched&&!force) return;
  if(!e.start_date) return;
  if(allDayNow(e)){ e.end_date=e.start_date; e.end_time=''; return }
  const r=plusHour(e.start_date,e.start_time);
  if(r){ e.end_date=r.date; e.end_time=r.time } else { e.end_date=e.start_date }
}
function opt(v,l,sel){return '<option value="'+esc(v)+'"'+(sel?' selected':'')+'>'+esc(l)+'</option>'}

// time zones (start and end zone of a timed entry)
const TZ_LIST=[['Europe/London','London'],['Europe/Dublin','Dublin'],['Europe/Lisbon','Lisbon'],['Europe/Paris','Paris / Central Europe'],['Europe/Athens','Athens'],['Europe/Istanbul','Istanbul'],['Africa/Cairo','Cairo'],['Africa/Nairobi','Nairobi'],['Africa/Johannesburg','Johannesburg'],['Indian/Mauritius','Mauritius'],['Asia/Dubai','Dubai'],['Asia/Qatar','Doha'],['Asia/Kolkata','India'],['Asia/Bangkok','Bangkok'],['Asia/Singapore','Singapore'],['Asia/Hong_Kong','Hong Kong'],['Asia/Tokyo','Tokyo'],['Australia/Perth','Perth'],['Australia/Sydney','Sydney'],['Pacific/Auckland','Auckland'],['America/New_York','New York'],['America/Chicago','Chicago'],['America/Denver','Denver'],['America/Los_Angeles','Los Angeles'],['America/Toronto','Toronto'],['America/Sao_Paulo','Sao Paulo']];
function tzOffMin(tz,ms){
  try{
    const p=new Intl.DateTimeFormat('en-GB',{timeZone:tz,timeZoneName:'longOffset'}).formatToParts(new Date(ms)).find(x=>x.type==='timeZoneName');
    const m=/GMT([+-])(\d{1,2})(?::(\d{2}))?/.exec(p?p.value:''); if(!m) return 0;
    return (m[1]==='-'?-1:1)*(+m[2]*60+(+m[3]||0));
  }catch(x){ return 0 }
}
function tzCity(tz){ const f=TZ_LIST.find(x=>x[0]===tz); return f?f[1]:String(tz).split('/').pop().replace(/_/g,' ') }
function tzLabel(tz,iso){
  const m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(iso||''), ms=m?Date.UTC(+m[1],+m[2]-1,+m[3],12):Date.now();
  const off=tzOffMin(tz,ms), a=Math.abs(off), hh=Math.floor(a/60), mm=a%60;
  return 'GMT '+(off<0?'-':'+')+hh+(mm?':'+String(mm).padStart(2,'0'):'')+' ('+tzCity(tz)+')';
}
function tzField(id,val,iso){
  val=val||'Europe/London'; const list=TZ_LIST.slice(); if(!list.some(x=>x[0]===val)) list.push([val,tzCity(val)]);
  return '<select class="fc" id="'+id+'">'+list.map(x=>opt(x[0],tzLabel(x[0],iso),x[0]===val)).join('')+'</select>';
}
function zoneMs(iso,hhmm,tz){                       // the real instant of a clock time in a zone (ms since epoch), or null
  const m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(iso||''), t=/^(\d{2}):(\d{2})$/.exec(hhmm||''); if(!m||!t) return null;
  const g=Date.UTC(+m[1],+m[2]-1,+m[3],+t[1],+t[2]), a=g-tzOffMin(tz,g)*60000;
  return g-tzOffMin(tz,a)*60000;
}
// the pieces of the form
function dateField(id,iso,yearly){
  if(!yearly) return '<input class="fc'+(F.bad[id]?' fe-badin':'')+'" type="date" lang="en-GB" id="'+id+'" value="'+esc(iso||'')+'">'; 
  const shown=(F.bad[id]&&F.txt[id]!=null)?F.txt[id]:isoToDm(iso);
  return '<div class="fe-datef"><input class="fc'+(F.bad[id]?' fe-badin':'')+'" type="text" inputmode="numeric" autocomplete="off" id="'+id+'" data-date="dm" placeholder="dd/mm" maxlength="5" value="'+esc(shown)+'"></div>';
}
function timeField(id,t){
  return '<input class="fc'+(F.bad[id]?' fe-badin':'')+'" type="time" id="'+id+'" data-time="1" value="'+esc(t||'')+'">';
}
function typeDropdown(e){
  return '<div class="fe-dd" id="f-type" data-value="'+esc(e.type)+'"><button type="button" class="fc fe-dd-btn" id="f-type-btn" aria-haspopup="listbox" aria-expanded="false"><span>'+esc(emoji(e.type)+' '+e.type)+'</span><span class="fe-dd-car">▾</span></button>'
    +'<div class="fe-dd-list" role="listbox" hidden>'+D.vocab.types.map(t=>'<div class="fe-dd-opt'+(t===e.type?' sel':'')+'" role="option" data-v="'+esc(t)+'" aria-selected="'+(t===e.type?'true':'false')+'">'+esc(emoji(t)+' '+t)+'</div>').join('')+'</div></div>';
}
function wireTypeDropdown(){
  const root=$('#f-type'), btn=$('#f-type-btn'), list=root.querySelector('.fe-dd-list');
  const opts=[...list.querySelectorAll('.fe-dd-opt')];
  let hi=Math.max(0,opts.findIndex(o=>o.classList.contains('sel')));
  const mark=i=>{ hi=Math.max(0,Math.min(opts.length-1,i)); opts.forEach((o,k)=>o.classList.toggle('hi',k===hi)) };
  const reveal=()=>{ const o=opts[hi]; if(o.offsetTop<list.scrollTop) list.scrollTop=o.offsetTop; else if(o.offsetTop+o.offsetHeight>list.scrollTop+list.clientHeight) list.scrollTop=o.offsetTop+o.offsetHeight-list.clientHeight };
  const open=()=>{
    const r=btn.getBoundingClientRect();
    list.style.maxHeight=Math.max(180,Math.min(640,window.innerHeight-r.bottom-16))+'px';      // fits under the button; scrolls inside itself
    list.hidden=false; btn.setAttribute('aria-expanded','true'); mark(hi); reveal();
  };
  const close=()=>{ list.hidden=true; btn.setAttribute('aria-expanded','false') };
  const choose=v=>{ close(); if(v===root.dataset.value) return; root.dataset.value=v; typeChosen() };
  btn.onclick=()=>{ if(list.hidden) open(); else close() };
  btn.onkeydown=ev=>{
    if(list.hidden){ if(['ArrowDown','ArrowUp','Enter',' '].includes(ev.key)){ ev.preventDefault(); open() } return }
    if(ev.key==='ArrowDown'){ ev.preventDefault(); mark(hi+1); reveal() }
    else if(ev.key==='ArrowUp'){ ev.preventDefault(); mark(hi-1); reveal() }
    else if(ev.key==='Enter'||ev.key===' '){ ev.preventDefault(); choose(opts[hi].dataset.v) }
    else if(ev.key==='Escape'){ ev.preventDefault(); ev.stopPropagation(); close() }
    else if(ev.key.length===1){
      const k=ev.key.toLowerCase(), from=opts.findIndex((o,i)=>i>hi&&o.dataset.v.toLowerCase().startsWith(k));
      const j=from>=0?from:opts.findIndex(o=>o.dataset.v.toLowerCase().startsWith(k));
      if(j>=0){ mark(j); reveal() }
    }
  };
  opts.forEach((o,i)=>{ o.onmousedown=ev=>ev.preventDefault(); o.onclick=()=>choose(o.dataset.v); o.onmouseenter=()=>mark(i) });
  if(F.ddOutside) document.removeEventListener('mousedown',F.ddOutside);
  F.ddOutside=ev=>{ if(!root.contains(ev.target)) close() };
  document.addEventListener('mousedown',F.ddOutside);
}
function whoBlock(e,personal){
  let h='<div class="full"><label class="fl">Who gets it</label>';
  if(personal&&e.owner==='admin'){
    h+='<div id="f-to">'+D.contacts.map(c=>'<label class="fe-chk"><input type="checkbox" data-to="'+esc(c.name)+'" '+((e.to||[]).includes(c.name)?'checked':'')+'> '+esc(c.name)+(c.status==='greylist'?' <span class="fe-mut">(grey list)</span>':'')+'</label>').join('')+'</div>'
      +'<div class="fe-hint">Anyone on the family or grey list. Each person gets the message on their own phone.</div>';
  } else {
    const allChk=(D.vocab.who.every(w=>e.who.includes(w.k)));const famChk=e.who.includes('family');
    h+='<div id="f-who"><label class="fe-chk"><input type="checkbox" id="f-who-all" '+(allChk?'checked':'')+'>&#xa0;All</label>'+D.vocab.who.map(w=>'<label class="fe-chk"><input type="checkbox" data-who="'+w.k+'" '+(e.who.includes(w.k)?'checked':'')+'> '+WHO_EMOJI[w.k]+' '+esc(w.n)+'</label>').join('')+'<label class="fe-chk"><input type="checkbox" data-who="family" '+(famChk?'checked':'')+'> '+WHO_EMOJI.family+' Family</label></div><div class="fe-hint">Family: every family member can ask the bot about it. No invite or message of its own; reminders are set per person.</div>';
    if(D.vocab.who_ext&&D.vocab.who_ext.length){h+='<div style="margin:.25rem 0 .1rem;font-size:.8rem;color:var(--t2)">Also include:</div><div id="f-who-ext">'+D.vocab.who_ext.map(w=>'<label class="fe-chk"><input type="checkbox" data-who-ext="'+w.k+'" '+(e.who.includes(w.k)?'checked':'')+'>&#xa0;'+(w.emoji||'🧑')+' '+esc(w.n)+'</label>').join('')+'</div>';}
    if(personal) h+='<div class="fe-hint">You can send this to anyone in the family.</div>';
  }
  return h+'</div>';
}
function sendBlock(e,personal){
  if(personal) return '<div class="full"><label class="fl">Send to</label><div>💬 Messages only</div><div class="fe-hint">Personal tabs are messages only. They never go in the calendar.</div></div>';
  return '<div class="full"><label class="fl">Send to</label><div id="f-send">'+[['Cal','📅 Calendar'],['Msg','💬 Messages'],['Both','📅💬 Both']].map(o=>'<label class="fe-chk"><input type="radio" name="f-send" value="'+o[0]+'" '+(e.send_to===o[0]?'checked':'')+'> '+o[1]+'</label>').join('')+'</div></div>';
}
function whenBlock(e,mode,yearly,allDay){
  let h='<div class="fe-sec">When</div>';
  if(!yearly&&!allDay){                                // timed entry: zones beside the times, Show as top right
    const stz=e.timezone||'Europe/London', etz=e.end_timezone||stz, three='grid-template-columns:1fr 1fr 1.4fr;max-width:75%';
    h+='<div class="fe-row1" style="display:flex;justify-content:space-between;align-items:flex-end;max-width:75%;gap:1rem"><div style="display:flex;gap:1.2rem;flex-wrap:wrap">'
      +'<label class="fe-chk"><input type="checkbox" id="f-allday" '+(e.all_day?'checked':'')+'> All day</label>'
      +'<label class="fe-chk"><input type="checkbox" id="f-yearly" '+(e.repeats_yearly?'checked':'')+'> Repeats every year</label></div>'
      +(mode!=='Msg'?'<div style="min-width:13rem"><label class="fl">Show as</label><select class="fc" id="f-show">'+opt('','Automatic (Busy timed, Free all-day)',!e.show_as)+D.vocab.show_as.map(s=>opt(s,s,s===e.show_as)).join('')+'</select></div>':'')+'</div>';
    h+='<div class="fe-row2 fe-dt" style="'+three+'"><div><label class="fl">Date (dd/mm/yyyy)</label>'+dateField('f-sd',e.start_date,false)+'</div>'
      +'<div><label class="fl">Start time (24 hour)</label>'+timeField('f-st',e.start_time)+'</div>'
      +'<div><label class="fl">Time zone</label>'+tzField('f-tz',stz,e.start_date)+'</div></div>';
    if(mode!=='Msg') h+='<div class="fe-row2 fe-dt" style="'+three+'"><div><label class="fl">End date <span class="fe-mut">(if it runs over days)</span></label>'+dateField('f-ed',e.end_date,false)+'</div>'
      +'<div><label class="fl">End time (24 hour)</label>'+timeField('f-et',e.end_time)+'</div>'
      +'<div><label class="fl">Time zone</label>'+tzField('f-etz',etz,e.end_date||e.start_date)+'</div></div>';
    h+='<div class="fe-row2"><div><label class="fl">Location</label><input class="fc" id="f-loc" value="'+esc(e.location)+'"></div>'
      +'<div><label class="fl">Notes</label><input class="fc" id="f-notes" value="'+esc(e.notes)+'"></div></div>';
    return h;
  }
  h+='<div class="fe-row2 fe-dt" style="max-width:50%"><div><label class="fl">'+(yearly?'Date (dd/mm)':'Date (dd/mm/yyyy)')+'</label>'+dateField('f-sd',e.start_date,yearly)+'</div>';
  if(!yearly&&mode!=='Msg') h+='<div><label class="fl">End date <span class="fe-mut">(if it runs over days)</span></label>'+dateField('f-ed',e.end_date,false)+'</div>';
  if(yearly) h+='<div><label class="fl">Notes</label><input class="fc" id="f-notes" value="'+esc(e.notes)+'"></div>';
  h+='</div>';
  if(!yearly){
    h+='<div class="fe-row1"><label class="fe-chk"><input type="checkbox" id="f-allday" '+(e.all_day?'checked':'')+'> All day</label>'
      +'<label class="fe-chk"><input type="checkbox" id="f-yearly" '+(e.repeats_yearly?'checked':'')+'> Repeats every year</label></div>';
    if(!allDay){
      const tcols=mode!=='Msg'?'1fr 1fr 1fr':'1fr';
      h+='<div class="fe-row2 fe-dt" style="max-width:50%;grid-template-columns:'+tcols+'"><div><label class="fl">Start time (24 hour)</label>'+timeField('f-st',e.start_time)+'</div>';
      if(mode!=='Msg') h+='<div><label class="fl">End time (24 hour)</label>'+timeField('f-et',e.end_time)+'</div>'
        +'<div><label class="fl">Show as</label><select class="fc" id="f-show">'+opt('','Automatic (Busy timed, Free all-day)',!e.show_as)+D.vocab.show_as.map(s=>opt(s,s,s===e.show_as)).join('')+'</select></div>';
      h+='</div>';
    }
    h+='<div class="fe-row2"><div><label class="fl">Location</label><input class="fc" id="f-loc" value="'+esc(e.location)+'"></div>'
      +'<div><label class="fl">Notes</label><input class="fc" id="f-notes" value="'+esc(e.notes)+'"></div></div>';
  }
  return h;
}
function calBlock(e,yearly,allDay){
  const alerts=allDay?D.vocab.alerts.filter(a=>DAY_ALERTS.includes(a.m)):D.vocab.alerts;
  let h='<div id="f-calbox"><div class="fe-sec">Calendar</div><div class="fe-row2"><div><label class="fl">Alert (one)</label><select class="fc" id="f-alert">'
    +opt('','No alert',e.cal_alert==null)+alerts.map(a=>opt(a.m,a.label,e.cal_alert===a.m)).join('')+'</select></div>';
  if(!yearly&&allDay) h+='<div><label class="fl">Show as</label><select class="fc" id="f-show">'+opt('','Automatic (Busy timed, Free all-day)',!e.show_as)+D.vocab.show_as.map(s=>opt(s,s,s===e.show_as)).join('')+'</select></div>';
  return h+'</div></div>';
}
function msgBlock(e,allDay){
  const cap=D.caps.msg;
  let h='<div id="f-msgbox"><div class="fe-sec">Message reminders <span class="fe-mut" style="text-transform:none;letter-spacing:0">(up to '+cap+')</span></div>';
  h+='<div style="margin-bottom:.7rem"><label class="fl">Default message <span class="fe-mut">(blank: built from entry; used when reminder has no custom text)</span></label>'
    +tokenChips('f-mtext')
    +'<textarea class="fc" id="f-mtext" rows="3">'+esc(e.msg_text)+'</textarea></div>';
  h+='<div id="f-rems"></div>'
    +'<button type="button" class="btn btn-g btn-sm" id="f-addrem">+ Add reminder</button>';
  if(F.mode!=='review') h+='<div id="f-arbox"></div>';
  if(!allDay) h+='<div class="fe-grid" style="margin-top:.7rem"><div><label class="fl">If a reminder lands outside 07:00 to 22:00</label><select class="fc" id="f-quiet">'
    +opt('hold','Wait until 07:00',e.quiet==='hold')+opt('evening','Send the evening before at 21:00',e.quiet==='evening')+'</select></div></div>';
  h+='</div>';
  return h;
}
// ─── attachments ─────────────────────────────────────────────────────────────
const ATT_MAX=20*1024*1024, ATT_FILES=5;
const ATT_ACCEPT='.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.csv,.jpg,.jpeg,.png,.gif,.heic';
function attSize(n){ return n>1048576?(n/1048576).toFixed(1)+' MB':Math.max(1,Math.round(n/1024))+' KB' }
function hasFiles(){ return !!(F.e.attachments||[]).length }
function attInner(){
  const list=F.e.attachments||[];
  let h='<div class="fe-sec">Attachments</div><label class="fl">Files (up to '+ATT_FILES+', each under 20 MB)</label>';
  h+='<div style="display:flex;flex-wrap:wrap;gap:.6rem;align-items:center">';
  h+=list.map((a,i)=>'<span class="fe-chk">📎 '+esc(a.name)+' <span class="fe-mut">'+attSize(a.size)+'</span> <button type="button" class="btn btn-g btn-sm" data-att-del="'+i+'" aria-label="Remove file">✕</button></span>').join('');
  h+='<input type="file" id="f-att" multiple accept="'+ATT_ACCEPT+'" style="display:none"><button type="button" class="btn btn-g btn-sm" id="f-att-btn">Choose file</button></div>';
  const hint=F.uploading?'Uploading…':(list.length&&F.e.send_to!=='Msg'?'Attached to the calendar entry.':'');
  if(hint) h+='<div class="fe-hint">'+hint+'</div>';
  if(F.attErr) h+='<div class="fe-errs" style="display:block;margin-top:.4rem">'+esc(F.attErr)+'</div>';
  return h;
}
function drawAtt(){
  const box=$('#f-attbox'); if(!box) return;
  box.innerHTML=attInner();
  $('#f-att-btn').onclick=()=>$('#f-att').click();
  $('#f-att').onchange=ev=>addFiles(Array.from(ev.target.files||[]));
  box.querySelectorAll('[data-att-del]').forEach(b=>b.onclick=()=>{
    syncFromForm(); F.e.attachments.splice(Number(b.dataset.attDel),1); F.attErr=''; attChanged();
  });
}
function attChanged(){                              // the file list changed: no files means nothing can be sent
  if(!hasFiles()&&F.e.attach_reminder) F.e.attach_reminder.to=[];
  drawAtt();
  drawAttRem();
}
async function addFiles(files){
  const form=F, errs=[]; F.attErr='';
  for(const f of files){
    if(F!==form) return;
    if(F.e.attachments.length>=ATT_FILES){ errs.push('At most '+ATT_FILES+' files can be attached.'); break }
    if(f.size>=ATT_MAX){ errs.push(f.name+' is '+attSize(f.size)+'. Files must be under 20 MB, so it was not added.'); continue }
    F.uploading++; drawAtt();
    const fdata=new FormData(); fdata.append('file',f);
    const r=await call('POST','/api/fe/attachment',undefined,fdata);
    if(F!==form) return;
    F.uploading--;
    if(r.ok) F.e.attachments.push(r.file); else errs.push(r.error||(f.name+' could not be uploaded.'));
  }
  F.attErr=errs.join(' ');
  syncFromForm(); attChanged();
}
// the attachment reminder: its own slot, on top of the normal reminders
function attRem(){ return F.e.attach_reminder||{k:'b',n:1,u:'day',to:[],text:''} }
function drawAttRem(){
  const box=$('#f-arbox'); if(!box) return;
  const r=attRem(), on=hasFiles(), to=r.to||[], core=D.vocab.who.map(w=>w.k), ext=D.vocab.who_ext||[];
  const kind=r.k==='c'?(r.day==='same'?'cs':'cp'):r.k;
  const chk=(attr,checked,label)=>'<label class="fe-chk"'+(on?'':' style="opacity:.4" title="Attach a file above first"')+'><input type="checkbox" '+attr+(on&&checked?' checked':'')+(on?'':' disabled')+'>&#xa0;'+label+'</label>';
  let h='<div class="fe-attrem" style="margin-top:.9rem;border:1px solid rgba(94,200,224,.45);border-radius:10px;padding:.6rem .75rem">'
    +'<div style="margin-bottom:.4rem"><span class="fe-sec" style="margin:0;border:0">📎 Attachment reminder</span> <span class="fe-mut" style="font-size:.78rem">'
    +(!on?'Attach a file above to choose who gets it.':(to.length?'Sends the message and the file.':'No one selected, so nothing is sent.'))+'</span></div>';
  h+='<select class="fe-in" data-a="kind">'+opt('b','before the start',kind==='b')+(r.k==='d'?opt('d','days before at',true):'')+opt('cs','on the day at',kind==='cs')+opt('cp','the day before at',kind==='cp')+'</select> ';
  if(r.k!=='c') h+='<input class="fe-in" type="number" min="0" max="9999" style="width:70px" data-a="n" value="'+esc(r.n)+'"> <select class="fe-in" data-a="u">'+(r.k==='d'?['day','week']:['minute','hour','day','week']).map(u=>opt(u,u+'s',r.u===u)).join('')+'</select>';
  if(r.k!=='b') h+=' <input class="fe-in" type="text" inputmode="numeric" maxlength="5" style="width:70px" data-a="t" value="'+esc(r.t)+'">';
  h+='<div style="display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;margin:.3rem 0">'+chk('data-a-all',core.every(k=>to.includes(k)),'All')
    +D.vocab.who.map(w=>chk('data-a-who="'+w.k+'"',to.includes(w.k),WHO_EMOJI[w.k]||'🧑')).join('')
    +ext.map(w=>chk('data-a-who="'+w.k+'"',to.includes(w.k),w.emoji||'🧑')).join('')+'</div>';
  h+=tokenChips('f-ar-text').replace(/f-mtext/g,'f-ar-text');
  h+='<textarea class="fe-in" id="f-ar-text" data-a="text" data-tip-ta="f-ar-text" rows="2" style="width:100%;resize:vertical" placeholder="Message (blank: use default)">'+esc(r.text||'')+'</textarea></div>';
  box.innerHTML=h;
  const set=v=>{ F.e.attach_reminder=v };
  box.querySelectorAll('[data-a]').forEach(inp=>{
    const f=inp.dataset.a;
    if(f==='text'){ inp.oninput=()=>set({...attRem(),text:inp.value}); return }
    if(f==='t') inp.oninput=()=>{ inp.value=maskTime(inp.value) };
    inp.onchange=()=>{
      const cur={...attRem()};
      if(f==='kind'){ const v=inp.value; if(v==='d') return; const keep={to:cur.to||[],text:cur.text||''};
        set(v==='b'?{k:'b',n:1,u:'day',...keep}:{k:'c',day:v==='cs'?'same':'prior',t:v==='cs'?'09:00':'12:00',...keep}); drawAttRem(); return }
      if(f==='n') cur.n=Number(inp.value); else if(f==='u') cur.u=inp.value;
      else { const t=parseTime(inp.value); if(t) cur.t=t; else inp.value=cur.t }
      set(cur);
    };
  });
  const boxes=[...box.querySelectorAll('[data-a-who]')], all=box.querySelector('[data-a-all]');
  const pick=()=>{ set({...attRem(),to:boxes.filter(b=>b.checked).map(b=>b.dataset.aWho)}); drawAttRem() };
  boxes.forEach(b=>b.onchange=pick);
  all.onchange=()=>{ boxes.forEach(b=>{ if(core.includes(b.dataset.aWho)) b.checked=all.checked }); pick() };
}
function drawForm(){
  const e=F.e, personal=e.section==='personal', yearly=isYearly(e), allDay=allDayNow(e), mode=e.send_to;
  let h='<div class="fe-panel fe-form"><h3><span>'+(F.mode==='edit'?'Edit entry':(F.mode==='review'?'Approve fixture':'Add entry'))+'</span><button type="button" class="btn btn-g btn-sm" id="f-close">Close</button></h3>';
  h+='<div class="fe-errs" id="f-errs"></div><div class="fe-warns" id="f-warns"></div>';
  h+='<div class="fe-grid fe-s1">'+whoBlock(e,personal)+sendBlock(e,personal)
    +(personal?'<div class="full"><label class="fl">Message</label><textarea class="fc" id="f-title" rows="4" style="resize:vertical">'+esc(e.title)+'</textarea></div>':'<div class="full"><label class="fl">Title</label><input class="fc" id="f-title" maxlength="120" value="'+esc(e.title)+'"></div>')
    +'<div><label class="fl">Type</label>'+typeDropdown(e)+'</div></div>';
  if(F.step===1){
    h+='<div class="btn-row" style="margin-top:1rem"><span style="flex:1"></span><button type="button" class="btn btn-p" id="f-next">Next</button></div>';
  } else {
    h+=whenBlock(e,mode,yearly,allDay);
    if(F.mode!=='review') h+='<div id="f-attbox"></div>';
    if(mode!=='Msg') h+=calBlock(e,yearly,allDay);
    if(mode!=='Cal') h+=msgBlock(e,allDay);
    h+='<div class="btn-row" style="margin-top:1rem">'+(mode!=='Cal'?'<button type="button" class="btn btn-g" id="f-prev">Preview messages</button>':'')+'<span style="flex:1"></span>'
      +'<button type="button" class="btn btn-p" id="f-save">'+(F.mode==='review'?'Approve':'Save')+'</button></div>';
    h+='<div class="fe-prev" id="f-preview"></div>';
  }
  h+='</div>';
  const m=$('#fe-modal'); m.innerHTML=h; m.style.display='flex';
  m.onclick=ev=>{if(ev.target===m) closeModal()};
  wireForm();
}
function closeModal(){ if(F&&F.ddOutside) document.removeEventListener('mousedown',F.ddOutside); $('#fe-modal').style.display='none'; $('#fe-modal').innerHTML=''; F=null; U=null }

// a new Type was chosen from the dropdown
function typeChosen(){
  syncFromForm(); const e=F.e;
  if(F.mode==='create'){
    if(e.section!=='personal'&&e.section!=='tv') e.section=(D.vocab.type_section||{})[e.type]||'other';
    const d=defaultsFor(e.type,e.section); e.cal_alert=d.cal; e.msg_reminders=d.msg;
    if(isYearly(e)&&F.step>1) e.start_date=e.start_date||isoOf(new Date());
  }
  normalize(); drawForm();
  const b=$('#f-type-btn'); if(b) b.focus();                 // keep the keyboard where it was
}
// reading the form back into F.e (hidden fields keep their values while the form is open)
function readDate(id,key,yearly){
  const el=$('#'+id); if(!el) return;
  if(!yearly&&el.type==='date'){F.bad[id]=false;F.e[key]=el.value||'';return;}
  const raw=el.value.trim(); F.txt[id]=raw;
  const iso=raw===''?'':(yearly?dmToIso(raw,F.year):dmyToIso(raw));
  F.bad[id]=(iso===null);
  F.e[key]=iso===null?'':iso;
}
function readTime(id,key){
  const el=$('#'+id); if(!el) return;
  F.bad[id]=false; F.e[key]=el.value||'';
}
function syncFromForm(){
  const e=F.e, g=id=>$(id);
  e.title=g('#f-title').value; e.type=g('#f-type').dataset.value;
  if(e.section==='personal'&&e.owner==='admin') e.to=[...document.querySelectorAll('[data-to]')].filter(x=>x.checked).map(x=>x.dataset.to);
  else{const core=[...document.querySelectorAll('[data-who]')].filter(x=>x.checked).map(x=>x.dataset.who);const ext=[...document.querySelectorAll('[data-who-ext]')].filter(x=>x.checked).map(x=>x.dataset.whoExt);e.who=[...core,...ext];}
  const sv=document.querySelector('input[name=f-send]:checked'); if(sv) e.send_to=sv.value;
  if(F.step<2) return;
  const y=isYearly(e);
  readDate('f-sd','start_date',y);
  if(!y){
    if($('#f-ed')) readDate('f-ed','end_date',false);
    if($('#f-allday')) e.all_day=g('#f-allday').checked;
    if($('#f-yearly')) e.repeats_yearly=g('#f-yearly').checked;
    if($('#f-st')) readTime('f-st','start_time');
    if($('#f-et')) readTime('f-et','end_time');
    if($('#f-tz')) e.timezone=g('#f-tz').value;
    if($('#f-etz')) e.end_timezone=g('#f-etz').value; else if($('#f-tz')) e.end_timezone=e.timezone;
    if($('#f-loc')) e.location=g('#f-loc').value;
  }
  e.notes=g('#f-notes').value;
  if($('#f-alert')){ const a=g('#f-alert').value; e.cal_alert=a===''?null:Number(a) }
  if($('#f-show')) e.show_as=g('#f-show').value;
  if($('#f-quiet')) e.quiet=g('#f-quiet').value;
  if($('#f-mtext')) e.msg_text=g('#f-mtext').value;
  if($('#f-ar-text')&&(e.attach_reminder||$('#f-ar-text').value)) e.attach_reminder={...attRem(),text:$('#f-ar-text').value};
  // Read per-reminder text directly from DOM so paste/autofill are never lost
  document.querySelectorAll('.fe-rem [data-f="text"]').forEach(ta=>{
    const idx=Number(ta.closest('.fe-rem').dataset.i);
    if(F.e.msg_reminders[idx]!==undefined) F.e.msg_reminders[idx].text=ta.value;
  });
}
// rules that follow from the Type and from All day
function normalize(){
  const e=F.e, y=isYearly(e);
  if(y){ e.all_day=true; e.repeats_yearly=true; e.show_as='' }
  if(e.section==='personal') e.send_to='Msg';
  const now=allDayNow(e);
  if(now&&!F.allPrev){                                    // timed -> all day
    F.hold.st=e.start_time; F.hold.et=e.end_time; e.start_time=''; e.end_time='';
    if(!(e.msg_reminders||[]).length) e.msg_reminders=[{k:'b',n:1,u:'hour',text:''}];
    if(e.cal_alert!=null&&!DAY_ALERTS.includes(e.cal_alert)) e.cal_alert=1440;
    followEnd(false);
  }
  if(!now&&F.allPrev){                                    // all day -> timed
    e.start_time=F.hold.st||hhmmOf(nextHour());
    e.msg_reminders=(e.msg_reminders||[]).map(r=>r.k==='d'?{k:'b',n:r.n,u:r.u}:r);
    if(F.hold.et&&F.endTouched) e.end_time=F.hold.et; else followEnd(true);
  }
  F.allPrev=now;
}
function setIfPresent(id,v){ const el=$(id); if(el&&document.activeElement!==el) el.value=v }
function refreshEndInputs(){
  const e=F.e;
  setIfPresent('#f-ed',e.end_date||'');
  setIfPresent('#f-et',e.end_time||'');
}

function wireForm(){
  const redraw=()=>{ syncFromForm(); normalize(); drawForm() };
  $('#f-close').onclick=closeModal;
  document.querySelectorAll('input[name=f-send]').forEach(x=>x.onchange=redraw);
  wireTypeDropdown();
  (()=>{const ab=$('#f-who-all');if(!ab)return;const fb=document.querySelector('[data-who="family"]');const ib=[...document.querySelectorAll('[data-who]')].filter(x=>x.dataset.who!=='family');ab.onchange=()=>{ib.forEach(x=>{x.checked=ab.checked;});if(ab.checked&&fb)fb.checked=false;};ib.forEach(x=>x.onchange=()=>{const all=ib.every(b=>b.checked);ab.checked=all;if(all&&fb)fb.checked=false;});if(fb)fb.onchange=()=>{if(fb.checked){ab.checked=false;if(ib.every(b=>b.checked))ib.forEach(x=>{x.checked=false;});}};})();
  if($('#f-next')) $('#f-next').onclick=()=>{
    const errs=validate(false); showIssues(errs,[]); if(errs.length) return;
    F.step=2; normalize(); followEnd(false); drawForm();
  };
  if(F.step<2) return;
  drawAtt();
  drawAttRem();
  if($('#f-allday')) $('#f-allday').onchange=redraw;
  if($('#f-yearly')) $('#f-yearly').onchange=()=>syncFromForm();
  document.querySelectorAll('[data-date]').forEach(el=>{
    const withYear=el.dataset.date==='dmy';
    el.oninput=()=>{ const p=el.selectionStart, before=el.value.length; el.value=maskDate(el.value,withYear) };
    el.onchange=()=>{
      syncFromForm();
      if(el.id==='f-ed') F.endTouched=true; else if(el.id==='f-sd') followEnd(false);
      refreshEndInputs(); if(el.id==='f-sd'&&isYearly(F.e)) F.year=+(F.e.start_date||'').slice(0,4)||F.year;
    };
  });
  document.querySelectorAll('[data-time]').forEach(el=>{
    el.onchange=()=>{ syncFromForm(); if(el.id==='f-et') F.endTouched=true; else if(el.id==='f-st') followEnd(false); refreshEndInputs() };
  });
  document.querySelectorAll('input[type=date].fc').forEach(el=>{
    el.onchange=()=>{
      syncFromForm();
      if(el.id==='f-ed') F.endTouched=true; else if(el.id==='f-sd'){followEnd(false);refreshEndInputs();}
      if(el.id==='f-sd'&&isYearly(F.e)) F.year=+(F.e.start_date||'').slice(0,4)||F.year;
    };
  });

  if($('#f-tz')) $('#f-tz').onchange=()=>{ syncFromForm(); if(!F.endTzTouched) F.e.end_timezone=F.e.timezone; drawForm() };
  if($('#f-etz')) $('#f-etz').onchange=()=>{ syncFromForm(); F.endTzTouched=true; drawForm() };
  if($('#f-alert')) $('#f-alert').onchange=()=>syncFromForm();
  if($('#f-msgbox')){
    drawRems();
    $('#f-addrem').onclick=()=>{
      syncFromForm(); const e=F.e, cap=D.caps.msg;
      if(e.msg_reminders.length>=cap) return note('That is the most message reminders allowed ('+cap+').',false);
      e.msg_reminders.push({k:'b',n:1,u:'hour',text:''});
      drawRems();
    };
  }
  if($('#f-save')) $('#f-save').onclick=save;
  if($('#f-prev')) $('#f-prev').onclick=preview;
}
function drawRems(){
  const e=F.e, box=$('#f-rems'), list=e.msg_reminders;
  box.innerHTML=list.length?list.map((r,i)=>{
    let h='<div class="fe-rem" data-i="'+i+'">';
      const kind=r.k==='c'?(r.day==='same'?'cs':'cp'):r.k;
      h+='<select class="fe-in" data-f="kind">'+opt('b','before the start',kind==='b')+(r.k==='d'?opt('d','days or weeks before, at',true):'')+opt('cs','on the day at',kind==='cs')+opt('cp','the day before at',kind==='cp')+'</select>';
      if(r.k!=='c') h+='<input class="fe-in" type="number" min="0" max="9999" style="width:70px" data-f="n" value="'+esc(r.n)+'"><select class="fe-in" data-f="u">'+(r.k==='d'?['day','week']:['minute','hour','day','week']).map(u=>opt(u,u+'s',r.u===u)).join('')+'</select>';
      if(r.k!=='b') h+='<input class="fe-in" type="text" inputmode="numeric" maxlength="5" style="width:70px" data-f="t" data-time="1" value="'+esc(r.t)+'">';
    if(D.vocab.who&&D.vocab.who.length){const rto=(r.to===null||r.to===undefined)?null:r.to;h+='<div class="fe-rem-to" style="display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;margin:.3rem 0"><label class="fe-chk"><input type="checkbox" data-rem-all="'+i+'" '+(rto===null?'checked':'')+'>&#xa0;All</label>'+D.vocab.who.map(w=>'<label class="fe-chk"><input type="checkbox" data-rw="'+w.k+'" data-ri="'+i+'" '+(rto===null||rto.includes(w.k)?'checked':'')+'>&#xa0;'+(WHO_EMOJI[w.k]||'🧑')+'</label>').join('')+((D.vocab.who_ext&&D.vocab.who_ext.length)?D.vocab.who_ext.map(w=>'<label class="fe-chk"><input type="checkbox" data-rw="'+w.k+'" data-ri="'+i+'" '+(rto&&rto.includes(w.k)?'checked':'')+'>&#xa0;'+(w.emoji||'🧑')+'</label>').join(''):'')+'</div>';}
    const remTaId='f-rem-text-'+i;
    h+=tokenChips(remTaId).replace(/f-mtext/g,remTaId);
    h+='<textarea class="fe-in" data-f="text" data-tip-ta="'+remTaId+'" rows="2" style="width:100%;resize:vertical" placeholder="'+(i===0?'Message (blank: use default)':'Message (blank: use prior reminder text or default)')+'">'+esc(r.text||'')+'</textarea>';
    h+='<button type="button" class="btn btn-g btn-sm" data-del="'+i+'">Remove</button>';
    return h+'</div>';
  }).join(''):'<div class="fe-mut" style="margin-bottom:.4rem;font-size:.78rem">No message reminders.</div>';
  box.querySelectorAll('.fe-rem').forEach(row=>{
    const i=Number(row.dataset.i);
    row.querySelectorAll('[data-f]').forEach(inp=>{
      if(inp.dataset.f==='text'){ inp.oninput=()=>{ F.e.msg_reminders[i].text=inp.value }; return; }
      if(inp.dataset.f==='t') inp.oninput=()=>{ inp.value=maskTime(inp.value) };
      inp.onchange=()=>{
        const r=F.e.msg_reminders[i], f=inp.dataset.f;
        if(f==='kind'){ const v=inp.value; if(v==='d') return; const keep={text:r.text||''}; if(r.to!==undefined) keep.to=r.to; F.e.msg_reminders[i]=v==='b'?{k:'b',n:1,u:'hour',...keep}:{k:'c',day:v==='cs'?'same':'prior',t:v==='cs'?'09:00':'12:00',...keep}; drawRems() }
        else if(f==='n') r.n=Number(inp.value); else if(f==='u') r.u=inp.value;
        else if(f==='t'){ const t=parseTime(inp.value); if(t) r.t=t; else inp.value=r.t }
      };
    });
    row.querySelector('[data-del]').onclick=()=>{F.e.msg_reminders.splice(i,1);drawRems()};
    const rab=row.querySelector('[data-rem-all]');
    if(rab){const rwb=[...row.querySelectorAll('[data-rw]')];const coreK=new Set(D.vocab.who.map(w=>w.k));rab.onchange=()=>{if(rab.checked){rwb.forEach(x=>{x.checked=coreK.has(x.dataset.rw);});F.e.msg_reminders[i].to=null;}else{rwb.forEach(x=>{x.checked=false;});F.e.msg_reminders[i].to=[];}};rwb.forEach(x=>x.onchange=()=>{rab.checked=false;const sel=rwb.filter(b=>b.checked).map(b=>b.dataset.rw);F.e.msg_reminders[i].to=sel.length?sel:null;});}
  });
}
// checks: step 1 before Next, everything before Save
function validate(final){
  syncFromForm();
  const e=F.e, errs=[], mode=e.send_to, allDay=allDayNow(e), yearly=isYearly(e), adminTab=e.section==='personal'&&e.owner==='admin';
  if(!e.title.trim()) errs.push(e.section==='personal'?'Add a message.':'Add a title.');
  if(adminTab?!(e.to||[]).length:!e.who.length) errs.push('Choose who gets it.');
  if(!final) return errs;
  if(F.bad['f-sd']||!e.start_date) errs.push(yearly?'Enter the date as dd/mm, for example 14/10.':'Enter the date as dd/mm/yyyy, for example 14/10/2026.');
  if(!yearly){
    if(F.bad['f-ed']) errs.push('Enter the end date as dd/mm/yyyy.');
    if(!allDay){
      if(F.bad['f-st']||!e.start_time) errs.push('Enter the start time as HH:MM (24 hour), or tick All day.');
      if(mode!=='Msg'&&F.bad['f-et']) errs.push('Enter the end time as HH:MM (24 hour).');
    }
    if(mode!=='Msg'&&e.start_date&&e.end_date&&e.end_date<e.start_date) errs.push('The end date is before the start date.');
    if(mode!=='Msg'&&!allDay&&e.start_date&&e.end_date&&e.start_time&&e.end_time){
      const stz=e.timezone||'Europe/London', etz=e.end_timezone||stz, a=zoneMs(e.start_date,e.start_time,stz), b=zoneMs(e.end_date,e.end_time,etz);
      if(a!==null&&b!==null&&b<a) errs.push(stz===etz?'The end time is before the start time.':'The end is before the start once the two time zones are applied.');
    }
  }
  return errs;
}
function payload(){
  syncFromForm(); const e=JSON.parse(JSON.stringify(F.e)), m=e.send_to;
  if(m==='Msg'){ e.cal_alert=null; e.show_as=''; e.end_date=''; e.end_time='' }     // hidden values are ignored on save; a message-only entry ends when it starts
  if(m==='Cal'){ e.msg_reminders=[]; e.msg_text='' }
  if(allDayNow(e)){ e.start_time=''; e.end_time=''; e.timezone=null; e.end_timezone=null }
  else if(m==='Msg'){ e.end_timezone=e.timezone }
  const ar=m==='Cal'?null:(e.attach_reminder||null);
  if(ar&&!(e.attachments||[]).length) ar.to=[];
  const files=F.mode==='review'?{}:{attachments:(e.attachments||[]).map(a=>a.token?{token:a.token}:{file:a.file}),attach_reminder:ar};
  return {...files,section:e.section,owner:e.owner,title:e.title.trim(),type:e.type,start_date:e.start_date,start_time:e.start_time,end_date:e.end_date,end_time:e.end_time,timezone:e.timezone,end_timezone:e.end_timezone,
    all_day:e.all_day,repeats_yearly:e.repeats_yearly,location:e.location,notes:e.notes,who:e.who,to:e.to||[],send_to:e.send_to,
    show_as:e.show_as,cal_alert:e.cal_alert,msg_reminders:e.msg_reminders,quiet:e.quiet,msg_text:e.msg_text};
}
function showIssues(errs,warns){
  const E=$('#f-errs'), W=$('#f-warns'); if(!E) return;
  E.style.display=errs&&errs.length?'block':'none'; E.innerHTML=errs&&errs.length?'<ul>'+errs.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'';
  W.style.display=warns&&warns.length?'block':'none'; W.innerHTML=warns&&warns.length?warns.map(esc).join('<br>'):'';
  if(errs&&errs.length) E.scrollIntoView({block:'nearest'});
}
async function preview(){
  const errs=validate(true); showIssues(errs,[]); if(errs.length) return;
  const r=await call('POST','/api/fe/preview',payload());
  if(!r.ok) return showIssues([r.error]);
  showIssues(r.errors,r.warnings);
  const box=$('#f-preview'); box.style.display='block';
  if(r.errors.length){ box.innerHTML='Fix the problems above to see the messages.'; return }
  let h='<b>Who receives messages:</b> '+(r.recipients&&r.recipients.length?esc(r.recipients.join(', ')):'<span class="fe-mut">nobody yet</span>')+'<br><br>';
  if(!r.messages.length) h+='<span class="fe-mut">No message reminders are set.</span>';
  r.messages.forEach(m=>{h+='<div class="fe-s">'+esc(m.when)+' ('+esc(m.reminder)+')'+(m.past?' - <span class="fe-bad">already passed, will not be sent</span>':'')+'</div><pre>'+esc(m.text)+'</pre>'});
  box.innerHTML=h;
}
async function save(){
  if(F.uploading) return showIssues(['Wait for the upload to finish.']);
  const errs=validate(true); showIssues(errs,[]); if(errs.length) return;
  const p=payload();
  const btn=$('#f-save'); btn.disabled=true;
  let r;
  if(F.mode==='review'){
    let edits=undefined;
    if(F.proposed){
      const diff={};
      for(const k of Object.keys(p)){
        if(JSON.stringify(p[k])!==JSON.stringify(F.proposed[k])) diff[k]=p[k];
      }
      if(Object.keys(diff).length) edits=diff;
    } else { edits=p; }
    r=await call('POST','/api/fe/review/approve',{key:F.reviewKey,...(edits?{edits}:{})});
  }
  else if(F.mode==='edit'){ r=await call('PUT','/api/fe/entry/'+encodeURIComponent(F.id),p) }
  else { r=await call('POST','/api/fe/entry',p) }
  if($('#f-save')) btn.disabled=false;
  if(!r.ok) return showIssues(r.errors||[r.error]);
  note((r.warnings&&r.warnings.length)?'Saved. '+r.warnings[0]:'Saved');
  closeModal(); load(true);
}

// ─── Excel upload ────────────────────────────────────────────────────────────
// ─── review queue ────────────────────────────────────────────────────────────
function rvDetail(it,f,i,ch){
  const nm={admin:'Admin',adult2:'Adult2',child1:'Child1',family:'Family'};
  const who=(f.who||[]).map(w=>nm[w]||w).join(', ')||'-';
  const dest={Cal:'Calendar only',Msg:'Messages only',Both:'Calendar and messages'}[f.send_to]||f.send_to||'-';
  const alrt=f.cal_alert==null?'None':(f.cal_alert>=60&&f.cal_alert%60===0?(f.cal_alert/60)+(f.cal_alert===60?' hour':' hours'):f.cal_alert+' minutes')+' before';
  const remU={minute:'m',hour:'h',day:'d',week:'w'};const rem=(f.msg_reminders||[]).length?f.msg_reminders.map(r=>r.k==='b'?'⏳'+r.n+(remU[r.u]||r.u):r.k==='d'?'📅-'+r.n+(remU[r.u]||r.u)+' '+r.t:(r.day==='same'?'⏰':'📅-1')+' '+r.t).join('  '):'None';
  const dt=(d,t)=>fd(d)+(t?' '+esc(t):'');
  const sameDay=!f.end_date||f.end_date===f.start_date;
  const when=f.all_day?fd(f.start_date)+(sameDay?'':' to '+fd(f.end_date))+' (all day)':dt(f.start_date,f.start_time)+' to '+(sameDay?esc(f.end_time||'-'):dt(f.end_date,f.end_time));
  const seen=s=>esc((s||'').replace('T',' ').slice(0,16)||'-');
  const row=(k,v,w)=>'<div'+(w?' class="fe-rv-w"':'')+'><b>'+k+'</b>'+v+'</div>';
  let h='<div class="fe-rv-g">'
    +row('When',when)+row('Where',esc(f.location||'-'))+row('Type',esc(f.type||'-'))
    +row('For',esc(who))+row('Approving sends it to',esc(dest))+row('Calendar alert',esc(alrt))+row('Shows as',esc(f.show_as||'-'))
    +row('Message reminders',esc(rem))+row('Source',esc(it.source||'-')+' - first seen '+seen(it.first_seen)+', last seen '+seen(it.last_seen))
    +row('Notes','<span style="white-space:pre-wrap">'+esc(f.notes||'-')+'</span>',true)
    +'</div>';
  if(ch) h+='<div class="fe-banner warn">Changed: '+esc((it.changes||[]).join(', '))+'</div>';
  else h+='<div class="btn-row" style="margin-top:.6rem"><button class="btn btn-g btn-sm" data-edit-rv="'+i+'">Edit...</button></div>';
  return h;
}

function renderReview(el){
  const items=D.review||[];
  if(!items.length){ el.innerHTML='<div class="card"><div class="card-b" style="color:var(--t2)">Nothing to review. New school and Spond fixtures appear here for you to approve.</div></div>'; return }
  const order=items.map((it,i)=>i).sort((a,b)=>{const x=items[a].proposed,y=items[b].proposed; return ((x.start_date||'')+' '+(x.start_time||'')).localeCompare((y.start_date||'')+' '+(y.start_time||''))});
  const hasNew=items.some(it=>it.kind!=='changed'), hasCh=items.some(it=>it.kind==='changed');
  let h='<div class="fe-banner info" style="margin-bottom:.7rem">'+(hasNew?'Approving a new fixture adds it to the calendar with a 1 hour alert. No message reminders, because fixture alerts already message the family (use Edit... to add one). ':'')+(hasCh?'Approving a changed fixture updates the details only; your choices stay.':'')+'</div>';
  h+='<div class="fe-rv-bar"><label class="fe-chk"><input type="checkbox" id="rv-all"> Select all</label><span class="fe-s" id="rv-n"></span><button class="btn btn-s btn-sm" id="rv-ok" disabled>Approve selected</button><button class="btn btn-d btn-sm" id="rv-no" disabled>Reject selected</button></div>';
  h+=order.map(i=>{
    const it=items[i], f=it.proposed, ch=it.kind==='changed';
    return '<div class="fe-rv"><div class="fe-rv-h" data-tg="'+i+'"><input type="checkbox" data-sel="'+i+'">'
      +'<span class="fe-rv-when">'+fd(f.start_date)+' '+(f.start_time?esc(f.start_time):'')+(f.end_time?' - '+esc(f.end_time):'')+'</span>'
      +'<span class="fe-rv-t">'+emoji(f.type)+' '+esc(f.title)+'</span>'
      +'<span class="bdg '+(ch?'b-warn':'b-info')+'">'+(ch?'Changed':'New')+' · '+esc(it.source)+'</span>'
      +'<span class="fe-rv-b"><button class="btn btn-sm" data-ed="'+i+'" style="background:rgba(194,105,0,.18);border:1px solid #c26900;color:#e07800">Edit</button><button class="btn btn-d btn-sm" data-no="'+i+'">Reject</button><button class="btn btn-s btn-sm" data-ok="'+i+'">Approve</button></span></div>'
      +'<div class="fe-rv-d" id="rv-d'+i+'" style="display:none">'+rvDetail(it,f,i,ch)+'</div></div>';
  }).join('');
  el.innerHTML=h;
  const chosen=()=>Array.from(el.querySelectorAll('[data-sel]:checked')).map(c=>+c.dataset.sel);
  const upd=()=>{const n=chosen().length; el.querySelector('#rv-n').textContent=n?n+' selected':''; el.querySelector('#rv-ok').disabled=!n; el.querySelector('#rv-no').disabled=!n; el.querySelector('#rv-all').checked=(n===items.length)};
  const approve=async idxs=>{
    const noWho=idxs.filter(i=>!(items[i].proposed.who||[]).length);
    if(noWho.length){note('Cannot approve: '+noWho.length+' entr'+(noWho.length===1?'y':'ies')+' ha'+(noWho.length===1?'s':'ve')+' no one selected. Open and edit to set who it\'s for.',false);return;}
    for(const i of idxs){ const r=await call('POST','/api/fe/review/approve',{key:items[i].key}); if(!r.ok){ note(r.error,false); load(true); return } } note(idxs.length>1?'Approved '+idxs.length:'Approved'); load(true) };
  const reject=async idxs=>{ if(!confirm(idxs.length>1?'Reject '+idxs.length+' fixtures? They will not be suggested again.':'Reject this fixture? It will not be suggested again.')) return; for(const i of idxs){ const r=await call('POST','/api/fe/review/reject',{key:items[i].key}); if(!r.ok){ note(r.error,false); load(true); return } } note(idxs.length>1?'Rejected '+idxs.length:'Rejected'); load(true) };
  el.querySelectorAll('[data-sel]').forEach(c=>{c.onclick=e=>{e.stopPropagation(); upd()}});
  el.querySelector('#rv-all').onclick=e=>{el.querySelectorAll('[data-sel]').forEach(c=>{c.checked=e.target.checked}); upd()};
  el.querySelectorAll('[data-tg]').forEach(r=>{r.onclick=e=>{ if(e.target.closest('button,input')) return; const d=el.querySelector('#rv-d'+r.dataset.tg); d.style.display=(d.style.display==='none')?'block':'none' }});
  el.querySelectorAll('[data-ed]').forEach(b=>{b.onclick=()=>{const i=+b.dataset.ed;openForm(null,{review:items[i].key,entry:JSON.parse(JSON.stringify(items[i].proposed)),proposed:items[i].proposed})}});
  el.querySelectorAll('[data-ok]').forEach(b=>{b.onclick=()=>approve([+b.dataset.ok])});
  el.querySelectorAll('[data-no]').forEach(b=>{b.onclick=()=>reject([+b.dataset.no])});
  el.querySelector('#rv-ok').onclick=()=>approve(chosen());
  el.querySelector('#rv-no').onclick=()=>reject(chosen());
  el.querySelectorAll('[data-edit-rv]').forEach(b=>b.onclick=()=>{const it=items[b.dataset.editRv]; openForm(null,{review:it.key,entry:Object.assign(newEntry(),it.proposed),proposed:it.proposed})});
}

// ─── subscriptions ───────────────────────────────────────────────────────────
function renderSubs(el){
  const subs=D.subscriptions;
  let h='<p class="fe-s" style="margin-bottom:.8rem">A subscription is allowed for the people listed here and received by those who have <b>subscribed</b> (on the console Subscriptions page or by text). Entries on this page no longer link to a subscription; sending to subscribers will move to the Subscriptions area.</p>'
    +'<div class="fe-cards">';
  subs.forEach((s,i)=>{ h+=subCard(s,i) });
  h+='<div class="fe-card"><h4>New subscription</h4><div class="fe-hint" style="margin-bottom:.6rem">For example "Sport A fixtures".</div><button class="btn btn-p btn-sm" id="s-new">+ Add subscription</button></div></div>';
  el.innerHTML=h;
  el.querySelectorAll('[data-ssave]').forEach(b=>b.onclick=()=>saveSub(b.dataset.ssave));
  el.querySelectorAll('[data-sdel]').forEach(b=>b.onclick=async()=>{ if(!confirm('Delete this subscription?')) return; const r=await call('DELETE','/api/fe/subscription/'+encodeURIComponent(b.dataset.sdel)); if(!r.ok) return note(r.error,false); note('Deleted'); load(true)});
  $('#s-new').onclick=()=>{ D.subscriptions.push({id:'',name:'',description:'',elig:'family',named:[],opt_in_format_ids:[],quiet:'evening',getting:[],not_subscribed:[],no_longer_eligible:[]}); renderSubs(el) };
}
function subCard(s,i){
  const nm=l=>l.length?l.map(x=>'<span class="bdg b-muted">'+esc(x)+'</span>').join(' '):'<span class="fe-mut">nobody</span>';
  return '<div class="fe-card" data-sub="'+i+'"><h4>'+esc(s.name||'New subscription')+'</h4>'
   +'<div class="fe-grid"><div class="full"><label class="fl">Name</label><input class="fc" data-sf="name" value="'+esc(s.name)+'"></div>'
   +'<div class="full"><label class="fl">Description</label><input class="fc" data-sf="description" value="'+esc(s.description||'')+'"></div>'
   +'<div><label class="fl">Who is allowed</label><select class="fc" data-sf="elig">'+opt('family','Family only',s.elig==='family')+opt('family+grey','Family and grey list',s.elig==='family+grey')+opt('named','Named people',s.elig==='named')+'</select></div>'
   +'<div><label class="fl">Named people <span class="fe-mut">(comma separated)</span></label><input class="fc" data-sf="named" value="'+esc((s.named||[]).join(', '))+'"></div>'
   +'<div><label class="fl">Opt-in format IDs</label><input class="fc" data-sf="ids" value="'+esc((s.opt_in_format_ids||[]).join(', '))+'"><div class="fe-hint">The existing subscription codes that mean "yes" (for example 6711, 6712).</div></div>'
   +'<div><label class="fl">Quiet hours</label><select class="fc" data-sf="quiet">'+opt('evening','Send the evening before at 21:00',s.quiet==='evening')+opt('hold','Wait until 07:00',s.quiet==='hold')+'</select></div></div>'
   +'<div class="fe-names" style="margin-top:.7rem"><div class="fe-s">Receiving now</div>'+nm(s.getting||[])+'<div class="fe-s" style="margin-top:.4rem">Allowed but not subscribed</div>'+nm(s.not_subscribed||[])
   +((s.no_longer_eligible||[]).length?'<div class="fe-s" style="margin-top:.4rem">Subscribed but no longer allowed</div>'+nm(s.no_longer_eligible):'')+'</div>'
   +'<div class="btn-row" style="margin-top:.8rem"><button class="btn btn-p btn-sm" data-ssave="'+i+'">Save</button>'+(s.id?'<button class="btn btn-d btn-sm" data-sdel="'+esc(s.id)+'">Delete</button>':'')+'</div></div>';
}
async function saveSub(i){
  const card=document.querySelector('[data-sub="'+i+'"]'); const s=D.subscriptions[i];
  const g=k=>card.querySelector('[data-sf="'+k+'"]').value;
  const body={id:s.id,name:g('name'),description:g('description'),elig:g('elig'),named:g('named').split(',').map(x=>x.trim()).filter(Boolean),
    opt_in_format_ids:g('ids').split(',').map(x=>x.trim()).filter(Boolean),quiet:g('quiet')};
  const r=await call('POST','/api/fe/subscription',body);
  if(!r.ok) return note(r.error,false);
  note('Saved'); load(true);
}

// ─── status ──────────────────────────────────────────────────────────────────
function renderStatus(el){
  const s=D.status, st=s.settings;
  const modeBadge={ 'dry-run':'b-warn', live:'b-ok', off:'b-muted' }[st.dispatcher_mode];
  let h='<div class="fe-cards"><div class="fe-card"><h4>Message reminders</h4>'
   +'<div style="margin:.3rem 0 .6rem"><span class="bdg '+modeBadge+'">'+esc(st.dispatcher_mode)+'</span></div>'
   +'<select class="fc" id="st-mode">'+opt('dry-run','Dry run: write what would be sent to the log, send nothing',st.dispatcher_mode==='dry-run')+opt('live','Live: send reminders',st.dispatcher_mode==='live')+opt('off','Off',st.dispatcher_mode==='off')+'</select>'
   +'<div class="fe-hint">Live never sends anything for a reminder time before you switched it on, and drops reminders more than 3 hours late.</div>'
   +'<div class="fe-s" style="margin-top:.6rem">Last run: '+esc(s.dispatcher_last_run||'never')+(s.live_since?'<br>Live since: '+esc(s.live_since):'')+'</div></div>'
   +'<div style="display:flex;flex-direction:column;gap:.9rem"><div class="fe-card"><h4>Calendar</h4><div class="fe-s">Backend: '+esc(st.calendar_backend)+'<br>Entries with a sync error: <b class="'+(s.calendar_errors?'fe-bad':'fe-ok')+'">'+s.calendar_errors+'</b></div></div><div class="fe-card"><h4>Review queue</h4><label class="fe-chk"><input type="checkbox" id="st-bot-notify" '+(st.bot_review_notify?'checked':'')+'> Message me immediately when a bot event needs review</label><div class="fe-s" style="margin-top:.4rem">The 2-hour stale reminder always fires regardless.</div></div></div>'
   +'<div class="fe-card"><h4>Fixtures</h4><label class="fe-chk"><input type="checkbox" id="st-notify" '+(st.review_notify?'checked':'')+'> Message me when fixtures need review</label>'
   +'<label class="fe-chk" style="margin-top:.5rem"><input type="checkbox" id="st-fix" '+((st.state_exclude_sources||[]).length?'':'checked')+'> Show approved fixtures to the other services (may repeat what the school and Spond services already send)</label>'
   +'<div class="fe-s" style="margin-top:.6rem">State file last written: '+esc(s.state_updated||'never')+'</div></div></div>';
  h+='<div class="card" style="margin-top:1rem"><div class="card-h">Recent reminder activity</div><div class="tbl-resp"><table class="tbl"><thead><tr><th>Time</th><th>To</th><th>Entry</th><th>Result</th><th>Message</th></tr></thead><tbody>'
   +(s.recent.length?s.recent.map(r=>'<tr><td>'+esc(r.send_at||'')+'</td><td>'+esc(r.to||'')+'</td><td>'+esc(r.title||'')+'</td><td><span class="bdg '+({sent:'b-ok',queued:'b-info','dry-run':'b-warn',failed:'b-err',lost:'b-err'}[r.status]||'b-muted')+'">'+esc(r.status)+'</span></td><td class="fe-s" style="white-space:pre-line">'+esc(r.message||'')+'</td></tr>').join(''):'<tr><td colspan="5" style="text-align:center;color:var(--t3);padding:1rem">Nothing yet.</td></tr>')
   +'</tbody></table></div></div>';
  el.innerHTML=h;
  $('#st-mode').onchange=async e=>{ if(e.target.value==='live' && !confirm('Switch message reminders to LIVE?\n\nFrom now on, due reminders are sent by iMessage.')) {e.target.value=st.dispatcher_mode;return}
    const r=await call('POST','/api/fe/settings',{dispatcher_mode:e.target.value}); if(!r.ok) return note(r.error,false); note('Saved'); load(true)};
  $('#st-notify').onchange=async e=>{const r=await call('POST','/api/fe/settings',{review_notify:e.target.checked}); if(!r.ok) return note(r.error,false); note('Saved'); load(true)};
  $('#st-bot-notify').onchange=async e=>{const r=await call('POST','/api/fe/settings',{bot_review_notify:e.target.checked}); if(!r.ok) return note(r.error,false); note('Saved'); load(true)};
  $('#st-fix').onchange=async e=>{const r=await call('POST','/api/fe/settings',{include_fixtures_in_state:e.target.checked}); if(!r.ok) return note(r.error,false); note('Saved'); load(true)};
}

document.addEventListener('keydown',e=>{ if(e.key==='Escape' && $('#fe-modal').style.display!=='none') closeModal() });
// The console page reload every 15 minutes is switched off for this page (it would wipe an open form); refresh the data instead,
// but never while a form or an upload preview is open.
setInterval(()=>{ if($('#fe-modal').style.display==='none') load(true) }, REFRESH_MS);
load();
})();
</script>
"""
