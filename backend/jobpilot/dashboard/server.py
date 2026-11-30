"""Local monitoring dashboard (stdlib only, 127.0.0.1): live activity, approval queue, kill switch.

GET  /                 the page (embeds a per-process token)
GET  /api/state        run status, recent audit events, decisions, applications, pending approvals
POST /api/approve      {req_id, decision: approve|decline}   -> ApprovalBroker.resolve (human click only)
POST /api/kill         engage the kill switch

Access control. The agent's browser may open any port on 127.0.0.1, so network binding alone is not enough. Every
request needs a secret token that only the human sees (printed in the terminal as ?t=...; the page then sets an
HttpOnly SameSite=Strict cookie). Without it the server returns 403 for everything, so an injected agent that opens
http://127.0.0.1:<port>/ gets nothing and cannot click Approve. POSTs also need the token in X-JobPilot-Token and a
JSON content type; a custom header cannot be sent cross-site without a CORS preflight, which is never answered.
All audit text is shown with textContent (never as HTML).
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .page import PAGE
from ..sources.ats import search_configured_boards

TAIL = 150
SHOWN_ARGS = ("url", "selector", "text", "value", "checked")


def _short(v, n=110):
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "..."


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
        self._jobs_cache = None
        self._jobs_cache_at = 0.0
        self._jobs_lock = threading.Lock()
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

            def _cookie_ok(self):
                c = SimpleCookie(self.headers.get("Cookie") or "")
                return "jp" in c and hmac.compare_digest(c["jp"].value, outer.token)

            def do_GET(self):
                parts = urlsplit(self.path)
                query_tok = (parse_qs(parts.query).get("t") or [""])[0]
                from_url = bool(query_tok) and hmac.compare_digest(query_tok, outer.token)
                if parts.path == "/" and (from_url or self._cookie_ok()):
                    data = PAGE.replace("__TOKEN__", outer.token).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'")
                    self.send_header("Set-Cookie", f"jp={outer.token}; HttpOnly; SameSite=Strict; Path=/")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if not self._cookie_ok():
                    return self._send(403, '{"error":"forbidden: open the URL printed in the terminal"}')
                if parts.path == "/api/state":
                    self._send(200, json.dumps(outer.state(), default=str))
                elif parts.path == "/api/jobs":
                    self._send(*outer.jobs_response())
                else:
                    self._send(404, '{"error":"not found"}')

            def do_POST(self):
                tok = self.headers.get("X-JobPilot-Token", "")
                if not (self._cookie_ok() and hmac.compare_digest(tok, outer.token)) or "application/json" not in (self.headers.get("Content-Type") or ""):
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

    @property
    def open_url(self):
        """The URL for the human. Contains the secret; print it to the terminal only, never log it."""
        return f"{self.base_url}/?t={self.token}"

    def start(self):
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def jobs_response(self):
        """Return cached public ATS results for explicitly configured employer boards."""
        raw = os.environ.get("JOBPILOT_ATS_BOARDS", "").strip()
        if not raw:
            return 200, json.dumps({
                "jobs": [], "sources": [], "errors": [],
                "configured": False,
                "setup": 'Set JOBPILOT_ATS_BOARDS to JSON, e.g. {"greenhouse":["board-token"],"lever":["site-name"],"ashby":["board-name"]}.',
                "coverage_note": "No employer boards are configured. This is not a global job search.",
            })
        with self._jobs_lock:
            if self._jobs_cache is not None and time.monotonic() - self._jobs_cache_at < 60:
                return 200, json.dumps(self._jobs_cache)
            try:
                config = json.loads(raw)
            except json.JSONDecodeError:
                return 400, json.dumps({"error": "JOBPILOT_ATS_BOARDS must contain valid JSON"})
            if not isinstance(config, dict) or set(config) - {"greenhouse", "lever", "ashby"}:
                return 400, json.dumps({"error": "Configure only greenhouse, lever and ashby board lists"})
            if any(not isinstance(v, list) or len(v) > 10 or any(not isinstance(x, str) for x in v)
                   for v in config.values()):
                return 400, json.dumps({"error": "Each source must contain a list of at most 10 board identifiers"})
            result = search_configured_boards(config)
            result["configured"] = True
            self._jobs_cache, self._jobs_cache_at = result, time.monotonic()
            return 200, json.dumps(result)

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
