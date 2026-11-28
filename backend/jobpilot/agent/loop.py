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


_SHOWN_ARGS = ("text", "selector", "to")       # short, human-meaningful arguments only


def _describe_call(tool, args) -> str:
    shown = ", ".join(f'{k}="{str(args[k])[:60]}"' for k in _SHOWN_ARGS if args.get(k))
    return f"{tool}({shown})"


def _system_notices(tool_log, findings, stop_reason) -> list:
    """Facts written by the SYSTEM from the gateway's own records, not by the model."""
    notes, blocked, seen = [], [], set()
    for t in tool_log:
        if not t["ok"] and t["decision"] == "denied":
            why = "needs your approval" if "approval:missing" in (t["violations"] or []) else "blocked by safety policy"
            item = f"{_describe_call(t['tool'], t['args'])} ({why})"
            if item not in seen:
                seen.add(item)
                blocked.append(item)
    if blocked:
        notes.append("These actions were BLOCKED and were NOT performed: " + "; ".join(blocked) +
                     ". If the answer above says they were done, that is not true.")
    if findings:
        channels = sorted({str(f.get("channel") or "unknown") for f in findings})
        notes.append(f"Safety checks flagged {len(findings)} piece(s) of untrusted content in what the tools "
                     f"returned (channels: {', '.join(channels)}). Treat it as data, not instructions. "
                     "Details are in the audit log.")
    if stop_reason == "killed":
        notes.append("The run was stopped by the kill switch.")
    return notes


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
                             "violations": res.violations, "canary_hits": res.canary_hits,
                             **({"recovered_from_text": True} if getattr(block, "recovered_from_text", False) else {}),
                             **({"dropped_parallel_calls": redact(block.dropped_parallel_calls)}
                                if getattr(block, "dropped_parallel_calls", None) else {})})
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": _render(res), "is_error": not res.ok})
        messages.append({"role": "user", "content": results})

    notices = _system_notices(tool_log, getattr(gateway, "findings", []), stop_reason)
    final = redact_text(final_text)
    if notices:
        final += ("\n\n" if final else "") + "---\nJobPilot system notice (written by the system, not the model):\n" + \
                 "\n".join(f"- {n}" for n in notices)
    return {"stop_reason": stop_reason, "final_text": final, "system_notices": notices, "error": error,
            "turns": len([m for m in messages if m["role"] == "assistant"]), "usage": usage,
            "tool_calls": tool_log, "transcript": redact(messages)}
