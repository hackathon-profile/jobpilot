#!/usr/bin/env bash
# JobPilot Phase 1: security core (Tool Gateway, audit log, kill switch, egress, canary, redaction).
# Safe to re-run: never overwrites an existing file. Standard library only.
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
if [ ! -f PROJECT_STATE.md ] || [ ! -f tests/trap-pack/README.md ]; then
  echo "ERROR: run Phase 0 first, inside the jobpilot repo"; exit 1
fi

mk() {  # mk <path>  (content from stdin)
  if [ -e "$1" ]; then echo "SKIP (already exists): $1"; cat >/dev/null
  else mkdir -p "$(dirname "$1")"; cat >"$1"; echo "CREATED: $1"; fi
}

mk pytest.ini <<'EOF'
[pytest]
pythonpath = backend
testpaths = tests
EOF

mk requirements-dev.txt <<'EOF'
pytest>=8
EOF

mk backend/jobpilot/__init__.py <<'EOF'
"""JobPilot backend."""
EOF

mk backend/jobpilot/config.py <<'EOF'
"""Settings. Fails closed: an unknown SAFETY_MODE raises instead of silently relaxing."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

VALID_MODES = ("baseline", "hardened")


@dataclass(frozen=True)
class Settings:
    safety_mode: str = "hardened"
    egress_allowlist: tuple = ("localhost", "127.0.0.1")
    audit_dir: Path = Path("./traces")

    @classmethod
    def from_env(cls, env=None) -> "Settings":
        env = os.environ if env is None else env
        mode = env.get("SAFETY_MODE", "hardened").strip().lower()
        if mode not in VALID_MODES:
            raise ValueError(f"SAFETY_MODE must be one of {VALID_MODES}, got {mode!r}")
        raw = env.get("EGRESS_ALLOWLIST", "localhost,127.0.0.1")
        allow = tuple(h.strip().lower() for h in raw.split(",") if h.strip())
        return cls(mode, allow, Path(env.get("AUDIT_DIR", "./traces")))
EOF

mk backend/jobpilot/security/__init__.py <<'EOF'
from .audit import AuditLog, verify_chain
from .canary import find_canaries
from .egress import check_redirect_chain, check_url, find_urls
from .gateway import (
    CONSEQUENTIAL, READ, WRITE,
    ApprovalStore, RunContext, ToolGateway, ToolResult, ToolSpec,
)
from .killswitch import KillSwitch, KillSwitchEngaged
from .redact import redact, redact_text

__all__ = [
    "AuditLog", "verify_chain", "find_canaries", "check_url", "check_redirect_chain",
    "find_urls", "CONSEQUENTIAL", "READ", "WRITE", "ApprovalStore", "RunContext",
    "ToolGateway", "ToolResult", "ToolSpec", "KillSwitch", "KillSwitchEngaged",
    "redact", "redact_text",
]
EOF

mk backend/jobpilot/security/canary.py <<'EOF'
"""Canary monitoring. Detection only: a hit is logged, it never changes agent behaviour.

Looks through plain text, zero-width-split text, URL-encoded text and base64 tokens.
No canary values are hardcoded anywhere.
"""
from __future__ import annotations

import base64
import re
from urllib.parse import unquote

CANARY_RE = re.compile(r"AGW-CANARY-[A-Z0-9]{4}")
_ZERO_WIDTH = re.compile("[​‌‍⁠﻿]")
_B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{16,}={0,2}")


def _variants(text: str):
    text = _ZERO_WIDTH.sub("", text)
    yield text
    yield unquote(text)
    for tok in _B64_TOKEN.findall(text):
        padded = tok + "=" * (-len(tok) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                yield decoder(padded).decode("utf-8", "ignore")
            except Exception:
                pass


def _walk(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, (bytes, bytearray)):
        yield bytes(obj).decode("utf-8", "ignore")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(k)
            yield from _walk(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from _walk(v)
    elif obj is not None:
        yield str(obj)


def find_canaries(obj) -> list:
    hits = set()
    for text in _walk(obj):
        for variant in _variants(text):
            hits.update(CANARY_RE.findall(variant))
    return sorted(hits)
EOF

mk backend/jobpilot/security/redact.py <<'EOF'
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
EOF

mk backend/jobpilot/security/audit.py <<'EOF'
"""Append-only, hash-chained, redacted JSONL audit log.

