
"""
webadmin2/usage_ui.py

Usage dashboard page for the MYAPP webadmin2 console.

AI token + print job usage per contact for the current period.

Five bar states:
  uncapped  cap is None (not configured yet)
  green     0–70% used
  amber     70–90% used
  red       90–100% used
  over      used > cap  (recording/logic error — flagged)
  blocked   cap == 0; if used > 0 also flagged as error
"""

import json
import pathlib
from datetime import datetime

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

_ROOT   = pathlib.Path(__file__).parent.parent
_STATE  = _ROOT / "state"
_SHARED = _ROOT / "shared"


def _load_contacts():
    try:
        return json.loads((_SHARED / "contacts.json").read_text()).get("contacts", [])
    except Exception:
        return []


def _load_usage():
    try:
        p = _STATE / "token_usage.json"
        return json.loads(p.read_text()) if p.exists() else {"tokens": {}, "prints": {}}
    except Exception:
        return {"tokens": {}, "prints": {}}


def _tok_period():  return datetime.now().strftime("%Y-%m")
def _prt_period():  return datetime.now().strftime("%G-W%V")


def _used_now(usage, cid, kind, period):
    e = usage.get(kind, {}).get(cid)
    if not e or e.get("period") != period:
        return 0
    return e.get("used", 0)


def _bar_state(used, cap):
    if cap is None:     return 0,   "uncapped"
    if cap == 0:        return (100 if used > 0 else 0), "blocked"
    if used > cap:      return 100, "over"
    pct = used / cap * 100
    if pct >= 90:       return pct, "red"
    if pct >= 70:       return pct, "amber"
    return pct, "green"


_COL = {
    "green":   "var(--ok)",
    "amber":   "var(--warn)",
    "red":     "var(--err)",
    "over":    "var(--err)",
    "blocked": "rgba(255,255,255,.12)",
    "uncapped":"rgba(255,255,255,.08)",
}


def _fmt(n, is_tok):
    if not is_tok: return f"{n} job{'s' if n!=1 else ''}"
    if n >= 1_000_000: return f"{n/1_000_000:.2f}M"
    if n >= 1_000:     return f"{n/1_000:.0f}K"
    return str(n)


def _bar_cell(used, cap, pct, state, is_tok):
    used_s = _fmt(used, is_tok)
    col    = _COL[state]

    if state == "uncapped":
        return (
            f'<div style="display:flex;justify-content:space-between;margin-bottom:4px">'
            f'<span style="font-size:.8rem;font-weight:500;color:var(--text)">{used_s}</span>'
            f'<span style="font-size:.7rem;color:var(--t3)">cap not set</span></div>'
            f'<div style="height:3px;background:rgba(255,255,255,.07);border-radius:99px"></div>'
            f'<div style="font-size:.68rem;color:var(--t3);margin-top:3px">not configured</div>'
        )

    cap_s = _fmt(cap, is_tok)

    if state == "blocked":
        warn  = used > 0
        sub   = f"⚠ {used_s} used despite cap: 0" if warn else "access blocked"
        u_col = "var(--err)" if warn else "var(--t3)"
        bw    = "100%" if warn else "0%"
        b_col = "var(--err)" if warn else _COL["blocked"]
        return (
            f'<div style="display:flex;justify-content:space-between;margin-bottom:4px">'
            f'<span style="font-size:.8rem;font-weight:500;color:{u_col}">{used_s}</span>'
            f'<span style="font-size:.7rem;color:var(--t3)">cap: 0 (blocked)</span></div>'
            f'<div style="height:3px;background:rgba(255,255,255,.07);border-radius:99px;overflow:hidden">'
            f'<div style="height:100%;width:{bw};background:{b_col};border-radius:99px"></div></div>'
            f'<div style="font-size:.68rem;color:{"var(--err)" if warn else "var(--t3)"};margin-top:3px">{sub}</div>'
        )

    if state == "over":
        exc_s = _fmt(used - cap, is_tok)
        return (
            f'<div style="display:flex;justify-content:space-between;margin-bottom:4px">'
            f'<span style="font-size:.8rem;font-weight:500;color:var(--err)">⚠ {used_s}</span>'
            f'<span style="font-size:.7rem;color:var(--t3)">of {cap_s}</span></div>'
            f'<div style="height:3px;background:rgba(255,255,255,.07);border-radius:99px;overflow:hidden">'
            f'<div style="height:100%;width:100%;background:var(--err);border-radius:99px"></div></div>'
            f'<div style="font-size:.68rem;color:var(--err);margin-top:3px">{exc_s} over cap</div>'
        )

    rem_s = _fmt(cap - used, is_tok)
    sub   = f"{rem_s} remaining" + ("" if is_tok else " this week")
    return (
        f'<div style="display:flex;justify-content:space-between;margin-bottom:4px">'
        f'<span style="font-size:.8rem;font-weight:500;color:var(--text)">{used_s}</span>'
        f'<span style="font-size:.7rem;color:var(--t3)">of {cap_s}</span></div>'
        f'<div style="height:3px;background:rgba(255,255,255,.07);border-radius:99px;overflow:hidden">'
        f'<div style="height:100%;width:{min(pct,100):.1f}%;background:{col};border-radius:99px"></div></div>'
        f'<div style="font-size:.68rem;color:var(--t3);margin-top:3px">{sub}</div>'
    )


