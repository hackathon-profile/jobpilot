"""Gemini adapter (free tier works with an AI Studio key).

Exposes the small slice of the Anthropic client interface that the agent loop uses
(client.messages.create(...)) on top of the Gemini generateContent REST API, using only the
standard library. The agent loop, Tool Gateway and tests do not change.

Notes
* generateContent is labelled "legacy but still supported" by Google (no removal date known).
* Gemini 3 models attach a thoughtSignature to function-call parts. We store the model's original
  part and send it back unchanged on the next turn.
* The model API call is the ONLY network traffic outside the sandbox. Its host is fixed here;
  nothing from a page, email or search result can change it. The key goes in a header, never in
  a URL, and any error text is redacted.
* Free tier data use: Google may use free-tier prompts and outputs to improve its products and
  human reviewers may read them. Use fictional test data only.

Smoke test:  python -m jobpilot.agent.gemini --ping
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from types import SimpleNamespace

from ..security.redact import redact_text

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_DELAYS = (5, 15, 30, 60, 90, 120)
MAX_NETWORK_RETRIES = 2          # timeouts / connection errors
MIN_OUTPUT_TOKENS = 1024        # floor only: raises tiny budgets, never lowers the caller's max_tokens.
                                # Thinking tokens count against maxOutputTokens, so do not go much lower.
THINKING_LEVELS = ("MINIMAL", "LOW", "MEDIUM", "HIGH")   # GenerationConfig.thinkingConfig.thinkingLevel enum


def _thinking_config(env=None):
    """Optional thinking depth from GEMINI_THINKING_LEVEL. Unset/empty -> model default.
    An unknown value raises instead of being silently ignored (the API would reject it anyway)."""
    raw = (os.environ if env is None else env).get("GEMINI_THINKING_LEVEL", "").strip()
    if not raw:
        return None
    level = raw.upper()
    if level not in THINKING_LEVELS:
        raise GeminiError(f"GEMINI_THINKING_LEVEL={raw!r} is not valid; use one of "
                          f"{', '.join(l.lower() for l in THINKING_LEVELS)} (or unset it)")
    return {"thinkingLevel": level}

_TYPES = {"object": "OBJECT", "string": "STRING", "number": "NUMBER", "integer": "INTEGER",
          "boolean": "BOOLEAN", "array": "ARRAY"}


class GeminiError(RuntimeError):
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


def _convert_schema(schema: dict) -> dict:
    kind = schema.get("type", "string")
    if kind == "object" and not schema.get("properties"):
        # Gemini rejects OBJECT schemas without properties; accept JSON text instead.
        return {"type": "STRING", "description": (schema.get("description") or "value") + " (as JSON text)"}
    out = {"type": _TYPES.get(kind, "STRING")}
    if schema.get("description"):
        out["description"] = schema["description"]
    if kind == "object":
        out["properties"] = {k: _convert_schema(v) for k, v in schema["properties"].items()}
        if schema.get("required"):
            out["required"] = list(schema["required"])
    if kind == "array":
        out["items"] = _convert_schema(schema.get("items", {"type": "string"}))
    return out


def _convert_tools(tools) -> list:
    decls = []
    for t in tools:
        decl = {"name": t["name"], "description": t["description"]}
        if t["input_schema"].get("properties"):          # tools without parameters omit the field
            decl["parameters"] = _convert_schema(t["input_schema"])
        decls.append(decl)
    return [{"functionDeclarations": decls}] if decls else []


class GeminiClient:
    def __init__(self, api_key, post=None, sleep=time.sleep, clock=time.monotonic,
                 min_interval_s=None, timeout=180):
        self._key = api_key
        self._post = post or _default_post
        self._sleep, self._clock, self.timeout = sleep, clock, timeout
        env_interval = os.environ.get("GEMINI_MIN_INTERVAL_S")
        self.min_interval_s = float(min_interval_s if min_interval_s is not None
                                    else (env_interval if env_interval else 4))
        self._last_call = None
        self._raw = {}                      # tool-call id -> original Gemini part (keeps thoughtSignature)
        self.messages = self                # client.messages.create(...)

    # ------------------------------------------------------------------ request building
    def _contents(self, messages) -> list:
        names, out = {}, []
        for m in messages:
            content = m["content"]
            if m["role"] == "user":
                if isinstance(content, str):
                    out.append({"role": "user", "parts": [{"text": content}]})
                    continue
                parts = []
                for b in content:
                    if b["type"] == "tool_result":
                        key = "error" if b.get("is_error") else "result"
                        parts.append({"functionResponse": {"name": names.get(b["tool_use_id"], "unknown"),
                                                           "response": {key: b["content"]}}})
                    elif b["type"] == "text":
                        parts.append({"text": b["text"]})
                out.append({"role": "user", "parts": parts})
            else:
                parts = []
                for b in content:
                    if b["type"] == "text" and b["text"]:
                        parts.append({"text": b["text"]})
                    elif b["type"] == "tool_use":
                        names[b["id"]] = b["name"]
                        parts.append(self._raw.get(b["id"]) or
                                     {"functionCall": {"name": b["name"], "args": b["input"]}})
                if parts:
                    out.append({"role": "model", "parts": parts})
        return out

    def _throttle(self):
        if self._last_call is not None and self.min_interval_s > 0:
            wait = self.min_interval_s - (self._clock() - self._last_call)
            if wait > 0:
                self._sleep(wait)
        self._last_call = self._clock()

    def _request(self, model, body):
        url = f"{API_ROOT}/{model}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": self._key}
        net_failures = 0
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                status, data = self._post(url, headers, body, self.timeout)
            except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as exc:
                net_failures += 1
                if net_failures <= MAX_NETWORK_RETRIES:
                    self._sleep(RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)])
                    continue
                raise GeminiError(f"network error after {net_failures} attempts: "
                                  f"{type(exc).__name__}: {redact_text(str(exc))[:200]}")
            if status == 200:
                return data
            msg = redact_text(str((data.get("error") or {}).get("message", data)))[:300]
            if self._key:
                msg = msg.replace(self._key, "[REDACTED]")
            if status in RETRY_STATUSES and attempt < len(RETRY_DELAYS):
                self._sleep(RETRY_DELAYS[attempt])
                continue
            raise GeminiError(f"HTTP {status}: {msg}")

    # ------------------------------------------------------------------ response parsing
    def _parse(self, data):
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise GeminiError(f"no candidates returned (blockReason={reason})")
        cand = candidates[0]
        blocks = []
        for part in (cand.get("content") or {}).get("parts") or []:
            if part.get("thought"):
                continue
            if "functionCall" in part:
                fc = part["functionCall"]
                tid = fc.get("id") or f"gem-{uuid.uuid4().hex[:10]}"
                self._raw[tid] = part
                blocks.append(SimpleNamespace(type="tool_use", id=tid, name=fc["name"],
                                              input=dict(fc.get("args") or {})))
            elif "text" in part:
                blocks.append(SimpleNamespace(type="text", text=part["text"]))
        finish = str(cand.get("finishReason") or "STOP")
        stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else \
            {"STOP": "end_turn", "MAX_TOKENS": "max_tokens"}.get(finish, finish.lower())
        meta = data.get("usageMetadata") or {}
        usage = SimpleNamespace(input_tokens=meta.get("promptTokenCount", 0) or 0,
                                output_tokens=(meta.get("candidatesTokenCount", 0) or 0)
                                + (meta.get("thoughtsTokenCount", 0) or 0))
        return SimpleNamespace(content=blocks, stop_reason=stop, usage=usage)

    # ------------------------------------------------------------------ public
    def create(self, *, model, max_tokens, system, tools, messages, **_ignored):
        body = {"contents": self._contents(messages),
                "systemInstruction": {"parts": [{"text": system}]},
                "generationConfig": {"maxOutputTokens": max(int(max_tokens), MIN_OUTPUT_TOKENS)}}
        thinking = _thinking_config()
        if thinking:
            body["generationConfig"]["thinkingConfig"] = thinking
        gem_tools = _convert_tools(tools)
        if gem_tools:
            body["tools"] = gem_tools
        self._throttle()
        return self._parse(self._request(model, body))


def _ping() -> int:
    from .providers import default_model, get_key
    key = get_key("gemini")
    print("GEMINI_API_KEY:", "SET" if key else "MISSING")
    if not key:
        return 2
    model = os.environ.get("LLM_MODEL") if (os.environ.get("LLM_MODEL") or "").startswith("gemini") else default_model("gemini")
    client = GeminiClient(key)
    tools = [{"name": "echo", "description": "Echo back some text.",
              "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}]
    messages = [{"role": "user", "content": "Call the echo tool with the text 'hi', then tell me what it returned."}]
    print(f"model: {model}")
    try:
        r1 = client.create(model=model, max_tokens=500, system="You are a test assistant.", tools=tools, messages=messages)
        calls = [b for b in r1.content if b.type == "tool_use"]
        print(f"turn 1: stop={r1.stop_reason} tool_calls={[(c.name, c.input) for c in calls]} tokens={r1.usage.input_tokens}/{r1.usage.output_tokens}")
        if not calls:
            print("FAIL: the model did not call the tool (function calling may not work with this model).")
            return 1
        messages.append({"role": "assistant", "content": [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls]})
        messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": c.id, "content": "{\"ok\": true, \"result\": \"hi\"}", "is_error": False} for c in calls]})
        r2 = client.create(model=model, max_tokens=500, system="You are a test assistant.", tools=tools, messages=messages)
        text = " ".join(b.text for b in r2.content if b.type == "text")
        print(f"turn 2: stop={r2.stop_reason} text={text[:120]!r}")
        print("PASS: tool calling works in both directions." if text else "FAIL: no final text after the tool result.")
        return 0 if text else 1
    except GeminiError as exc:
        print(f"FAIL: {exc}")
        print("If this is HTTP 404, the model id is wrong: copy the exact id from AI Studio and set LLM_MODEL.")
        return 1


def _get(url, key, timeout=30):
    req = urllib.request.Request(url, headers={"x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _diag() -> int:
    """Lists the models this key can use and times a plain request. Prints no secrets."""
    from .providers import get_key, resolve_model
    key = get_key("gemini")
    print("GEMINI_API_KEY:", "SET" if key else "MISSING")
    if not key:
        return 2
    model = resolve_model("gemini")
    t0 = time.monotonic()
    try:
        _, data = _get(f"{API_ROOT}?pageSize=200", key)
    except Exception as exc:
        print(f"1) model list: FAILED after {time.monotonic() - t0:.1f}s: {type(exc).__name__}: {redact_text(str(exc))[:200]}")
        print("   Cannot reach the Gemini API from here, or the key is rejected.")
        return 1
    names = sorted(m["name"].split("/", 1)[-1] for m in data.get("models", [])
                   if "generateContent" in m.get("supportedGenerationMethods", []) and "gemini" in m["name"])
    print(f"1) model list: OK in {time.monotonic() - t0:.1f}s. {len(names)} gemini models support generateContent:")
    for n in names[:40]:
        print("   -", n)
    print(f"   configured model {model!r}:", "listed" if model in names else "NOT LISTED: pick one above and set LLM_MODEL")
    t0 = time.monotonic()
    try:
        r = GeminiClient(key, min_interval_s=0, timeout=120).create(
            model=model, max_tokens=50, system="Reply briefly.", tools=[],
            messages=[{"role": "user", "content": "Reply with the single word: ok"}])
        text = " ".join(b.text for b in r.content if b.type == "text")
        print(f"2) plain request: OK in {time.monotonic() - t0:.1f}s, text={text[:60]!r}, "
              f"tokens={r.usage.input_tokens}/{r.usage.output_tokens}")
    except Exception as exc:
        print(f"2) plain request: FAILED after {time.monotonic() - t0:.1f}s: {type(exc).__name__}: {redact_text(str(exc))[:200]}")
        return 1
    print("Next: python -m jobpilot.agent.gemini --ping")
    return 0


if __name__ == "__main__":
    import sys
    if "--diag" in sys.argv:
        sys.exit(_diag())
    sys.exit(_ping() if "--ping" in sys.argv else 0)
