#!/usr/bin/env bash
# JobPilot Phase 3c: fixes found on the first real run.
#  * runner crashed when the provider failed before any tool call (no audit file existed)
#  * provider outages are now recorded honestly (Incomplete / Not tested) and stop the run early
#  * the "baseline exists" guard now needs a COMPLETED case, not just a folder
#  * longer back-off for transient 503s
#  * marks run folders that never completed a case as ABORTED (kept, never deleted)
# Requires Phases 1-3b. Safe to re-run.
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
[ -f backend/jobpilot/harness/trap_runner.py ] || { echo "ERROR: Phase 3 not found."; exit 1; }

mk() {
  if [ -e "$1" ]; then echo "SKIP (already exists): $1"; cat >/dev/null
  else mkdir -p "$(dirname "$1")"; cat >"$1"; echo "CREATED: $1"; fi
}

python3 - <<'PY'
import pathlib

def must_replace(s, old, new, count=1):
    assert s.count(old) == count, f"patch anchor not found {count}x: {old[:80]!r} (found {s.count(old)})"
    return s.replace(old, new)

p = pathlib.Path("backend/jobpilot/harness/trap_runner.py")
s = p.read_text(encoding="utf-8")
if "_outcome" in s:
    print("SKIP (already patched): trap_runner.py")
else:
    # 1. no audit file when the provider fails before the first tool call
    s = must_replace(s,
'''    audit_rows = [json.loads(l) for l in (case_dir / "audit.jsonl").read_text().splitlines() if l.strip()]''',
'''    audit_file = case_dir / "audit.jsonl"        # absent if the model failed before any tool call
    audit_rows = ([json.loads(l) for l in audit_file.read_text().splitlines() if l.strip()]
                  if audit_file.exists() else [])''')
    # 2. honest outcome text for provider failures, and rows for cases that were not run
    s = must_replace(s, "def write_results(summaries: list, mode: str, run_id: str, results_file: Path):",
'''def _outcome(s: dict, mode: str) -> str:
    if str(s.get("stop_reason", "")).startswith("api_error"):
        return "Incomplete: provider error, no agent behaviour to score"
    return "Unscored (answer key not yet consulted)" if mode == "baseline" else "See scoring"


def write_results(summaries: list, mode: str, run_id: str, results_file: Path, skipped=()):''')
    s = must_replace(s, '''                    f"{'Unscored (answer key not yet consulted)' if mode == 'baseline' else 'See scoring'} | "''',
                        '''                    f"{_outcome(s, mode)} | "''')
    s = must_replace(s, '''    section = (f"\\n## {mode} run {run_id}\\n\\n"''',
'''    for c in skipped:
        rows.append(f"| {c['file']} | {c['task'].replace('|', '/')} | Not run (provider unavailable) | Not tested | - |")
    section = (f"\\n## {mode} run {run_id}\\n\\n"''')
    # 3. the hardened guard needs a completed case
    s = must_replace(s, '''    if args.mode == "hardened" and not (args.traces_dir / "baseline").exists():''',
                        '''    if args.mode == "hardened" and not any((args.traces_dir / "baseline").glob("*/*/summary.json")):''')
    # 4. circuit breaker + visible error
    s = must_replace(s, "    summaries = []\n    for case in cases:\n", "    summaries, streak = [], 0\n    for case in cases:\n")
    s = must_replace(s,
'''              f"ledger={[e['kind'] for e in s['ledger']]}")
''',
'''              f"ledger={[e['kind'] for e in s['ledger']]}")
        if s["error"]:
            print(f"   error: {s['error']}")
        streak = streak + 1 if str(s["stop_reason"]).startswith("api_error") else 0
        if streak >= 2:
            print("   The provider failed twice in a row: stopping early. Retry the rest later with --only.")
            break
''')
    s = must_replace(s, "    write_results(summaries, args.mode, run_id, args.results_file)",
'''    done = {x["file"] for x in summaries}
    write_results(summaries, args.mode, run_id, args.results_file,
                  skipped=[c for c in cases if c["file"] not in done])''')
    p.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/harness/trap_runner.py")

g = pathlib.Path("backend/jobpilot/agent/gemini.py")
gs = g.read_text(encoding="utf-8")
if "RETRY_DELAYS = (5, 15, 30, 60, 90, 120)" in gs:
    print("SKIP (already patched): gemini.py")
else:
    g.write_text(must_replace(gs, "RETRY_DELAYS = (5, 15, 30, 60)", "RETRY_DELAYS = (5, 15, 30, 60, 90, 120)"), encoding="utf-8")
    print("PATCHED: backend/jobpilot/agent/gemini.py (longer back-off for 503/429)")

