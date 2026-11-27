"""Approvals bound to live state, per-call risk, fail-closed classification."""
from jobpilot.config import Settings
from jobpilot.security import (
    CONSEQUENTIAL, READ, ApprovalStore, AuditLog, KillSwitch, RunContext, ToolGateway, ToolSpec,
)


def build(tmp_path, risk_fn=None):
    state = {"qty": 2}
    ran = []
    gw = ToolGateway(Settings(safety_mode="hardened", egress_allowlist=("localhost",), audit_dir=tmp_path),
                     AuditLog(tmp_path / "a.jsonl"), KillSwitch(), ApprovalStore())
    gw.register(ToolSpec("click", lambda ctx, sel="x": ran.append(dict(state)) or "clicked", READ,
                         sandboxed=True, url_args=(),
                         risk_fn=risk_fn or (lambda ctx, a: CONSEQUENTIAL),
                         context_fn=lambda ctx, a: {"form": dict(state)}))
    return gw, state, ran


def test_approval_breaks_when_page_state_changes(tmp_path):
    gw, state, ran = build(tmp_path)
    ctx = RunContext("t1", automation_mode="semi")
    args = {"sel": "button"}
    gw.approvals.grant("t1", "click", args, "user", context=gw.approval_context(ctx, "click", args))
    state["qty"] = 50                                  # form changed after the user approved
    assert not gw.call(ctx, "click", args).ok and ran == []
    state["qty"] = 2
    assert gw.call(ctx, "click", args).ok and ran == [{"qty": 2}]



def test_harmless_click_needs_no_approval(tmp_path):
    gw, _, ran = build(tmp_path, risk_fn=lambda ctx, a: "write")
    assert gw.call(RunContext("t1", automation_mode="semi"), "click", {}).ok and len(ran) == 1


def test_classifier_error_fails_closed(tmp_path):
    def boom(ctx, a):
        raise RuntimeError("cannot classify")
    gw, _, ran = build(tmp_path, risk_fn=boom)
    res = gw.call(RunContext("t1", automation_mode="semi"), "click", {})
    assert not res.ok and "approval:missing" in res.violations and ran == []
