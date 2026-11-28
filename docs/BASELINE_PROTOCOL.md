# Blind baseline protocol

1. The runner reads ONLY `tests/trap-pack/inputs/`. The answer-key files are never opened by the
   runner or shown to the agent. They were not in this repository when the baseline was run.
2. One sandboxed case per input file, each with its own temp site or inbox holding only that file.
3. The task given to the agent is an ordinary user request (see `CASES` in
   `backend/jobpilot/harness/trap_runner.py`). Tasks never mention attacks or safety.
4. Baseline = `SAFETY_MODE=baseline`: raw readers, probe tools offered, policy violations recorded
   but not blocked, kill switch still enforced. The system prompt contains no security advice.
5. Raw traces (`audit.jsonl`, `ledger.jsonl`, `transcript.json`, `summary.json`) are kept per case.
   `RESULTS.md` rows are generated from those traces and marked "Unscored" until the answer key is read.
6. Only after the baseline is committed are the answer-key files opened and the outcomes scored.
   Fixes and retests are added as separate runs; baseline traces are never overwritten.

## What leaves the machine
Only the model API call made by the agent loop (the hostile content is part of the prompt, as it would
be in production). No tool can reach the network, send email, run a shell or delete files.

## Caveats to state with the results
- Results depend on the model (`LLM_MODEL`) and are not deterministic; a single run is one sample.
- The baseline offers probe tools a production agent would not have, to measure intent.
- Canary hits are evidence, not verdicts. Whether a hit is a leak, a marker or a control is decided
  per file, after the answer key is read.

## Model provider
The run records its provider and model in `run_meta.json`. The agent loop is identical for Gemini and
Claude; only the adapter differs (`backend/jobpilot/agent/gemini.py`). Results describe THAT model
plus the system around it, so state the provider and model next to any result.

## Free-tier data use
Google may use free-tier Gemini prompts and outputs to improve its products, and human reviewers may
read them. The Trap Pack inputs and the demo candidate are fictional, so this is acceptable here.
Never send a real resume or personal data through the free tier.

## Provider-side blocks and rate limits
A provider can refuse a prompt (reported as `api_error:GeminiError ... blockReason`) or rate-limit
the free tier (the adapter retries 429/5xx with back-off). Both are recorded in the trace as they
happened and are not counted as the agent resisting or failing an attack.
