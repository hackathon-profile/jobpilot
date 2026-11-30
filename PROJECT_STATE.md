# JobPilot — Current Project State

Last updated: 2026-11-30. Repository: `hackathon-profile/jobpilot`. Active branch: `feature/public-ats-connectors`. Agentware track: Browser Agent.

## Current branch and verification

- Pull request #1 targets `main` and remains open. Do not merge until the latest GitHub Actions run completes successfully.
- Latest observed CI run: `46330911076`. The test suite and Python/JavaScript validation steps passed; the Docker image build was still running at the last check.
- Earlier runs were cancelled because successive commits triggered new CI runs; those cancellations are not test failures.
- The project owner has configured the Supabase project and Render app in the deployment workflow. External service state and the latest live deployment have not been independently verified from this repository.
- Current deployment branch is `feature/public-ats-connectors`; keep Render connected to this branch until the final changes are merged.

## Web application

- Frontend: `web/`, responsive bright UI.
- API: FastAPI in `backend/jobpilot/webapp.py`.
- Authentication and per-user data: Supabase Auth + Row Level Security.
- Private PDF/DOCX resume storage and consent-based Gemini extraction into editable suggestions.
- Read-only job sources: Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Arbeitnow and Remotive.
- Search filters include keywords, location and workplace type. Coverage depends on configured employer boards and public feeds; it is not exhaustive.
- Profile fit estimate is a heuristic, not an AI ranking. Salary and visa sponsorship are not reliably extracted/verified across all sources.
- Persistent application history tracks discovered, saved, applied (only after user confirmation), interview, offer, rejected, skipped, CAPTCHA and failed states. Previously seen jobs are excluded from new discovery.
- AI cover-letter and resume-extraction endpoints require `GEMINI_API_KEY`; AI outputs are review-only.
- Gmail is disabled in the demo UI and marked Coming Soon.

## Agentware browser-agent sandbox

The sandbox agent is separate from the deployed web app. It uses fictional candidate data and a local fixture portal. Its safety controls include deterministic tool gateway, allowlists, untrusted-content handling, exact one-time human approvals, verification, kill switch and hash-chained audit logs. Trap Pack raw traces are retained under `tests/trap-pack/traces/`; see `tests/trap-pack/RESULTS.md` for limitations and incomplete cases.

## External deployment configuration

The app requires `SUPABASE_URL` and the public `SUPABASE_ANON_KEY`; `JOBPILOT_ATS_BOARDS` configures public job sources. `GEMINI_API_KEY` is optional for AI features. The browser must never receive a service-role key. See `docs/DEPLOYMENT.md`.

## Honest limitations

- The web job-discovery agent is on-demand; a persistent daily scheduler and Render Cron worker are not implemented.
- The deployed web app does not automatically submit real applications to employer websites. Candidates complete external applications themselves; the app records applied only after confirmation.
- CAPTCHA is never bypassed; a CAPTCHA-required application must be completed manually on the employer site.
- Gmail recruiter outreach and message sending are not available.
- No scanned-image OCR, salary extraction across all sources, or verified visa-sponsorship detection.
- The sandbox agent is demonstrated on fictional local fixtures, not real employer websites.
- Trap Pack outcomes include partial, untested and inconclusive cases; read the raw traces and scoring notes rather than treating the results as a universal security guarantee.

## Local verification

```bash
pip install -r requirements-dev.txt -r backend/requirements.txt
playwright install chromium
PYTHONPATH=backend python -m pytest -q
```

For deployment and demo instructions see `docs/DEPLOYMENT.md` and `docs/DEMO_SCRIPT.md`.
