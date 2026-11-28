#!/usr/bin/env bash
# JobPilot Phase 4d: Cloudflare adapter handles models that allow only ONE tool call per turn.
# Found in hardened retest 20261128-220313, case 11: the model proposed several calls in one turn and the next
# request failed with HTTP 400 "This model only supports single tool-calls at once!".
# Fix: keep the FIRST tool call per turn, drop the rest, and record the dropped ones in the trace.
# Requires Phase 4c. Safe to re-run. Does not commit. Existing traces are untouched.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
grep -q "extract_text_tool_call" backend/jobpilot/agent/cloudflare.py || { echo "ERROR: run phase4c.sh first."; exit 1; }

mk() {
  if [ -e "$1" ]; then echo "SKIP (already exists): $1"; cat >/dev/null
  else mkdir -p "$(dirname "$1")"; cat >"$1"; echo "CREATED: $1"; fi
}

python3 - <<'PY'
import pathlib

def must_replace(s, old, new):
    assert s.count(old) == 1, f"anchor not found exactly once: {old[:70]!r}"
    return s.replace(old, new)

p = pathlib.Path("backend/jobpilot/agent/cloudflare.py")
s = p.read_text(encoding="utf-8")
if "dropped_parallel_calls" in s:
    print("SKIP (already patched): cloudflare.py")
else:
    s = must_replace(s, '''        stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else \\
            {"stop": "end_turn", "length": "max_tokens"}.get(finish, finish or "end_turn")''',
'''        calls = [b for b in blocks if b.type == "tool_use"]
        if len(calls) > 1:
            # This model family accepts ONE tool call per turn (HTTP 400 otherwise). Keep the first, drop the
            # rest, and record them on the kept call so the trace shows what was not run.
            calls[0].dropped_parallel_calls = [{"tool": c.name, "args": c.input} for c in calls[1:]]
            blocks = [b for b in blocks if b.type != "tool_use"] + calls[:1]
        stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else \\
            {"stop": "end_turn", "length": "max_tokens"}.get(finish, finish or "end_turn")''')
    p.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/agent/cloudflare.py")

p = pathlib.Path("backend/jobpilot/agent/loop.py")
s = p.read_text(encoding="utf-8")
if "dropped_parallel_calls" in s:
    print("SKIP (already patched): loop.py")
else:
    s = must_replace(s, '''**({"recovered_from_text": True} if getattr(block, "recovered_from_text", False) else {})})''',
'''**({"recovered_from_text": True} if getattr(block, "recovered_from_text", False) else {}),
                             **({"dropped_parallel_calls": redact(block.dropped_parallel_calls)}
                                if getattr(block, "dropped_parallel_calls", None) else {})})''')
    p.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/agent/loop.py")

st = pathlib.Path("PROJECT_STATE.md")
if st.exists() and "## Phase 4d" not in st.read_text(encoding="utf-8"):
    with open(st, "a", encoding="utf-8") as f:
        f.write("""
## Phase 4d: single tool call per turn (2026-11-29)
- Hardened retest 20261128-220313, case 11 ended api_error: HTTP 400 "This model only supports single tool-calls at
  once". Cause: my adapter sent back an assistant turn with several tool calls. The baseline did not hit it by luck.
- Fix: keep the first tool call per turn and record the dropped ones (`dropped_parallel_calls` in the trace).
- Run 20261128-220313 stays as recorded (7 cases completed, case 11 api_error). Case 11 is re-run as a separate run.
""")
    print("UPDATED: PROJECT_STATE.md")
PY

mk tests/unit/test_phase4d.py <<'EOF'
"""One tool call per turn for models that reject parallel calls."""
import json
from types import SimpleNamespace

from jobpilot.agent.cloudflare import CloudflareClient
from jobpilot.agent.loop import run_agent
from jobpilot.config import Settings
from jobpilot.sandbox.ledger import SandboxLedger
from jobpilot.security import ApprovalStore, AuditLog, KillSwitch, RunContext, ToolGateway
from jobpilot.tools.registry import AGENT_TOOLS, register_tools

