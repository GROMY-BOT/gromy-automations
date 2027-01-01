"""Embed the contacts console page inside webadmin2's page frame (no iframe).

    content, scripts = embed.build(page_html, config_json)
    html = base("Contacts", "contacts", content, user, scripts)

Why: inside an iframe the page cannot share the console's background blur, its Settings colours or its opacity. Rendered
directly in the console document it gets all three from the console's own stylesheet.

How it stays out of the way (all tested in tests/test_embed.py):
  * every selector of the page's CSS is prefixed with #cc-root, including selectors inside @media blocks;
  * :root / html / body rules become #cc-root rules, and the page's own background is dropped;
  * the variables the console owns are NOT redefined: --bg, --card-bg, --card-bg2, --text, --ok, --warn. The page's --line,
    --dim and --teal-l are mapped to the console's --cb, --t2 and --acc;
  * the page's script only reacts to events inside #cc-root (see inRoot in static/index.html).
"""
from __future__ import annotations

import re
from typing import List, Tuple

ROOT = "#cc-root"
CONSOLE_OWNED = ("--bg", "--card-bg", "--card-bg2", "--text", "--ok", "--warn")
MAPPED = {"--line": "var(--cb)", "--dim": "var(--t2)", "--teal-l": "var(--acc)"}
ROOT_ONLY_DROP = ("background", "min-height")
ROOT_SELECTORS = {":root", "html", "body"}

EXTRA = """
#cc-root{background:none;display:block}
#cc-root .cc-wrap{min-height:0}
#cc-root p{margin:.5em 0}
#cc-root ol,#cc-root ul{margin:.5em 0;padding-left:1.4em}
#cc-root .card{overflow:visible}
#cc-root .cc-tabs.card{padding:0 14px;margin:0 0 14px;overflow-x:auto;overflow-y:hidden}
#cc-root input[type=checkbox],#cc-root input[type=radio]{margin:0 .2em 0 0}
#cc-root table{margin:0}
""".strip()


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _split_top(text: str, sep: str = ",") -> List[str]:
    out, depth, cur = [], 0, []
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [x.strip() for x in out if x.strip()]


def _scope_selector(sel: str) -> str:
    sel = " ".join(sel.split())
    if sel in ROOT_SELECTORS:
        return ROOT
    for head in ("html ", "body "):
        if sel.startswith(head):
            return ROOT + " " + sel[len(head):]
    if sel == "*":
        return ROOT + " *"
    return ROOT + " " + sel


def _declarations(body: str, is_root: bool) -> str:
    decls = []
    for part in _split_top(body, ";"):
        if ":" not in part:
            continue
        name, value = part.split(":", 1)
        name, value = name.strip(), value.strip()
        if is_root and (name in CONSOLE_OWNED or name in ROOT_ONLY_DROP):
            continue
        if name in MAPPED:
            value = MAPPED[name]
        decls.append("%s:%s" % (name, value))
    return ";".join(decls)


def _blocks(css: str):
    """Yield (prelude, body) for each top-level rule; body keeps nested braces for @media."""
    i, n = 0, len(css)
    while i < n:
        j = css.find("{", i)
        if j < 0:
            break
        prelude = css[i:j].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        yield prelude, css[j + 1:k - 1]
        i = k


def scope_css(css: str) -> str:
    """Prefix every selector with #cc-root. Raises ValueError on at-rules this scoper does not understand."""
    out: List[str] = []
    for prelude, body in _blocks(_strip_comments(css)):
        if prelude.startswith("@media") or prelude.startswith("@supports"):
            out.append("%s{%s}" % (prelude, scope_css(body)))
            continue
        if prelude.startswith("@"):
            raise ValueError("unsupported at-rule in the page CSS: %s" % prelude.split("{")[0][:40])
        sels = _split_top(prelude)
        is_root = any(_scope_selector(s) == ROOT and s in ROOT_SELECTORS for s in sels)
        scoped = []
        for s in sels:
            t = _scope_selector(s)
            if t not in scoped:
                scoped.append(t)
        decl = _declarations(body, is_root)
        if decl:
            out.append("%s{%s}" % (",".join(scoped), decl))
    return "\n".join(out)


def _first_style(html: str) -> str:
    m = re.search(r"<style>(.*?)</style>", html, flags=re.S)
    if not m:
        raise ValueError("no <style> block in the page")
    return m.group(1)


def _main_script(html: str) -> str:
    blocks = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
    code = [b for b in blocks if "(function()" in b]
    if not code:
        raise ValueError("no page script found")
    return code[-1]


def build(page_html: str, config_json: str) -> Tuple[str, str]:
    """Returns (content, scripts) for webadmin2's base(title, active, content, user, scripts)."""
    css = scope_css(_first_style(page_html)) + "\n" + EXTRA
    content = '<div id="cc-root"><style>\n%s\n</style><div id="app"></div><div id="toast" class="toast"></div></div>' % css
    scripts = "<script>window.__CC__=%s;</script>\n<script>%s</script>" % (config_json, _main_script(page_html))
    return content, scripts
