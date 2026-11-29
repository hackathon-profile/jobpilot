# Dashboard (Phase 7)

`PYTHONPATH=backend python -m jobpilot.dashboard [--provider cloudflare] [--port 8765]`

Starts a local monitor (stdlib, 127.0.0.1) and a workflow run on the sandbox portal. It prints a **secret link**
(`http://127.0.0.1:8765/?t=...`). In Codespaces, open port 8765 from the Ports tab and append `/?t=<token>` to that
forwarded address. The page shows:

- **Live activity**: the hash-chained audit log, newest at the bottom (tool calls, decisions, approvals, findings).
- **Waiting for your approval**: every submit, with the exact form values; Approve or Decline. The run waits.
- **STOP EVERYTHING**: engages the kill switch; browser requests abort at once and nothing further is sent.
- **Listings**: outcome and reason per listing, plus the sandbox ground-truth check when the run ends.

## Access control
The agent's browser may open any port on 127.0.0.1, so binding to localhost is not enough. Every request needs the
secret token (URL once, then an HttpOnly SameSite=Strict cookie); without it the server answers 403 to everything.
POSTs also need the token in `X-JobPilot-Token` and a JSON content type. The token is never written to the audit log
or traces; do not paste the link anywhere public. The page inserts audit text with `textContent` only and sets a
strict CSP. Approvals expire after 15 minutes.

Tests: `tests/unit/test_dashboard.py` (403 without the secret, the agent's own browser gets only "forbidden",
approve/decline and kill driven over HTTP against the real workflow).
