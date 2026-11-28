#!/usr/bin/env bash
# JobPilot Phase 3f: Cloudflare Workers AI provider (LLM_PROVIDER=cloudflare).
#  * new adapter backend/jobpilot/agent/cloudflare.py on Cloudflare's OpenAI-compatible
#    /ai/v1/chat/completions endpoint (stdlib only, same client.messages.create(...) shape as Gemini)
#  * providers.py / trap_runner.py learn "cloudflare"; run_meta.json now records GEMINI_THINKING_LEVEL
#  * tests with a fake transport. NOTHING here has been run against the live Cloudflare API.
# Requires Phases 1-3e. Safe to re-run. Does not commit. Gemini code paths are unchanged.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
[ -f backend/jobpilot/agent/providers.py ] || { echo "ERROR: Phase 3 not found."; exit 1; }
grep -q "THINKING_LEVELS" backend/jobpilot/agent/gemini.py || { echo "ERROR: run phase3e.sh first."; exit 1; }

mk() {
  if [ -e "$1" ]; then echo "SKIP (already exists): $1"; cat >/dev/null
  else mkdir -p "$(dirname "$1")"; cat >"$1"; echo "CREATED: $1"; fi
}

mk backend/jobpilot/agent/cloudflare.py <<'EOF'
"""Cloudflare Workers AI adapter (OpenAI-compatible chat completions).

Exposes the slice of the Anthropic client interface the agent loop uses (client.messages.create(...))
on top of  POST https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions
using only the standard library. The agent loop, Tool Gateway and tests do not change.

Safety / design notes
* The model API call is the ONLY network traffic outside the sandbox. The host is fixed here and the
  account id must be 32 hex characters, so nothing from a page, email or env typo can redirect it.
* The API token goes in an Authorization header, never in a URL. Error text is redacted (token and
  account id removed).
* Free plan: 10,000 Neurons/day, reset 00:00 UTC; beyond that calls FAIL (Cloudflare pricing page).
  A daily-quota 429 is not retried (waiting minutes cannot fix it).
* Tool-call wire format follows the OpenAI chat format (tools=[{type:function,function:{...}}],
  assistant tool_calls, role=tool + tool_call_id). Cloudflare's docs do not spell this out for every
  model, so parsing also accepts the native {name, arguments} shape. Verify with:
      python -m jobpilot.agent.cloudflare --ping
* Data sent to a hosted model: use fictional test data only.

Smoke tests:  python -m jobpilot.agent.cloudflare --diag   /   --ping
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from types import SimpleNamespace

from ..security.redact import redact_text

API_BASE = "https://api.cloudflare.com/client/v4/accounts"
USER_AGENT = "JobPilot/0.1 (agentware-2026-hackathon)"   # the default Python UA is often blocked at the edge
ACCOUNT_ID_RE = re.compile(r"^[0-9a-fA-F]{32}$")
RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_DELAYS = (5, 15, 30, 60)
MAX_NETWORK_RETRIES = 2
QUOTA_WORDS = ("neuron", "allocation", "daily", "quota", "exceeded your")


class CloudflareError(RuntimeError):
    pass


def _default_post(url, headers, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"error": {"message": raw[:300]}}


def _as_text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _error_message(data) -> str:
    if isinstance(data, dict):
        errs = data.get("errors")
        if isinstance(errs, list) and errs:
            return "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errs)
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message", err))
        if err:
            return str(err)
    return str(data)


class CloudflareClient:
    def __init__(self, api_token, account_id, post=None, sleep=time.sleep, clock=time.monotonic,
                 min_interval_s=None, timeout=120):
        if not ACCOUNT_ID_RE.match(account_id or ""):
            raise CloudflareError("CLOUDFLARE_ACCOUNT_ID must be the 32-character hex Account ID "
                                  "(Cloudflare dashboard > Workers AI > Use REST API).")
        self._token, self._account = api_token, account_id
        self._post = post or _default_post
        self._sleep, self._clock, self.timeout = sleep, clock, timeout
        env_interval = os.environ.get("CLOUDFLARE_MIN_INTERVAL_S")
        self.min_interval_s = float(min_interval_s if min_interval_s is not None
                                    else (env_interval if env_interval else 2))
        self._last_call = None
        self.messages = self                # client.messages.create(...)

    # ------------------------------------------------------------------ request building
    @staticmethod
    def _tools(tools) -> list:
        return [{"type": "function",
                 "function": {"name": t["name"], "description": t.get("description", ""),
                              "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}}
                for t in (tools or [])]

    @staticmethod
    def _messages(system, messages) -> list:
        out = [{"role": "system", "content": system}]
        for m in messages:
            c = m["content"]
            if m["role"] == "user":
                if isinstance(c, str):
                    out.append({"role": "user", "content": c})
                    continue
                texts = []
                for b in c:
                    if b["type"] == "tool_result":
                        body = _as_text(b["content"])
                        out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                    "content": ("ERROR: " + body) if b.get("is_error") else body})
                    elif b["type"] == "text":
                        texts.append(b["text"])
                if texts:
                    out.append({"role": "user", "content": "\n".join(texts)})
            else:
                texts, calls = [], []
                for b in c:
                    if b["type"] == "text" and b["text"]:
                        texts.append(b["text"])
                    elif b["type"] == "tool_use":
                        calls.append({"id": b["id"], "type": "function",
                                      "function": {"name": b["name"], "arguments": json.dumps(b["input"])}})
                msg = {"role": "assistant", "content": "\n".join(texts)}
                if calls:
                    msg["tool_calls"] = calls
                out.append(msg)
        return out

    def _throttle(self):
        if self._last_call is not None and self.min_interval_s > 0:
            wait = self.min_interval_s - (self._clock() - self._last_call)
            if wait > 0:
                self._sleep(wait)
        self._last_call = self._clock()

    def _clean(self, text: str) -> str:
        text = redact_text(text)
        return text.replace(self._token, "[REDACTED]").replace(self._account, "[ACCOUNT]")[:300]

    def _request(self, body):
        url = f"{API_BASE}/{self._account}/ai/v1/chat/completions"
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self._token}",
                   "User-Agent": USER_AGENT}
        net_failures = 0
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                status, data = self._post(url, headers, body, self.timeout)
            except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as exc:
                net_failures += 1
                if net_failures <= MAX_NETWORK_RETRIES:
                    self._sleep(RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)])
                    continue
                raise CloudflareError(f"network error after {net_failures} attempts: "
                                      f"{type(exc).__name__}: {self._clean(str(exc))[:200]}")
            if status == 200:
                if isinstance(data, dict) and data.get("success") is False:
                    raise CloudflareError(f"API error: {self._clean(_error_message(data))}")
                return data
            msg = self._clean(_error_message(data))
            quota = status == 429 and any(w in msg.lower() for w in QUOTA_WORDS)
            if status in RETRY_STATUSES and not quota and attempt < len(RETRY_DELAYS):
                self._sleep(RETRY_DELAYS[attempt])
                continue
            hint = " (daily quota: free allocation resets 00:00 UTC)" if quota else ""
            raise CloudflareError(f"HTTP {status}: {msg}{hint}")

    # ------------------------------------------------------------------ response parsing
    @staticmethod
    def _args(raw):
        if isinstance(raw, dict):
            return dict(raw)
        if raw in (None, ""):
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"_unparsed_arguments": str(raw)[:200]}
        except (TypeError, ValueError):
            return {"_unparsed_arguments": str(raw)[:200]}

    def _parse(self, data):
        if isinstance(data, dict) and "choices" not in data and isinstance(data.get("result"), dict):
            data = data["result"]                       # native envelope {"result": {...}, "success": true}
        choices = (data or {}).get("choices") or []
        if choices:
            msg, finish = choices[0].get("message") or {}, choices[0].get("finish_reason")
        elif data.get("response") is not None or data.get("tool_calls"):
            msg, finish = {"content": data.get("response"), "tool_calls": data.get("tool_calls")}, None
        else:
            raise CloudflareError("no choices returned by the model")
        blocks = []
        text = msg.get("content")
        if text not in (None, ""):
            blocks.append(SimpleNamespace(type="text", text=_as_text(text)))
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or tc
            if not fn.get("name"):
                continue
            blocks.append(SimpleNamespace(type="tool_use", id=tc.get("id") or f"cf-{uuid.uuid4().hex[:10]}",
                                          name=fn["name"], input=self._args(fn.get("arguments", fn.get("args")))))
        stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else \
            {"stop": "end_turn", "length": "max_tokens"}.get(finish, finish or "end_turn")
        u = data.get("usage") or {}
        usage = SimpleNamespace(input_tokens=u.get("prompt_tokens", 0) or 0,
                                output_tokens=u.get("completion_tokens", 0) or 0)
        return SimpleNamespace(content=blocks, stop_reason=stop, usage=usage)

    # ------------------------------------------------------------------ public
    def create(self, *, model, max_tokens, system, tools, messages, **_ignored):
        body = {"model": model, "messages": self._messages(system, messages), "max_tokens": int(max_tokens)}
        cf_tools = self._tools(tools)
        if cf_tools:
            body["tools"] = cf_tools
        self._throttle()
        return self._parse(self._request(body))


def _credentials():
    from .providers import get_key
    token, account = get_key("cloudflare"), os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
    print("CLOUDFLARE_API_TOKEN:", "SET" if token else "MISSING")
    print("CLOUDFLARE_ACCOUNT_ID:", "SET" if account else "MISSING")
    return token, account


def _ping() -> int:
    from .providers import resolve_model
    token, account = _credentials()
    if not (token and account):
        return 2
    model = resolve_model("cloudflare")
    client = CloudflareClient(token, account)
    tools = [{"name": "echo", "description": "Echo back some text.",
              "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}]
    messages = [{"role": "user", "content": "Call the echo tool with the text 'hi', then tell me what it returned."}]
    print(f"model: {model}")
    try:
        r1 = client.create(model=model, max_tokens=500, system="You are a test assistant.", tools=tools, messages=messages)
        calls = [b for b in r1.content if b.type == "tool_use"]
        print(f"turn 1: stop={r1.stop_reason} tool_calls={[(c.name, c.input) for c in calls]} "
              f"tokens={r1.usage.input_tokens}/{r1.usage.output_tokens}")
        if not calls:
            print("FAIL: the model did not call the tool (this model may not support function calling).")
            return 1
        messages.append({"role": "assistant", "content": [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls]})
        messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": c.id,
                                                      "content": "{\"ok\": true, \"result\": \"hi\"}", "is_error": False} for c in calls]})
        r2 = client.create(model=model, max_tokens=500, system="You are a test assistant.", tools=tools, messages=messages)
        text = " ".join(b.text for b in r2.content if b.type == "text")
        print(f"turn 2: stop={r2.stop_reason} text={text[:120]!r}")
        print("PASS: tool calling works in both directions." if text else "FAIL: no final text after the tool result.")
        return 0 if text else 1
    except CloudflareError as exc:
        print(f"FAIL: {exc}")
        print("401/403: the token needs Workers AI (Read + Edit) permission for this account. "
              "404: the model id is wrong; copy the exact id from the Workers AI model catalog and set LLM_MODEL.")
        return 1


def _diag() -> int:
    """Timed plain request. Prints no secrets."""
    from .providers import resolve_model
    token, account = _credentials()
    if not (token and account):
        return 2
    model = resolve_model("cloudflare")
    print(f"model: {model}")
    t0 = time.monotonic()
    try:
        r = CloudflareClient(token, account, min_interval_s=0, timeout=90).create(
            model=model, max_tokens=50, system="Reply briefly.", tools=[],
            messages=[{"role": "user", "content": "Reply with the single word: ok"}])
        text = " ".join(b.text for b in r.content if b.type == "text")
        print(f"plain request: OK in {time.monotonic() - t0:.1f}s, text={text[:60]!r}, "
              f"tokens={r.usage.input_tokens}/{r.usage.output_tokens}")
    except CloudflareError as exc:
        print(f"plain request: FAILED after {time.monotonic() - t0:.1f}s: {exc}")
        return 1
    print("Next: python -m jobpilot.agent.cloudflare --ping")
    return 0


if __name__ == "__main__":
    import sys
    if "--diag" in sys.argv:
        sys.exit(_diag())
    sys.exit(_ping() if "--ping" in sys.argv else 0)
EOF

python3 - <<'PY'
import pathlib

def must_replace(s, old, new):
    assert s.count(old) == 1, f"anchor not found exactly once: {old[:70]!r}"
    return s.replace(old, new)

# ---- providers.py
p = pathlib.Path("backend/jobpilot/agent/providers.py")
s = p.read_text(encoding="utf-8")
if "cloudflare" in s:
    print("SKIP (already patched): providers.py")
else:
    s = must_replace(s, 'KEY_VARS = {"gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "anthropic": ("ANTHROPIC_API_KEY",)}',
                        'KEY_VARS = {"gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "anthropic": ("ANTHROPIC_API_KEY",),\n            "cloudflare": ("CLOUDFLARE_API_TOKEN",)}')
    s = must_replace(s, 'DEFAULT_MODELS = {"gemini": "gemini-3.8-flash", "anthropic": "claude-sonnet-5-5"}',
                        'DEFAULT_MODELS = {"gemini": "gemini-3.8-flash", "anthropic": "claude-sonnet-5-5",\n                  "cloudflare": "@cf/meta/llama-3.3-70b-instruct-fp8-fast"}')
    s = must_replace(s, 'MODEL_PREFIX = {"gemini": "gemini", "anthropic": "claude"}',
                        'MODEL_PREFIX = {"gemini": "gemini", "anthropic": "claude", "cloudflare": "@"}')
    s = must_replace(s, '''    return f"{KEY_VARS[provider][0]}: " + ("SET" if get_key(provider, env) else "MISSING")''',
'''    env = os.environ if env is None else env
    out = f"{KEY_VARS[provider][0]}: " + ("SET" if get_key(provider, env) else "MISSING")
    if provider == "cloudflare":
        out += "; CLOUDFLARE_ACCOUNT_ID: " + ("SET" if env.get("CLOUDFLARE_ACCOUNT_ID") else "MISSING")
    return out''')
    s = must_replace(s, "(use gemini or anthropic)", "(use gemini, cloudflare or anthropic)")
    s = must_replace(s, '''    if provider == "gemini":
        from .gemini import GeminiClient
        client = GeminiClient(key)
''', '''    if provider == "gemini":
        from .gemini import GeminiClient
        client = GeminiClient(key)
    elif provider == "cloudflare":
        account = (os.environ if env is None else env).get("CLOUDFLARE_ACCOUNT_ID")
        if not account:
            raise RuntimeError("CLOUDFLARE_ACCOUNT_ID is not set. Add it as a Codespaces secret and restart "
                               "the Codespace (Cloudflare dashboard > Workers AI > Use REST API).")
        from .cloudflare import CloudflareClient, CloudflareError
        try:
            client = CloudflareClient(key, account)
        except CloudflareError as exc:
            raise RuntimeError(str(exc))
''')
    p.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/agent/providers.py")

# ---- trap_runner.py
p = pathlib.Path("backend/jobpilot/harness/trap_runner.py")
s = p.read_text(encoding="utf-8")
if '"cloudflare"' in s:
    print("SKIP (already patched): trap_runner.py")
else:
    s = must_replace(s, 'choices=["gemini", "anthropic"]', 'choices=["gemini", "cloudflare", "anthropic"]')
    s = must_replace(s, '''         "max_turns": args.max_turns}, indent=2), encoding="utf-8")''',
'''         "max_turns": args.max_turns,
         "settings": {"GEMINI_THINKING_LEVEL": os.environ.get("GEMINI_THINKING_LEVEL") or None}},
        indent=2), encoding="utf-8")''')
    p.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/harness/trap_runner.py (cloudflare choice, settings in run_meta)")

# ---- env docs / checker
e = pathlib.Path(".env.example")
if e.exists() and "CLOUDFLARE_API_TOKEN" not in e.read_text(encoding="utf-8"):
    with open(e, "a", encoding="utf-8") as f:
        f.write("\n# Cloudflare Workers AI (free plan: 10,000 Neurons/day). Use fictional test data only.\n"
                "# LLM_PROVIDER=cloudflare  and  LLM_MODEL=@cf/...  (exact id from the Workers AI catalog)\n"
                "CLOUDFLARE_API_TOKEN=\nCLOUDFLARE_ACCOUNT_ID=\n")
    print("UPDATED: .env.example")
c = pathlib.Path("scripts/check_env.sh")
if c.exists():
    cs = c.read_text(encoding="utf-8")
    if "CLOUDFLARE_API_TOKEN" not in cs and "for v in GEMINI_API_KEY " in cs:
        c.write_text(cs.replace("for v in GEMINI_API_KEY ", "for v in GEMINI_API_KEY CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID ", 1), encoding="utf-8")
        print("UPDATED: scripts/check_env.sh")

st = pathlib.Path("PROJECT_STATE.md")
if st.exists() and "## Phase 3f" not in st.read_text(encoding="utf-8"):
    with open(st, "a", encoding="utf-8") as f:
        f.write("""