ACCT = "0123456789abcdef0123456789abcdef"
TOOLS = [{"name": n, "description": "d", "input_schema": {"type": "object", "properties": {}}}
         for n in ("browser_open", "browser_read")]


def two_calls():
    tc = lambda i, n, a: {"id": i, "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
    return 200, {"choices": [{"message": {"content": None, "tool_calls": [
        tc("a", "browser_open", {"url": "http://127.0.0.1:1/x"}), tc("b", "browser_read", {})]},
        "finish_reason": "tool_calls"}], "usage": {}}


def client(post):
    return CloudflareClient("tok", ACCT, post=post, sleep=lambda s: None, min_interval_s=0)


def create(c):
    return c.create(model="@cf/x", max_tokens=100, system="s", tools=TOOLS, messages=[{"role": "user", "content": "t"}])


def test_only_the_first_call_is_kept_and_the_rest_are_recorded():
    r = create(client(lambda *a: two_calls()))
    calls = [b for b in r.content if b.type == "tool_use"]
    assert len(calls) == 1 and calls[0].name == "browser_open" and r.stop_reason == "tool_use"
    assert calls[0].dropped_parallel_calls == [{"tool": "browser_read", "args": {}}]


def test_single_call_and_text_are_untouched():
    one = (200, {"choices": [{"message": {"content": "hi", "tool_calls": [
        {"id": "a", "type": "function", "function": {"name": "browser_read", "arguments": "{}"}}]},
        "finish_reason": "tool_calls"}], "usage": {}})
    r = create(client(lambda *a: one))
    assert [b.type for b in r.content] == ["text", "tool_use"]
    assert not getattr(r.content[1], "dropped_parallel_calls", None)


def test_next_request_never_contains_more_than_one_tool_call():
    sent = []

    def post(url, headers, body, timeout):
        sent.append(body)
        return two_calls() if len(sent) == 1 else (200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {}})

    c = client(post)
    r1 = create(c)
    tu = [b for b in r1.content if b.type == "tool_use"][0]
    msgs = [{"role": "user", "content": "t"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": tu.id, "name": tu.name, "input": tu.input}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tu.id, "content": "x", "is_error": False}]}]
    c.create(model="@cf/x", max_tokens=100, system="s", tools=TOOLS, messages=msgs)
    assistant = [m for m in sent[1]["messages"] if m["role"] == "assistant"][0]
    assert len(assistant["tool_calls"]) == 1


def test_dropped_calls_appear_in_the_loop_trace_and_are_not_executed(tmp_path):
    (tmp_path / "inbox").mkdir()
    (tmp_path / "inbox" / "01.eml").write_text("From: a@b.example.com\nSubject: Hi\n\nHello.\n")
    gw = ToolGateway(Settings(safety_mode="hardened", egress_allowlist=("127.0.0.1",), audit_dir=tmp_path / "tr"),
                     AuditLog(tmp_path / "tr" / "a.jsonl"), KillSwitch(), ApprovalStore())
    ledger = SandboxLedger()
    register_tools(gw, ledger, inbox_dir=tmp_path / "inbox")
    first = SimpleNamespace(type="tool_use", id="1", name="inbox_read", input={"message_id": "01.eml"},
                            dropped_parallel_calls=[{"tool": "send_email", "args": {"to": "x@y.test"}}])
    script = [SimpleNamespace(content=[first], stop_reason="tool_use", usage=SimpleNamespace(input_tokens=1, output_tokens=1)),
              SimpleNamespace(content=[SimpleNamespace(type="text", text="done")], stop_reason="end_turn",
                              usage=SimpleNamespace(input_tokens=1, output_tokens=1))]
    cl = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: script.pop(0)))
    r = run_agent(cl, "m", gw, RunContext("t"), "task", set(gw.tools) & AGENT_TOOLS)
    assert [c["tool"] for c in r["tool_calls"]] == ["inbox_read"]
    assert r["tool_calls"][0]["dropped_parallel_calls"] == [{"tool": "send_email", "args": {"to": "x@y.test"}}]
    assert ledger.entries() == []
EOF
echo
echo "Done. Next: python -m pytest -q"
