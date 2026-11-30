# Production deployment

JobPilot is packaged as a **FastAPI + static frontend Docker service**. Render is the recommended first host because the API, static files and Python ATS adapters run together in one service. Vercel is not required for this architecture; deploying only the static frontend there would still need a separate Python API host.

## Services and secrets

Create a Supabase project, then:

1. Open **SQL Editor** and run all migrations in filename order: `202611300001_initial_jobpilot.sql`, `202611300002_gmail_connections.sql`, and `202611300003_job_history.sql`. The first creates user data and private resume storage, the second creates private Gmail connection storage, and the third enables durable discovery/history statuses.
2. In **Project Settings → API**, copy the Project URL and public anon/publishable key.
3. In **Authentication → URL Configuration**, set the deployed HTTPS URL as the Site URL and add it to Redirect URLs.
4. Enable email/password sign-in. Configure SMTP before inviting external users if Supabase's default email limits are insufficient.

The migrations create:
- Per-user candidate profiles, saved jobs and application tracker rows protected by Row Level Security.
- A private `candidate-resumes` storage bucket with per-user folder policies and a 10 MiB limit.

The browser receives only `SUPABASE_URL` and `SUPABASE_ANON_KEY`. Never expose a Supabase service-role key in frontend code or public environment variables. The application does not need the service-role key.

## Deploy with Render Blueprint

1. Push `feature/public-ats-connectors` to GitHub.
2. In Render, select **New → Blueprint** and connect `hackathon-profile/jobpilot`.
3. Render reads `render.yaml` and builds the included `Dockerfile`.
4. Set the prompted environment values:
   - `SUPABASE_URL`
   - `SUPABASE_ANON_KEY` (public anon/publishable key)
   - `JOBPILOT_ATS_BOARDS` (JSON board identifiers; see below)
5. To enable AI cover-letter drafts and resume profile extraction, add `GEMINI_API_KEY` as a secret in Render's Environment settings. Optionally set `LLM_MODEL=gemini-2.5-flash`. AI writing remains disabled with a clear message until the key is configured.
6. Deploy and wait for `/api/health` to return HTTP 200.
7. Add the deployed HTTPS URL to Supabase Auth's Site URL and Redirect URLs, then create an account.

The free Render plan may sleep after inactivity and cold-start on the next visit. Choose a paid always-on instance if continuous availability matters.

## Configure real public job boards

Set `JOBPILOT_ATS_BOARDS` to a JSON object of public employer board identifiers:

```json
{"greenhouse":["company-board-token"],"lever":["company-site-name"],"ashby":["company-board-name"],"smartrecruiters":["company-id"],"recruitee":["company-subdomain"],"arbeitnow":["all"],"remotive":["all"]}
```

Use identifiers from the employer's public career page. These are not API keys. Current integrations are read-only Greenhouse, Lever, Ashby, SmartRecruiters and Recruitee employer boards, plus the public Arbeitnow and Remotive feeds. Configure up to 10 board identifiers per source. Global feeds are queried with their public feed identifiers. Results are not a global job index and only include the employers you configure. A 60-second server cache avoids repeatedly querying the same boards.

## Included product features

- Supabase email/password sign-up, sign-in, sign-out and password reset.
- Private candidate profile and job preferences.
- Private PDF/DOCX resume upload (10 MiB) with short-lived signed viewing links.
- Consent-based AI resume extraction to editable profile suggestions; the user must apply and save suggestions manually.
- Search configured public sources (Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Arbeitnow and Remotive) by keyword, location and workplace type.
- Profile-based fit estimate using target roles, skills and location. This is a transparent heuristic, not an AI score; salary is not currently parsed from every source.
- Save jobs and maintain durable application history, including discovered, skipped, CAPTCHA-stopped and failed statuses. CAPTCHA is recorded as a stop state; it is never bypassed.
- Gmail is disabled in the demo UI and marked Coming Soon; recruiter outreach and email sending are not available.
- Authenticated Gemini cover-letter drafting and AI-assisted PDF/DOCX profile extraction when `GEMINI_API_KEY` is configured. Drafts and profile suggestions are review-only; nothing is automatically saved or submitted.
- Responsive bright UI for desktop and mobile.

## Safety and current boundaries

- Public job feeds are read-only; JobPilot preserves the employer's official application URL.
- No CAPTCHA bypass, credential collection, anti-bot circumvention, or automatic real-site application submission.
- A role is not marked as applied merely because its listing was opened.
- AI drafts and extracted profile suggestions are sent to Google Gemini only after the user clicks the relevant AI action. They may contain errors; review every factual claim.
- Resume files are private in Supabase Storage. Do not upload documents you do not want stored with your Supabase project.

## Post-deployment verification

After deployment, run the public smoke checks from the repository root:

```bash
JOBPILOT_BASE_URL=https://your-service.onrender.com python scripts/smoke_test.py
```

The script checks the homepage, static JavaScript, health endpoint, OpenAPI routes, public runtime config and unauthenticated rejection on the AI endpoint. It never prints secret values.

## Health and diagnostics

- Health: `GET /api/health`
- OpenAPI docs: `/docs`
- Public runtime config: `/config.js` (contains only the public Supabase URL/key)
- Job search: `GET /api/jobs`
- AI draft: `POST /api/ai/cover-letter` (requires a valid Supabase access token)
- AI resume parsing: `POST /api/ai/parse-resume` (requires a valid Supabase access token and a private resume path)

## Optional Vercel hosting

Vercel is not the recommended host for this combined Docker/FastAPI application. Keep the full app on Render (or another Docker host) to avoid splitting the API and static assets across providers. A Vercel-only static deployment would not provide the Python API, ATS connectors or AI endpoint.
