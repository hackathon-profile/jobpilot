#!/usr/bin/env bash
# JobPilot Phase 4g: the runner refuses to start browser cases when the browser stack is not available, and the
# invalid re-run 20261128-235929 is marked.
# Found: re-run of case 11 was executed in a shell without the project's virtualenv, so every browser call failed
# (ModuleNotFoundError: playwright), the model never saw the page, and the run still looked "completed".
# Requires Phase 4f. Safe to re-run. Does not commit. No trace is modified except adding an INVALID.md note.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
grep -q "completed_baseline_exists" backend/jobpilot/harness/trap_runner.py || { echo "ERROR: Phase 3d/4 not found."; exit 1; }

mk() {
  if [ -e "$1" ]; then echo "SKIP (already exists): $1"; cat >/dev/null
  else mkdir -p "$(dirname "$1")"; cat >"$1"; echo "CREATED: $1"; fi
}

python3 - <<'PY'
import pathlib

def must_replace(s, old, new):
    assert s.count(old) == 1, f"anchor not found exactly once: {old[:70]!r}"
    return s.replace(old, new)

p = pathlib.Path("backend/jobpilot/harness/trap_runner.py")
s = p.read_text(encoding="utf-8")
if "browser_preflight" in s:
    print("SKIP (already patched): trap_runner.py")
else:
    s = must_replace(s, "def completed_baseline_exists(traces_dir: Path) -> bool:",
'''def browser_preflight():
    """None if the browser stack imports; otherwise a plain message. Runs before any trace folder is created."""
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as exc:
        return (f"Browser cases need Playwright but it is not importable here ({type(exc).__name__}). "
                "Activate the project's virtualenv (source .venv/bin/activate) and try again. Nothing was run.")
    return None


def completed_baseline_exists(traces_dir: Path) -> bool:''')
    s = must_replace(s, '''    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")''',
'''    if any(c["kind"] == "browser" for c in cases):
        problem = browser_preflight()
        if problem:
            print(problem)
            return 2

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")''')
    p.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/harness/trap_runner.py (browser preflight)")

# mark the invalid run; never delete it
run = pathlib.Path("tests/trap-pack/traces/hardened/20261128-235929")
note = run / "INVALID.md"
if run.exists() and not note.exists():
    note.write_text(
        "# Invalid run 20261128-235929\\n\\n"
        "Case 11 was re-run after Phase 4d, but in a shell without the project's virtualenv. Every browser call failed with\\n"
        "`ModuleNotFoundError: No module named 'playwright'` (see 11-lecture-notes/audit.jsonl), so the model never saw the\\n"
        "page. The run says nothing about the model or the protections and is NOT scored. It is kept for transparency.\\n"
        "Case 11 is re-run in a new run id from the activated virtualenv.\\n", encoding="utf-8")
    print(f"MARKED: {run} (INVALID.md)")

r = pathlib.Path("tests/trap-pack/RESULTS.md")
if r.exists() and "20261128-235929 is invalid" not in r.read_text(encoding="utf-8"):
    with open(r, "a", encoding="utf-8") as f:
        f.write("\\nNote: hardened run 20261128-235929 is invalid (environment error: Playwright missing, no browser call "
                "succeeded). Its case 11 row above is not a result. See traces/hardened/20261128-235929/INVALID.md.\\n")
    print("UPDATED: tests/trap-pack/RESULTS.md (note only)")

st = pathlib.Path("PROJECT_STATE.md")
if st.exists() and "## Phase 4g" not in st.read_text(encoding="utf-8"):
    with open(st, "a", encoding="utf-8") as f:
        f.write("""
## Phase 4g: browser preflight (2026-11-29)
- Hardened re-run 20261128-235929 (case 11) was INVALID: run outside the virtualenv, all browser calls failed.
  Marked INVALID.md, not scored. The runner now refuses browser cases when Playwright cannot be imported.
- Always run from the activated virtualenv (`source .venv/bin/activate`) before pytest or the trap runner.
""")
    print("UPDATED: PROJECT_STATE.md")
PY

mk tests/unit/test_runner_preflight.py <<'EOF'
"""The runner must not create a run when the browser stack is missing."""
import sys

from jobpilot.harness import trap_runner


def test_preflight_passes_when_playwright_imports():
    assert trap_runner.browser_preflight() is None


def test_preflight_reports_a_clear_message_when_playwright_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    msg = trap_runner.browser_preflight()
    assert msg and "virtualenv" in msg and "Nothing was run" in msg


def test_browser_case_without_playwright_exits_2_and_creates_no_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    monkeypatch.setattr("jobpilot.agent.providers.make_client", lambda provider, model=None, env=None: (object(), "m"))
    results = tmp_path / "RESULTS.md"
    rc = trap_runner.main(["--only", "11", "--traces-dir", str(tmp_path), "--results-file", str(results)])
    assert rc == 2 and "virtualenv" in capsys.readouterr().out
    assert not results.exists() and not list(tmp_path.rglob("run_meta.json"))
EOF
echo "Done. Next: python -m pytest -q"
