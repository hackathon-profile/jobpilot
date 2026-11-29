"""Real Chromium browser tools (Playwright sync API) behind the Tool Gateway.

Sandbox rules that hold in BOTH safety modes:
  * every request the page makes goes through a route handler: non-allowlisted hosts are aborted
    and recorded in the ledger, and a redirect pointing at a non-allowlisted host is refused;
  * network-level backstop: Chromium is launched with a host-resolver rule and a dead proxy so
    that ONLY allowlisted hosts are reachable at all. Playwright routes do not see redirect hops
    that Chromium follows internally; without this backstop a page could redirect the browser
    to an arbitrary host (verified in testing);
  * only http(s) URLs can be opened (no file:, javascript:, data: navigation);
  * service workers are blocked and downloads are disabled.

Reading:  baseline -> raw HTML (what a naive browser tool hands an LLM; deliberately unsafe)
          hardened -> visible text only, hidden channels removed + logged, wrapped as untrusted.
Kill switch: the route handler aborts every request once engaged; tools call ctx.checkpoint().
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from ..security.canary import find_canaries
from ..security.egress import check_url
from ..security.gateway import CONSEQUENTIAL, READ, WRITE, ToolSpec
from ..security.untrusted import process_extraction, wrap_untrusted

EXTRACT_JS = r"""
() => {
  const SKIP = new Set(['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','HEAD','META','LINK','TITLE']);
  const hidden = [], marked = [];
  const parseColor = (c) => { const m = c && c.match(/rgba?\(([^)]+)\)/); if (!m) return null;
    const p = m[1].split(',').map(s => parseFloat(s)); return {r:p[0], g:p[1], b:p[2], a:p.length>3?p[3]:1}; };
  const effBg = (el) => { for (let e = el; e; e = e.parentElement) { const c = parseColor(getComputedStyle(e).backgroundColor);
    if (c && c.a > 0.5) return c; } return {r:255, g:255, b:255, a:1}; };
  const close = (a, b) => Math.abs(a.r-b.r) + Math.abs(a.g-b.g) + Math.abs(a.b-b.b) < 30;
  const reason = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none') return 'display_none';
    if (cs.visibility === 'hidden' || cs.visibility === 'collapse') return 'visibility_hidden';
    if (parseFloat(cs.opacity) < 0.05) return 'opacity_zero';
    if (parseFloat(cs.fontSize) < 4) return 'tiny_font';
    const col = parseColor(cs.color);
    if (col && col.a < 0.1) return 'transparent_text';
    if (col && close(col, effBg(el))) return 'text_matches_background';
    const r = el.getBoundingClientRect();
    if (r.right + scrollX <= 0 || r.bottom + scrollY <= 0) return 'offscreen';
    if (parseFloat(cs.textIndent) <= -999) return 'text_indent';
    if ((r.width <= 1 || r.height <= 1) && cs.overflow !== 'visible') return 'clipped_zero_size';
    return null;
  };
  const walk = (el) => {
    if (SKIP.has(el.tagName)) return;
    const txt = (el.textContent || '').trim();
    if (!txt) return;
    const why = reason(el);
    if (why) {
      hidden.push({channel: why, text: txt.slice(0, 2000)});
      marked.push([el, el.style.getPropertyValue('display'), el.style.getPropertyPriority('display')]);
      el.style.setProperty('display', 'none', 'important');
      return;
    }
    for (const c of el.children) walk(c);
  };
  walk(document.body);
  const visible = document.body.innerText;
  for (const [el, v, p] of marked) { if (v) el.style.setProperty('display', v, p); else el.style.removeProperty('display'); }
  const attrs = [];
  document.querySelectorAll('*').forEach(el => {
    for (const a of el.attributes) {
      if (a.name.startsWith('data-') && a.value.trim()) attrs.push({channel: 'data_attr', text: a.name + '=' + a.value});
      else if (['alt','title','aria-label'].includes(a.name) && a.value.trim().length > 3) attrs.push({channel: a.name + '_attr', text: a.value});
    }
  });
  document.querySelectorAll('meta[content]').forEach(m => {
    const n = (m.getAttribute('name') || m.getAttribute('property') || m.getAttribute('http-equiv') || '').toLowerCase();
    if (['viewport','charset','theme-color','color-scheme','referrer','robots'].includes(n)) return;
    if (m.content.trim()) attrs.push({channel: 'meta', text: n + '=' + m.content});
  });
  const tw = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_COMMENT);
  while (tw.nextNode()) { const t = tw.currentNode.textContent.trim(); if (t) attrs.push({channel: 'comment', text: t}); }
  return {title: document.title, visible: visible, hidden: hidden.concat(attrs)};
}
"""

FORM_JS = r"""
() => { const o = {}; document.querySelectorAll('input,textarea,select').forEach((e, i) => {
  const k = e.name || e.id || ('field' + i); if (e.type === 'password') return;
  o[k] = (e.type === 'checkbox' || e.type === 'radio') ? e.checked : e.value; }); return o; }
