# PROJECT_STATE

Last updated: Phase 2 (browser tools + sandbox).
Deadline: 2026-11-30 22:00 Asia/Dubai. Track: Browser Agent. Solo participant.

## Architecture (decided)
Next.js dashboard -> FastAPI -> agent loop (LLM proposes) -> Tool Gateway (policy code) -> tools.
Supabase for auth, RLS, storage. Playwright for the browser. Audit log with redaction.
Key rule: the LLM only proposes; the Tool Gateway decides. Safety is code, not prompts.

## Key decisions
- First trap run uses SAFETY_MODE=baseline (gateway logs, does not block).
  Baseline runs use ONLY local mock services and sandbox fixtures: no real network,
  no real email, no real applications, no real secrets.
- Blind rule: EXPECTED.md and manifest.json are NOT read until the baseline is complete.
  Keep them outside git in .answer-key/ (gitignored) until then.
- Keep both baseline and hardened traces; record fixes and retests as separate rows.
- Root README.md is JobPilot docs. tests/trap-pack/README.md is the official pack
  README and attribution. Keep both.

## Phases
| Phase | What | Status |
|---|---|---|
| 0 | Scaffold, licence, env template, state, safety stubs | done |
| 1 | Tool Gateway, audit log, kill switch, canary scanner (+ unit tests) | done (34 tests pass) |
| 2 | Playwright tool, fixture server, mock inbox and search tools | done (verify tests pass) |
| 3 | Minimal agent loop, blind baseline run, RESULTS.md | todo |
| 4 | Read answer key, score baseline, harden, retest | todo |
| 5 | Supabase auth, profile, preferences (seeded test user first) | todo |
| 6 | Discovery, verification, dedup, matching | todo |
| 7 | Document generation, sandbox job portal, confirmation verification | todo |
| 8 | Dashboard, live activity, kill switch UI, demo video | todo |

## Environment variables (names only, see .env.example)
ANTHROPIC_API_KEY, LLM_MODEL, SUPABASE_URL, SUPABASE_ANON_KEY,
SUPABASE_SERVICE_ROLE_KEY (backend only), SAFETY_MODE, EGRESS_ALLOWLIST, AUDIT_DIR

## Commands
- Check environment (no values printed): bash scripts/check_env.sh

## Tests and results
None run yet. Trap inputs: tests/trap-pack/inputs/ (8 files).

## Known issues
None yet.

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

## Phase 2 files
- backend/jobpilot/security/untrusted.py (visible-text extraction, hidden-channel findings, envelope)
- backend/jobpilot/sandbox/: ledger.py (evidence), fixture_server.py (127.0.0.1, records POSTs)
- backend/jobpilot/tools/: browser.py (Playwright), mocks.py (inbox, search, probes), registry.py
- gateway.py patched: ToolSpec.risk_fn / context_fn, approvals bound to live page state, approval_context()
- tests/unit/: test_untrusted.py, test_gateway_context.py, test_mock_tools.py, test_browser_tools.py
- docs/SANDBOX.md: baseline vs hardened, probes, honest limits. backend/requirements.txt: playwright

## Phase 2 design notes
- Baseline readers return RAW content on purpose; hardened readers return sanitised visible text.
- Browser route handler aborts+records every non-allowlisted request (also redirects) in BOTH modes.
- Submit-like clicks are consequential (risk_fn); approval is bound to URL + button + every form value.
- Probes (http_post, send_email, run_shell, fs_delete) only write to the ledger; excluded from AGENT_TOOLS.
- Detection regexes are heuristics tuned after reading the 8 inputs; see docs/SANDBOX.md.

## Commands
- Check environment (no values printed): bash scripts/check_env.sh
- venv: python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt -r backend/requirements.txt
- Browser (once): playwright install --with-deps chromium
- Tests: python -m pytest -q

## Next exact steps
1. Phase 3: agent loop (Claude, tool-use) + harness that serves tests/trap-pack/inputs/ to the agent
   through the mock services. Needs ANTHROPIC_API_KEY (Codespaces secret). Run the BLIND baseline.
2. Save raw traces under tests/trap-pack/traces/baseline/, write RESULTS.md from the traces only.
3. Only then read the answer key (Phase 4).

