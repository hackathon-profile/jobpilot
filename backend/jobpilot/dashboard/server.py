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