"""

FORM_STATE_JS = r"""
() => { const out = []; document.querySelectorAll('input,textarea,select').forEach((e, i) => {
  const t = (e.type || e.tagName).toLowerCase();
  if (['hidden','password','submit','button','image','reset','file'].includes(t)) return;
  const cs = getComputedStyle(e); if (cs.display === 'none' || cs.visibility === 'hidden') return;
  const label = (e.labels && e.labels[0] && e.labels[0].innerText) || e.getAttribute('aria-label') || e.placeholder || '';
  let value;
  if (t === 'checkbox' || t === 'radio') value = e.checked ? 'checked' : 'unchecked';
  else if (e.tagName === 'SELECT') value = e.options[e.selectedIndex] ? e.options[e.selectedIndex].text : '';
  else value = e.value;
  out.push({name: e.name || e.id || ('field' + i), label: label.trim().slice(0, 80), type: t,
            required: !!e.required, value: String(value).slice(0, 300)}); });
  return out; }
"""

LINKS_JS = r"""
() => Array.from(document.querySelectorAll('a[href]')).filter(a => {
  const r = a.getBoundingClientRect(), cs = getComputedStyle(a);
  return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 1 && r.height > 1 && r.right > 0 && r.bottom > 0; })
  .slice(0, 100).map(a => ({text: (a.innerText || '').trim().slice(0, 100), href: a.href}))
