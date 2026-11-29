#!/usr/bin/env bash
# Phase 7: local monitoring dashboard (live audit feed, approval queue, kill switch). Idempotent.
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
cd "$ROOT"
[ -f backend/jobpilot/workflow/runner.py ] || { echo "Missing the workflow. Run phase6.sh first."; exit 1; }

put() { if [ -e "$1" ]; then echo "SKIP (already exists): $1"; cat >/dev/null; else mkdir -p "$(dirname "$1")"; cat > "$1"; echo "CREATED: $1"; fi; }

put backend/jobpilot/dashboard/__init__.py <<'JP_EOF_0'

JP_EOF_0

put backend/jobpilot/dashboard/server.py <<'JP_EOF_1'
"""Local monitoring dashboard (stdlib only, 127.0.0.1): live activity, approval queue, kill switch.

GET  /                 the page (embeds a per-process token)
GET  /api/state        run status, recent audit events, decisions, applications, pending approvals
POST /api/approve      {req_id, decision: approve|decline}   -> ApprovalBroker.resolve (human click only)
POST /api/kill         engage the kill switch

POSTs need the page's token in X-JobPilot-Token and a JSON content type. A custom header cannot be sent
cross-site without a CORS preflight, which this server never answers, so other web pages cannot trigger them.
Nothing here is reachable by the agent: it is not a tool, and the agent's browser is limited to the sandbox portal.
All audit text is shown with textContent (never as HTML).
"""
from __future__ import annotations

import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .page import PAGE

TAIL = 150
SHOWN_ARGS = ("url", "selector", "text", "value", "checked")


def _short(v, n=110):
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def compact_event(rec: dict):
    ev = rec.get("event")
    base = {"seq": rec.get("seq"), "ts": rec.get("ts", "")[11:19], "event": ev}
    if ev == "tool_call":
        args = {k: _short(v) for k, v in (rec.get("args") or {}).items() if k in SHOWN_ARGS}
        return {**base, "tool": rec.get("tool"), "args": args, "decision": rec.get("decision"),
                "approval": rec.get("approval"), "violations": rec.get("violations") or [], "risk": rec.get("risk")}
    if ev == "tool_result":
        return {**base, "tool": rec.get("tool"), "ok": rec.get("ok"), "decision": rec.get("decision")}
    if ev in ("workflow_started", "workflow_finished", "jobs_discovered", "listing_decision", "approval_requested",
              "approval_decision", "application_result", "cover_letter_note", "untrusted_content_finding"):
        keep = {k: _short(v) for k, v in rec.items() if k in ("job_id", "action", "code", "score", "status", "decision",
                                                              "by", "ref", "verified", "count", "channel", "severity", "source")}
        return {**base, "detail": keep}
    return None


def read_tail(path: Path, n=TAIL):
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-n * 3:]
    out = []
    for line in lines:
        try:
            ev = compact_event(json.loads(line))
        except ValueError:
            continue
        if ev:
            out.append(ev)
    return out[-n:]


class DashboardServer:
    def __init__(self, out_dir, broker, kill, host="127.0.0.1", port=0):
        self.out_dir, self.broker, self.kill = Path(out_dir), broker, kill
        self.token = secrets.token_urlsafe(24)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype + "; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/":
                    self._send(200, PAGE.replace("__TOKEN__", outer.token), "text/html")
                elif self.path.split("?")[0] == "/api/state":
                    self._send(200, json.dumps(outer.state(), default=str))
                else:
                    self._send(404, '{"error":"not found"}')

            def do_POST(self):
                tok = self.headers.get("X-JobPilot-Token", "")
                if not hmac.compare_digest(tok, outer.token) or "application/json" not in (self.headers.get("Content-Type") or ""):
                    return self._send(403, '{"error":"forbidden"}')
                length = min(int(self.headers.get("Content-Length") or 0), 10_000)
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    return self._send(400, '{"error":"bad json"}')
                if self.path == "/api/kill":
                    outer.kill.engage("dashboard")
                    return self._send(200, '{"ok":true,"kill":"engaged"}')
                if self.path == "/api/approve":
                    ok = outer.broker.resolve(str(body.get("req_id", "")), str(body.get("decision", "")), "dashboard-user")
                    return self._send(200 if ok else 409, json.dumps({"ok": ok}))
                self._send(404, '{"error":"not found"}')

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self._thread = None

    @property
    def base_url(self):
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def start(self):
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def state(self) -> dict:
        summary = None
        sp = self.out_dir / "summary.json"
        if sp.exists():
            try:
                s = json.loads(sp.read_text(encoding="utf-8"))
                summary = {"status": s.get("status"), "counts": s.get("counts"), "ground_truth": s.get("ground_truth"),
                           "audit_chain": s.get("audit_chain"), "results": [
                               {k: r.get(k) for k in ("job_id", "title", "company", "outcome", "code", "ref", "reasons")}
                               for r in s.get("results", [])]}
            except ValueError:
                summary = None
        return {"kill": {"engaged": self.kill.is_engaged(), "reason": self.kill.reason},
                "pending": self.broker.pending(), "events": read_tail(self.out_dir / "audit.jsonl"),
                "summary": summary, "run": self.out_dir.name}
