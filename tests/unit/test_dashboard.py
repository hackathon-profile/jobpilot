"""Dashboard API: auth on POSTs, approval and kill by HTTP, escaping, and a full run driven through the dashboard."""
import json
import re
import threading
import time
import urllib.error
import urllib.request
from unittest.mock import patch

from jobpilot.dashboard.page import PAGE
from jobpilot.dashboard.server import DashboardServer, compact_event
from jobpilot.security import AuditLog, KillSwitch
from jobpilot.workflow import cli
from jobpilot.workflow.approvals import ApprovalBroker


def http(dash, path, body=None, token=None, ctype="application/json", method=None, cookie=True):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(dash.base_url + path, data=data, method=method or ("POST" if data is not None else "GET"))
    if ctype:
        req.add_header("Content-Type", ctype)
    if token:
        req.add_header("X-JobPilot-Token", token)
    if cookie:
        req.add_header("Cookie", f"jp={dash.token}")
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
        code, body, headers = http(dash, "/?t=" + dash.token, cookie=False)
        assert code == 200 and "HttpOnly" in headers["Set-Cookie"]
        code, body, headers = http(dash, "/")
        assert code == 200 and "default-src 'none'" in headers["Content-Security-Policy"]
        assert "innerHTML" not in PAGE and "__TOKEN__" not in body and dash.token in body
    finally:
        dash.stop()


def test_nothing_is_served_without_the_secret(tmp_path):
    """The agent's browser can reach 127.0.0.1:<port>; without the secret it must get nothing."""
    dash, broker, kill = make(tmp_path)
    try:
        for path in ("/", "/api/state", "/api/jobs", "/?t=wrong", "/api/anything"):
            code, body, _ = http(dash, path, cookie=False)
            assert code == 403 and dash.token not in body, path
        assert http(dash, "/api/kill", {}, token=dash.token, cookie=False)[0] == 403      # token header alone is not enough
        assert http(dash, "/api/approve", {"req_id": "x", "decision": "approve"}, cookie=False)[0] == 403
        assert not kill.is_engaged()
    finally:
        dash.stop()


def test_agent_browser_cannot_load_the_dashboard(tmp_path):
    """Real Chromium through the gateway, as the agent would: the dashboard page is forbidden."""
    from jobpilot.config import Settings
    from jobpilot.sandbox.ledger import SandboxLedger
    from jobpilot.security import ApprovalStore, RunContext, ToolGateway
    from jobpilot.tools.browser import BrowserSession
    from jobpilot.tools.registry import AGENT_TOOLS, register_tools
    dash, broker, kill = make(tmp_path)
    st = Settings(safety_mode="hardened", egress_allowlist=("127.0.0.1", "localhost"), audit_dir=tmp_path)
    gw = ToolGateway(st, AuditLog(tmp_path / "gw.jsonl"), kill, ApprovalStore())
    led = SandboxLedger()
    sess = BrowserSession(st, led, kill)
    register_tools(gw, led, session=sess)
    ctx = RunContext("t", allowed_tools=frozenset(AGENT_TOOLS))
    try:
        gw.call(ctx, "browser_open", {"url": dash.base_url + "/"})
        out = gw.call(ctx, "browser_read", {}).output
        assert "forbidden" in out["content"] and dash.token not in out["content"] and "Approve and submit" not in out["content"]
    finally:
        sess.stop()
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



def test_public_ats_endpoint_requires_dashboard_cookie(tmp_path):
    dash, _, _ = make(tmp_path)
    try:
        code, _, _ = http(dash, "/api/jobs", cookie=False)
        assert code == 403
    finally:
        dash.stop()


def test_public_ats_endpoint_returns_setup_when_no_boards_configured(tmp_path, monkeypatch):
    monkeypatch.delenv("JOBPILOT_ATS_BOARDS", raising=False)
    dash, _, _ = make(tmp_path)
    try:
        code, body, _ = http(dash, "/api/jobs")
        data = json.loads(body)
        assert code == 200
        assert data["configured"] is False
        assert data["jobs"] == []
        assert "not a global job search" in data["coverage_note"]
    finally:
        dash.stop()


def test_public_ats_endpoint_queries_configured_boards_and_caches(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_ATS_BOARDS", '{"greenhouse":["acme"]}')
    expected = {
        "jobs": [{"source": "greenhouse", "title": "QA Engineer"}],
        "sources": [{"source": "greenhouse", "board": "acme", "status": "ok", "count": "1"}],
        "errors": [],
        "coverage_note": "configured employer boards only",
    }
    dash, _, _ = make(tmp_path)
    try:
        with patch("jobpilot.dashboard.server.search_configured_boards", return_value=expected) as search:
            code, body, _ = http(dash, "/api/jobs")
            assert code == 200
            assert json.loads(body)["jobs"][0]["title"] == "QA Engineer"
            http(dash, "/api/jobs")
            assert search.call_count == 1
    finally:
        dash.stop()


def test_public_ats_endpoint_rejects_invalid_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_ATS_BOARDS", '{"workday":["company"]}')
    dash, _, _ = make(tmp_path)
    try:
        code, body, _ = http(dash, "/api/jobs")
        assert code == 400
        assert "only greenhouse, lever and ashby" in json.loads(body)["error"]
    finally:
        dash.stop()
