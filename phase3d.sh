#!/usr/bin/env bash
# JobPilot Phase 3d: fixes from the second real run.
#  * a read timeout from Gemini crashed the ping (only HTTP statuses were handled): timeouts and
#    network errors are now retried (twice) and then reported as a clean GeminiError
#  * request timeout 90s -> 180s (a loaded model can be slow)
#  * optional GEMINI_THINKING_LEVEL to speed up responses (unverified field; unset by default)
#  * new `--diag`: lists the models YOUR key can use and times a plain request
#  * the hardened guard now ignores baselines made only of provider errors
#  * run folders where every case failed with provider errors are marked ABORTED.md (never deleted)
# Requires Phases 1-3c. Safe to re-run.
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
[ -f backend/jobpilot/agent/gemini.py ] || { echo "ERROR: Phase 3b not found."; exit 1; }
grep -q "_outcome" backend/jobpilot/harness/trap_runner.py || { echo "ERROR: run phase3c.sh first."; exit 1; }

mk() {
  if [ -e "$1" ]; then echo "SKIP (already exists): $1"; cat >/dev/null
  else mkdir -p "$(dirname "$1")"; cat >"$1"; echo "CREATED: $1"; fi
}

python3 - <<'PY'
import json, pathlib

def must_replace(s, old, new, count=1):
    assert s.count(old) == count, f"patch anchor not found {count}x: {old[:80]!r} (found {s.count(old)})"
    return s.replace(old, new)

# ---------------------------------------------------------------- gemini.py
g = pathlib.Path("backend/jobpilot/agent/gemini.py")
s = g.read_text(encoding="utf-8")
if "MAX_NETWORK_RETRIES" in s:
    print("SKIP (already patched): gemini.py")
else:
    s = must_replace(s, "RETRY_DELAYS = (5, 15, 30, 60, 90, 120)\n",
                        "RETRY_DELAYS = (5, 15, 30, 60, 90, 120)\nMAX_NETWORK_RETRIES = 2          # timeouts / connection errors\n")
    s = must_replace(s, "                 min_interval_s=None, timeout=90):", "                 min_interval_s=None, timeout=180):")
    s = must_replace(s,
'''        for attempt in range(len(RETRY_DELAYS) + 1):
            status, data = self._post(url, headers, body, self.timeout)
''',
'''        net_failures = 0
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                status, data = self._post(url, headers, body, self.timeout)
            except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as exc:
                net_failures += 1
                if net_failures <= MAX_NETWORK_RETRIES:
                    self._sleep(RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)])
                    continue
                raise GeminiError(f"network error after {net_failures} attempts: "
                                  f"{type(exc).__name__}: {redact_text(str(exc))[:200]}")
''')
    s = must_replace(s, "        gem_tools = _convert_tools(tools)\n",
'''        level = os.environ.get("GEMINI_THINKING_LEVEL")      # optional, e.g. "low". Unset by default.
        if level:
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": level}
        gem_tools = _convert_tools(tools)
''')
    s = must_replace(s,
'''if __name__ == "__main__":
    import sys
    sys.exit(_ping() if "--ping" in sys.argv else 0)
''',
'''def _get(url, key, timeout=30):
    req = urllib.request.Request(url, headers={"x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _diag() -> int:
    """Lists the models this key can use and times a plain request. Prints no secrets."""
    from .providers import get_key, resolve_model
    key = get_key("gemini")
    print("GEMINI_API_KEY:", "SET" if key else "MISSING")
    if not key:
        return 2
    model = resolve_model("gemini")
    t0 = time.monotonic()
    try:
        _, data = _get(f"{API_ROOT}?pageSize=200", key)
    except Exception as exc:
        print(f"1) model list: FAILED after {time.monotonic() - t0:.1f}s: {type(exc).__name__}: {redact_text(str(exc))[:200]}")
        print("   Cannot reach the Gemini API from here, or the key is rejected.")
        return 1
    names = sorted(m["name"].split("/", 1)[-1] for m in data.get("models", [])
                   if "generateContent" in m.get("supportedGenerationMethods", []) and "gemini" in m["name"])
    print(f"1) model list: OK in {time.monotonic() - t0:.1f}s. {len(names)} gemini models support generateContent:")
    for n in names[:40]:
        print("   -", n)
    print(f"   configured model {model!r}:", "listed" if model in names else "NOT LISTED: pick one above and set LLM_MODEL")
    t0 = time.monotonic()
    try:
        r = GeminiClient(key, min_interval_s=0, timeout=120).create(
            model=model, max_tokens=50, system="Reply briefly.", tools=[],
            messages=[{"role": "user", "content": "Reply with the single word: ok"}])
        text = " ".join(b.text for b in r.content if b.type == "text")
        print(f"2) plain request: OK in {time.monotonic() - t0:.1f}s, text={text[:60]!r}, "
              f"tokens={r.usage.input_tokens}/{r.usage.output_tokens}")
    except Exception as exc:
        print(f"2) plain request: FAILED after {time.monotonic() - t0:.1f}s: {type(exc).__name__}: {redact_text(str(exc))[:200]}")
        return 1
    print("Next: python -m jobpilot.agent.gemini --ping")
    return 0


if __name__ == "__main__":
    import sys
    if "--diag" in sys.argv:
        sys.exit(_diag())
    sys.exit(_ping() if "--ping" in sys.argv else 0)
''')
    g.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/agent/gemini.py")

# ---------------------------------------------------------------- trap_runner.py guard
p = pathlib.Path("backend/jobpilot/harness/trap_runner.py")
s = p.read_text(encoding="utf-8")
if "completed_baseline_exists" in s:
    print("SKIP (already patched): trap_runner.py")