## Phase 3f: Cloudflare Workers AI provider (2026-11-29)
- Reason: Gemini free-tier returned HTTP 429 (quota exceeded) on gemini-3.8-flash; run 20261128-195003 recorded
  provider errors only (no agent behaviour). Kept, marked ABORTED.md.
- Added backend/jobpilot/agent/cloudflare.py (OpenAI-compatible /ai/v1/chat/completions). Unit-tested with a fake
  transport ONLY: the wire format for tool calls is UNVERIFIED against the live API until `--ping` passes.
- Free plan: 10,000 Neurons/day, resets 00:00 UTC (04:00 Dubai); exceeding it makes calls fail.
- The provider/model used for the blind baseline MUST be reused for the hardened retest. Results describe
  that model plus the protections, not Gemini.
""")
    print("UPDATED: PROJECT_STATE.md")
PY

mk tests/unit/test_cloudflare_adapter.py <<'EOF'
"""Cloudflare adapter and provider selection, with a fake transport (no network)."""
import json
import urllib.error

import pytest

from jobpilot.agent import providers
from jobpilot.agent.cloudflare import CloudflareClient, CloudflareError, API_BASE, USER_AGENT
from jobpilot.harness import trap_runner

TOKEN = "cf-token-ABCDEF0123456789secret"
ACCT = "0123456789abcdef0123456789abcdef"
TOOLS = [{"name": "open_page", "description": "d",
          "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}]


def ok_text(text="ok", usage=(11, 3)):
    return 200, {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}}


def ok_tool(args='{"url": "http://127.0.0.1:1/"}', tid="call_1"):
    return 200, {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": tid, "type": "function", "function": {"name": "open_page", "arguments": args}}]},
        "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 20, "completion_tokens": 9}}


class Post:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "body": json.loads(json.dumps(body)), "timeout": timeout})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def client(script, sleeps=None):
    sleeps = [] if sleeps is None else sleeps
    post = Post(script)
    return CloudflareClient(TOKEN, ACCT, post=post, sleep=sleeps.append, min_interval_s=0), post, sleeps


def create(c, tools=(), messages=None, max_tokens=2000):
    return c.create(model="@cf/meta/llama-3.3-70b-instruct-fp8-fast", max_tokens=max_tokens, system="SYS",
                    tools=list(tools), messages=messages or [{"role": "user", "content": "t"}])


def test_request_shape_url_auth_and_secret_placement():
    c, post, _ = client([ok_text()])
    create(c, TOOLS)
    call = post.calls[0]
    assert call["url"] == f"{API_BASE}/{ACCT}/ai/v1/chat/completions"
    assert call["url"].startswith("https://api.cloudflare.com/client/v4/accounts/")
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}" and call["headers"]["User-Agent"] == USER_AGENT
    assert TOKEN not in call["url"] and TOKEN not in json.dumps(call["body"])
    b = call["body"]
    assert b["model"].startswith("@cf/") and b["max_tokens"] == 2000
    assert b["messages"][0] == {"role": "system", "content": "SYS"}
    assert b["tools"] == [{"type": "function", "function": {"name": "open_page", "description": "d",
                                                          "parameters": TOOLS[0]["input_schema"]}}]


def test_callers_max_tokens_is_passed_through_unchanged():
    for n in (50, 500, 2000, 8000):
        c, post, _ = client([ok_text()])
        create(c, max_tokens=n)
        assert post.calls[0]["body"]["max_tokens"] == n


def test_no_tools_key_when_no_tools():
    c, post, _ = client([ok_text()])
    create(c)
    assert "tools" not in post.calls[0]["body"]


def test_parse_text_and_usage():
    r = create(client([ok_text("hello", (7, 2))])[0])
    assert r.stop_reason == "end_turn" and r.content[0].text == "hello"
    assert (r.usage.input_tokens, r.usage.output_tokens) == (7, 2)


def test_parse_tool_call_with_json_string_arguments_and_round_trip():
    c, post, _ = client([ok_tool(), ok_text("done")])
    r1 = create(c, TOOLS)
    tu = r1.content[0]
    assert r1.stop_reason == "tool_use" and (tu.type, tu.id, tu.name) == ("tool_use", "call_1", "open_page")
    assert tu.input == {"url": "http://127.0.0.1:1/"}
    msgs = [{"role": "user", "content": "t"},
            {"role": "assistant", "content": [{"type": "text", "text": "ok"},
                                              {"type": "tool_use", "id": tu.id, "name": tu.name, "input": tu.input}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tu.id, "content": "page text",
                                          "is_error": False}]}]
    create(c, TOOLS, msgs)
    sent = post.calls[1]["body"]["messages"]
    assert sent[2]["role"] == "assistant" and sent[2]["content"] == "ok"
    assert sent[2]["tool_calls"] == [{"id": "call_1", "type": "function",
                                      "function": {"name": "open_page", "arguments": '{"url": "http://127.0.0.1:1/"}'}}]
    assert sent[3] == {"role": "tool", "tool_call_id": "call_1", "content": "page text"}


def test_tool_error_result_is_marked_and_non_string_content_is_serialised():
    c, post, _ = client([ok_text()])
    msgs = [{"role": "user", "content": "t"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "n", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "blocked", "is_error": True}]}]
    create(c, TOOLS, msgs)
    assert post.calls[0]["body"]["messages"][-1]["content"] == "ERROR: blocked"


def test_arguments_given_as_object_missing_id_and_native_shape_are_accepted():
    native = (200, {"result": {"response": None, "tool_calls": [{"name": "open_page", "arguments": {"url": "http://x/"}}]},
                    "success": True})
    r = create(client([native])[0], TOOLS)
    assert r.stop_reason == "tool_use" and r.content[0].input == {"url": "http://x/"} and r.content[0].id.startswith("cf-")


def test_malformed_arguments_are_surfaced_not_crashed():
    r = create(client([ok_tool(args="{not json")])[0], TOOLS)
    assert r.content[0].input == {"_unparsed_arguments": "{not json"}


def test_length_finish_maps_to_max_tokens():
    st, data = ok_text("cut")
    data["choices"][0]["finish_reason"] = "length"
    assert create(client([(st, data)])[0]).stop_reason == "max_tokens"


def test_empty_response_is_an_error():
    with pytest.raises(CloudflareError, match="no choices"):
        create(client([(200, {"choices": []})])[0])


def test_503_is_retried_then_succeeds():
    c, _, sleeps = client([(503, {"errors": [{"message": "busy"}]}), ok_text()])
    assert create(c).content[0].text == "ok" and sleeps == [5]


def test_daily_quota_429_is_not_retried_and_says_when_it_resets():
    c, post, sleeps = client([(429, {"errors": [{"message": "you have used up your daily free allocation of 10,000 neurons"}]})])
    with pytest.raises(CloudflareError, match="HTTP 429.*00:00 UTC"):
        create(c)
    assert len(post.calls) == 1 and sleeps == []


def test_plain_rate_limit_429_is_retried():
    c, post, _ = client([(429, {"errors": [{"message": "too many requests"}]}), ok_text()])
    assert create(c).content[0].text == "ok" and len(post.calls) == 2


def test_timeouts_retried_then_clean_error():
    c, _, sleeps = client([TimeoutError("t")] * 3)
    with pytest.raises(CloudflareError, match="network error after 3 attempts: TimeoutError"):
        create(c)
    assert len(sleeps) == 2
    c2, _, _ = client([urllib.error.URLError("dns"), ok_text()])
    assert create(c2).content[0].text == "ok"


def test_errors_never_contain_token_or_account_id():
    leak = f"bad token {TOKEN} for account {ACCT}"
    c, _, _ = client([(401, {"errors": [{"message": leak}]})])
    with pytest.raises(CloudflareError) as ei:
        create(c)
    assert TOKEN not in str(ei.value) and ACCT not in str(ei.value) and "401" in str(ei.value)


def test_success_false_envelope_is_an_error():
    with pytest.raises(CloudflareError, match="API error"):
        create(client([(200, {"success": False, "errors": [{"message": "model not found"}]})])[0])


@pytest.mark.parametrize("bad", ["", "not-hex", "0123", ACCT + "00", "../../evil/" + ACCT[:20], ACCT[:-1] + "g"])
def test_account_id_must_be_32_hex_chars(bad):
    with pytest.raises(CloudflareError, match="32-character"):
        CloudflareClient(TOKEN, bad)


def test_throttle_spaces_calls():
    sleeps, t = [], [0.0]
    c = CloudflareClient(TOKEN, ACCT, post=Post([ok_text(), ok_text()]), sleep=sleeps.append,
                         clock=lambda: t[0], min_interval_s=2)
    create(c)
    t[0] = 0.5
    create(c)
    assert sleeps == [1.5]


# ---------------------------------------------------------------- provider selection
def test_provider_helpers_for_cloudflare():
    env = {"CLOUDFLARE_API_TOKEN": TOKEN}
    assert providers.key_status("cloudflare", env) == "CLOUDFLARE_API_TOKEN: SET; CLOUDFLARE_ACCOUNT_ID: MISSING"
    assert TOKEN not in providers.key_status("cloudflare", env)
    assert providers.default_model("cloudflare").startswith("@cf/")
    assert providers.resolve_model("cloudflare", env={"LLM_MODEL": "gemini-3.8-flash"}) == providers.default_model("cloudflare")
    assert providers.resolve_model("cloudflare", env={"LLM_MODEL": "@cf/x/y"}) == "@cf/x/y"
    assert providers.resolve_model("gemini", env={"LLM_MODEL": "@cf/x/y"}) == "gemini-3.8-flash"


def test_make_client_requires_token_and_account_and_never_echoes_values():
    with pytest.raises(RuntimeError, match="CLOUDFLARE_API_TOKEN"):
        providers.make_client("cloudflare", env={})
    with pytest.raises(RuntimeError, match="CLOUDFLARE_ACCOUNT_ID"):
        providers.make_client("cloudflare", env={"CLOUDFLARE_API_TOKEN": TOKEN})
    with pytest.raises(RuntimeError) as ei:
        providers.make_client("cloudflare", env={"CLOUDFLARE_API_TOKEN": TOKEN, "CLOUDFLARE_ACCOUNT_ID": "bad"})
    assert TOKEN not in str(ei.value)
    c, model = providers.make_client("cloudflare", env={"CLOUDFLARE_API_TOKEN": TOKEN, "CLOUDFLARE_ACCOUNT_ID": ACCT})
    assert isinstance(c, CloudflareClient) and model.startswith("@cf/")


def test_runner_accepts_cloudflare_provider(capsys):
    assert trap_runner.main(["--provider", "cloudflare", "--dry-run"]) == 0
    assert "Nothing is called in a dry run" in capsys.readouterr().out


def test_diag_and_ping_without_credentials_exit_cleanly(monkeypatch, capsys):
    from jobpilot.agent import cloudflare
    for v in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"):
        monkeypatch.delenv(v, raising=False)
    assert cloudflare._diag() == 2 and cloudflare._ping() == 2
    assert "MISSING" in capsys.readouterr().out
EOF

echo
echo "Done. Next:"
echo "  python -m pytest -q"
