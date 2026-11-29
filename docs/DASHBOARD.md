# Dashboard (Phase 7)

`PYTHONPATH=backend python -m jobpilot.dashboard [--provider cloudflare] [--port 8765]`

Starts a local monitor (stdlib, 127.0.0.1) and a workflow run on the sandbox portal. In Codespaces open port 8765
from the Ports tab. The page shows:

- **Live activity**: the hash-chained audit log, newest at the bottom (tool calls, decisions, approvals, findings).
- **Waiting for your approval**: every submit, with the exact form values; Approve or Decline. The run waits.
- **STOP EVERYTHING**: engages the kill switch; browser requests abort at once and nothing further is sent.
- **Listings**: outcome and reason per listing, plus the sandbox ground-truth check when the run ends.

Safety notes: POSTs need a per-process token in a custom header plus a JSON content type, so other web pages cannot
trigger them; the page inserts audit text with textContent only and sets a strict CSP; the agent cannot reach the
dashboard (its browser is limited to the sandbox portal and the broker is not a tool). Approvals expire after 15 min.
Tests: tests/unit/test_dashboard.py (approve/decline and kill driven over HTTP against the real workflow).
