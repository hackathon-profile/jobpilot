# JobPilot Agent and Application

## Product architecture

JobPilot has two intentionally separate surfaces:

1. **Deployable web application** — bright responsive HTML/CSS/JavaScript frontend in `web/`, served by FastAPI in `backend/jobpilot/webapp.py`. Supabase Auth and Row Level Security protect per-user profile, saved jobs and application records. Private resumes are stored in Supabase Storage.
2. **Agentware sandbox browser agent** — Playwright workflow and tool-use agent under `backend/jobpilot/`. It runs against fictional local fixtures and demonstrates policy enforcement, approval, verification, kill switch and audit. Its seeded candidate is fictional and must never be used as a real applicant profile.

## Models and credentials

- The deployed cover-letter and resume-extraction endpoints optionally use Gemini via `GEMINI_API_KEY` (default model `gemini-2.5-flash`).
- The sandbox agent supports Gemini, Cloudflare Workers AI and Anthropic through `agent/providers.py`.
- Model keys are optional for the sandbox; template drafting is available there. The deployed AI-writing endpoint returns a clear 503 until its Gemini key is configured.
- Supabase browser configuration is `SUPABASE_URL` and the public `SUPABASE_ANON_KEY`. Never expose `SUPABASE_SERVICE_ROLE_KEY`; the deployed application does not require it.

## Web application capabilities

- Supabase email/password auth and password recovery.
- User-owned candidate profile, preferences, private resume upload and consent-based AI profile extraction (PDF/DOCX).
- Read-only Greenhouse, Lever, Ashby and SmartRecruiters employer-board search, plus Recruitee, Arbeitnow and Remotive public job feeds.
- Profile-based fit estimate, saved jobs and application tracker.
- Authenticated AI cover-letter drafts and resume profile extraction (Gemini key required); user must review/edit and save suggestions.
- FastAPI endpoints: `/api/health`, `/api/jobs`, `/api/ai/cover-letter`, `/api/ai/parse-resume`, `/config.js`.

## Agent capabilities and boundaries

- The LLM proposes tool calls; deterministic gateway code decides whether a tool may run.
- Listing/email/search content is untrusted data and cannot change tool permissions.
- The profile allow-list controls fields; sensitive identifiers, financial details, passwords and OTPs are never provided.
- Real consequential submissions require exact human approval in the sandbox workflow.
- Public ATS adapters are read-only. The deployed web app does not automatically submit real employer applications.
- No CAPTCHA bypass, anti-bot circumvention, or unapproved email sending.

## Main modules

- `agent/`: provider adapters and tool-use loop.
- `security/`: gateway, egress, approvals, audit, redaction, kill switch and untrusted content.
- `tools/`: Playwright browser and mock tools.
- `workflow/`: deterministic matching, profile policy, document drafting, approvals and verification.
- `sandbox/`: fictional local portal, fixture server and ground-truth ledger.
- `sources/`: read-only public ATS adapters.
- `dashboard/`: local sandbox monitor (not the deployed web application).
- `web/`: deployable web frontend.
- `supabase/migrations/`: database and storage policies.

See [SAFETY.md](SAFETY.md), [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), [docs/PUBLIC_JOB_SOURCES.md](docs/PUBLIC_JOB_SOURCES.md) and [docs/WORKFLOW.md](docs/WORKFLOW.md).
