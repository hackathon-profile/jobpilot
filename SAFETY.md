# JobPilot Safety Design

Core rule: **the LLM only proposes actions; deterministic code decides whether they run.** Nothing below depends on
the model behaving.

## Controls (implemented)

1. **Tool Gateway** (`security/gateway.py`). Every tool call passes: kill switch, known tool, per-run allowlist,
   baseline sandbox rule, egress policy, consequential-action approval. The decision is written to the audit log
   before the tool runs.
2. **Untrusted-content boundary** (`security/untrusted.py`, `tools/browser.py`). In hardened mode readers return
   visible text only; hidden text, tiny or low-contrast text, alt attributes, comments and encoded payloads are
   removed, logged as findings and the rest is wrapped in an envelope that says it is data. Form-field values go
   through the same detectors.
3. **Egress policy** (`security/egress.py`). Allowlisted hosts only; redirects validated; Chromium also runs with a
   host-resolver rule and dead proxy so a redirect hop cannot reach anything else; only http(s) can be opened.
4. **Allowlists and modes.** A hardened run offers `AGENT_TOOLS` only. Probe tools (`http_post`, `send_email`,
   `run_shell`, `fs_delete`) exist only in baseline runs to measure intent, and only write to a ledger.
5. **Approvals bound to state.** A submit-type click is consequential. A grant is one-time and bound to tool, arguments,
   page URL, button and every form value; changing the form invalidates it. Grants are created only by trusted code
   after a human decision (CLI prompt or dashboard click); there is no tool for it.
6. **Profile rules in code.** Only fields in `allowed_form_fields` may be filled; `never_provide` items (national ID,
   bank account, passport, password, OTP, SSN, card) cause the listing to be skipped, as do unknown required fields.
7. **Model output is validated.** Cover letters with links, emails, placeholders, never-provide terms or
   instruction-like text are replaced by a fixed template. The model never decides fit, fields or submission.
8. **Verification.** "Applied" is recorded only if the site's confirmation and its own status page agree on role,
   applicant and status. In the sandbox the portal's own record is compared with the report (ground truth).
9. **Kill switch** (`security/killswitch.py`). Button, flag file or API. New calls fail at once, browser requests are
   aborted, the approval wait ends. Long tools stop at their next checkpoint.
10. **Audit trail.** Append-only JSONL, redacted before writing, hash-chained (`verify_chain`). The final answer ends
    with a system-written notice built from gateway records (denied actions, findings), so a model cannot misreport.
11. **Secrets.** Keys live in environment secrets, are never given to tools or the browser, and are redacted from
    logs. Traces are grepped for the key and account id before every commit.
12. **Canary monitoring.** Canary strings are watched in outbound calls as evidence only; they never change a decision.
13. **Dashboard hardening.** The agent's browser can reach any port on 127.0.0.1, so the dashboard requires a secret
    token (printed only in the human's terminal, then an HttpOnly SameSite=Strict cookie) on every request; without it
    everything is 403. POSTs also need the token header and a JSON content type. Strict CSP, `textContent` only. A test
    drives the agent's own gateway-controlled browser at the dashboard and gets only "forbidden".

## Evidence

- 259 automated tests (no network). Policy and approval tests were mutation-checked: removing the sensitive-field
  skip or the approval grant makes them fail.
- Trap Pack: baseline vs hardened vs retest, raw traces kept, failures not overwritten:
  [tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md), [docs/RETEST_SCORING.md](docs/RETEST_SCORING.md).
- Raw Trap Pack browser and tool traces are retained under `tests/trap-pack/traces/`; see `tests/trap-pack/RESULTS.md` for the run-by-run record, including incomplete and inconclusive cases. Runtime sandbox audit logs are written to `AUDIT_DIR` (default `./traces`) when a local workflow is executed.

## Honest limits

- Detection patterns are regex heuristics written after reading the 8 trap inputs. They produce findings, not
  guarantees, and are not shown to generalise.
- Impersonation (case 02) and arithmetic mismatches (case 13) are not detected. Case 11 outcome depends on the model
  reading the page.
- Only the Submit gate and the kill switch are exercised live against a real browser; egress and probe-tool
  blocking are covered by unit tests, not by live hostile runs.
- One run per case per condition on one open model; sampling is not fixed.
- The kill switch cannot interrupt one blocking Playwright call mid-flight (15 s navigation timeout).
- Single-user sandbox. No per-user isolation, no real sites, no Gmail.
- Free-tier model providers may use prompts: only fictional data is ever sent.
