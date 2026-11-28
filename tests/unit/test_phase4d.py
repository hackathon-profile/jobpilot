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
