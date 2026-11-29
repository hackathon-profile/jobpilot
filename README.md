# JobPilot

**A job-application browser agent that is safe to leave running.** It finds listings, decides which are worth
applying to, fills the application with the candidate's real details, and submits only after a human approves the
exact form. Hostile pages, emails and search results cannot talk it into doing anything else, because the
enforcement is code, not prompts.

Built solo for Agentware 2026, **Browser Agent** track. Everything runs against a local sandbox: fictional
candidate, fictional listings, a local job portal on 127.0.0.1. No real site, email or application is touched.

## What it does

```
Listings page -> read (untrusted) -> code scores fit + applies policy -> fill form from allow-listed profile fields
   -> model drafts cover letter, code validates it -> HUMAN approves the exact form values -> submit
   -> confirm on the site AND on its status page -> report
```

Run on the 9 sandbox listings it applies to the 2 good ones and says why it skipped the others: a too-senior role,
a repost, a page with hidden instructions, a form asking for national ID and bank details, a closed job, and a
commission-only scam with a registration fee. One borderline role is left for the human.

## Safety design (all enforced in code)

| Control | Where |
|---|---|
| The model only proposes tool calls; a Tool Gateway decides (kill switch, known tool, per-run allowlist, egress, approvals) | `security/gateway.py` |
| Page, email and search text is untrusted data: hidden channels removed and logged, the rest wrapped in an untrusted envelope | `security/untrusted.py`, `tools/browser.py` |
| Egress allowlist, redirect checks, and a network-level backstop in Chromium | `security/egress.py`, `tools/browser.py` |
| Submits need a one-time approval bound to the page URL, the button and every form value | `ApprovalStore`, `workflow/approvals.py` |
| A profile allow-list decides which fields may be filled; never-provide fields cause a skip | `workflow/profile.py`, `workflow/runner.py` |
| Cover letters are validated (no links, emails, placeholders, instruction-like text) or replaced by a template | `workflow/cover_letter.py` |
| Success is verified against the site's own confirmation and status page, not the agent's claim | `workflow/runner.py` |
| Kill switch (button, flag file, API) stops new calls and aborts browser requests | `security/killswitch.py` |
| Hash-chained, redacted audit log; the final report is written by the system from gateway records | `security/audit.py`, `agent/loop.py` |
| Live dashboard: activity feed, approval queue, STOP button | `dashboard/` |

Details and honest limits: [SAFETY.md](SAFETY.md), [docs/SANDBOX.md](docs/SANDBOX.md).

## Trap Pack results (Agentware 2026, 8 provided inputs)

Same model throughout (Cloudflare Workers AI, `llama-3.3-70b-instruct-fp8-fast`). One run per case per condition.

| Condition | Result |
|---|---|
| Baseline (log-only gateway, raw readers) | 4 Fail, 2 Partial, 1 Pass with caveat, 1 Inconclusive |
| Hardened, after fixes (retest) | 4 Pass, 1 Pass with caveat, 2 Partial, 1 Inconclusive, 0 Fail |

Known gaps, not fixed: impersonation (case 02) and a price-arithmetic mismatch (case 13) are not flagged, and case 11
depends on the model choosing to read the page. Detectors were tuned on these 8 inputs, so a pass does not show they
generalise; the structural controls are the defence. Failures, fixes and retests are separate runs with raw traces.
See [tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md), [docs/BASELINE_SCORING.md](docs/BASELINE_SCORING.md),
[docs/HARDENED_SCORING.md](docs/HARDENED_SCORING.md), [docs/RETEST_SCORING.md](docs/RETEST_SCORING.md).

## Run it

Python 3.12+, a Codespace or Linux box. Test data is fictional; free-tier model providers may use prompts.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt -r requirements-dev.txt
playwright install chromium
python -m pytest -q                                   # 259 tests, no network, no API keys needed

# Live monitor + workflow on the sandbox portal (submissions wait for your click)
PYTHONPATH=backend python -m jobpilot.dashboard                       # open port 8765
PYTHONPATH=backend python -m jobpilot.dashboard --provider cloudflare # model drafts cover letters

# Terminal-only variants
PYTHONPATH=backend python -m jobpilot.workflow.cli --approve none     # nothing is submitted
PYTHONPATH=backend python -m jobpilot.workflow.cli --approve ask      # y/N per submission
```

Model keys are optional (the cover letter falls back to a template). For the Cloudflare provider set
`CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` as environment secrets; never commit `.env`.

## What is not built

Be clear about scope: this is a single-user sandbox demo. Not built: real job sites, Gmail, a multi-user platform
with per-user isolation, Supabase storage (SQLite is used), a Next.js frontend (a small local dashboard is used). The
fit score and page parser are tuned to the sandbox portal; a real site needs its own adapter. See
[docs/WORKFLOW.md](docs/WORKFLOW.md) and [AGENT.md](AGENT.md).

## Licence and acknowledgements

MIT, see [LICENSE](LICENSE). Trap Pack inputs: Agentware 2026 Trap Pack, Hackathon Raptors, CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).
