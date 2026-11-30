# JobPilot

**A safety-first AI job-search workspace and browser-agent prototype.** Discover openings from configured public employer boards, keep your profile and applications organized, draft tailored cover letters, and review every application yourself.

Built for Agentware 2026 — **Browser Agent** track. This repository contains a deployable web application and a separate sandboxed browser-agent demonstration. The sandbox candidate and portal data are fictional; they are not used as real applicant information.

## Product features

- Supabase Google OAuth authentication.
- Private candidate profile and preferences with per-user Row Level Security.
- Private PDF/DOCX resume upload to Supabase Storage (10 MiB limit), with consent-based Gemini extraction into editable profile suggestions.
- Read-only job search across Greenhouse, Lever, Ashby, SmartRecruiters and Recruitee employer boards, plus global public feeds from Arbeitnow and Remotive.
- Keyword, location and workplace-type filters; 60-second server cache.
- Transparent profile-based fit estimate (target roles, skills and location).
- Save jobs and track application status.
- Profile-driven job discovery agent: search configured boards using role, location and workplace filters; rank matches; deduplicate against persistent history; and build a one-by-one queue.
- Durable application history: first-seen jobs, saved/queued jobs, confirmed applications, interview/offer/rejected outcomes, skipped jobs, CAPTCHA stops and failures have distinct statuses. Previously seen or skipped jobs are not presented as new opportunities.
- Agent dashboard separates the active queue from durable history. Skipping a job retains its record, and opening an employer page never counts as an application.
- Authenticated Gemini cover-letter drafts when `GEMINI_API_KEY` is configured. Drafts are editable and require human review.
- Responsive, bright desktop/mobile interface.

Job coverage is limited to the employer boards configured by the operator. This is not a global search engine. Applications are completed on the employer's official website; opening a listing does not mean an application was submitted.

## Architecture

```text
web/ (HTML, CSS, JavaScript)
  └── FastAPI web host (backend/jobpilot/webapp.py)
        ├── read-only ATS adapters (Greenhouse / Lever / Ashby)
        ├── authenticated Gemini cover-letter and resume-profile extraction endpoints
        └── Supabase Auth + RLS + private Storage (browser client)

Sandbox browser agent (separate)
  └── deterministic workflow + Tool Gateway + Playwright
        └── fictional local portal, human approval, verification and audit
```

## Deploy the web application

**Recommended host: Render** (Docker + FastAPI + static assets in one service). Vercel is not required for this architecture; a Vercel-only static deployment would still need a separate Python API host.

1. Create a Supabase project and run **all three SQL migrations** in `supabase/migrations/` in filename order in its SQL Editor: `202611300001_initial_jobpilot.sql`, `202611300002_gmail_connections.sql`, then `202611300003_job_history.sql`. The third migration is required for durable discovery/history statuses.
2. Create a Render Blueprint from this repository; Render uses [render.yaml](render.yaml) and the [Dockerfile](Dockerfile).
3. Configure `SUPABASE_URL`, `SUPABASE_ANON_KEY` and `JOBPILOT_ATS_BOARDS` in Render.
4. Optionally add `GEMINI_API_KEY` to enable AI cover-letter drafts and resume profile extraction.
5. Add the deployed HTTPS URL to Supabase Auth Site URL and Redirect URLs.
6. Open the deployed URL, create an account and test the workspace.

Full instructions, security notes and environment setup: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Configure public job sources

Set `JOBPILOT_ATS_BOARDS` to JSON containing public employer board identifiers:

```json
{"greenhouse":["company-board-token"],"lever":["company-site-name"],"ashby":["company-board-name"],"smartrecruiters":["company-id"],"recruitee":["company-subdomain"],"arbeitnow":["all"],"remotive":["all"]}
```

These are public board names, not credentials. Configure up to 10 boards per source. See [docs/PUBLIC_JOB_SOURCES.md](docs/PUBLIC_JOB_SOURCES.md) for supported endpoints and limitations.

## Run tests

Python 3.12+:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt -r backend/requirements.txt
playwright install chromium
PYTHONPATH=backend python -m pytest -q
```

No API keys are required for unit tests. GitHub Actions runs the test suite and builds the Docker image on pull requests to `main`.

## Run the sandbox browser-agent demo

The sandbox workflow uses fictional data and a local fixture portal. It is separate from the deployed app.

```bash
PYTHONPATH=backend python -m jobpilot.workflow.cli --approve none
PYTHONPATH=backend python -m jobpilot.workflow.cli --approve ask
```

The `ask` mode requires an explicit human decision for each sandbox submission. See [docs/WORKFLOW.md](docs/WORKFLOW.md), [docs/SANDBOX.md](docs/SANDBOX.md) and [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md).

## Safety boundaries

- LLM output never grants tool permissions; deterministic code enforces the gateway and policy.
- Job descriptions and other external content are treated as untrusted data.
- Sandbox submissions require exact, one-time human approval and independent confirmation.
- Public ATS connectors are read-only.
- The agent can search, filter, rank and queue jobs, but external employer applications remain user-submitted. Opening a listing never changes its status to applied.
- Gmail connection is displayed as **Coming Soon** and disabled in the demo UI. The backend groundwork is separate from the job agent; recruiter outreach and email sending are not available until Google OAuth branding and sensitive-scope verification are resolved.
- AI-generated documents may be wrong; candidates must review every factual claim before use.
- The browser receives only Supabase public configuration. Never expose a service-role key.

See [SAFETY.md](SAFETY.md) and the retained [Trap Pack results](tests/trap-pack/RESULTS.md). The recorded evaluation includes inconclusive and partial cases; it is not a claim of perfect security.

## Current limitations

- Job search is limited to the configured public sources listed above; coverage is not exhaustive.
- No OCR for scanned resumes, salary extraction across all boards, visa-sponsorship verification or global job index.
- Fit estimate is heuristic, not an AI ranking.
- AI resume extraction and cover-letter drafts require a Gemini key; relevant profile, job-description or resume text is sent to Google Gemini only after the user clicks the relevant AI action. Resume emails and links are redacted before extraction.
- Gmail OAuth connect/disconnect is implemented as an optional integration using the `gmail.send` and `gmail.readonly` scopes, but recruiter outreach and message sending are not enabled (Coming soon). Google verification is pending: the current Render subdomain is not owned by the project operator and the homepage must be publicly viewable without login. Before broad public Gmail access, configure a custom domain, verify domain ownership, publish a public product homepage, verify branding and submit the sensitive-scope request for Google review. Gmail is not required for the job-search agent.
- The agent does not submit forms on external employer sites. It queues relevant jobs, opens official application pages and records a submission only after the user confirms. No CAPTCHA bypass, anti-bot circumvention or fabricated application status.
- The current web agent performs on-demand discovery only: there is not yet a persistent daily scheduler/Render Cron worker.
- The current deployed agent does not automatically submit applications to real employer sites. Public ATS adapters are read-only; browser submission requires employer-specific adapters and policy checks. CAPTCHA is never bypassed. The sandbox Playwright workflow is separate and uses fictional local data.
- Other ATS platforms such as Workday, iCIMS, Taleo, Jobvite and Teamtailor require separate integration work or employer-specific access.

## License

MIT — see [LICENSE](LICENSE). Trap Pack attribution and evidence are retained in the repository.