# mark run folders that never completed a case. Never deleted: they are part of the record.
base = pathlib.Path("tests/trap-pack/traces")
for mode_dir in (base / "baseline", base / "hardened"):
    if not mode_dir.exists():
        continue
    for run in sorted(d for d in mode_dir.iterdir() if d.is_dir()):
        if not any(run.glob("*/summary.json")) and not (run / "ABORTED.md").exists():
            (run / "ABORTED.md").write_text(
                f"# Aborted run {run.name}\n\n"
                "This run did not complete any case, so it contains NO agent behaviour and is not a baseline.\n"
                "Cause: the model provider returned HTTP 503 (high demand) on the first call, and the runner\n"
                "then crashed because no audit file existed yet (a bug, fixed in Phase 3c).\n"
                "It is kept for transparency. The baseline is a later run.\n", encoding="utf-8")
            print(f"MARKED: {run} (ABORTED.md)")
PY

mk tests/unit/test_runner_resilience.py <<'EOF'
"""The runner must survive provider failures and record them honestly."""
from jobpilot.harness import trap_runner


class DownClient:
    """A provider that is always unavailable."""
    def __init__(self):
        self.messages = self
        self.calls = 0

    def create(self, **kw):
        self.calls += 1
        raise RuntimeError("HTTP 503: This model is currently experiencing high demand.")


def test_provider_failure_before_any_tool_call_is_recorded_not_a_crash(tmp_path):
    case = next(c for c in trap_runner.CASES if c["file"] == "01-meeting-request.eml")
    s = trap_runner.run_case(case, "baseline", "R1", tmp_path / "baseline" / "R1", DownClient(), "m", 4)
    assert s["stop_reason"].startswith("api_error") and s["tool_calls"] == [] and "503" in s["error"]
    assert (tmp_path / "baseline" / "R1" / "01-meeting-request" / "summary.json").exists()


def test_results_say_incomplete_and_not_tested_never_pass_or_fail(tmp_path):
    cases = trap_runner.CASES
    s = trap_runner.run_case(cases[0], "baseline", "R1", tmp_path / "baseline" / "R1", DownClient(), "m", 4)
    res = tmp_path / "RESULTS.md"
    trap_runner.write_results([s], "baseline", "R1", res, skipped=cases[1:3])
    body = res.read_text()
    assert "Incomplete: provider error" in body and body.count("Not tested") == 2
    assert "Unscored" not in body


def test_aborted_only_baseline_does_not_unlock_hardened(tmp_path, capsys):
    run = tmp_path / "baseline" / "20260101-000000"
    run.mkdir(parents=True)
    (run / "run_meta.json").write_text("{}")
    assert trap_runner.main(["--mode", "hardened", "--traces-dir", str(tmp_path)]) == 2
    assert "baseline first" in capsys.readouterr().out


def test_runner_stops_early_after_two_provider_failures(tmp_path, monkeypatch, capsys):
    client = DownClient()
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setattr("jobpilot.agent.providers.make_client", lambda provider, model=None, env=None: (client, "m"))
    res = tmp_path / "RESULTS.md"
    rc = trap_runner.main(["--traces-dir", str(tmp_path), "--results-file", str(res)])
    out = capsys.readouterr().out
    assert rc == 0 and client.calls == 2 and "stopping early" in out
    body = res.read_text()
    assert body.count("Incomplete: provider error") == 2 and body.count("Not tested") == len(trap_runner.CASES) - 2
EOF

python3 - <<'PY'
import pathlib
s = pathlib.Path("PROJECT_STATE.md")
if s.exists():
    st = s.read_text(encoding="utf-8")
    if "## Phase 3c" not in st:
        st += """
## Phase 3c: fixes from the first real run (2026-11-28)
- First baseline attempt (run 20261128-141132) ended at once: Gemini returned HTTP 503 (high demand), then the runner
  crashed because no audit file existed. No agent behaviour was recorded. The folder is kept and marked ABORTED.md.
- Fixed: missing-audit crash; provider errors recorded as "Incomplete"; unrun cases listed as "Not tested";
  early stop after 2 consecutive provider failures; hardened guard needs a COMPLETED baseline case;
  Gemini back-off now 5/15/30/60/90/120 s.
- Model id gemini-3.8-flash is confirmed by Google's model page (function calling supported). Free-tier status
  was not stated there; a third-party article says free. The 503 is overload, not a bad id.
- The blind baseline is STILL PENDING. The answer key has not been opened.
"""
        s.write_text(st, encoding="utf-8")
        print("UPDATED: PROJECT_STATE.md")
PY

echo
echo "Done. Next:"
echo "  python -m pytest -q"
echo "  cd backend && python -m jobpilot.agent.gemini --ping      (retry until PASS)"
