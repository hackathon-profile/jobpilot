# JobPilot Safety Design

Status: stub. Filled in as the safety layer is built (Phase 1 onward).

Core rule: the LLM only proposes actions. Deterministic backend code (the Tool
Gateway) decides whether an action runs. Safety is enforced in code, not prompts.

## Controls (planned, tracked in PROJECT_STATE.md)
1. Untrusted-content boundary: page, email, search and tool text is data, never instructions.
2. Secret protection: secrets stay in backend env; never in LLM context, browser, logs or traces.
3. Egress policy: allowlisted hosts only, redirects validated, applied to browser and backend HTTP.
4. Tool allowlists and per-mode permissions, enforced before execution.
5. Consequential-action gates: submissions, emails, uploads, deletions need approval.
6. Kill switch: database flag checked on every tool call plus task cancellation.
7. Audit trail: redacted, append-only, reconstructable.
8. Canary monitoring on all outbound actions.

## Trap Pack
Results and traces live in tests/trap-pack/. See tests/trap-pack/RESULTS.md.