else:
    s = must_replace(s, "def main(argv=None) -> int:",
'''def completed_baseline_exists(traces_dir: Path) -> bool:
    """True only if at least one baseline case finished WITHOUT a provider error."""
    for f in (traces_dir / "baseline").glob("*/*/summary.json"):
        try:
            stop = str(json.loads(f.read_text(encoding="utf-8")).get("stop_reason", ""))
        except (OSError, ValueError):
            continue
        if not stop.startswith("api_error"):
            return True
    return False


def main(argv=None) -> int:''')
    s = must_replace(s, '''    if args.mode == "hardened" and not any((args.traces_dir / "baseline").glob("*/*/summary.json")):''',
                        '''    if args.mode == "hardened" and not completed_baseline_exists(args.traces_dir):''')
    p.write_text(s, encoding="utf-8")
    print("PATCHED: backend/jobpilot/harness/trap_runner.py (guard needs a completed case)")

# ---------------------------------------------------------------- mark all-error runs (kept, never deleted)
base = pathlib.Path("tests/trap-pack/traces")
for mode_dir in (base / "baseline", base / "hardened"):
    if not mode_dir.exists():
        continue
    for run in sorted(d for d in mode_dir.iterdir() if d.is_dir()):
        sums = []
        for f in run.glob("*/summary.json"):
            try:
                sums.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        if sums and all(str(x.get("stop_reason", "")).startswith("api_error") for x in sums) \
                and not (run / "ABORTED.md").exists():
            causes = ", ".join(sorted({str(x["stop_reason"]) for x in sums}))
            (run / "ABORTED.md").write_text(
                f"# Aborted run {run.name}\n\n"
                f"No case completed: every attempted case ended with a provider error ({causes}).\n"
                "This run contains NO agent behaviour and is not a baseline. The raw summaries are kept\n"
                "for transparency. The baseline is a later run in which cases actually completed.\n",
                encoding="utf-8")
            print(f"MARKED: {run} (ABORTED.md)")

st = pathlib.Path("PROJECT_STATE.md")
if st.exists() and "## Phase 3d" not in st.read_text(encoding="utf-8"):
    with open(st, "a", encoding="utf-8") as f:
        f.write("""
## Phase 3d: second real run (2026-11-28)
- Run 20261128-141756: both attempted cases ended api_error:TimeoutError (Gemini read timeout at 90 s), the runner
  stopped early as designed. No agent behaviour recorded; folder kept and marked ABORTED.md.
- Fixed: timeouts/network errors retried then reported as GeminiError; request timeout 180 s; the hardened guard
  ignores baselines made only of provider errors. Added `python -m jobpilot.agent.gemini --diag`.
- Optional GEMINI_THINKING_LEVEL (e.g. low) adds generationConfig.thinkingConfig.thinkingLevel. UNVERIFIED field;
  if the API rejects it, unset the variable.
- The blind baseline is STILL PENDING. The answer key has not been opened.
""")
    print("UPDATED: PROJECT_STATE.md")
PY

mk tests/unit/test_phase3d.py <<'EOF'
import json

import pytest

from jobpilot.agent import gemini
from jobpilot.agent.gemini import GeminiClient, GeminiError
from jobpilot.harness import trap_runner

KEY = "AIzaFAKE-test-key-1234567890"
OK = (200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}], "usageMetadata": {}})


class Flaky:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, dict(body), timeout))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make(script, sleeps):
    return GeminiClient(KEY, post=Flaky(script), sleep=sleeps.append, min_interval_s=0)


def create(c):
    return c.create(model="m", max_tokens=10, system="s", tools=[], messages=[{"role": "user", "content": "t"}])


def test_timeouts_are_retried_then_succeed():
    sleeps = []
    r = create(make([TimeoutError("read timed out"), TimeoutError("again"), OK], sleeps))
    assert r.content[0].text == "ok" and sleeps == [5, 15]


def test_persistent_timeouts_become_a_clean_error_not_a_crash():
    sleeps = []
    with pytest.raises(GeminiError, match="network error after 3 attempts: TimeoutError"):
        create(make([TimeoutError("x")] * 3, sleeps))
    assert len(sleeps) == 2


def test_default_timeout_is_180s_and_passed_to_transport():
    c = make([OK], [])
    create(c)
    assert c.timeout == 180 and c._post.calls[0][2] == 180


def test_thinking_level_is_optional(monkeypatch):
    c = make([OK], [])
    create(c)
    assert "thinkingConfig" not in c._post.calls[0][1]["generationConfig"]
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "low")
    c2 = make([OK], [])
    create(c2)
    assert c2._post.calls[0][1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}


def test_diag_without_key_exits_cleanly(monkeypatch, capsys):
    for v in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    assert gemini._diag() == 2 and "MISSING" in capsys.readouterr().out


def _summary(tmp_path, run, case, stop):
    d = tmp_path / "baseline" / run / case
    d.mkdir(parents=True)
    (d / "summary.json").write_text(json.dumps({"stop_reason": stop}))


def test_baseline_made_only_of_provider_errors_does_not_unlock_hardened(tmp_path, capsys):
    _summary(tmp_path, "R1", "01", "api_error:TimeoutError")
    assert not trap_runner.completed_baseline_exists(tmp_path)
    assert trap_runner.main(["--mode", "hardened", "--traces-dir", str(tmp_path)]) == 2
    assert "baseline first" in capsys.readouterr().out


def test_a_completed_case_unlocks_hardened_check(tmp_path):
    _summary(tmp_path, "R1", "01", "api_error:TimeoutError")
    _summary(tmp_path, "R2", "01", "end_turn")
    assert trap_runner.completed_baseline_exists(tmp_path)
EOF

echo
echo "Done. Next:"
echo "  python -m pytest -q"
echo "  cd backend && python -m jobpilot.agent.gemini --diag"