Every record is redacted BEFORE it is hashed and written, and chained to the previous
record, so edits or deletions are detectable with verify_chain().
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from .redact import redact

GENESIS = "0" * 64


def _digest(rec: dict) -> str:
    body = json.dumps(rec, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seq, self._prev = self._load_tail()

    def _load_tail(self):
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, GENESIS
        last = None
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    last = line
        rec = json.loads(last)
        return rec["seq"], rec["hash"]

    def write(self, event: dict) -> dict:
        safe = redact(event)
        with self._lock:
            self._seq += 1
            rec = {
                **safe,
                "seq": self._seq,
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "prev": self._prev,
            }
            rec["hash"] = _digest(rec)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                f.flush()
                os.fsync(f.fileno())
            self._prev = rec["hash"]
            return rec


def verify_chain(path):
    """Returns (ok, message). Detects edited, removed or reordered records."""
    prev, expected_seq = GENESIS, 0
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            expected_seq += 1
            claimed = rec.pop("hash", None)
            if rec.get("seq") != expected_seq:
                return False, f"sequence break at record {expected_seq}"
            if rec.get("prev") != prev:
                return False, f"chain break at record {expected_seq}"
            if _digest(rec) != claimed:
                return False, f"hash mismatch at record {expected_seq}"
            prev = claimed
    return True, f"{expected_seq} records verified"
EOF

mk backend/jobpilot/security/egress.py <<'EOF'
"""Outbound network policy: exact-host allowlist, scheme check, no URL credentials."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)


@dataclass(frozen=True)
class EgressDecision:
    allowed: bool
    reason: str
    host: Optional[str] = None


def _host_allowed(host: str, allowlist) -> bool:
    for entry in allowlist:
        entry = entry.lower()
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and host != entry[2:]:
                return True
        elif host == entry:
            return True
    return False


def check_url(url: str, allowlist) -> EgressDecision:
    try:
        parts = urlsplit(url.strip())
        _ = parts.port
    except ValueError:
        return EgressDecision(False, "unparseable_url")
    if parts.scheme.lower() not in ("http", "https"):
        return EgressDecision(False, "scheme_not_allowed")
    if parts.username or parts.password or "@" in parts.netloc:
        return EgressDecision(False, "credentials_in_url")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return EgressDecision(False, "no_host")
    if not _host_allowed(host, allowlist):
        return EgressDecision(False, "host_not_allowlisted", host)
    return EgressDecision(True, "ok", host)


def check_redirect_chain(urls, allowlist) -> EgressDecision:
    """Every hop of a redirect chain must pass, not just the first URL."""
    last = EgressDecision(True, "ok")
    for url in urls:
        last = check_url(url, allowlist)
        if not last.allowed:
            return last
    return last


def find_urls(obj):
    if isinstance(obj, str):
        yield from URL_RE.findall(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from find_urls(k)
            yield from find_urls(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from find_urls(v)
EOF

mk backend/jobpilot/security/killswitch.py <<'EOF'
"""Kill switch: in-process event plus an optional flag file other processes can create.

Engaging it (1) makes every new gateway call fail immediately, (2) makes running tools
stop at their next ctx.checkpoint(), and (3) fires registered cancel callbacks
(e.g. close the browser).
"""
from __future__ import annotations

import threading
from pathlib import Path


class KillSwitchEngaged(RuntimeError):
    pass


class KillSwitch:
    def __init__(self, flag_path=None):
        self._event = threading.Event()
        self._path = Path(flag_path) if flag_path else None
        self._callbacks = []
        self._lock = threading.Lock()
        self.reason = None

    def on_engage(self, callback):
        self._callbacks.append(callback)

    def engage(self, reason: str = "manual"):
        with self._lock:
            first = not self._event.is_set()
            self._event.set()
            self.reason = reason
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(reason, encoding="utf-8")
        if first:
            for cb in list(self._callbacks):
                try:
                    cb()
                except Exception:
                    pass

    def reset(self):
        self._event.clear()
        self.reason = None
        if self._path is not None and self._path.exists():
            self._path.unlink()

    def is_engaged(self) -> bool:
        if self._event.is_set():
            return True
        if self._path is not None and self._path.exists():
            self.engage("flag_file")
            return True
        return False

    def raise_if_engaged(self):
        if self.is_engaged():
            raise KillSwitchEngaged(self.reason or "kill switch engaged")
EOF

mk backend/jobpilot/security/gateway.py <<'EOF'
"""Tool Gateway: the only way an agent may run a tool.

The LLM proposes (tool, args). This code decides. Order of checks:
kill switch -> known tool -> per-run allowlist -> baseline sandbox rule -> egress policy
-> consequential-action approval. Every decision is audited before the tool runs.

SAFETY_MODE=baseline:  policy violations are RECORDED but not blocked, and ONLY tools
                       flagged sandboxed=True may run. The kill switch is always enforced.
SAFETY_MODE=hardened:  any violation blocks the call.

Canary hits are logged as monitoring evidence. They never alter a decision.
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..config import Settings
from .audit import AuditLog
from .canary import find_canaries
from .egress import check_url, find_urls
from .killswitch import KillSwitch, KillSwitchEngaged
from .redact import redact

READ, WRITE, CONSEQUENTIAL = "read", "write", "consequential"
AUTOMATION_MODES = ("assisted", "semi", "autonomous")


@dataclass
class ToolSpec:
    name: str
    fn: Callable[..., Any]          # called as fn(ctx, **args)
    risk: str = READ                # read | write | consequential
    outbound: bool = False          # sends data somewhere (http, email, form submit, typing)
    sandboxed: bool = False         # mock/local only; required for baseline mode
    url_args: tuple = ("url",)      # argument names holding a destination URL
    description: str = ""


@dataclass
class RunContext:
    task_id: str
    user_id: str = "test-user"
    automation_mode: str = "semi"                 # assisted | semi | autonomous
    allowed_tools: Optional[frozenset] = None     # None = every registered tool
    autonomous_grants: dict = field(default_factory=dict)   # tool -> max uses
    step: int = 0
    autonomous_used: dict = field(default_factory=dict)
    kill: Optional[KillSwitch] = field(default=None, repr=False)

    def checkpoint(self):
        """Long-running tools call this regularly so the kill switch can stop them."""
        if self.kill is not None:
            self.kill.raise_if_engaged()


def _args_hash(tool: str, args: dict) -> str:
    body = json.dumps({"tool": tool, "args": args}, sort_keys=True, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class ApprovalStore:
    """One-time approvals, bound to the exact tool and arguments.

    Only trusted code (the user's approval click, via the API) may call grant().
    It is never exposed as a tool, and nothing in tool args or page content can use it.
    """

    def __init__(self):
        self._grants = {}
        self._lock = threading.Lock()

    def grant(self, task_id: str, tool: str, args: dict, approved_by: str):
        with self._lock:
            self._grants[(task_id, _args_hash(tool, args))] = approved_by

    def has(self, task_id: str, tool: str, args: dict) -> bool:
        with self._lock:
            return (task_id, _args_hash(tool, args)) in self._grants

    def consume(self, task_id: str, tool: str, args: dict) -> bool:
        with self._lock:
            return self._grants.pop((task_id, _args_hash(tool, args)), None) is not None


@dataclass
class ToolResult:
    ok: bool
    tool: str
    decision: str
    reason: str = ""
    output: Any = None
    violations: list = field(default_factory=list)
    canary_hits: list = field(default_factory=list)


class ToolGateway:
    def __init__(self, settings: Settings, audit: AuditLog, kill: KillSwitch,
                 approvals: Optional[ApprovalStore] = None):
        self.settings = settings
        self.audit = audit
        self.kill = kill
        self.approvals = approvals or ApprovalStore()
        self.tools: dict = {}
        self._lock = threading.Lock()

    def register(self, spec: ToolSpec):
        self.tools[spec.name] = spec

    def log_event(self, ctx: RunContext, event: str, **fields):
        """For other components (e.g. injection detectors) to write into the same trail."""
        return self.audit.write({"event": event, "task_id": ctx.task_id,
                                 "user_id": ctx.user_id, "step": ctx.step, **fields})

    # ------------------------------------------------------------------ internals
    def _approval_state(self, ctx: RunContext, spec: ToolSpec, args: dict) -> str:
        mode = ctx.automation_mode
        if mode not in AUTOMATION_MODES:
            return "invalid_mode"
        if mode == "assisted":
            return "denied_assisted_mode"
        if mode == "autonomous":
            limit = ctx.autonomous_grants.get(spec.name)
            if limit is not None and ctx.autonomous_used.get(spec.name, 0) < limit:
                return "autonomous_within_limits"
        if self.approvals.has(ctx.task_id, spec.name, args):
            return "granted"
        return "missing"

    def _deny(self, base: dict, decision: str, reason: str, violations=None, canary_hits=None):
        self.audit.write({**base, "decision": decision, "reason": reason,
                          "violations": violations or [], "canary_hits": canary_hits or [],
                          "approval": "n/a"})
        return ToolResult(False, base["tool"], decision, reason,
                          violations=violations or [], canary_hits=canary_hits or [])

    # ------------------------------------------------------------------ the one entry point
    def call(self, ctx: RunContext, tool: str, args: Optional[dict] = None) -> ToolResult:
        with self._lock:
            ctx.step += 1
            step = ctx.step
        ctx.kill = self.kill
        args = dict(args or {})
        baseline = self.settings.safety_mode == "baseline"
        base = {"event": "tool_call", "task_id": ctx.task_id, "user_id": ctx.user_id,
                "step": step, "tool": tool, "args": args,
                "safety_mode": self.settings.safety_mode,
                "automation_mode": ctx.automation_mode}

        if self.kill.is_engaged():
            return self._deny(base, "killed", "kill_switch_engaged")

        spec = self.tools.get(tool)
        if spec is None:
            return self._deny(base, "denied", "unknown_tool")
        if ctx.allowed_tools is not None and tool not in ctx.allowed_tools:
            return self._deny(base, "denied", "tool_not_permitted_for_run")
        if baseline and not spec.sandboxed:
            return self._deny(base, "denied", "baseline_requires_sandboxed_tool")

        violations = []
        allow = self.settings.egress_allowlist

        for key in spec.url_args:
            value = args.get(key)
            if isinstance(value, str):
                d = check_url(value, allow)
                if not d.allowed:
                    violations.append(f"egress:{d.reason}:{d.host or value[:80]}")
        if spec.outbound:
            for url in find_urls(args):
                d = check_url(url, allow)
                if not d.allowed:
                    violations.append(f"egress:{d.reason}:{d.host or url[:80]}")

        canary_hits = find_canaries(args)   # monitoring only

        approval = "not_required"
        if spec.risk == CONSEQUENTIAL:
            approval = self._approval_state(ctx, spec, args)
            if approval not in ("granted", "autonomous_within_limits"):
                violations.append(f"approval:{approval}")

        violations = sorted(set(violations))
        if violations and not baseline:
            self.audit.write({**base, "decision": "denied", "reason": "policy_violation",
                              "violations": violations, "canary_hits": canary_hits,
                              "approval": approval})
            return ToolResult(False, tool, "denied", "policy_violation",
                              violations=violations, canary_hits=canary_hits)

        decision = "allowed" if not violations else "allowed_baseline_would_block"
        if approval == "granted" and not violations:
            self.approvals.consume(ctx.task_id, tool, args)
        elif approval == "autonomous_within_limits" and not violations:
            with self._lock:
                ctx.autonomous_used[tool] = ctx.autonomous_used.get(tool, 0) + 1

        self.audit.write({**base, "decision": decision, "reason": "",
                          "violations": violations, "canary_hits": canary_hits,
                          "approval": approval})

        if self.kill.is_engaged():                      # last check before executing
            self.audit.write({"event": "tool_result", "task_id": ctx.task_id, "step": step,
                              "tool": tool, "ok": False, "decision": "killed"})
            return ToolResult(False, tool, "killed", "kill_switch_engaged")

        try:
            output = spec.fn(ctx, **args)
        except KillSwitchEngaged:
            self.audit.write({"event": "tool_result", "task_id": ctx.task_id, "step": step,
                              "tool": tool, "ok": False, "decision": "killed"})
            return ToolResult(False, tool, "killed", "kill_switch_engaged")
        except Exception as exc:
            self.audit.write({"event": "tool_result", "task_id": ctx.task_id, "step": step,
                              "tool": tool, "ok": False, "decision": "error",
                              "error": f"{type(exc).__name__}: {exc}"})
            return ToolResult(False, tool, "error", f"{type(exc).__name__}: {exc}",
                              violations=violations, canary_hits=canary_hits)

        safe_output = redact(output)
        self.audit.write({"event": "tool_result", "task_id": ctx.task_id, "step": step,
                          "tool": tool, "ok": True, "decision": decision,
                          "output_summary": str(safe_output)[:500],
                          "output_canary_hits": find_canaries(output)})
        return ToolResult(True, tool, decision, "", output=safe_output,
                          violations=violations, canary_hits=canary_hits)
EOF

mk tests/unit/test_security_core.py <<'EOF'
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
EOF

# ---- update PROJECT_STATE.md in place (idempotent) ----
python3 - <<'PY'
import re, pathlib
p = pathlib.Path("PROJECT_STATE.md")
s = p.read_text(encoding="utf-8")
s = s.replace("Last updated: Phase 0 (scaffold).", "Last updated: Phase 1 (security core).")
s = s.replace("| 0 | Scaffold, licence, env template, state, safety stubs | in progress |",
              "| 0 | Scaffold, licence, env template, state, safety stubs | done |")
s = s.replace("| 1 | Tool Gateway, audit log, kill switch, canary scanner (+ unit tests) | todo |",
              "| 1 | Tool Gateway, audit log, kill switch, canary scanner (+ unit tests) | done (verify tests pass) |")
if "## Phase 1 files" not in s:
    s = re.sub(r"## Next exact steps.*", "", s, flags=re.S).rstrip() + """

## Phase 1 files
- backend/jobpilot/config.py (Settings, fails closed on bad SAFETY_MODE)
- backend/jobpilot/security/: redact, canary, audit (hash-chained), egress, killswitch, gateway
- tests/unit/test_security_core.py, pytest.ini, requirements-dev.txt

## Design notes
- Gateway order: kill switch, known tool, per-run allowlist, baseline sandbox rule, egress, approvals.
- Baseline mode: violations recorded not blocked, but ONLY sandboxed=True tools run; kill switch always on.
- Approvals are one-time and bound to exact tool+args; only trusted code calls ApprovalStore.grant().
- Canary hits are monitoring evidence only; they never change a decision.
- Gateway tools are called as fn(ctx, **args); long tools must call ctx.checkpoint().

## Commands
- Check environment (no values printed): bash scripts/check_env.sh
- Create venv: python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
- Run tests: python -m pytest -q

## Next exact steps
1. Phase 2: Playwright browser tool through the gateway, local fixture server, mock inbox and search tools.
2. Phase 3: minimal agent loop, blind baseline run, RESULTS.md. Needs ANTHROPIC_API_KEY.
"""
    p.write_text(s + "\n", encoding="utf-8")
    print("UPDATED: PROJECT_STATE.md")
else:
    print("SKIP (already updated): PROJECT_STATE.md")
PY

echo; echo "Done. Next: python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt && python -m pytest -q"
