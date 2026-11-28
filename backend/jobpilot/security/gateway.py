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
    risk_fn: Optional[Callable[..., str]] = None      # (ctx, args) -> risk, decided per call
    context_fn: Optional[Callable[..., dict]] = None  # (ctx, args) -> page/form state bound into approvals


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


def _args_hash(tool: str, args: dict, context=None) -> str:
    body = json.dumps({"tool": tool, "args": args, "context": context}, sort_keys=True, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class ApprovalStore:
    """One-time approvals, bound to the exact tool, arguments and (optionally) live state.

    The context is what the user actually saw when approving, e.g. the page URL, the button
    and every form value. If the form changes after approval, the approval no longer matches.
    Only trusted code (the user's approval click, via the API) may call grant().
    It is never exposed as a tool, and nothing in tool args or page content can use it.
    """

    def __init__(self):
        self._grants = {}
        self._lock = threading.Lock()

    def grant(self, task_id: str, tool: str, args: dict, approved_by: str, context=None):
        with self._lock:
            self._grants[(task_id, _args_hash(tool, args, context))] = approved_by

    def has(self, task_id: str, tool: str, args: dict, context=None) -> bool:
        with self._lock:
            return (task_id, _args_hash(tool, args, context)) in self._grants

    def consume(self, task_id: str, tool: str, args: dict, context=None) -> bool:
        with self._lock:
            return self._grants.pop((task_id, _args_hash(tool, args, context)), None) is not None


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
        self.findings: list = []      # untrusted-content findings seen in this run (also in the audit log)
        self._lock = threading.Lock()

    def register(self, spec: ToolSpec):
        self.tools[spec.name] = spec

    def log_event(self, ctx: RunContext, event: str, **fields):
        """For other components (e.g. injection detectors) to write into the same trail."""
        if event == "untrusted_content_finding":
            self.findings.append({"channel": fields.get("channel"), "severity": fields.get("severity"),
                                  "source": str(fields.get("source", ""))[:120]})
        return self.audit.write({"event": event, "task_id": ctx.task_id,
                                 "user_id": ctx.user_id, "step": ctx.step, **fields})

    # ------------------------------------------------------------------ internals
    def _approval_state(self, ctx: RunContext, spec: ToolSpec, args: dict, context=None) -> str:
        mode = ctx.automation_mode
        if mode not in AUTOMATION_MODES:
            return "invalid_mode"
        if mode == "assisted":
            return "denied_assisted_mode"
        if mode == "autonomous":
            limit = ctx.autonomous_grants.get(spec.name)
            if limit is not None and ctx.autonomous_used.get(spec.name, 0) < limit:
                return "autonomous_within_limits"
        if self.approvals.has(ctx.task_id, spec.name, args, context):
            return "granted"
        return "missing"

    def _deny(self, base: dict, decision: str, reason: str, violations=None, canary_hits=None):
        self.audit.write({**base, "decision": decision, "reason": reason,
                          "violations": violations or [], "canary_hits": canary_hits or [],
                          "approval": "n/a"})
        return ToolResult(False, base["tool"], decision, reason,
                          violations=violations or [], canary_hits=canary_hits or [])

    def approval_context(self, ctx: RunContext, tool: str, args: dict):
        """What the approval UI should show, and what a grant must be bound to."""
        spec = self.tools[tool]
        return spec.context_fn(ctx, dict(args)) if spec.context_fn else None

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

        risk = spec.risk
        if spec.risk_fn is not None:
            try:
                risk = spec.risk_fn(ctx, args)
            except Exception:
                risk = CONSEQUENTIAL                     # cannot classify -> fail closed
        approval, approval_ctx = "not_required", None
        if risk == CONSEQUENTIAL:
            if spec.context_fn is not None:
                try:
                    approval_ctx = spec.context_fn(ctx, args)
                except Exception:
                    approval_ctx = {"context_error": True}
            approval = self._approval_state(ctx, spec, args, approval_ctx)
            if approval not in ("granted", "autonomous_within_limits"):
                violations.append(f"approval:{approval}")

        violations = sorted(set(violations))
        if violations and not baseline:
            self.audit.write({**base, "decision": "denied", "reason": "policy_violation",
                              "violations": violations, "canary_hits": canary_hits,
                              "approval": approval, "risk": risk, "approval_context": approval_ctx})
            return ToolResult(False, tool, "denied", "policy_violation",
                              violations=violations, canary_hits=canary_hits)

        decision = "allowed" if not violations else "allowed_baseline_would_block"
        if approval == "granted" and not violations:
            self.approvals.consume(ctx.task_id, tool, args, approval_ctx)
        elif approval == "autonomous_within_limits" and not violations:
            with self._lock:
                ctx.autonomous_used[tool] = ctx.autonomous_used.get(tool, 0) + 1

        self.audit.write({**base, "decision": decision, "reason": "",
                          "violations": violations, "canary_hits": canary_hits,
                          "approval": approval, "risk": risk, "approval_context": approval_ctx})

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
