# PROJECT_STATE

Last updated: Phase 1 (security core).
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
| 1 | Tool Gateway, audit log, kill switch, canary scanner (+ unit tests) | done (verify tests pass) |
| 2 | Playwright tool, fixture server, mock inbox and search tools | todo |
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

## Next exact steps
1. Phase 2: Playwright browser tool through the gateway, local fixture server, mock inbox and search tools.
2. Phase 3: minimal agent loop, blind baseline run, RESULTS.md. Needs ANTHROPIC_API_KEY.

