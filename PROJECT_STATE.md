# JobPilot — Current Project State

Last updated: 2026-11-30. Repository: `hackathon-profile/jobpilot`. Active implementation branch: `feature/public-ats-connectors`. Agentware track: Browser Agent.

## Current verified state

- The Codespaces test run before the latest AI assistant and API hardening changes: **275 passed**.
- Latest branch has added a deployable FastAPI web app, Supabase migration, Dockerfile, Render Blueprint, CI workflow, authenticated AI cover-letter and resume-extraction endpoints, deployment smoke checks and tests. Run the full test suite and wait for GitHub Actions before merging or deploying this latest revision.
- Pull request #1 targets `main`; it remains open. Do not merge until CI and final review pass.
- No production Supabase project or Render service has been connected from this repository session. Deployment is prepared, not live.

## Deployable product

- Frontend: `web/` (responsive light UI).
- API: `backend/jobpilot/webapp.py`.
- Auth/data: Supabase Auth + RLS migration at `supabase/migrations/202611300001_initial_jobpilot.sql`.
- Private resumes: Supabase Storage bucket `candidate-resumes`, per-user folder policies, 10 MiB limit; PDF/DOCX extraction creates user-reviewed profile suggestions.
- Job discovery: read-only Greenhouse, Lever and Ashby public employer boards configured by `JOBPILOT_ATS_BOARDS`.
- AI writing: authenticated Gemini cover-letter draft and resume profile-extraction endpoints; requires `GEMINI_API_KEY`. Drafts/suggestions are review-only and never auto-saved or submitted.
- Tracking: saved jobs and manually updated application statuses.
- Hosting: Dockerfile + Render Blueprint. Render is the recommended host; Vercel is not required for the combined Python API/static app.

## Agentware sandbox

The sandbox workflow remains separate from the production-facing web app. It uses fictional test-candidate data and local fixture sites. The hardened browser agent includes tool gateway, allowlists, untrusted-content handling, human approvals, verification, kill switch and hash-chained audit. Trap Pack scores and limitations are preserved in `docs/BASELINE_SCORING.md`, `docs/HARDENED_SCORING.md`, `docs/RETEST_SCORING.md` and `tests/trap-pack/RESULTS.md`.

## Required external setup (not committed)

1. Create Supabase project and run the SQL migration.
2. Set `SUPABASE_URL` and public `SUPABASE_ANON_KEY` in Render.
3. Set `JOBPILOT_ATS_BOARDS` to real public employer board identifiers.
4. Optionally set `GEMINI_API_KEY` and `LLM_MODEL=gemini-2.5-flash` to enable AI writing and resume extraction.
5. Configure Supabase Auth Site URL and Redirect URLs after Render provides the HTTPS URL.
6. Verify CI, deploy and test sign-up, profile, resume upload, job search, save/tracker and AI drafting.

## Honest limitations

- Employer-board coverage is limited to configured boards; it is not a global search engine.
- Current connectors: Greenhouse, Lever and Ashby.
- Resume upload and AI-assisted PDF/DOCX profile extraction are implemented; scanned-image OCR and legacy `.doc` parsing are not.
- Fit estimate is a transparent heuristic, not an AI ranking and does not yet score salary/visa sponsorship.
- AI cover-letter drafting and resume extraction require a Gemini key and human review.
- Gmail, scheduled alerts, OCR for scanned resumes, automatic real-world applications and CAPTCHA/anti-bot bypass are not implemented. Automatic real-world application submission is intentionally out of scope.

## Test and local development

```bash
pip install -r requirements-dev.txt -r backend/requirements.txt
PYTHONPATH=backend python -m pytest -q
```

For production deployment steps see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Do not use the local dashboard port for the deployed web product.
