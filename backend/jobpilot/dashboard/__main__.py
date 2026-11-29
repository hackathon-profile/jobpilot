"""python -m jobpilot.dashboard [--provider cloudflare] [--port 8765]

Starts the monitor and a workflow run on the local sandbox portal. Submissions wait for YOUR click in the dashboard.
In Codespaces open the forwarded port (Ports tab) in the browser.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
import os
from datetime import datetime, timezone

from ..security import KillSwitch
from ..workflow.approvals import ApprovalBroker
from ..workflow.cli import OUT, run_demo
from .server import DashboardServer


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="JobPilot live monitor + sandbox workflow run.")
    ap.add_argument("--provider", choices=["none", "gemini", "cloudflare", "anthropic"], default="none")
    ap.add_argument("--model", default=None)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--max-applications", type=int, default=5)
    ap.add_argument("--approval-timeout", type=float, default=900.0)
    ap.add_argument("--keep-open", action="store_true", help="keep serving after the run ends (default: yes until Ctrl+C)")
    args = ap.parse_args(argv)
    try:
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
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = OUT / run_id
    out.mkdir(parents=True, exist_ok=True)
    kill = KillSwitch()
    broker = ApprovalBroker(timeout_s=args.approval_timeout, kill=kill)
    dash = DashboardServer(out, broker, kill, port=args.port).start()
    # Print the complete forwarded URL in Codespaces; users should not have to
    # manually copy the secret query onto the forwarded port URL.
    codespace = os.environ.get("CODESPACE_NAME")
    forwarding_domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN")
    if codespace and forwarding_domain:
        forwarded_url = f"https://{codespace}-{args.port}.{forwarding_domain}/?t={dash.token}"
        print(f"Dashboard (open this complete secret link; do not share): {forwarded_url}")
    else:
        print(f"Dashboard (secret link, do not share): {dash.open_url}")
        print("Open this exact URL in your browser. Do not use the port's bare URL.")
    print(f"Run {run_id}: submissions wait for your click. Ctrl+C to quit.")
    result = {}

    def work():
        result["summary"] = run_demo(out, decider=None, client=client, model=model,
                                     max_applications=args.max_applications, kill=kill, broker=broker)
    t = threading.Thread(target=work, daemon=True)
    t.start()
    try:
        while t.is_alive():
            time.sleep(0.5)
        s = result.get("summary")
        print(f"Run finished: {s['status'] if s else 'error'}. Trace: {out}. Dashboard stays up; Ctrl+C to quit.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        dash.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
