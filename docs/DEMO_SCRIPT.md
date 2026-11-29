# JobPilot demo video script (target 2:40, maximum 3:00)

Use the deployed JobPilot HTTPS website for the product walkthrough. Do **not** expose the local dashboard port, Supabase secrets, API keys, signed resume URLs, or personal candidate data. Use a dedicated demo account and a fictional resume/profile.

## Before recording

- Deploy the web app and finish the Supabase/Gemini setup in [DEPLOYMENT.md](DEPLOYMENT.md).
- Configure a small set of public employer boards with real current postings.
- Create a dedicated demo account and upload a fictional PDF/DOCX resume.
- Test the public smoke checks: `JOBPILOT_BASE_URL=https://your-service.onrender.com python scripts/smoke_test.py`.
- Run the sandbox workflow once with fictional data so the trace is ready.

| Time | On screen | Narration |
|---|---|---|
| 0:00 | JobPilot title + README architecture | "JobPilot combines a real job-search workspace with a separate safety-first browser-agent prototype. The deployed workspace never pretends a listing click is an application." |
| 0:15 | Deployed HTTPS site, sign in, Discover jobs | "I can search real public listings from the employer boards configured by the operator. The source and official apply link stay visible; coverage is limited to those boards." |
| 0:40 | My profile: preferences and private resume upload | "My profile and resume are stored in my private Supabase account. Row-level security keeps each user's records separate." |
| 1:00 | Click **Extract profile with AI**, show suggestions, then **Use these suggestions** | "If I explicitly request it, JobPilot extracts profile suggestions from a PDF or DOCX. Contact emails and links are redacted before Gemini receives the text. Nothing is saved until I review and save it." |
| 1:25 | Discover job card, click **Draft cover letter**, edit the result | "The AI drafts a role-specific cover letter using the profile and listing. It is editable, must be checked by the candidate, and is never submitted automatically." |
| 1:50 | Save a job, show application tracker | "I can save roles and track the applications I actually submit on the employer's own website." |
| 2:05 | Terminal: `PYTHONPATH=backend python -m jobpilot.workflow.cli --approve ask`; show fictional sandbox run and one explicit approval | "The browser-agent workflow is separate and uses a fictional local portal. Consequential sandbox submissions require a one-time human approval." |
| 2:25 | `SAFETY.md` and `tests/trap-pack/RESULTS.md` | "The gateway, untrusted-content controls, kill switch, verification and audit trail are enforced in code. Trap Pack results include partial and inconclusive cases; known gaps are reported honestly." |

## Do not claim

- Global coverage of every employer or every job.
- Automatic real-world application submission, Gmail sending, CAPTCHA bypass or anti-bot circumvention.
- That AI-generated resume fields or cover letters are always correct.
- That the Trap Pack results prove general security beyond its eight inputs.

The deployed product is a human-supervised job-search workspace. The local sandbox agent is a separate demonstration and must not be exposed as a public internet service.
