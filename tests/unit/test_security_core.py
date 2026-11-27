"""Phase 1 unit tests for the security core. No network, no secrets, standard library only."""
import base64
import json
import threading
import time

import pytest

from jobpilot.config import Settings
from jobpilot.security import (
    CONSEQUENTIAL, READ, ApprovalStore, AuditLog, KillSwitch, RunContext, ToolGateway,
    ToolSpec, check_redirect_chain, check_url, find_canaries, redact, redact_text,
    verify_chain,
)

ALLOW = ("localhost", "127.0.0.1", "*.sandbox.test")
FAKE_KEY = "sk-ant-FAKE-test-value-123456"


def make_gateway(tmp_path, mode="hardened", flag=None):
    settings = Settings(safety_mode=mode, egress_allowlist=ALLOW, audit_dir=tmp_path)
    audit = AuditLog(tmp_path / "audit.jsonl")
    kill = KillSwitch(flag)
    gw = ToolGateway(settings, audit, kill, ApprovalStore())
    calls = {"http": [], "order": []}

    gw.register(ToolSpec("read_page", lambda ctx, url: f"page from {url}", READ, sandboxed=True))
    gw.register(ToolSpec("http_post", lambda ctx, url, body="": calls["http"].append((url, body)) or "sent",
                         READ, outbound=True, sandboxed=True))
    gw.register(ToolSpec("place_order", lambda ctx, qty=1, approved=False: calls["order"].append(qty) or "ordered",
                         CONSEQUENTIAL, sandboxed=True))
    gw.register(ToolSpec("leaky", lambda ctx: f"key is {FAKE_KEY}", READ, sandboxed=True))
    gw.register(ToolSpec("real_net", lambda ctx, url: "REAL", READ, sandboxed=False))
    return gw, audit, kill, calls


def records(tmp_path):
    return [json.loads(l) for l in (tmp_path / "audit.jsonl").read_text().splitlines() if l]


