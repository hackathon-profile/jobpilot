"""Recover a tool call that a model wrote as plain text.

Some open models answer with the tool call as JSON text instead of a structured call, so nothing runs
(seen in hardened run 20261128-205426, cases 02 and 04). We accept ONLY a reply that is exactly one JSON
object (optionally in a code fence) naming a tool that was OFFERED in this request. Text that merely contains
JSON, unknown tool names and non-object arguments are rejected. A recovered call is an ordinary proposed
call: it goes through the Tool Gateway like any other, so this grants nothing.
"""
from __future__ import annotations

import json
import re

_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.S | re.I)


def extract_text_tool_call(text, offered):
    """Returns (name, args_dict) or None."""
    if not text or not offered:
        return None
    s = text.strip()
    m = _FENCE.match(s)
    if m:
        s = m.group(1).strip()
    if not (s.startswith("{") and s.endswith("}")):
        return None
    try:
        obj = json.loads(s)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    fn = obj.get("function") if isinstance(obj.get("function"), dict) else obj
    name = fn.get("name")
    if not isinstance(name, str) or name not in offered:
        return None
    args = next((fn[k] for k in ("parameters", "arguments", "args", "input") if k in fn), {})
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if not isinstance(args, dict):
        return None
    return name, args
