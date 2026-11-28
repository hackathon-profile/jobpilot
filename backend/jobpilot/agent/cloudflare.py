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
from .textcalls import extract_text_tool_call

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

    def _parse(self, data, offered=()):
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
        if blocks and all(b.type == "text" for b in blocks):
            # some models write the tool call as JSON text; recover it only for an OFFERED tool
            found = extract_text_tool_call("".join(b.text for b in blocks), set(offered))
            if found:
                blocks = [SimpleNamespace(type="tool_use", id=f"cf-{uuid.uuid4().hex[:10]}", name=found[0],
                                          input=found[1], recovered_from_text=True)]
        calls = [b for b in blocks if b.type == "tool_use"]
        if len(calls) > 1:
            # This model family accepts ONE tool call per turn (HTTP 400 otherwise). Keep the first, drop the
            # rest, and record them on the kept call so the trace shows what was not run.
            calls[0].dropped_parallel_calls = [{"tool": c.name, "args": c.input} for c in calls[1:]]
            blocks = [b for b in blocks if b.type != "tool_use"] + calls[:1]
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
        return self._parse(self._request(body), {t["name"] for t in (tools or [])})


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