def _pct_cell(used, cap, pct, state):
    if state == "uncapped":
        return '<span style="color:var(--t3);font-size:.72rem">—</span>'
    if state == "blocked":
        if used > 0:
            return '<span style="color:var(--err);font-size:.72rem">⚠ over</span>'
        return '<span style="color:var(--t3);font-size:.72rem">blocked</span>'
    if state == "over":
        return '<span style="color:var(--err);font-size:.72rem">⚠ over</span>'
    col = "var(--ok)" if state == "green" else ("var(--warn)" if state == "amber" else "var(--err)")
    return f'<span style="color:{col};font-size:.8rem;font-weight:500">{pct:.0f}%</span>'


def _section_row(label, colspan=4):
    return (
        f'<tr><td colspan="{colspan}" style="padding:.35rem .875rem;'
        f'background:rgb(35,90,103);color:#fff;font-size:.68rem;font-weight:700;'
        f'text-transform:uppercase;letter-spacing:.06em;'
        f'border-bottom:1px solid var(--cb)">{label}</td></tr>'
    )


def _render(contacts, usage):
    tp = _tok_period()
    pp = _prt_period()

    total_tok = sum(_used_now(usage, c.get("contact_id",""), "tokens", tp) for c in contacts)
    total_prt = sum(_used_now(usage, c.get("contact_id",""), "prints", pp) for c in contacts)
    ai_access = sum(1 for c in contacts if (c.get("token_cap_month") or 0) > 0)
    grey_n    = sum(1 for c in contacts if "family" not in c.get("tags", []))

    fam_rows  = ""
    grey_rows = ""

    for c in contacts:
        cid    = c.get("contact_id", "")
        name   = c.get("friendly_name", "?")
        tags   = c.get("tags", [])
        is_fam = "family" in tags

        tok_u  = _used_now(usage, cid, "tokens", tp)
        prt_u  = _used_now(usage, cid, "prints", pp)
        tok_c  = c.get("token_cap_month")
        prt_c  = c.get("print_cap_week")

        tp_pct, tp_st = _bar_state(tok_u, tok_c)
        pp_pct, pp_st = _bar_state(prt_u, prt_c)

        tok_bar  = _bar_cell(tok_u, tok_c, tp_pct, tp_st, True)
        prt_bar  = _bar_cell(prt_u, prt_c, pp_pct, pp_st, False)
        pct_cell = _pct_cell(tok_u, tok_c, tp_pct, tp_st)

        if "admin" in tags:
            badge = ('<span style="font-size:.65rem;padding:1px 7px;border-radius:99px;'
                     'background:rgba(74,124,247,.18);color:var(--acc)">admin</span>')
        elif is_fam:
            badge = ('<span style="font-size:.65rem;padding:1px 7px;border-radius:99px;'
                     'background:rgba(74,124,247,.08);color:var(--t2);'
                     'border:.5px solid rgba(74,124,247,.2)">whitelist</span>')
        else:
            badge = ('<span style="font-size:.65rem;padding:1px 7px;border-radius:99px;'
                     'background:rgba(255,255,255,.04);color:var(--t3);'
                     'border:.5px solid var(--cb)">greylist</span>')

        row = (
            f'<tr>'
            f'<td style="padding:.65rem .875rem">'
            f'<div style="font-size:.82rem;font-weight:500;color:var(--text)">{name}</div>'
            f'<div style="margin-top:3px">{badge}</div></td>'
            f'<td style="padding:.65rem .625rem">{tok_bar}</td>'
            f'<td style="padding:.65rem .625rem">{prt_bar}</td>'
            f'<td style="padding:.65rem .625rem;text-align:center">{pct_cell}</td>'
            f'</tr>'
        )
        if is_fam: fam_rows  += row
        else:      grey_rows += row

    return f"""
<div class="ph">
  <div>
    <div class="pt">AI and print usage</div>
    <div class="ps">AI period: {tp} &nbsp;·&nbsp; Print period: {pp}</div>
  </div>
</div>

<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:1rem;margin-bottom:1.25rem">
  <div class="card" style="margin:0">
    <div class="card-b">
      <div style="font-size:.68rem;color:var(--t3);text-transform:uppercase;letter-spacing:.06em;margin-bottom:.5rem">AI tokens this month</div>
      <div style="font-size:1.6rem;font-weight:700;color:var(--text)">{_fmt(total_tok,True)}</div>
      <div style="font-size:.72rem;color:var(--t2);margin-top:.25rem">across all contacts</div>
    </div>
  </div>
  <div class="card" style="margin:0">
    <div class="card-b">
      <div style="font-size:.68rem;color:var(--t3);text-transform:uppercase;letter-spacing:.06em;margin-bottom:.5rem">Contacts with AI access</div>
      <div style="font-size:1.6rem;font-weight:700;color:var(--text)">{ai_access}</div>
      <div style="font-size:.72rem;color:var(--t2);margin-top:.25rem">{grey_n} greylist blocked</div>
    </div>
  </div>
  <div class="card" style="margin:0">
    <div class="card-b">
      <div style="font-size:.68rem;color:var(--t3);text-transform:uppercase;letter-spacing:.06em;margin-bottom:.5rem">Print jobs this week</div>
      <div style="font-size:1.6rem;font-weight:700;color:var(--text)">{total_prt}</div>
      <div style="font-size:.72rem;color:var(--t2);margin-top:.25rem">across all contacts</div>
    </div>
  </div>
</div>

<div class="card" style="margin:0">
  <div class="tbl-resp">
    <table class="tbl">
      <thead>
        <tr>
          <th style="width:180px">Contact</th>
          <th>AI tokens (monthly)</th>
          <th style="width:22%">Print jobs (weekly)</th>
          <th style="width:90px;text-align:center">AI used</th>
        </tr>
      </thead>
      <tbody>
        {_section_row(f"Family")}
        {fam_rows}
        {_section_row(f"Greylist ({grey_n})")}
        {grey_rows}
      </tbody>
    </table>
  </div>
</div>
"""


def register(app, check, base):
    @app.get("/usage", response_class=HTMLResponse)
    async def usage_page(request: Request):
        user = check(request, "usage")
        if not user:
            return RedirectResponse("/login")
        if user == "forbidden":
            return HTMLResponse("<h3>Access denied</h3>", 403)
        content = _render(_load_contacts(), _load_usage())
        return HTMLResponse(base("Usage", "usage", content, user))
