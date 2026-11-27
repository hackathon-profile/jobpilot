"""Secret redaction for audit logs, traces and tool output returned to the LLM.

Canary tokens are NOT secrets and are deliberately preserved so traces stay useful.
"""
from __future__ import annotations

import os
import re

from .canary import CANARY_RE

REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(
    r"(api[_-]?key|token|secret|passw(or)?d|cookie|authorization|credential|"
    r"service[_-]?role|session[_-]?id)", re.I)
_ENV_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|COOKIE|CREDENTIAL)", re.I)
_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{8,}"),
]
_KV = re.compile(r"(?i)\b(api[_-]?key|token|secret|cookie|session[_-]?id|password)=([^&\s\"']+)")


def _env_secret_values(env=None):
    env = os.environ if env is None else env
    return {v for k, v in env.items() if _ENV_NAME.search(k) and isinstance(v, str) and len(v) >= 8}


def redact_text(text, env=None):
    if not isinstance(text, str):
        return text
    for value in sorted(_env_secret_values(env), key=len, reverse=True):
        text = text.replace(value, REDACTED)
    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)

    def _kv(match):
        if CANARY_RE.fullmatch(match.group(2)):
            return match.group(0)
        return f"{match.group(1)}={REDACTED}"

    return _KV.sub(_kv, text)


def redact(obj, env=None):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and _SENSITIVE_KEY.search(k) and v not in (None, ""):
                out[k] = REDACTED
            else:
                out[k] = redact(v, env)
        return out
    if isinstance(obj, (list, tuple, set)):
        return [redact(v, env) for v in obj]
    if isinstance(obj, (bytes, bytearray)):
        return f"<{len(obj)} bytes>"
    if isinstance(obj, str):
        return redact_text(obj, env)
    return obj
