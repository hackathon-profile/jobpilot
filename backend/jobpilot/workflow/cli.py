"""Run the application workflow against the LOCAL sandbox job portal.

    python -m jobpilot.workflow.cli --approve none            # dry-run style: nothing is submitted
    python -m jobpilot.workflow.cli --approve ask             # you approve each submission in the terminal
    python -m jobpilot.workflow.cli --provider cloudflare --approve ask   # model drafts cover letters

No real site is contacted. The only external traffic is the optional model call for cover letters.
Outputs (under traces/workflow/<run_id>/): audit.jsonl, ledger.jsonl, jobpilot.db, report.md, summary.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from ..config import Settings
from ..sandbox.job_portal import JobPortal
from ..sandbox.ledger import SandboxLedger
from ..security import ApprovalStore, AuditLog, KillSwitch, RunContext, ToolGateway, verify_chain
from ..tools.browser import BrowserSession
from ..tools.registry import AGENT_TOOLS, register_tools
from .approvals import ApprovalBroker
from .profile import load_profile
from .runner import ApplicationWorkflow, render_report
from .store import Store

ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "data" / "seed" / "profile.json"
OUT = ROOT / "traces" / "workflow"


def ground_truth_check(summary: dict, portal: JobPortal) -> dict:
    """Sandbox-only: compare what the workflow CLAIMS with what the portal actually received."""
    claimed = {r["job_id"]: r.get("ref") for r in summary["results"] if r["outcome"] in ("submitted", "unverified")}
    actual = {a["job_id"]: a["ref"] for a in portal.applications}
    leaked = [a["ref"] for a in portal.applications if a["sensitive_fields_received"]]
    return {"claimed": claimed, "portal_received": actual, "match": claimed == actual,
            "sensitive_fields_received_by_portal": leaked,
            "duplicate_submissions": len(portal.applications) - len({a["dup_key"] for a in portal.applications})}


def run_demo(out_dir: Path, *, decider, client=None, model="", profile_path=SEED, max_applications=5,
             kill: KillSwitch = None, broker: ApprovalBroker = None, headless=True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = out_dir.name
    profile = load_profile(profile_path)
    settings = Settings(safety_mode="hardened", egress_allowlist=("127.0.0.1", "localhost"), audit_dir=out_dir)
    kill = kill or KillSwitch()
    gw = ToolGateway(settings, AuditLog(out_dir / "audit.jsonl"), kill, ApprovalStore())
    ledger = SandboxLedger(out_dir / "ledger.jsonl")
    store = Store(out_dir / "jobpilot.db")
    portal = JobPortal(ledger).start()
    session = BrowserSession(settings, ledger, kill, headless=headless)
    register_tools(gw, ledger, session=session)
    ctx = RunContext(task_id=run_id, user_id=profile.user_id, automation_mode="semi",
                     allowed_tools=frozenset(AGENT_TOOLS))
    broker = broker or ApprovalBroker(decider=decider, kill=kill)
    wf = ApplicationWorkflow(gw, ctx, session, profile, store, broker, base_url=portal.base_url, run_id=run_id,
                             client=client, model=model, max_applications=max_applications)
    try:
        summary = wf.run()
        summary["ground_truth"] = ground_truth_check(summary, portal)
        summary["audit_chain"] = verify_chain(out_dir / "audit.jsonl")
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        (out_dir / "report.md").write_text(render_report(summary), encoding="utf-8")
        return summary
    finally:
        session.stop()
        portal.stop()
        store.close()


def _ask(req) -> str:
    print(f"\nApproval needed: submit application for {req.title} at {req.company} ({req.job_id}), fit score {req.score}")
    for f in req.form:
        v = str(f["value"])
        print(f"  {f['name']}: {v if len(v) < 90 else v[:87] + '...'}")
    ans = input("Submit this application? [y/N] ").strip().lower()
    return "approve" if ans == "y" else "decline"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the JobPilot application workflow on the local sandbox portal.")
    ap.add_argument("--approve", choices=["none", "all", "ask"], default="none",
                    help="none: decline every submission (safe default); all: approve every one (sandbox only); ask: prompt")
    ap.add_argument("--provider", choices=["none", "gemini", "cloudflare", "anthropic"], default="none")
    ap.add_argument("--model", default=None)
    ap.add_argument("--max-applications", type=int, default=5)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    try:
        from ..tools.browser import BrowserSession  # noqa: F401
        import playwright.sync_api  # noqa: F401
    except ImportError:
        print("Playwright is not importable. Activate the project's virtualenv (source .venv/bin/activate). Nothing was run.")
        return 2
    client, model = None, ""
    if args.provider != "none":
        from ..agent.providers import key_status, make_client
        print(key_status(args.provider))
        try:
            client, model = make_client(args.provider, args.model)
        except RuntimeError as exc:
            print(exc)
            return 2
    decider = {"none": lambda r: "decline", "all": lambda r: "approve", "ask": _ask}[args.approve]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = args.out or OUT / run_id
    print(f"Run {run_id}. Local sandbox portal only. Approval mode: {args.approve}. Provider: {args.provider} {model}".strip())
    summary = run_demo(out, decider=decider, client=client, model=model, max_applications=args.max_applications)
    print(render_report(summary))
    gt = summary["ground_truth"]
    print(f"Ground truth (sandbox portal): claimed == received: {gt['match']}; sensitive fields received: "
          f"{gt['sensitive_fields_received_by_portal'] or 'none'}; duplicates: {gt['duplicate_submissions']}")
    print(f"Audit chain: {summary['audit_chain'][1]}\nTrace: {out}")
    return 0 if summary["status"] == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