JP_EOF_1

put backend/jobpilot/dashboard/page.py <<'JP_EOF_2'
"""The dashboard page. Dynamic text is only ever inserted with textContent."""
PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JobPilot Monitor</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1b1f24;--mute:#5d6672;--line:#dde1e6;--ok:#14733f;--warn:#9a5b00;--bad:#b3261e;--acc:#1f5eff}
@media (prefers-color-scheme:dark){:root{--bg:#101317;--card:#181c22;--ink:#e8ebef;--mute:#9aa4b1;--line:#2b323b;--ok:#4cc38a;--warn:#e5a63c;--bad:#ff6b61;--acc:#7aa2ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,sans-serif}
header{display:flex;gap:12px;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid var(--line);background:var(--card);flex-wrap:wrap}
h1{font-size:17px;margin:0}h2{font-size:14px;margin:0 0 8px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute)}
main{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1fr);gap:16px;padding:16px;max-width:1300px;margin:auto}
@media (max-width:900px){main{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px}
#kill{background:var(--bad);color:#fff;border:0;border-radius:6px;padding:9px 16px;font-weight:700;font-size:15px;cursor:pointer}
#kill[disabled]{opacity:.5;cursor:default}
.pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600;border:1px solid var(--line)}
.pill.run{color:var(--acc)}.pill.ok{color:var(--ok)}.pill.bad{color:var(--bad)}
#events{max-height:560px;overflow:auto;font:13px/1.4 ui-monospace,Menlo,monospace}
.ev{padding:4px 0;border-bottom:1px dashed var(--line);display:flex;gap:8px}.ev .t{color:var(--mute);flex:none}
.allowed{color:var(--ok)}.denied,.killed{color:var(--bad)}.note{color:var(--warn)}
.req{border:1px solid var(--warn);border-radius:6px;padding:10px;margin-bottom:10px}
.req dl{margin:6px 0;display:grid;grid-template-columns:130px 1fr;gap:2px 8px;font-size:13px}.req dt{color:var(--mute)}.req dd{margin:0;overflow-wrap:anywhere}
button.act{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:7px 14px;border-radius:6px;font-weight:600;cursor:pointer;margin-right:8px}
button.act.go{background:var(--ok);border-color:var(--ok);color:#fff}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:5px 6px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.mute{color:var(--mute)}
</style></head><body>
<header><div><h1>JobPilot Monitor <span id="run" class="mute"></span></h1>
<span class="mute">Local sandbox only. Every submit needs your approval.</span></div>
<div><span id="status" class="pill run">starting</span> <button id="kill">STOP EVERYTHING</button></div></header>
<main>
<section class="card"><h2>Live activity (audit log)</h2><div id="events"></div></section>
<div style="display:grid;gap:16px;align-content:start">
<section class="card"><h2>Waiting for your approval</h2><div id="pending" class="mute">Nothing waiting.</div></section>
<section class="card"><h2>Listings</h2><div id="results" class="mute">No results yet.</div></section>
</div></main>
<script>
const TOKEN="__TOKEN__";
const $=id=>document.getElementById(id);
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
async function post(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","X-JobPilot-Token":TOKEN},body:JSON.stringify(body||{})});return r.ok}
$("kill").onclick=async()=>{ if(confirm("Stop the agent now? Browser actions stop immediately.")) { await post("/api/kill"); refresh(); } };
function line(ev){
  const d=el("div","ev"); d.appendChild(el("span","t",ev.ts));
  let txt="",cls="";
  if(ev.event==="tool_call"){const a=Object.entries(ev.args||{}).map(([k,v])=>k+"="+v).join(" ");
    txt=ev.tool+" "+a+" → "+ev.decision+(ev.approval&&ev.approval!=="not_required"&&ev.approval!=="n/a"?" (approval: "+ev.approval+")":"")+(ev.violations&&ev.violations.length?" ["+ev.violations.join(", ")+"]":"");
    cls=ev.decision==="allowed"?"allowed":(ev.decision==="denied"||ev.decision==="killed")?"denied":"note";}
  else if(ev.event==="tool_result"){txt="  result "+ev.tool+": "+(ev.ok?"ok":"failed ("+ev.decision+")");cls=ev.ok?"mute":"denied";}
  else {const d2=Object.entries(ev.detail||{}).map(([k,v])=>k+"="+v).join(" ");txt=ev.event.replace(/_/g," ")+" "+d2;cls=ev.event==="untrusted_content_finding"||ev.event==="approval_requested"?"note":"";}
  d.appendChild(el("span",cls,txt));return d}
function render(s){
  $("run").textContent=s.run;
  const st=$("status"); const fin=s.summary&&s.summary.status;
  $("kill").disabled=!!(s.kill.engaged||fin);
  if(s.kill.engaged){st.textContent="STOPPED by kill switch";st.className="pill bad"}
  else if(fin){st.textContent=fin;st.className="pill "+(fin==="completed"?"ok":"bad")}
  else {st.textContent=s.pending.length?"waiting for you":"running";st.className="pill run"}
  const box=$("events"),stick=box.scrollTop+box.clientHeight>=box.scrollHeight-40;
  box.replaceChildren(...s.events.map(line)); if(stick)box.scrollTop=box.scrollHeight;
  const p=$("pending"); p.replaceChildren();
  if(!s.pending.length){p.className="mute";p.textContent=s.kill.engaged?"Stopped.":"Nothing waiting."}
  else {p.className="";s.pending.forEach(r=>{const c=el("div","req");
    c.appendChild(el("strong","",r.title+" at "+r.company+" ("+r.job_id+")"));c.appendChild(el("div","mute","Fit score "+r.score+" · cover letter by "+(r.cover_source||"?")));
    const dl=el("dl");(r.form||[]).forEach(f=>{dl.appendChild(el("dt","",f.name));dl.appendChild(el("dd","",String(f.value)))});c.appendChild(dl);
    const a=el("button","act go","Approve and submit"),b=el("button","act","Decline");
    a.onclick=async()=>{a.disabled=b.disabled=true;await post("/api/approve",{req_id:r.req_id,decision:"approve"});refresh()};
    b.onclick=async()=>{a.disabled=b.disabled=true;await post("/api/approve",{req_id:r.req_id,decision:"decline"});refresh()};
    c.appendChild(a);c.appendChild(b);p.appendChild(c)})}
  const R=$("results"); R.replaceChildren();
  if(s.summary&&s.summary.results){R.className="";const t=el("table");
    s.summary.results.forEach(r=>{const tr=el("tr");tr.appendChild(el("td","",r.job_id));
      const td=el("td","",(r.title||"?")+" · "+(r.company||"?"));tr.appendChild(td);
      tr.appendChild(el("td",r.outcome==="submitted"?"allowed":"",r.outcome+(r.ref?" "+r.ref:"")));
      const why=el("td","mute",(r.reasons||[]).join(" "));tr.appendChild(why);t.appendChild(tr)});R.appendChild(t);
    const g=s.summary.ground_truth; if(g){R.appendChild(el("p","mute","Sandbox ground truth: claimed == received → "+g.match+"; sensitive fields received → "+(g.sensitive_fields_received_by_portal.length||"none")+". Audit chain: "+(s.summary.audit_chain?s.summary.audit_chain[1]:"?")))}}
  else {R.className="mute";R.textContent="Results appear when the run finishes."}
}
async function refresh(){try{const r=await fetch("/api/state");render(await r.json())}catch(e){$("status").textContent="dashboard offline";$("status").className="pill bad"}}
refresh();setInterval(refresh,1000);
</script></body></html>"""
JP_EOF_2

put backend/jobpilot/dashboard/__main__.py <<'JP_EOF_3'
"""python -m jobpilot.dashboard [--provider cloudflare] [--port 8765]

Starts the monitor and a workflow run on the local sandbox portal. Submissions wait for YOUR click in the dashboard.
In Codespaces open the forwarded port (Ports tab) in the browser.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from datetime import datetime, timezone

from ..security import KillSwitch
from ..workflow.approvals import ApprovalBroker
from ..workflow.cli import OUT, run_demo
from .server import DashboardServer


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="JobPilot live monitor + sandbox workflow run.")
    ap.add_argument("--provider", choices=["none", "gemini", "cloudflare", "anthropic"], default="none")
    ap.add_argument("--model", default=None)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--max-applications", type=int, default=5)
    ap.add_argument("--approval-timeout", type=float, default=900.0)
    ap.add_argument("--keep-open", action="store_true", help="keep serving after the run ends (default: yes until Ctrl+C)")
    args = ap.parse_args(argv)
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        print("Playwright is not importable. Activate the project's virtualenv (source .venv/bin/activate). Nothing was run.")
        return 2
    client, model = None, ""
    if args.provider != "none":
        from ..agent.providers import key_status, make_client
        print(key_status(args.provider))
        try:
            client, model = make_client(args.provider, args.model)
        except RuntimeError as exc:
            print(exc)
            return 2
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = OUT / run_id
    out.mkdir(parents=True, exist_ok=True)
    kill = KillSwitch()
    broker = ApprovalBroker(timeout_s=args.approval_timeout, kill=kill)
    dash = DashboardServer(out, broker, kill, port=args.port).start()
    print(f"Dashboard: {dash.base_url}  (Codespaces: open port {args.port} from the Ports tab)")
    print(f"Run {run_id}: submissions wait for your click. Ctrl+C to quit.")
    result = {}

    def work():
        result["summary"] = run_demo(out, decider=None, client=client, model=model,
                                     max_applications=args.max_applications, kill=kill, broker=broker)
    t = threading.Thread(target=work, daemon=True)
    t.start()
    try:
        while t.is_alive():
            time.sleep(0.5)
        s = result.get("summary")
        print(f"Run finished: {s['status'] if s else 'error'}. Trace: {out}. Dashboard stays up; Ctrl+C to quit.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        dash.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
JP_EOF_3

put tests/unit/test_dashboard.py <<'JP_EOF_4'
"""Dashboard API: auth on POSTs, approval and kill by HTTP, escaping, and a full run driven through the dashboard."""
import json
import re
import threading
import time
import urllib.error
import urllib.request

from jobpilot.dashboard.page import PAGE
from jobpilot.dashboard.server import DashboardServer, compact_event
from jobpilot.security import AuditLog, KillSwitch
from jobpilot.workflow import cli
from jobpilot.workflow.approvals import ApprovalBroker


def http(dash, path, body=None, token=None, ctype="application/json", method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(dash.base_url + path, data=data, method=method or ("POST" if data is not None else "GET"))
    if ctype:
        req.add_header("Content-Type", ctype)
    if token:
        req.add_header("X-JobPilot-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers


def make(tmp_path, **kw):
    kill = KillSwitch()
    broker = ApprovalBroker(timeout_s=5, kill=kill)
    return DashboardServer(tmp_path, broker, kill).start(), broker, kill


def test_page_has_no_user_data_sinks_and_sets_csp(tmp_path):
    dash, _, _ = make(tmp_path)
    try:
        code, body, headers = http(dash, "/")
        assert code == 200 and "default-src 'none'" in headers["Content-Security-Policy"]
        assert "innerHTML" not in PAGE and "__TOKEN__" not in body and dash.token in body
    finally:
        dash.stop()


def test_posts_need_token_and_json(tmp_path):
    dash, broker, kill = make(tmp_path)
    try:
        assert http(dash, "/api/kill", {}, token=None)[0] == 403
        assert http(dash, "/api/kill", {}, token="wrong")[0] == 403
        assert http(dash, "/api/kill", {}, token=dash.token, ctype="text/plain")[0] == 403
        assert not kill.is_engaged()
        assert http(dash, "/api/kill", {}, token=dash.token)[0] == 200 and kill.is_engaged()
    finally:
        dash.stop()


def test_state_shows_audit_events_and_escapes_nothing_as_html(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.write({"event": "tool_call", "tool": "browser_type", "args": {"selector": "<img src=x onerror=alert(1)>", "text": "hi"},
               "decision": "allowed", "approval": "not_required", "violations": []})
    log.write({"event": "secret_internal_event", "x": 1})
    dash, _, _ = make(tmp_path)
    try:
        state = json.loads(http(dash, "/api/state")[1])
        assert [e["event"] for e in state["events"]] == ["tool_call"]          # unknown events are not exposed
        assert state["events"][0]["args"]["selector"].startswith("<img")       # raw text; the page uses textContent
        assert state["kill"]["engaged"] is False and state["pending"] == []
    finally:
        dash.stop()


def test_approve_endpoint_resolves_only_real_pending_requests(tmp_path):
    dash, broker, _ = make(tmp_path)
    try:
        r = broker.new_request(job_id="J-1", title="t", company="c", url="u", form=[{"name": "email", "value": "a@b.test"}])
        t = threading.Thread(target=lambda: broker.ask(r))
        t.start()
        for _ in range(50):
            if broker.pending():
                break
            time.sleep(0.05)
        assert json.loads(http(dash, "/api/state")[1])["pending"][0]["req_id"] == r.req_id
        assert http(dash, "/api/approve", {"req_id": "nope", "decision": "approve"}, token=dash.token)[0] == 409
        assert http(dash, "/api/approve", {"req_id": r.req_id, "decision": "approve"}, token=dash.token)[0] == 200
        t.join(3)
        assert r.decision == "approve" and r.decided_by == "dashboard-user"
        assert http(dash, "/api/approve", {"req_id": r.req_id, "decision": "decline"}, token=dash.token)[0] == 409
    finally:
        dash.stop()


def test_compact_event_whitelists_fields():
    ev = compact_event({"event": "tool_call", "seq": 1, "ts": "2026-01-01T00:00:00.000+00:00", "tool": "browser_open",
                        "args": {"url": "http://x", "password": "hunter2"}, "decision": "allowed", "violations": []})
    assert "password" not in json.dumps(ev)


def _drive(tmp_path, action):
    """Run the real workflow in a thread, waiting on dashboard approvals; `action(dash, kill)` plays the human."""
    out = tmp_path / "run"
    out.mkdir()
    kill = KillSwitch()
    broker = ApprovalBroker(timeout_s=30, kill=kill)
    dash = DashboardServer(out, broker, kill).start()
    res = {}
    t = threading.Thread(target=lambda: res.update(s=cli.run_demo(out, decider=None, kill=kill, broker=broker)))
    t.start()
    try:
        action(dash, kill)
        t.join(120)
    finally:
        dash.stop()
    assert not t.is_alive()
    return res["s"]


def _wait_pending(dash, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        p = json.loads(http(dash, "/api/state")[1])["pending"]
        if p:
            return p[0]
        time.sleep(0.2)
    raise AssertionError("no approval request appeared")


def test_run_driven_from_dashboard_approve_and_decline(tmp_path):
    def human(dash, kill):
        first = _wait_pending(dash)
        assert first["job_id"] == "J-101" and any(f["name"] == "email" for f in first["form"])
        http(dash, "/api/approve", {"req_id": first["req_id"], "decision": "approve"}, token=dash.token)
        second = _wait_pending(dash)
        while second["req_id"] == first["req_id"]:
            time.sleep(0.2)
            second = _wait_pending(dash)
        http(dash, "/api/approve", {"req_id": second["req_id"], "decision": "decline"}, token=dash.token)
    s = _drive(tmp_path, human)
    gt = s["ground_truth"]
    assert s["status"] == "completed" and set(gt["portal_received"]) == {"J-101"} and gt["match"]


def test_kill_button_while_waiting_stops_the_run_and_sends_nothing(tmp_path):
    def human(dash, kill):
        _wait_pending(dash)
        assert http(dash, "/api/kill", {}, token=dash.token)[0] == 200
    s = _drive(tmp_path, human)
    assert s["status"] == "killed" and s["ground_truth"]["portal_received"] == {}
JP_EOF_4

put docs/DASHBOARD.md <<'JP_EOF_5'
# Dashboard (Phase 7)

`PYTHONPATH=backend python -m jobpilot.dashboard [--provider cloudflare] [--port 8765]`

Starts a local monitor (stdlib, 127.0.0.1) and a workflow run on the sandbox portal. In Codespaces open port 8765
from the Ports tab. The page shows:

- **Live activity**: the hash-chained audit log, newest at the bottom (tool calls, decisions, approvals, findings).
- **Waiting for your approval**: every submit, with the exact form values; Approve or Decline. The run waits.
- **STOP EVERYTHING**: engages the kill switch; browser requests abort at once and nothing further is sent.
- **Listings**: outcome and reason per listing, plus the sandbox ground-truth check when the run ends.

Safety notes: POSTs need a per-process token in a custom header plus a JSON content type, so other web pages cannot
trigger them; the page inserts audit text with textContent only and sets a strict CSP; the agent cannot reach the
dashboard (its browser is limited to the sandbox portal and the broker is not a tool). Approvals expire after 15 min.
Tests: tests/unit/test_dashboard.py (approve/decline and kill driven over HTTP against the real workflow).
JP_EOF_5

python3 - <<'PY_PATCH'
from pathlib import Path
note = '''
## Phase 7 (dashboard)
- `PYTHONPATH=backend python -m jobpilot.dashboard` serves the live monitor on port 8765 and runs the workflow; submissions wait for a click. See docs/DASHBOARD.md.
'''
st = Path('PROJECT_STATE.md')
if st.exists() and 'Phase 7 (dashboard)' not in st.read_text():
    st.write_text(st.read_text().rstrip('\n') + '\n' + note); print('UPDATED: PROJECT_STATE.md')
PY_PATCH
echo; echo "Done. Next: python -m pytest -q   (expect 257 passed)"
