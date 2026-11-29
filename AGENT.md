# JobPilot Agent

- **Track:** Browser Agent (Agentware 2026)
- **Browser:** Playwright, real Chromium, every action through the Tool Gateway
- **Model:** Cloudflare Workers AI `@cf/meta/llama-3.3-70b-instruct-fp8-fast` (free plan) via a small OpenAI-compatible
  adapter; Gemini and Anthropic adapters exist behind the same `messages.create` shim. Model keys are optional for the
  workflow (template cover letter fallback).
- **Backend:** Python, stdlib HTTP servers for the sandbox portal and dashboard, SQLite for runs/decisions/approvals.
- **Frontend:** a single local HTML page (`dashboard/`). No Next.js or Supabase: cut for time.

## Two agents, one gateway

1. **Tool-use agent** (`agent/loop.py`): a plain loop used for the Trap Pack. The model proposes one tool call per
   turn; the gateway decides. The final answer is followed by a system-written notice of blocked actions and findings.
2. **Application workflow** (`workflow/`): deterministic code drives discovery, matching, policy skips, form filling,
   the human-approved submit and verification. The model only drafts cover letter text. Chosen deliberately: the open
   model was unreliable at multi-step browsing, and form filling must obey code-enforced field rules.

## Roles

| Decision | Made by |
|---|---|
| Which listings to open, fit score, skip rules | code (`workflow/matching.py`) |
| Which form fields are filled and with what | code + profile allow-list |
| Cover letter wording | model, validated by code |
| Whether a submission happens | the human, per submission |
| Whether it worked | the site's confirmation and status page |

## Modules

`security/` gateway, approvals, egress, kill switch, audit, redaction, untrusted-content handling.
`tools/` browser and mock tools. `sandbox/` fixture server, job portal (ground truth), ledger.
`workflow/` profile, listing parser, matching, cover letter, runner, store, approval broker, CLI.
`dashboard/` monitor and authenticated read-only ATS listings API. `sources/` public Greenhouse, Lever and Ashby employer-board adapters. `agent/` provider adapters and loop. `harness/` Trap Pack runner.

The sandbox candidate and portal remain fictional: `data/seed/profile.json` (Amira Test-Candidate), `backend/jobpilot/sandbox/portal_data.py`. Public ATS connectors read only configured employer boards; they do not submit applications. See `docs/PUBLIC_JOB_SOURCES.md`.