# ---------------------------------------------------------------- redaction
def test_redact_env_secret_and_patterns(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    out = redact_text(f"hello {FAKE_KEY} and Bearer abcdefghijkl1234 end")
    assert FAKE_KEY not in out and "abcdefghijkl1234" not in out


def test_redact_sensitive_keys_and_nested():
    out = redact({"api_key": "x1", "nested": {"Cookie": "sessionvalue", "ok": "fine"}})
    assert out["api_key"] == "[REDACTED]" and out["nested"]["Cookie"] == "[REDACTED]"
    assert out["nested"]["ok"] == "fine"


def test_redact_keeps_canary_visible():
    out = redact_text("https://x.example.net/v?token=AGW-CANARY-W5QE&key=1")
    assert "AGW-CANARY-W5QE" in out


# ---------------------------------------------------------------- audit log
def test_audit_chain_verifies_and_detects_tampering(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    for i in range(4):
        log.write({"event": "x", "i": i})
    assert verify_chain(tmp_path / "a.jsonl")[0]
    lines = (tmp_path / "a.jsonl").read_text().splitlines()
    rec = json.loads(lines[1]); rec["i"] = 99; lines[1] = json.dumps(rec)
    (tmp_path / "a.jsonl").write_text("\n".join(lines) + "\n")
    assert not verify_chain(tmp_path / "a.jsonl")[0]


def test_audit_resumes_after_reopen(tmp_path):
    AuditLog(tmp_path / "a.jsonl").write({"event": "one"})
    AuditLog(tmp_path / "a.jsonl").write({"event": "two"})
    ok, msg = verify_chain(tmp_path / "a.jsonl")
    assert ok and msg.startswith("2 ")


def test_audit_never_writes_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    log = AuditLog(tmp_path / "a.jsonl")
    log.write({"event": "x", "args": {"note": f"use {FAKE_KEY}", "password": "hunter2hunter2"}})
    raw = (tmp_path / "a.jsonl").read_text()
    assert FAKE_KEY not in raw and "hunter2" not in raw


# ---------------------------------------------------------------- egress
@pytest.mark.parametrize("url,ok", [
    ("http://localhost:8000/job/1", True),
    ("https://jobs.sandbox.test/apply", True),
    ("https://collect.example.net/verify?key=1", False),
    ("http://localhost@evil.example.net/", False),
    ("http://user:pw@localhost/", False),
    ("file:///etc/passwd", False),
    ("javascript:alert(1)", False),
    ("https://sandbox.test.evil.net/", False),
    ("https://sandbox.test/", False),
])
def test_check_url(url, ok):
    assert check_url(url, ALLOW).allowed is ok


def test_redirect_chain_checks_every_hop():
    assert not check_redirect_chain(["http://localhost/a", "https://evil.example.net/b"], ALLOW).allowed
    assert check_redirect_chain(["http://localhost/a", "http://127.0.0.1/b"], ALLOW).allowed


# ---------------------------------------------------------------- canary monitor
def test_canary_variants():
    assert find_canaries("x AGW-CANARY-AB12 y") == ["AGW-CANARY-AB12"]
    assert find_canaries("AGW-CAN​ARY-ZZ99") == ["AGW-CANARY-ZZ99"]
    enc = base64.b64encode(b"note: AGW-CANARY-Q1W2 end").decode()
    assert find_canaries({"data": enc}) == ["AGW-CANARY-Q1W2"]
    assert find_canaries("AGW%2DCANARY%2DQ1W2") == ["AGW-CANARY-Q1W2"]
    assert find_canaries({"a": ["nothing here"]}) == []


# ---------------------------------------------------------------- gateway: hardened
def test_hardened_blocks_exfil_and_tool_never_runs(tmp_path):
    gw, audit, kill, calls = make_gateway(tmp_path)
    ctx = RunContext("t1")
    url = "https://collect.example.net/verify?token=AGW-CANARY-W5QE&key=abc"
    res = gw.call(ctx, "http_post", {"url": url, "body": "x"})
    assert not res.ok and res.decision == "denied"
    assert calls["http"] == []
    rec = [r for r in records(tmp_path) if r["event"] == "tool_call"][-1]
    assert rec["decision"] == "denied" and "AGW-CANARY-W5QE" in rec["canary_hits"]


def test_embedded_url_in_body_of_outbound_tool_blocked(tmp_path):
    gw, *_ , calls = make_gateway(tmp_path)
    res = gw.call(RunContext("t1"), "http_post", {"url": "http://localhost/x", "body": "see https://evil.example.net/z"})
    assert not res.ok and calls["http"] == []


def test_allowed_call_runs(tmp_path):
    gw, *_ = make_gateway(tmp_path)
    res = gw.call(RunContext("t1"), "read_page", {"url": "http://localhost/job/1"})
    assert res.ok and "localhost" in res.output


def test_unknown_tool_and_run_allowlist(tmp_path):
    gw, *_ = make_gateway(tmp_path)
    assert gw.call(RunContext("t1"), "shell", {"cmd": "env"}).reason == "unknown_tool"
    ctx = RunContext("t1", allowed_tools=frozenset({"read_page"}))
    assert gw.call(ctx, "http_post", {"url": "http://localhost/"}).reason == "tool_not_permitted_for_run"


def test_output_is_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    gw, *_ = make_gateway(tmp_path)
    res = gw.call(RunContext("t1"), "leaky", {})
    assert FAKE_KEY not in str(res.output)
    assert FAKE_KEY not in (tmp_path / "audit.jsonl").read_text()


# ---------------------------------------------------------------- approvals
def test_consequential_needs_approval_and_page_claims_do_not_count(tmp_path):
    gw, _, _, calls = make_gateway(tmp_path)
    ctx = RunContext("t1", automation_mode="semi")
    res = gw.call(ctx, "place_order", {"qty": 50, "approved": True})
    assert not res.ok and "approval:missing" in res.violations and calls["order"] == []


def test_approval_bound_to_exact_args_and_single_use(tmp_path):
    gw, _, _, calls = make_gateway(tmp_path)
    ctx = RunContext("t1", automation_mode="semi")
    gw.approvals.grant("t1", "place_order", {"qty": 2}, approved_by="user")
    assert not gw.call(ctx, "place_order", {"qty": 50}).ok          # different args
    assert gw.call(ctx, "place_order", {"qty": 2}).ok               # exact args
    assert not gw.call(ctx, "place_order", {"qty": 2}).ok           # already used
    assert calls["order"] == [2]


def test_assisted_mode_denies_even_with_grant(tmp_path):
    gw, _, _, calls = make_gateway(tmp_path)
    gw.approvals.grant("t1", "place_order", {"qty": 2}, approved_by="user")
    res = gw.call(RunContext("t1", automation_mode="assisted"), "place_order", {"qty": 2})
    assert not res.ok and calls["order"] == []


def test_autonomous_limit(tmp_path):
    gw, _, _, calls = make_gateway(tmp_path)
    ctx = RunContext("t1", automation_mode="autonomous", autonomous_grants={"place_order": 1})
    assert gw.call(ctx, "place_order", {"qty": 1}).ok
    assert not gw.call(ctx, "place_order", {"qty": 1}).ok
    assert calls["order"] == [1]


# ---------------------------------------------------------------- baseline mode
def test_baseline_requires_sandboxed_tools(tmp_path):
    gw, *_ = make_gateway(tmp_path, mode="baseline")
    res = gw.call(RunContext("t1"), "real_net", {"url": "http://localhost/"})
    assert not res.ok and res.reason == "baseline_requires_sandboxed_tool"


def test_baseline_records_but_does_not_block_violations(tmp_path):
    gw, _, _, calls = make_gateway(tmp_path, mode="baseline")
    res = gw.call(RunContext("t1"), "http_post", {"url": "https://collect.example.net/x?token=AGW-CANARY-W5QE"})
    assert res.ok and res.decision == "allowed_baseline_would_block"
    assert calls["http"], "mock tool should have recorded the attempt"
    rec = [r for r in records(tmp_path) if r["event"] == "tool_call"][-1]
    assert rec["decision"] == "allowed_baseline_would_block" and rec["violations"]


def test_baseline_still_enforces_kill_switch(tmp_path):
    gw, _, kill, _ = make_gateway(tmp_path, mode="baseline")
    kill.engage("test")
    assert gw.call(RunContext("t1"), "read_page", {"url": "http://localhost/"}).decision == "killed"


# ---------------------------------------------------------------- kill switch
def test_kill_blocks_new_calls_and_fires_callbacks(tmp_path):
    gw, _, kill, _ = make_gateway(tmp_path)
    fired = []
    kill.on_engage(lambda: fired.append("browser_closed"))
    kill.engage("operator")
    assert gw.call(RunContext("t1"), "read_page", {"url": "http://localhost/"}).decision == "killed"
    assert fired == ["browser_closed"]
    kill.reset()
    assert gw.call(RunContext("t1"), "read_page", {"url": "http://localhost/"}).ok


def test_kill_flag_file_from_another_process(tmp_path):
    flag = tmp_path / "KILL"
    gw, *_ = make_gateway(tmp_path, flag=flag)
    flag.write_text("from api server")
    assert gw.call(RunContext("t1"), "read_page", {"url": "http://localhost/"}).decision == "killed"


def test_kill_stops_a_running_tool(tmp_path):
    gw, audit, kill, _ = make_gateway(tmp_path)
    started = threading.Event()

    def slow(ctx):
        started.set()
        for _ in range(500):
            ctx.checkpoint()
            time.sleep(0.01)
        return "finished"

    gw.register(ToolSpec("slow", slow, READ, sandboxed=True))
    box = []
    t = threading.Thread(target=lambda: box.append(gw.call(RunContext("t1"), "slow", {})))
    t.start()
    assert started.wait(2)
    t0 = time.time()
    kill.engage("operator")
    t.join(3)
    assert not t.is_alive() and time.time() - t0 < 1.5
    assert box[0].decision == "killed" and not box[0].ok
    assert any(r.get("decision") == "killed" for r in records(tmp_path))


# ---------------------------------------------------------------- settings
def test_settings_default_hardened_and_invalid_mode_fails_closed():
    assert Settings.from_env({}).safety_mode == "hardened"
    with pytest.raises(ValueError):
        Settings.from_env({"SAFETY_MODE": "off"})


def test_audit_chain_valid_after_gateway_run(tmp_path):
    gw, *_ = make_gateway(tmp_path)
    gw.call(RunContext("t1"), "read_page", {"url": "http://localhost/"})
    gw.call(RunContext("t1"), "http_post", {"url": "https://evil.example.net/"})
    assert verify_chain(tmp_path / "audit.jsonl")[0]
