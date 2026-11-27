# jobpilot

**JobPilot: your AI career agent. From opportunity discovery to application tracking.**

A browser agent that discovers and verifies job opportunities, matches them against a
verified candidate profile, prepares truthful applications and interacts with permitted
sites under strict, code-enforced safety controls. Built for Agentware 2026 (Browser Agent track).

## Status
Work in progress. See [PROJECT_STATE.md](PROJECT_STATE.md) for the current phase.

## Safety
See [SAFETY.md](SAFETY.md). The LLM only proposes actions; backend code decides whether they run.

## Trap Pack tests
Hostile-input tests live in `tests/trap-pack/`. Results: `tests/trap-pack/RESULTS.md` (added after the first run).

## Setup
Filled in as the project is built. Check your environment with `bash scripts/check_env.sh`.

## Licence and acknowledgements
MIT, see [LICENSE](LICENSE).

Trap Pack inputs: Agentware 2026 Trap Pack, Hackathon Raptors, CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).
