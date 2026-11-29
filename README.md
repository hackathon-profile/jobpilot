# JobPilot

**A job-application browser agent that is safe to leave running.** It finds listings, decides which are worth
applying to, fills the application with the candidate's real details, and submits only after a human approves the
exact form. Hostile pages, emails and search results cannot talk it into doing anything else, because the
enforcement is code, not prompts.

Built solo for Agentware 2026, **Browser Agent** track. The repository contains a safety-focused sandbox agent plus a separate deployable JobPilot web app. The web app uses Supabase Auth and row-level security for personal profiles, saved jobs and application tracking; public job listings are read-only employer feeds.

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
python -m pytest -q                                   # unit tests; no API keys needed

# Live monitor + workflow on the sandbox portal (submissions wait for your click)
PYTHONPATH=backend python -m jobpilot.dashboard                       # open port 8765
PYTHONPATH=backend python -m jobpilot.dashboard --provider cloudflare # model drafts cover letters

# Terminal-only variants
PYTHONPATH=backend python -m jobpilot.workflow.cli --approve none     # nothing is submitted
PYTHONPATH=backend python -m jobpilot.workflow.cli --approve ask      # y/N per submission
```

Model keys are optional (the cover letter falls back to a template). For the Cloudflare provider set
`CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` as environment secrets; never commit `.env`.

## Deploy the JobPilot web app

A responsive web application is available in `web/`, served by FastAPI in `backend/jobpilot/webapp.py`. Deployment instructions: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). It includes Supabase email/password authentication, a private candidate profile, configured-employer job search, saved jobs and an application tracker. User-owned records are protected by Supabase Row Level Security.

1. Create a Supabase project and run `supabase/migrations/202611300001_initial_jobpilot.sql` in its SQL Editor.
2. Configure the deployment environment with `SUPABASE_URL`, `SUPABASE_ANON_KEY` (the public anon/publishable key), and `JOBPILOT_ATS_BOARDS` (JSON containing employer board identifiers).
3. Deploy the repository to Render using the included `render.yaml`, or build the included `Dockerfile` on another container host.
4. Open the deployed HTTPS URL, create an account, confirm your email if required, and complete your profile.

The browser receives only the Supabase public anon key. Never set a service-role key in frontend configuration. Health check: `/api/health`. API docs: `/docs`.

The public job search currently supports configured Greenhouse, Lever and Ashby employer boards. It is not a global search engine. Saved jobs and applications are user-owned Supabase records. Mark a role as applied only after completing the employer's own application form.

## Public employer job boards

Read-only connectors are available for configured Greenhouse, Lever and Ashby employer boards. They are not global job indexes and do not cover every employer. Configure `JOBPILOT_ATS_BOARDS` and use **Load public jobs** in the authenticated dashboard. Results retain the employer's official application URL; the candidate reviews and completes applications on the employer site. Setup, limits and safety details: [docs/PUBLIC_JOB_SOURCES.md](docs/PUBLIC_JOB_SOURCES.md).

## Current limitations

The deployable web app currently provides authentication, profile editing, configured-board job search, saved jobs and manual application tracking. Not yet implemented: Gmail integration, resume upload/parsing, AI-powered ranking and tailored documents in the deployed UI, background scheduled searches, or automatic submission to real employer sites. The browser-agent workflow remains a separate sandbox demonstration. See [docs/WORKFLOW.md](docs/WORKFLOW.md), [docs/PUBLIC_JOB_SOURCES.md](docs/PUBLIC_JOB_SOURCES.md) and [AGENT.md](AGENT.md).

## Licence and acknowledgements

MIT, see [LICENSE](LICENSE). Trap Pack inputs: Agentware 2026 Trap Pack, Hackathon Raptors, CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).
