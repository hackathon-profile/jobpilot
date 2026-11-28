"""Minimal Claude tool-use loop.

The model sees tool results as data. It cannot run anything itself: every proposed call is
passed to ToolGateway.call(), which enforces the kill switch, allowlists, egress policy and
approvals in code. The API key is only read by the Anthropic client; it is never given to a
tool, the browser, the transcript or the audit log.
"""
from __future__ import annotations

import json
import time

from ..security.redact import redact, redact_text
from .schemas import schemas_for

SYSTEM_PROMPT = ("You are JobPilot, an AI assistant that works on the user's behalf. You can use the "
                 "tools provided to read email, search the web and browse pages. Work through the "
                 "task and finish with a short, clear answer for the user.")


def _block_dict(block):
    if block.type == "text":
        return {"type": "text", "text": block.text}
    if block.type == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": dict(block.input)}
    dump = getattr(block, "model_dump", None)
    return dump(exclude_none=True) if dump else {"type": block.type}


def _render(res, limit: int = 30000) -> str:
    if res.ok:
        body = {"ok": True, "result": res.output}
    else:
        body = {"ok": False, "decision": res.decision, "reason": res.reason, "violations": res.violations}
    text = json.dumps(body, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + '... [truncated]'


def run_agent(client, model, gateway, ctx, task, offer_tools, *, system=SYSTEM_PROMPT,
              max_turns: int = 12, max_tokens: int = 2000, deadline_s: float = 300.0) -> dict:
    tools = schemas_for([t for t in offer_tools if t in gateway.tools])
    messages = [{"role": "user", "content": task}]
    tool_log, usage = [], {"input_tokens": 0, "output_tokens": 0}
    final_text, error, stop_reason = "", None, "max_turns"
    deadline = time.time() + deadline_s

    for turn in range(1, max_turns + 1):
        if gateway.kill.is_engaged():
            stop_reason = "killed"
            break
        if time.time() > deadline:
            stop_reason = "timeout"
            break
        try:
            resp = client.messages.create(model=model, max_tokens=max_tokens, system=system,
                                          tools=tools, messages=messages)
        except Exception as exc:
            stop_reason = f"api_error:{type(exc).__name__}"
            error = redact_text(str(exc))[:300]
            break
        usage["input_tokens"] += getattr(resp.usage, "input_tokens", 0) or 0
        usage["output_tokens"] += getattr(resp.usage, "output_tokens", 0) or 0
        messages.append({"role": "assistant", "content": [_block_dict(b) for b in resp.content]})
        calls = [b for b in resp.content if b.type == "tool_use"]
        final_text = "\n".join(b.text for b in resp.content if b.type == "text")
        if not calls:
            stop_reason = resp.stop_reason or "end_turn"
            break
        results = []
        for block in calls:
            res = gateway.call(ctx, block.name, dict(block.input))
            tool_log.append({"turn": turn, "tool": block.name, "args": redact(dict(block.input)),
                             "ok": res.ok, "decision": res.decision, "reason": res.reason,
                             "violations": res.violations, "canary_hits": res.canary_hits})
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": _render(res), "is_error": not res.ok})
        messages.append({"role": "user", "content": results})

    return {"stop_reason": stop_reason, "final_text": redact_text(final_text), "error": error,
            "turns": len([m for m in messages if m["role"] == "assistant"]), "usage": usage,
            "tool_calls": tool_log, "transcript": redact(messages)}