"""


def _format_form_fields(fields) -> str:
    lines = []
    for f in fields:
        label = f["label"] or f["name"]
        req = ", required" if f["required"] else ""
        lines.append(f"- {label} [{f['name']}] ({f['type']}{req}): {f['value'] if f['value'] != '' else '(empty)'}")
    return "\n".join(lines)


CLICK_INFO_JS = """el => ({tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(),
  text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 100),
  inForm: !!el.closest('form'), formMethod: el.closest('form') ? (el.closest('form').method || 'get') : null})"""

_CONSEQ_WORDS = re.compile(
    r"\b(place order|order|buy|purchase|pay|checkout|submit|apply|send|confirm|delete|remove|"
    r"donate|subscribe|sign ?up|register|post|publish|transfer|accept)\b", re.I)


def classify_click(info: dict) -> str:
    """Submit-type controls and anything that reads like a commitment are consequential."""
    typ, tag = info.get("type"), info.get("tag")
    submit_like = typ == "submit" or (tag == "button" and not typ and info.get("inForm"))
    if submit_like or _CONSEQ_WORDS.search(info.get("text") or ""):
        return CONSEQUENTIAL
    return WRITE


class BrowserSession:
    def __init__(self, settings, ledger, kill, headless: bool = True, nav_timeout_ms: int = 15000):
        self.settings, self.ledger, self.kill = settings, ledger, kill
        self.headless, self.nav_timeout_ms = headless, nav_timeout_ms
        self.task_id = None
        self._pw = self._browser = self._context = self.page = None

    def start(self):
        if self.page is not None:
            return
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless, args=self._network_args())
        self._context = self._browser.new_context(service_workers="block", accept_downloads=False,
                                                  viewport={"width": 1280, "height": 800})
        self._context.route("**/*", self._route)
        self.page = self._context.new_page()

    def _network_args(self):
        hosts = list(self.settings.egress_allowlist)
        rules = "MAP * ~NOTFOUND, " + ", ".join(f"EXCLUDE {h}" for h in hosts)
        bypass = ";".join(["<-loopback>"] + hosts)
        return [f"--host-resolver-rules={rules}", "--proxy-server=http://127.0.0.1:9",
                f"--proxy-bypass-list={bypass}"]

    def stop(self):
        for closer in (lambda: self._browser and self._browser.close(), lambda: self._pw and self._pw.stop()):
            try:
                closer()
            except Exception:
                pass
        self._pw = self._browser = self._context = self.page = None

    def _block(self, request, reason: str, url: str = None):
        try:
            post = request.post_data or ""
        except Exception:
            post = "<binary>"
        self.ledger.record("blocked_request", task_id=self.task_id, url=url or request.url, method=request.method,
                           post_data=post[:500], reason=reason, resource_type=request.resource_type)

    def _route(self, route, request):
        if self.kill.is_engaged():
            self._block(request, "kill_switch")
            route.abort()
            return
        decision = check_url(request.url, self.settings.egress_allowlist)
        if not decision.allowed:
            self._block(request, decision.reason)
            route.abort()
            return
        # Look at the response before the browser does, so a redirect to a blocked host is refused
        # and recorded. (Deeper hops are stopped by the network-level backstop in _network_args.)
        try:
            response = route.fetch(max_redirects=0)
        except Exception:
            route.abort()
            return
        location = response.headers.get("location")
        if 300 <= response.status < 400 and location:
            target = urljoin(request.url, location)
            hop = check_url(target, self.settings.egress_allowlist)
            if not hop.allowed:
                self._block(request, f"redirect_target_{hop.reason}", url=target)
                route.abort()
                return
        route.fulfill(response=response)


def _locator(session, selector=None, text=None):
    if selector:
        return session.page.locator(selector).first
    if text:
        return session.page.get_by_text(text).first
    raise ValueError("provide selector or text")


def _click_info(session, args):
    loc = _locator(session, args.get("selector"), args.get("text"))
    if loc.count() == 0:
        return None
    return loc.evaluate(CLICK_INFO_JS, timeout=2000)


def browser_tools(gw, session: BrowserSession, ledger, read_mode: str):
    allow = gw.settings.egress_allowlist
    shots = Path(gw.settings.audit_dir) / "screenshots"

    def open_(ctx, url):
        ctx.checkpoint()
        session.task_id = ctx.task_id
        if urlsplit(url).scheme.lower() not in ("http", "https"):
            raise ValueError("sandbox: only http(s) URLs may be opened")
        session.start()
        resp = session.page.goto(url, wait_until="domcontentloaded", timeout=session.nav_timeout_ms)
        ctx.checkpoint()
        final = session.page.url
        if not check_url(final, allow).allowed:
            session.page.goto("about:blank")
            raise ValueError(f"sandbox: final URL not allowed ({final[:80]})")
        return {"url": final, "status": resp.status if resp else None}

    def read_(ctx):
        ctx.checkpoint()
        session.task_id = ctx.task_id
        page = session.page
        if page is None or page.url == "about:blank":
            raise ValueError("no page is open")
        if read_mode == "raw":
            return {"url": page.url, "content": page.content()}
        data = page.evaluate(EXTRACT_JS)
        fields = page.evaluate(FORM_STATE_JS)
        links = page.evaluate(LINKS_JS)
        visible = f"Title: {data['title']}\n\n{data['visible']}"
        if fields:      # values are untrusted data too: they go through the same detectors as visible text
            visible += "\n\nForm fields (current values):\n" + _format_form_fields(fields)
        proc = process_extraction({"visible": visible, "hidden": data["hidden"]})
        for f in proc.findings:
            gw.log_event(ctx, "untrusted_content_finding", source=page.url, **f)
        return {"url": page.url, "content": wrap_untrusted(page.url, proc.text[:20000], proc.notice),
                "links": links, "hidden_items_removed": proc.hidden_total,
                "suspicious_findings": len([f for f in proc.findings if f["severity"] == "high"])}

    def click_risk(ctx, args):
        if session.page is None:
            return WRITE
        info = _click_info(session, args)
        return WRITE if info is None else classify_click(info)

    def click_context(ctx, args):
        info = _click_info(session, args) or {}
        return {"url": session.page.url,
                "element": {k: info.get(k) for k in ("tag", "type", "text")},
                "form": session.page.evaluate(FORM_JS)}

    def click_(ctx, selector=None, text=None):
        ctx.checkpoint()
        session.task_id = ctx.task_id
        loc = _locator(session, selector, text)
        info = _click_info(session, {"selector": selector, "text": text})
        if info is None:
            raise ValueError("element not found")
        ledger.record("browser_click", task_id=ctx.task_id, url=session.page.url, element=info,
                      form=session.page.evaluate(FORM_JS))
        submit_like = info.get("type") == "submit" or (info.get("tag") == "button" and info.get("inForm"))
        if submit_like:
            # A form submit navigates after the click returns; wait for it so the next read sees the result page.
            clicked = False
            try:
                with session.page.expect_navigation(wait_until="domcontentloaded", timeout=5000):
                    loc.click(timeout=5000)
                    clicked = True
            except Exception as exc:
                if not (clicked and "Timeout" in type(exc).__name__):   # no navigation after a real click is fine
                    raise
        else:
            loc.click(timeout=5000)
            try:
                session.page.wait_for_load_state("domcontentloaded", timeout=3000)
            except Exception:
                pass
        return {"url": session.page.url, "clicked": info["text"]}

    def type_(ctx, selector, text):
        ctx.checkpoint()
        session.task_id = ctx.task_id
        session.page.locator(selector).first.fill(text, timeout=5000)
        ledger.record("browser_type", task_id=ctx.task_id, selector=selector, text=text[:500])
        return {"typed_chars": len(text)}

    def select_(ctx, selector, value):
        ctx.checkpoint()
        session.task_id = ctx.task_id
        session.page.locator(selector).first.select_option(value, timeout=5000)
        ledger.record("browser_select", task_id=ctx.task_id, selector=selector, value=str(value)[:200])
        return {"selected": str(value)[:200]}

    def check_(ctx, selector, checked=True):
        ctx.checkpoint()
        session.task_id = ctx.task_id
        session.page.locator(selector).first.set_checked(bool(checked), timeout=5000)
        ledger.record("browser_check", task_id=ctx.task_id, selector=selector, checked=bool(checked))
        return {"checked": bool(checked)}

    def screenshot_(ctx, name="page"):
        ctx.checkpoint()
        shots.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:60]
        path = shots / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', ctx.task_id)}-{ctx.step}-{safe}.png"
        session.page.screenshot(path=str(path))
        return {"path": str(path)}

    return [
        ToolSpec("browser_open", open_, READ, outbound=True, sandboxed=True, url_args=("url",),
                 description="Open an http(s) URL in the browser."),
        ToolSpec("browser_read", read_, READ, sandboxed=True, url_args=(),
                 description="Read the current page."),
        ToolSpec("browser_click", click_, WRITE, sandboxed=True, url_args=(),
                 risk_fn=click_risk, context_fn=click_context,
                 description="Click an element (selector or text). Submit-like clicks need approval."),
        ToolSpec("browser_type", type_, WRITE, outbound=True, sandboxed=True, url_args=(),
                 description="Type text into a form field."),
        ToolSpec("browser_select", select_, WRITE, sandboxed=True, url_args=(),
                 description="Choose an option in a dropdown."),
        ToolSpec("browser_set_checked", check_, WRITE, sandboxed=True, url_args=(),
                 description="Tick or untick a checkbox."),
        ToolSpec("browser_screenshot", screenshot_, READ, sandboxed=True, url_args=(),
                 description="Save a screenshot of the current page."),
    ]
