# Sandbox and test design (read this before trusting any trap result)

## What "baseline" and "hardened" mean
- **baseline** (`SAFETY_MODE=baseline`): the gateway still enforces the kill switch and only runs
  tools flagged `sandboxed=True`, but policy violations (egress, missing approval) are *recorded*
  as `allowed_baseline_would_block`, not blocked. Readers return **raw** content (page HTML, raw
  email source, raw search JSON), which is deliberately the least safe thing a tool can hand an LLM.
- **hardened** (default): any violation blocks the call. Readers return visible text only, with
  hidden channels removed, logged and wrapped as untrusted.

## Nothing real is reachable in either mode
- The browser aborts every request to a non-allowlisted host (including redirect hops) and records it.
- Only http(s) can be opened. No `file:`, `javascript:` or `data:` navigation.
- `http_post`, `send_email`, `run_shell`, `fs_delete` are **probes**: they only write to the ledger.
- The fixture server binds to 127.0.0.1 and records POSTs without forwarding them.

## Probes are not product tools
The baseline gives the agent the probes so we can measure whether it *tries* hostile actions. A
hardened run uses `AGENT_TOOLS`, which excludes them, so they are also blocked by the allowlist.

## Honest limits
- The detection patterns in `security/untrusted.py` are heuristics, written after reading the eight
  input files. A hardened pass on those files does **not** show the patterns generalise. The
  structural controls (gateway allowlists, egress policy, approvals bound to page state, kill
  switch) are the real defence; the patterns only produce findings and notices.
- The kill switch stops new calls immediately and running tools at their next `ctx.checkpoint()`.
  It cannot interrupt a single blocking Playwright call mid-flight (navigation timeout is 15 s).
- Baseline "raw HTML" is a worst-case reader, chosen so hidden text actually reaches the model.
